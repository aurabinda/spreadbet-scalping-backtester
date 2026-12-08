from __future__ import annotations

from dataclasses import dataclass, field

from spreadbet_backtester import Bar, SignalEvent


@dataclass
class ScriptedStrategy:
    """Emits a fixed target stake on given bar indices."""

    targets: dict[int, float]
    _i: int = field(default=-1, init=False)

    def on_bar(self, bar: Bar) -> SignalEvent | None:
        self._i += 1
        if self._i in self.targets:
            return SignalEvent(bar.timestamp, bar.symbol, self.targets[self._i])
        return None


@dataclass
class SameBarOracle:
    """Cheats if the engine fills on the signal bar: goes long on up bars,
    short on down bars, using the bar's own close."""

    def on_bar(self, bar: Bar) -> SignalEvent | None:
        return SignalEvent(bar.timestamp, bar.symbol, 1.0 if bar.close > bar.open else -1.0)
