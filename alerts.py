"""Pure, zero-IO alert state machine. Tracks per-coin armed/fired state in memory."""

from dataclasses import dataclass, field
from typing import Literal

from models import Alert

DEFAULT_THRESHOLD_PCT = 3.0
DEFAULT_RESET_PCT = 2.5


@dataclass
class _CoinState:
    fired_direction: Literal["up", "down", None] = None


class AlertTracker:
    """In-memory hysteresis state machine, one state slot per coin."""

    def __init__(self, threshold: float = DEFAULT_THRESHOLD_PCT, reset: float = DEFAULT_RESET_PCT):
        self.threshold = threshold
        self.reset = reset
        self._state: dict[str, _CoinState] = {}

    def evaluate(self, coin: str, pct: float) -> Alert | None:
        state = self._state.setdefault(coin, _CoinState())
        direction = "up" if pct > 0 else "down"

        if abs(pct) < self.reset:
            state.fired_direction = None
            return None

        if abs(pct) > self.threshold:
            if state.fired_direction != direction:
                state.fired_direction = direction
                return Alert(coin=coin, pct=pct, direction=direction)
            return None

        # between reset and threshold inclusive: hysteresis band, no change
        return None

    def prune(self, live_coins: set[str]) -> None:
        for coin in list(self._state.keys()):
            if coin not in live_coins:
                del self._state[coin]
