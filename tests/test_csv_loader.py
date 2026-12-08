from datetime import timezone
from pathlib import Path

import pandas as pd
import pytest

from spreadbet_backtester.data import (
    BAR_COLUMNS,
    DUKASCOPY_BARS,
    DUKASCOPY_TICKS,
    HISTDATA_M1,
    BidAskBar,
    CsvFormat,
    DataQualityError,
    load_bars_csv,
    load_ticks_csv,
    merge_bid_ask,
    read_bar_frame,
    read_side_frame,
    read_tick_frame,
    ticks_to_bars,
)

SAMPLES = Path(__file__).resolve().parents[1] / "sample_data"


def write(tmp_path: Path, name: str, text: str) -> Path:
    p = tmp_path / name
    p.write_text(text.strip() + "\n")
    return p


GENERIC_BAR_CSV = """
timestamp,bid_open,bid_high,bid_low,bid_close,ask_open,ask_high,ask_low,ask_close,volume
2024-03-04T08:01:00Z,100.0,101.0,99.5,100.5,101.0,102.0,100.5,101.5,10
2024-03-04T08:00:00Z,99.0,100.5,98.5,100.0,100.0,101.5,99.5,101.0,12
"""


def test_generic_bars_sorted_utc_and_records(tmp_path):
    path = write(tmp_path, "bars.csv", GENERIC_BAR_CSV)
    frame = read_bar_frame(path)
    assert list(frame.columns) == list(BAR_COLUMNS)
    assert str(frame.index.tz) == "UTC"
    assert frame.index.is_monotonic_increasing
    assert frame.attrs["synthetic_spread"] is None

    bars = load_bars_csv(path, "UK100")
    assert isinstance(bars[0], BidAskBar)
    assert bars[0].timestamp.tzinfo is not None
    assert bars[0].timestamp.utcoffset() == timezone.utc.utcoffset(None)
    assert bars[0].bid_close == 100.0 and bars[0].ask_close == 101.0
    assert bars[0].spread == pytest.approx(1.0)
    assert bars[0].close == pytest.approx(100.5)  # mid alias


def test_naive_timestamps_localised_to_source_timezone(tmp_path):
    path = write(
        tmp_path,
        "bars.csv",
        GENERIC_BAR_CSV.replace("T08:01:00Z", " 08:01:00").replace("T08:00:00Z", " 08:00:00"),
    )
    frame = read_bar_frame(path, CsvFormat(timezone="Europe/London"))
    # 4 March is GMT, so London 08:00 == 08:00 UTC.
    assert frame.index[0] == pd.Timestamp("2024-03-04 08:00", tz="UTC")
    summer = write(
        tmp_path,
        "summer.csv",
        GENERIC_BAR_CSV.replace("2024-03-04T08:01:00Z", "2024-07-01 08:01:00").replace(
            "2024-03-04T08:00:00Z", "2024-07-01 08:00:00"
        ),
    )
    frame = read_bar_frame(summer, CsvFormat(timezone="Europe/London"))
    assert frame.index[0] == pd.Timestamp("2024-07-01 07:00", tz="UTC")


def test_bad_rows_dropped_raised_or_kept(tmp_path):
    text = GENERIC_BAR_CSV + (
        # crossed close (ask < bid)
        "2024-03-04T08:02:00Z,100.0,101.0,99.5,100.5,100.0,101.0,99.0,100.0,5\n"
        # high < low
        "2024-03-04T08:03:00Z,100.0,99.0,101.0,100.0,101.0,102.0,100.5,101.5,5\n"
        # duplicate timestamp: last one wins
        "2024-03-04T08:01:00Z,200.0,201.0,199.5,200.5,201.0,202.0,200.5,201.5,10\n"
    )
    path = write(tmp_path, "bad.csv", text)

    with pytest.warns(UserWarning, match="dropped 2 bad bars rows"):
        frame = read_bar_frame(path)
    assert len(frame) == 2
    assert frame.attrs["quality"]["duplicates_dropped"] == 1
    assert frame.loc["2024-03-04 08:01", "bid_open"].item() == 200.0

    with pytest.raises(DataQualityError):
        read_bar_frame(path, on_bad_rows="raise")

    assert len(read_bar_frame(path, on_bad_rows="keep")) == 4


def test_single_sided_bars_with_synthetic_spread(tmp_path):
    path = write(
        tmp_path,
        "mid.csv",
        """
timestamp,open,high,low,close
2024-03-04T08:00:00Z,100,102,99,101
""",
    )
    with pytest.raises(ValueError, match="spread"):
        read_bar_frame(path)

    mid = read_bar_frame(path, synthetic_spread=1.0)
    assert mid.attrs["synthetic_spread"] == 1.0
    assert mid.iloc[0]["bid_close"] == 100.5 and mid.iloc[0]["ask_close"] == 101.5

    bid = read_bar_frame(path, price_side="bid", synthetic_spread=2.0)
    assert bid.iloc[0]["bid_close"] == 101 and bid.iloc[0]["ask_close"] == 103


