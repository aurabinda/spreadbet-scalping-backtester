from __future__ import annotations

from dataclasses import dataclass, field

from .costs import CostModel, SimpleCostModel
from .models import Bar, FillEvent, OrderEvent


@dataclass(frozen=True)
class SimulatedBroker:
    """Fills orders at the open of the bar it is given, priced by a cost model.

    The engine only ever passes the bar *after* the signal bar, so fills
    never use information from the bar that produced the signal.
    """

    cost_model: CostModel = field(default_factory=SimpleCostModel)

    def fill(self, order: OrderEvent, bar: Bar) -> FillEvent:
        if bar.timestamp <= order.timestamp:
            raise ValueError(
                f"Look-ahead: order from {order.timestamp} cannot fill on bar {bar.timestamp}"
            )
        price = self.cost_model.fill_price(order.side, order.stake, bar)
        commission = self.cost_model.commission(order.side, order.stake, price)
        return FillEvent(
            timestamp=bar.timestamp,
            symbol=order.symbol,
            side=order.side,
            stake=order.stake,
            price=price,
            commission=commission,
            order_timestamp=order.timestamp,
        )
