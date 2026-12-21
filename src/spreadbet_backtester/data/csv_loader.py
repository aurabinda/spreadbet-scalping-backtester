"""CSV loaders for intraday bid/ask bars and quote ticks.

Everything is driven by a :class:`CsvFormat`, so a new data vendor's layout is
a new ``CsvFormat`` instance, not new code. Loaders return either a pandas
DataFrame (fast, for research and vectorised signals) or a list of
:class:`BidAskBar` / :class:`QuoteTick` records (for the event-driven engine).

Canonical DataFrame layouts (index is a tz-aware UTC ``DatetimeIndex`` named
``timestamp``, sorted, unique):

* bars:  ``bid_open bid_high bid_low bid_close ask_open ask_high ask_low ask_close volume``
* ticks: ``bid ask bid_size ask_size``

Data that only has one price side (bid-only HistData, mid-only exports) can be
loaded with a synthetic spread. Those frames get ``attrs["synthetic_spread"]``
set so a report can say the spread cost was assumed, not observed.
"""

from __future__ import annotations

import warnings
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from os import PathLike
from typing import Literal

import numpy as np
import pandas as pd

from .intraday import BidAskBar, QuoteTick

BAR_COLUMNS: tuple[str, ...] = (
    "bid_open",
    "bid_high",
    "bid_low",
    "bid_close",
    "ask_open",
    "ask_high",
    "ask_low",
    "ask_close",
    "volume",
)
TICK_COLUMNS: tuple[str, ...] = ("bid", "ask", "bid_size", "ask_size")
_OHLC = ("open", "high", "low", "close")

PriceSide = Literal["mid", "bid", "ask"]
OnBadRow = Literal["raise", "drop", "keep"]


class DataQualityError(ValueError):
    """Raised when rows fail validation and ``on_bad_rows="raise"``."""


@dataclass(frozen=True)
class CsvFormat:
    """Describes how a vendor CSV maps onto the canonical columns.

    ``columns`` maps *canonical* name -> *source* column name. Canonical names
    for bars are the ``BAR_COLUMNS`` plus, for single-sided data, ``open high
    low close`` and an optional ``spread``. For ticks they are ``TICK_COLUMNS``
    plus, for single-price data, ``price`` and an optional ``spread``.
    Canonical names not listed map to a source column of the same name.

    ``timestamp_cols`` can name two columns (e.g. date and time) which are
    joined with a space before parsing. ``timestamp_format`` takes a
    ``strftime`` pattern, ``"unix_s"``, ``"unix_ms"``, or ``None`` for ISO-8601 with a fallback to
    pandas inference. Naive timestamps are localised to ``timezone`` and converted to UTC.
    ``timezone="MT5_NY+7"`` handles the common MetaTrader server clock that runs
    7 hours ahead of New York (UTC+2 in winter, UTC+3 in US summer time), as
    Pepperstone and many other brokers use. ``spread_multiplier`` converts a
    ``spread`` column into price units (MT5 exports spread in symbol points,
    e.g. 0.1 for a 1-decimal index quote).
    """

    timestamp_cols: str | tuple[str, ...] = "timestamp"
    timestamp_format: str | None = None
    timezone: str = "UTC"
    sep: str = ","
    has_header: bool = True
    names: tuple[str, ...] | None = None
    columns: Mapping[str, str] = field(default_factory=dict)
    dayfirst: bool = False
    spread_multiplier: float = 1.0

    def source(self, canonical: str) -> str:
        return self.columns.get(canonical, canonical)


# ---------------------------------------------------------------------------
# Presets. Vendor layouts below are from public docs and common exports;
# check them against your own files before trusting a backtest.
# ---------------------------------------------------------------------------

GENERIC_BARS = CsvFormat()
"""``timestamp,bid_open,...,ask_close,volume`` with ISO-8601 UTC timestamps."""

GENERIC_TICKS = CsvFormat()
"""``timestamp,bid,ask[,bid_size,ask_size]`` with ISO-8601 UTC timestamps."""

DUKASCOPY_BARS = CsvFormat(
    timestamp_cols="Gmt time",
    timestamp_format="%d.%m.%Y %H:%M:%S.%f",
    columns={"open": "Open", "high": "High", "low": "Low", "close": "Close", "volume": "Volume"},
)
"""GUESS: Dukascopy candle export (one file per side; combine with :func:`merge_bid_ask`)."""