def test_spread_column_used_when_present(tmp_path):
    path = write(
        tmp_path,
        "spread.csv",
        """
time,o,h,l,c,spr
2024-03-04 08:00,100,102,99,101,0.4
""",
    )
    fmt = CsvFormat(
        timestamp_cols="time",
        columns={"open": "o", "high": "h", "low": "l", "close": "c", "spread": "spr"},
    )
    frame = read_bar_frame(path, fmt)
    assert frame.attrs["synthetic_spread"] is None
    assert frame.iloc[0]["ask_close"] - frame.iloc[0]["bid_close"] == pytest.approx(0.4)


def test_histdata_preset_fixed_est(tmp_path):
    path = write(
        tmp_path,
        "hd.csv",
        """
20240702 170000;1.07300;1.07310;1.07290;1.07305;0
20240702 170100;1.07305;1.07320;1.07300;1.07315;0
""",
    )
    frame = read_bar_frame(path, HISTDATA_M1, price_side="bid", synthetic_spread=0.0001)
    # Fixed UTC-5 all year: 17:00 EST == 22:00 UTC even in July.
    assert frame.index[0] == pd.Timestamp("2024-07-02 22:00", tz="UTC")
    assert frame.iloc[0]["ask_close"] == pytest.approx(1.07315)


def test_dukascopy_separate_sides_merge(tmp_path):
    header = "Gmt time,Open,High,Low,Close,Volume\n"
    bid = write(
        tmp_path,
        "bid.csv",
        header
        + "04.03.2024 08:00:00.000,7700.0,7702.0,7699.0,7701.0,120\n"
        + "04.03.2024 08:01:00.000,7701.0,7703.0,7700.0,7702.0,80\n",
    )
    ask = write(
        tmp_path,
        "ask.csv",
        header + "04.03.2024 08:00:00.000,7701.0,7703.0,7700.0,7702.0,110\n",
    )
    merged = merge_bid_ask(read_side_frame(bid, DUKASCOPY_BARS), read_side_frame(ask, DUKASCOPY_BARS))
    assert len(merged) == 1  # inner join: only 08:00 has both sides
    row = merged.iloc[0]
    assert row["bid_close"] == 7701.0 and row["ask_close"] == 7702.0 and row["volume"] == 120


def test_dukascopy_ticks_and_unix_ms(tmp_path):
    path = write(
        tmp_path,
        "t.csv",
        """
Gmt time,Ask,Bid,AskVolume,BidVolume
04.03.2024 08:00:00.250,1.08502,1.08500,1.5,2.25
""",
    )
    ticks = load_ticks_csv(path, "EURUSD", DUKASCOPY_TICKS)
    assert ticks[0].bid == 1.085 and ticks[0].ask == 1.08502
    assert ticks[0].bid_size == 2.25 and ticks[0].ask_size == 1.5
    assert ticks[0].timestamp.microsecond == 250_000

    unix = write(tmp_path, "u.csv", "ts,bid,ask\n1709539200250,1.0,1.1\n")
    frame = read_tick_frame(unix, CsvFormat(timestamp_cols="ts", timestamp_format="unix_ms"))
    assert frame.index[0] == pd.Timestamp("2024-03-04 08:00:00.250", tz="UTC")
    assert frame["bid_size"].isna().all()


def test_ticks_to_bars_left_labelled_no_forward_fill(tmp_path):
    path = write(
        tmp_path,
        "t.csv",
        """
timestamp,bid,ask
2024-03-04T08:00:05Z,100.0,101.0
2024-03-04T08:00:30Z,102.0,103.0
2024-03-04T08:00:59.999Z,99.0,100.0
2024-03-04T08:02:00Z,105.0,106.0
""",
    )
    bars = ticks_to_bars(read_tick_frame(path), "1min")
    # 08:01 had no ticks: no bar, rather than a stale forward-filled one.
    assert list(bars.index) == [
        pd.Timestamp("2024-03-04 08:00", tz="UTC"),
        pd.Timestamp("2024-03-04 08:02", tz="UTC"),
    ]
    first = bars.iloc[0]
    assert (first["bid_open"], first["bid_high"], first["bid_low"], first["bid_close"]) == (100, 102, 99, 99)
    assert first["ask_close"] == 100 and first["volume"] == 3
    # A tick exactly on 08:02:00 belongs to the 08:02 bar.
    assert bars.iloc[1]["bid_open"] == 105


def test_start_end_slice_half_open(tmp_path):
    path = write(tmp_path, "bars.csv", GENERIC_BAR_CSV)
    frame = read_bar_frame(path, start="2024-03-04 08:00", end="2024-03-04 08:01")
    assert len(frame) == 1 and frame.index[0].minute == 0


def test_sample_files_load():
    ticks = read_tick_frame(SAMPLES / "synthetic_ftse_ticks.csv")
    bars = read_bar_frame(SAMPLES / "synthetic_ftse_1min.csv")
    assert len(ticks) == 2000 and len(bars) == 9
    rebuilt = ticks_to_bars(ticks, "1min")
    pd.testing.assert_frame_equal(rebuilt.round(2), bars, check_freq=False)


def test_to_bar_bridges_to_engine_model(tmp_path):
    models = pytest.importorskip("spreadbet_backtester.models")
    bar = load_bars_csv(write(tmp_path, "bars.csv", GENERIC_BAR_CSV), "UK100")[0].to_bar()
    assert isinstance(bar, models.Bar)
    assert (bar.bid, bar.ask) == (99.0, 100.0)  # quote at the bar open
    assert bar.close == pytest.approx(100.5)
