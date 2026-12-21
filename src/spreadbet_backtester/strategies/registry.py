"""Strategy registry: plug a strategy in once, then backtest or optimise it by name.

A strategy for the spread bet loop is any object with
``on_bar(bar, account) -> list[Order]`` (see :class:`OrderStrategy`). To make
it available to ``examples/backtest.py`` and ``examples/optimise.py``:

.. code-block:: python

    from spreadbet_backtester.strategies.registry import StrategySpec, register

    register(StrategySpec(
        name="my_strategy",
        strategy=MyStrategy,          # called as MyStrategy(params)
        params=MyParams,              # frozen dataclass of tunable settings
        grid={"risk_reward": [1.5, 2, 3]},
        description="one line shown by --list",
    ))

Grids map a dimension name to a list of choices. A choice is either a value
for the parameter of the same name, or a dict of several parameters that go
together (e.g. ``{"stop_mode": "atr", "atr_stop_mult": 1.5}``) with an
optional ``"label"`` used in reports.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, fields
from itertools import product
from typing import Any

from ..spreadbet_engine import OrderStrategy


@dataclass(frozen=True)
class StrategySpec:
    name: str
    strategy: Callable[[Any], OrderStrategy]
    params: type
    grid: Mapping[str, Sequence[Any]] = field(default_factory=dict)
    description: str = ""
    # Settings that depend on the instrument (session times, cost estimate),
    # keyed by symbol, e.g. {"GER40": {"session_open": "08:00"}}.
    per_symbol: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)

    def symbol_defaults(self, symbol: str) -> dict[str, Any]:
        return dict(self.per_symbol.get(symbol.upper(), {}))

    def make_params(self, overrides: Mapping[str, Any]) -> Any:
        known = {f.name for f in fields(self.params)}
        unknown = set(overrides) - known
        if unknown:
            raise ValueError(f"{self.name}: unknown parameter(s) {sorted(unknown)}")
        return self.params(**overrides)

    def build(self, overrides: Mapping[str, Any]) -> OrderStrategy:
        return self.strategy(self.make_params(overrides))


REGISTRY: dict[str, StrategySpec] = {}


def register(spec: StrategySpec) -> StrategySpec:
    REGISTRY[spec.name] = spec
    return spec


def get_strategy(name: str) -> StrategySpec:
    """Look up a registered strategy, or load ``package.module:spec_name`` on the fly."""
    if name in REGISTRY:
        return REGISTRY[name]
    if ":" in name:
        module, attr = name.split(":", 1)
        spec = getattr(importlib.import_module(module), attr)
        return register(spec)
    raise KeyError(f"unknown strategy {name!r}; registered: {sorted(REGISTRY)}")


def build_strategy(name: str, overrides: Mapping[str, Any]) -> OrderStrategy:
    """Top-level (picklable) factory used by parallel grid runs."""
    return get_strategy(name).build({k: v for k, v in overrides.items() if not k.startswith("_")})


def expand_grid(grid: Mapping[str, Sequence[Any]], base: Mapping[str, Any] | None = None
                ) -> list[dict[str, Any]]:
    """Cartesian product of grid choices merged over ``base``.

    Each combination also gets ``_labels``: dimension -> readable choice.
    """
    names = list(grid)
    out = []
    for choice in product(*(grid[n] for n in names)):
        cfg: dict[str, Any] = dict(base or {})
        labels = {}
        for dim, val in zip(names, choice):
            if isinstance(val, Mapping):
                v = dict(val)
                labels[dim] = str(v.pop("label", v))
                cfg.update(v)
            else:
                cfg[dim] = val
                labels[dim] = str(val)
        cfg["_labels"] = labels
        out.append(cfg)
    return out


def parse_value(text: str) -> Any:
    """Parse a ``--set key=value`` value: numbers, None/True/False, JSON lists, else a string."""
    import json

    low = text.strip()
    if low in ("None", "none", "null"):
        return None
    if low in ("True", "true"):
        return True
    if low in ("False", "false"):
        return False
    try:
        v = json.loads(low)
    except ValueError:
        return low
    if isinstance(v, list):  # JSON lists -> tuples (dataclass params are frozen)
        return tuple(tuple(x) if isinstance(x, list) else x for x in v)
    return v