DUKASCOPY_TICKS = CsvFormat(
    timestamp_cols="Gmt time",
    timestamp_format="%d.%m.%Y %H:%M:%S.%f",
    columns={"bid": "Bid", "ask": "Ask", "bid_size": "BidVolume", "ask_size": "AskVolume"},
)
"""GUESS: Dukascopy tick export ``Gmt time,Ask,Bid,AskVolume,BidVolume``."""

HISTDATA_M1 = CsvFormat(
    timestamp_cols="timestamp",
    timestamp_format="%Y%m%d %H%M%S",
    timezone="Etc/GMT+5",  # HistData says EST with no daylight saving, i.e. fixed UTC-5.
    sep=";",
    has_header=False,
    names=("timestamp", "open", "high", "low", "close", "volume"),
)
"""GUESS: HistData.com generic ASCII M1 bars, bid side only, no header."""

MT5_BARS = CsvFormat(
    timestamp_cols=("<DATE>", "<TIME>"),
    timestamp_format="%Y.%m.%d %H:%M:%S",
    timezone="MT5_NY+7",
    sep="\t",
    columns={
        "open": "<OPEN>",
        "high": "<HIGH>",
        "low": "<LOW>",
        "close": "<CLOSE>",
        "volume": "<TICKVOL>",
        "spread": "<SPREAD>",
    },
)
"""MetaTrader 5 "Bars" export (Symbols > Bars > Export): tab separated, bid
prices, server time (NY+7), spread in symbol points. Set ``spread_multiplier``
to the symbol's point (e.g. ``replace(MT5_BARS, spread_multiplier=0.1)``) or
ignore the column and let the cost config supply the spread. MT5's bar spread
is the *lowest* spread seen in the bar, so it understates the typical cost."""


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------


def _read_raw(path: str | PathLike[str], fmt: CsvFormat) -> pd.DataFrame:
    return pd.read_csv(
        path,
        sep=fmt.sep,
        header=0 if fmt.has_header else None,
        names=list(fmt.names) if fmt.names else None,
        skipinitialspace=True,
    )


def _parse_timestamps(raw: pd.DataFrame, fmt: CsvFormat) -> pd.DatetimeIndex:
    cols = (fmt.timestamp_cols,) if isinstance(fmt.timestamp_cols, str) else fmt.timestamp_cols
    missing = [c for c in cols if c not in raw.columns]
    if missing:
        raise KeyError(f"timestamp column(s) {missing} not in CSV columns {list(raw.columns)}")

    if fmt.timestamp_format in ("unix_s", "unix_ms"):
        unit = "s" if fmt.timestamp_format == "unix_s" else "ms"
        ts = pd.to_datetime(pd.to_numeric(raw[cols[0]]), unit=unit, utc=True)
        return pd.DatetimeIndex(ts, name="timestamp")

    text = raw[cols[0]].astype(str).str.strip()
    for extra in cols[1:]:
        text = text + " " + raw[extra].astype(str).str.strip()

    if fmt.timestamp_format is None:
        # ISO-8601 first (tolerates mixed sub-second precision), then pandas inference.
        try:
            ts = pd.to_datetime(text, format="ISO8601")
        except ValueError:
            ts = pd.to_datetime(text, dayfirst=fmt.dayfirst)
    else:
        ts = pd.to_datetime(text, format=fmt.timestamp_format, dayfirst=fmt.dayfirst)
    idx = pd.DatetimeIndex(ts, name="timestamp")
    if idx.tz is None and fmt.timezone == "MT5_NY+7":
        idx = (idx - pd.Timedelta(hours=7)).tz_localize(
            # The repeated hour at the autumn change is read as summer time;
            # a clash with the next hour is then removed as a duplicate.
            "America/New_York", ambiguous=np.ones(len(idx), dtype=bool), nonexistent="shift_forward"
        )
    elif idx.tz is None:
        idx = idx.tz_localize(fmt.timezone, ambiguous="raise", nonexistent="raise")
    return idx.tz_convert("UTC")


def _column(raw: pd.DataFrame, fmt: CsvFormat, canonical: str) -> pd.Series | None:
    src = fmt.source(canonical)
    if src not in raw.columns:
        return None
    return pd.to_numeric(raw[src], errors="coerce").astype(float)


def _split_single_side(
    prices: dict[str, pd.Series],
    spread: pd.Series | float,
    price_side: PriceSide,
) -> dict[str, pd.Series]:
    """Turn one side of OHLC (or one price) into bid and ask using ``spread``."""
    out: dict[str, pd.Series] = {}
    for name, p in prices.items():
        if price_side == "mid":
            bid, ask = p - spread / 2, p + spread / 2
        elif price_side == "bid":
            bid, ask = p, p + spread
        elif price_side == "ask":
            bid, ask = p - spread, p
        else:  # pragma: no cover - guarded by Literal
            raise ValueError(f"price_side must be mid, bid or ask, got {price_side!r}")
        out[f"bid_{name}" if name else "bid"] = bid
        out[f"ask_{name}" if name else "ask"] = ask
    return out


