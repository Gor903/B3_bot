"""Plain data containers shared across the bot. No logic, no IO."""

from dataclasses import dataclass


@dataclass
class CoinBalance:
    coin: str
    equity: float
    usd_value: float


@dataclass
class PriceChange:
    coin: str
    symbol: str
    baseline: float
    current: float
    pct: float
    series: list[tuple[int, float]]


@dataclass
class Alert:
    coin: str
    pct: float
    direction: str
