"""Tests for charts.py — PNG generation for the Telegram bot.

Checks structural correctness (valid PNG, size, buffer position, no figure
leaks) per the dataviz skill TDD contract. Visual quality is a manual check.
"""

import io

import matplotlib
import pytest

from charts import render_allocation, render_price_trend
from models import CoinBalance, PriceChange

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
MIN_SIZE_BYTES = 5_000


def _assert_valid_png(buf: io.BytesIO) -> None:
    assert isinstance(buf, io.BytesIO)
    assert buf.tell() == 0
    data = buf.read()
    assert data.startswith(PNG_MAGIC)
    assert len(data) > MIN_SIZE_BYTES
    buf.seek(0)
    assert buf.tell() == 0


def _no_leaked_figures() -> None:
    assert len(matplotlib.pyplot.get_fignums()) == 0


def _make_series(n: int, start_price: float = 100.0, step: float = 1.0) -> list[tuple[int, float]]:
    base_ts = 1_700_000_000_000
    return [(base_ts + i * 60_000, start_price + i * step) for i in range(n)]


class TestRenderPriceTrend:
    def test_returns_valid_png(self):
        change = PriceChange(
            coin="SHIB",
            symbol="SHIBUSDT",
            baseline=100.0,
            current=103.4,
            pct=3.4,
            series=_make_series(20, 100.0, 0.17),
        )
        buf = render_price_trend(change)
        _assert_valid_png(buf)
        _no_leaked_figures()

    def test_downward_trend(self):
        change = PriceChange(
            coin="BTC",
            symbol="BTCUSDT",
            baseline=100.0,
            current=92.0,
            pct=-8.0,
            series=_make_series(20, 100.0, -0.4),
        )
        buf = render_price_trend(change)
        _assert_valid_png(buf)
        _no_leaked_figures()

    def test_two_point_series(self):
        change = PriceChange(
            coin="ETH",
            symbol="ETHUSDT",
            baseline=100.0,
            current=101.0,
            pct=1.0,
            series=[(1_700_000_000_000, 100.0), (1_700_000_060_000, 101.0)],
        )
        buf = render_price_trend(change)
        _assert_valid_png(buf)
        _no_leaked_figures()

    def test_flat_zero_change_series(self):
        change = PriceChange(
            coin="USDT",
            symbol="USDTUSDT",
            baseline=100.0,
            current=100.0,
            pct=0.0,
            series=_make_series(10, 100.0, 0.0),
        )
        buf = render_price_trend(change)
        _assert_valid_png(buf)
        _no_leaked_figures()

    def test_no_figure_leak_across_repeated_calls(self):
        change = PriceChange(
            coin="SOL",
            symbol="SOLUSDT",
            baseline=100.0,
            current=105.0,
            pct=5.0,
            series=_make_series(15, 100.0, 0.33),
        )
        for _ in range(5):
            buf = render_price_trend(change)
            _assert_valid_png(buf)
        _no_leaked_figures()


class TestRenderAllocation:
    def test_multiple_coins(self):
        balances = [
            CoinBalance(coin="BTC", equity=0.5, usd_value=25_000.0),
            CoinBalance(coin="ETH", equity=10.0, usd_value=18_000.0),
            CoinBalance(coin="SOL", equity=100.0, usd_value=5_000.0),
        ]
        buf = render_allocation(balances)
        _assert_valid_png(buf)
        _no_leaked_figures()

    def test_single_coin_is_100_percent(self):
        balances = [CoinBalance(coin="BTC", equity=1.0, usd_value=50_000.0)]
        buf = render_allocation(balances)
        _assert_valid_png(buf)
        _no_leaked_figures()

    def test_empty_list_renders_placeholder_without_crashing(self):
        buf = render_allocation([])
        _assert_valid_png(buf)
        _no_leaked_figures()

    def test_tiny_usd_values_not_forced_scientific_notation(self):
        balances = [
            CoinBalance(coin="SHIB", equity=1_000_000.0, usd_value=0.0042),
            CoinBalance(coin="PEPE", equity=500_000.0, usd_value=0.0011),
        ]
        buf = render_allocation(balances)
        _assert_valid_png(buf)
        _no_leaked_figures()

    def test_many_coins_beyond_palette_size(self):
        balances = [
            CoinBalance(coin=f"COIN{i}", equity=float(i + 1), usd_value=float((i + 1) * 100))
            for i in range(12)
        ]
        buf = render_allocation(balances)
        _assert_valid_png(buf)
        _no_leaked_figures()

    def test_no_figure_leak_across_repeated_calls(self):
        balances = [
            CoinBalance(coin="BTC", equity=0.5, usd_value=25_000.0),
            CoinBalance(coin="ETH", equity=10.0, usd_value=18_000.0),
        ]
        for _ in range(5):
            buf = render_allocation(balances)
            _assert_valid_png(buf)
        _no_leaked_figures()