def read_bar_frame(
    path: str | PathLike[str],
    fmt: CsvFormat = GENERIC_BARS,
    *,
    price_side: PriceSide = "mid",
    synthetic_spread: float | None = None,
    on_bad_rows: OnBadRow = "drop",
    start: str | pd.Timestamp | None = None,
    end: str | pd.Timestamp | None = None,
) -> pd.DataFrame:
    """Load intraday bars into the canonical bid/ask DataFrame.

    If the CSV has full bid and ask OHLC, they are used as-is. Otherwise the
    CSV must have ``open high low close`` for one side (``price_side``), and a
    spread comes from a ``spread`` column or ``synthetic_spread`` (in price
    units, e.g. ``1.0`` for a 1-point FTSE spread).
    """
    raw = _read_raw(path, fmt)
    index = _parse_timestamps(raw, fmt)

    cols = {c: _column(raw, fmt, c) for c in BAR_COLUMNS}
    has_two_sided = all(cols[c] is not None for c in BAR_COLUMNS[:8])
    synthetic = False

    if has_two_sided:
        data = {c: cols[c] for c in BAR_COLUMNS[:8]}
    else:
        single = {c: _column(raw, fmt, c) for c in _OHLC}
        if any(v is None for v in single.values()):
            raise KeyError(
                "CSV needs either bid_/ask_ OHLC columns or open/high/low/close plus a spread; "
                f"found {list(raw.columns)}"
            )
        spread_col = _column(raw, fmt, "spread")
        if spread_col is not None and synthetic_spread is None:
            spread: pd.Series | float = spread_col * fmt.spread_multiplier
        elif synthetic_spread is not None:
            spread = float(synthetic_spread)
            synthetic = True
        else:
            raise ValueError(
                "single-sided bar data needs a 'spread' column or synthetic_spread=..."
            )
        data = _split_single_side(single, spread, price_side)  # type: ignore[arg-type]

    vol = cols["volume"]
    data["volume"] = vol.fillna(0.0) if vol is not None else pd.Series(0.0, index=raw.index)

    frame = pd.DataFrame({k: np.asarray(v, dtype=float) for k, v in data.items()}, index=index)
    frame = frame[list(BAR_COLUMNS)]
    frame = _clean(frame, kind="bars", on_bad_rows=on_bad_rows)
    frame = _slice(frame, start, end)
    frame.attrs["synthetic_spread"] = synthetic_spread if synthetic else None
    return frame


def read_tick_frame(
    path: str | PathLike[str],
    fmt: CsvFormat = GENERIC_TICKS,
    *,
    price_side: PriceSide = "mid",
    synthetic_spread: float | None = None,
    on_bad_rows: OnBadRow = "drop",
    start: str | pd.Timestamp | None = None,
    end: str | pd.Timestamp | None = None,
) -> pd.DataFrame:
    """Load quote ticks into the canonical ``bid ask bid_size ask_size`` frame.

    Trade-only tick files (one ``price`` column) need a ``spread`` column or
    ``synthetic_spread``, as with bars.
    """
    raw = _read_raw(path, fmt)
    index = _parse_timestamps(raw, fmt)

    bid, ask = _column(raw, fmt, "bid"), _column(raw, fmt, "ask")
    synthetic = False
    if bid is None or ask is None:
        price = _column(raw, fmt, "price")
        if price is None:
            raise KeyError(f"tick CSV needs bid/ask or price columns; found {list(raw.columns)}")
        spread_col = _column(raw, fmt, "spread")
        if spread_col is not None and synthetic_spread is None:
            spread: pd.Series | float = spread_col * fmt.spread_multiplier
        elif synthetic_spread is not None:
            spread, synthetic = float(synthetic_spread), True
        else:
            raise ValueError("single-price tick data needs a 'spread' column or synthetic_spread=...")
        sides = _split_single_side({"": price}, spread, price_side)  # type: ignore[arg-type]
        bid, ask = sides["bid"], sides["ask"]

    bid_size = _column(raw, fmt, "bid_size")
    ask_size = _column(raw, fmt, "ask_size")
    nan = pd.Series(np.nan, index=raw.index)
    frame = pd.DataFrame(
        {
            "bid": np.asarray(bid, dtype=float),
            "ask": np.asarray(ask, dtype=float),
            "bid_size": np.asarray(bid_size if bid_size is not None else nan, dtype=float),
            "ask_size": np.asarray(ask_size if ask_size is not None else nan, dtype=float),
        },
        index=index,
    )
    frame = _clean(frame, kind="ticks", on_bad_rows=on_bad_rows)
    frame = _slice(frame, start, end)
    frame.attrs["synthetic_spread"] = synthetic_spread if synthetic else None
    return frame


