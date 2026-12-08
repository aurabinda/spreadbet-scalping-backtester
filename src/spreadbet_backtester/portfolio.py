from __future__ import annotations

from dataclasses import dataclass, field

from .models import FillEvent


@dataclass
class Portfolio:
    """Cash-and-position ledger for spread bets.

    Positions are signed stakes per point; shorts are allowed. ``cash``
    holds realised P&L plus the notional offset of open positions, so
    ``equity = cash + sum(stake * mark)`` is the account value.
    Margin is not modelled yet.
    """

    initial_cash: float
    cash: float = field(init=False)
    positions: dict[str, float] = field(default_factory=dict)
    total_commissions: float = 0.0
    total_holding_costs: float = 0.0

    def __post_init__(self) -> None:
        self.cash = self.initial_cash

    def stake(self, symbol: str) -> float:
        return self.positions.get(symbol, 0.0)

    def apply_fill(self, fill: FillEvent) -> None:
        signed = fill.side.sign * fill.stake
        self.cash -= fill.price * signed + fill.commission
        new_stake = self.stake(fill.symbol) + signed
        if abs(new_stake) < 1e-12:
            self.positions.pop(fill.symbol, None)
        else:
            self.positions[fill.symbol] = new_stake
        self.total_commissions += fill.commission

    def charge(self, amount: float) -> None:
        """Apply a holding cost (positive) or credit (negative)."""
        self.cash -= amount
        self.total_holding_costs += amount

    def equity(self, marks: dict[str, float]) -> float:
        return self.cash + sum(stake * marks[symbol] for symbol, stake in self.positions.items())
