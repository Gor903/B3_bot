"""Application configuration. Only this module touches os.environ directly."""

import os
from dataclasses import dataclass
from typing import Mapping, Optional

_REQUIRED_VARS = ("TG_BOT_TOKEN", "TG_CHAT_ID", "BYBIT_API_KEY", "BYBIT_API_SECRET")


def _truthy(value: str) -> bool:
    return value.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Config:
    tg_bot_token: str
    tg_chat_id: int
    bybit_api_key: str
    bybit_api_secret: str
    bybit_testnet: bool = False
    alert_threshold_pct: float = 3.0
    alert_reset_pct: float = 2.5
    poll_interval_seconds: int = 900
    min_usd_value: float = 1.0
    max_coins: int = 25

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None) -> "Config":
        if env is None:
            env = os.environ

        missing = [name for name in _REQUIRED_VARS if not env.get(name)]
        if missing:
            raise ValueError(
                "Missing required environment variable(s): " + ", ".join(missing)
            )

        return cls(
            tg_bot_token=env["TG_BOT_TOKEN"],
            tg_chat_id=int(env["TG_CHAT_ID"]),
            bybit_api_key=env["BYBIT_API_KEY"],
            bybit_api_secret=env["BYBIT_API_SECRET"],
            bybit_testnet=_truthy(env.get("BYBIT_TESTNET", "false")),
            alert_threshold_pct=float(env.get("ALERT_THRESHOLD_PCT", 3.0)),
            alert_reset_pct=float(env.get("ALERT_RESET_PCT", 2.5)),
            poll_interval_seconds=int(env.get("POLL_INTERVAL_SECONDS", 900)),
            min_usd_value=float(env.get("MIN_USD_VALUE", 1.0)),
            max_coins=int(env.get("MAX_COINS", 25)),
        )