def merge_bid_ask(bid: pd.DataFrame, ask: pd.DataFrame, *, how: Literal["inner", "outer"] = "inner") -> pd.DataFrame:
    """Combine separate bid-side and ask-side bar frames (e.g. Dukascopy exports).

    Each input is a frame from :func:`read_side_frame` with ``open high low
    close volume`` columns. ``how="inner"`` keeps only bars present on both
    sides; ``"outer"`` keeps all and leaves NaN that :func:`_clean` will drop.
    """
    b = bid.rename(columns={c: f"bid_{c}" for c in _OHLC})
    a = ask.rename(columns={c: f"ask_{c}" for c in _OHLC})
    merged = b.join(a.drop(columns=["volume"], errors="ignore"), how=how)
    if "volume" not in merged:
        merged["volume"] = 0.0
    merged = merged[list(BAR_COLUMNS)]
    return _clean(merged, kind="bars", on_bad_rows="drop")


def read_side_frame(path: str | PathLike[str], fmt: CsvFormat) -> pd.DataFrame:
    """Load a one-sided OHLC file as ``open high low close volume`` (for :func:`merge_bid_ask`)."""
    raw = _read_raw(path, fmt)
    index = _parse_timestamps(raw, fmt)
    data = {}
    for c in (*_OHLC, "volume"):
        col = _column(raw, fmt, c)
        if col is None and c != "volume":
            raise KeyError(f"column {fmt.source(c)!r} not in {list(raw.columns)}")
        data[c] = col.to_numpy(dtype=float) if col is not None else 0.0
    frame = pd.DataFrame(data, index=index)
    frame = frame[~frame.index.duplicated(keep="last")].sort_index()
    return frame.dropna(subset=list(_OHLC))


# ---------------------------------------------------------------------------
# Cleaning
# ---------------------------------------------------------------------------


def _bad_bar_mask(f: pd.DataFrame) -> pd.Series:
    bad = f[list(BAR_COLUMNS[:8])].isna().any(axis=1)
    bad |= (f[list(BAR_COLUMNS[:8])] <= 0).any(axis=1)
    for side in ("bid", "ask"):
        o, h, l, c = (f[f"{side}_{x}"] for x in _OHLC)
        bad |= h < l
        bad |= (o > h) | (o < l) | (c > h) | (c < l)
    # Crossed market at the open or close. Highs and lows can legitimately come
    # from different moments, so only open/close are checked.
    bad |= f["ask_open"] < f["bid_open"]
    bad |= f["ask_close"] < f["bid_close"]
    return bad


def _bad_tick_mask(f: pd.DataFrame) -> pd.Series:
    bad = f[["bid", "ask"]].isna().any(axis=1)
    bad |= (f[["bid", "ask"]] <= 0).any(axis=1)
    bad |= f["ask"] < f["bid"]
    return bad


def _clean(frame: pd.DataFrame, *, kind: Literal["bars", "ticks"], on_bad_rows: OnBadRow) -> pd.DataFrame:
    report: dict[str, int] = {"rows_in": len(frame)}

    if not frame.index.is_monotonic_increasing:
        frame = frame.sort_index(kind="stable")
        report["resorted"] = 1

    if kind == "bars":
        # Two bars with the same open time are a data error: keep the last.
        dup = frame.index.duplicated(keep="last")
        report["duplicates_dropped"] = int(dup.sum())
        frame = frame[~dup]
    # Ticks can legitimately share a timestamp at coarse resolution, so they are kept.

    bad = _bad_bar_mask(frame) if kind == "bars" else _bad_tick_mask(frame)
    report["bad_rows"] = int(bad.sum())
    if bad.any():
        if on_bad_rows == "raise":
            sample = frame[bad].head(5)
            raise DataQualityError(f"{int(bad.sum())} bad {kind} rows, e.g.:\n{sample}")
        if on_bad_rows == "drop":
            frame = frame[~bad]
            warnings.warn(f"dropped {report['bad_rows']} bad {kind} rows", stacklevel=3)

    report["rows_out"] = len(frame)
    frame = frame.copy()
    frame.index.name = "timestamp"
    frame.attrs["quality"] = report
    return frame


