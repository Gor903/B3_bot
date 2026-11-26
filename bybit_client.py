"""Async wrapper around pybit's sync HTTP client for Bybit v5 unified trading."""

import asyncio
import logging

from pybit.unified_trading import HTTP

from config import Config
from models import CoinBalance, PriceChange

logger = logging.getLogger(__name__)

STABLECOINS = {"USDT", "USDC", "DAI", "FDUSD"}


def pct_change(baseline: float, current: float) -> float:
    return (current - baseline) / baseline * 100


class BybitClient:
    """Wraps pybit.unified_trading.HTTP; every sync call runs via asyncio.to_thread."""

    def __init__(self, config: Config):
        self.config = config
        self.session = HTTP(
            api_key=config.bybit_api_key,
            api_secret=config.bybit_api_secret,
            testnet=config.bybit_testnet,
        )

    async def get_balances(self) -> list[CoinBalance]:
        response = await asyncio.to_thread(
            self.session.get_wallet_balance, accountType="UNIFIED"
        )

        if response.get("retCode") != 0:
            raise RuntimeError(f"Bybit get_wallet_balance failed: {response.get('retMsg')}")

        try:
            coins = response["result"]["list"][0]["coin"]
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError("Unexpected get_wallet_balance response shape") from exc

        balances: list[CoinBalance] = []
        for entry in coins:
            try:
                coin = entry["coin"]
                equity = float(entry["equity"])
                usd_value = float(entry["usdValue"])
            except (KeyError, TypeError, ValueError) as exc:
                raise RuntimeError("Unexpected coin entry shape in wallet balance") from exc

            if usd_value < self.config.min_usd_value:
                continue
            if coin in STABLECOINS:
                continue
            balances.append(CoinBalance(coin=coin, equity=equity, usd_value=usd_value))

        balances.sort(key=lambda b: b.usd_value, reverse=True)
        return balances[: self.config.max_coins]

    async def _get_change(self, coin: str, interval: str, limit: int) -> PriceChange | None:
        symbol = f"{coin}USDT"
        response = await asyncio.to_thread(
            self.session.get_kline,
            category="spot",
            symbol=symbol,
            interval=interval,
            limit=limit,
        )

        if response.get("retCode") != 0:
            logger.warning("get_kline failed for %s: %s", symbol, response.get("retMsg"))
            return None

        rows = response.get("result", {}).get("list", [])
        if len(rows) < 2:
            logger.warning("get_kline returned insufficient data for %s", symbol)
            return None

        current = float(rows[0][4])
        baseline = float(rows[-1][1])
        pct = pct_change(baseline, current)
        series = [(int(row[0]), float(row[4])) for row in reversed(rows)]

        return PriceChange(
            coin=coin,
            symbol=symbol,
            baseline=baseline,
            current=current,
            pct=pct,
            series=series,
        )

    async def get_4h_change(self, coin: str) -> PriceChange | None:
        return await self._get_change(coin, interval="15", limit=17)

    async def get_7d_change(self, coin: str) -> PriceChange | None:
        return await self._get_change(coin, interval="D", limit=8)