def _slice(frame: pd.DataFrame, start, end) -> pd.DataFrame:
    def ts(x):
        t = pd.Timestamp(x)
        return t.tz_localize("UTC") if t.tz is None else t.tz_convert("UTC")

    attrs = dict(frame.attrs)
    if start is not None:
        frame = frame[frame.index >= ts(start)]
    if end is not None:
        frame = frame[frame.index < ts(end)]
    frame.attrs.update(attrs)
    return frame


# ---------------------------------------------------------------------------
# Resampling and conversion
# ---------------------------------------------------------------------------


def ticks_to_bars(
    ticks: pd.DataFrame,
    freq: str = "1min",
    *,
    volume: Literal["count", "size"] = "count",
) -> pd.DataFrame:
    """Aggregate a tick frame into bid/ask bars.

    Bars are labelled by their open time and cover ``[t, t + freq)``. Periods
    with no ticks are dropped rather than forward-filled, so a strategy never
    trades on a stale quote it could not have seen. ``volume="count"`` gives
    tick count (the usual FX/CFD proxy); ``"size"`` sums bid and ask sizes.
    """
    if ticks.empty:
        return pd.DataFrame(columns=list(BAR_COLUMNS), index=pd.DatetimeIndex([], tz="UTC", name="timestamp"))

    rs = ticks.resample(freq, label="left", closed="left")
    bid = rs["bid"].ohlc().add_prefix("bid_")
    ask = rs["ask"].ohlc().add_prefix("ask_")
    if volume == "count":
        vol = rs["bid"].count().astype(float)
    else:
        vol = (ticks["bid_size"].fillna(0) + ticks["ask_size"].fillna(0)).resample(
            freq, label="left", closed="left"
        ).sum()
    bars = pd.concat([bid, ask, vol.rename("volume")], axis=1).dropna(subset=["bid_open", "ask_open"])
    bars.index.name = "timestamp"
    bars.attrs["synthetic_spread"] = ticks.attrs.get("synthetic_spread")
    bars.attrs["source_freq"] = "ticks"
    return bars[list(BAR_COLUMNS)]


def frame_to_bars(frame: pd.DataFrame, symbol: str) -> list[BidAskBar]:
    """Convert a canonical bar frame to ``BidAskBar`` records."""
    out: list[BidAskBar] = []
    for ts, row in zip(frame.index, frame[list(BAR_COLUMNS)].itertuples(index=False, name=None)):
        out.append(BidAskBar(ts.to_pydatetime(), symbol, *map(float, row)))
    return out


def frame_to_ticks(frame: pd.DataFrame, symbol: str) -> list[QuoteTick]:
    """Convert a canonical tick frame to ``QuoteTick`` records (NaN sizes become ``None``)."""
    out: list[QuoteTick] = []
    for ts, bid, ask, bs, as_ in zip(
        frame.index, frame["bid"], frame["ask"], frame["bid_size"], frame["ask_size"]
    ):
        out.append(
            QuoteTick(
                ts.to_pydatetime(),
                symbol,
                float(bid),
                float(ask),
                None if pd.isna(bs) else float(bs),
                None if pd.isna(as_) else float(as_),
            )
        )
    return out


def load_bars_csv(
    path: str | PathLike[str], symbol: str, fmt: CsvFormat = GENERIC_BARS, **kwargs
) -> list[BidAskBar]:
    """Read a bar CSV straight into ``BidAskBar`` records. ``kwargs`` go to :func:`read_bar_frame`."""
    return frame_to_bars(read_bar_frame(path, fmt, **kwargs), symbol)


def load_ticks_csv(
    path: str | PathLike[str], symbol: str, fmt: CsvFormat = GENERIC_TICKS, **kwargs
) -> list[QuoteTick]:
    """Read a tick CSV straight into ``QuoteTick`` records. ``kwargs`` go to :func:`read_tick_frame`."""
    return frame_to_ticks(read_tick_frame(path, fmt, **kwargs), symbol)


def iter_bars(frames: Iterable[pd.DataFrame], symbol: str) -> Iterable[BidAskBar]:
    """Yield bars from several frames (e.g. one per day file) in timestamp order."""
    merged = pd.concat(list(frames)).sort_index(kind="stable")
    merged = merged[~merged.index.duplicated(keep="last")]
    yield from frame_to_bars(merged, symbol)
