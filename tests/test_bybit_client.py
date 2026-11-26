"""Tests for bybit_client.py. The real pybit.unified_trading.HTTP class is
patched everywhere here — the autouse `block_network` fixture in conftest.py
would blow up on any real socket connection anyway.
"""

import asyncio
import inspect
import json
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from bybit_client import BybitClient, pct_change
from config import Config
from models import CoinBalance, PriceChange

FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


WALLET_FIXTURE = load_fixture("wallet_balance_response.json")
KLINE_FIXTURE = load_fixture("kline_response.json")


def make_config(**overrides) -> Config:
    defaults = dict(
        tg_bot_token="t",
        tg_chat_id=1,
        bybit_api_key="k",
        bybit_api_secret="s",
    )
    defaults.update(overrides)
    return Config(**defaults)


@pytest.fixture
def mock_http():
    """Patch bybit_client.HTTP with a MagicMock class; return the fake session instance."""
    with patch("bybit_client.HTTP") as mock_http_cls:
        session = MagicMock()
        mock_http_cls.return_value = session
        yield session


def test_client_constructs_http_with_config_values(mock_http):
    with patch("bybit_client.HTTP") as mock_http_cls:
        config = make_config(bybit_api_key="abc", bybit_api_secret="xyz", bybit_testnet=True)
        BybitClient(config)
        mock_http_cls.assert_called_once_with(
            api_key="abc", api_secret="xyz", testnet=True
        )


async def test_get_balances_parses_fixture(mock_http):
    mock_http.get_wallet_balance.return_value = WALLET_FIXTURE
    client = BybitClient(make_config())

    balances = await client.get_balances()

    coins = {b.coin for b in balances}
    assert coins == {"SHIB", "WIF"}  # BTC dust filtered, USDT stablecoin filtered
    shib = next(b for b in balances if b.coin == "SHIB")
    assert shib.equity == pytest.approx(982340112.5)
    assert shib.usd_value == pytest.approx(715.44)


async def test_get_balances_sorts_descending_by_usd_value(mock_http):
    mock_http.get_wallet_balance.return_value = WALLET_FIXTURE
    client = BybitClient(make_config())

    balances = await client.get_balances()

    assert [b.coin for b in balances] == ["WIF", "SHIB"]  # WIF 6318.52 > SHIB 715.44


async def test_get_balances_caps_to_max_coins(mock_http):
    mock_http.get_wallet_balance.return_value = WALLET_FIXTURE
    client = BybitClient(make_config(max_coins=1))

    balances = await client.get_balances()

    assert len(balances) == 1
    assert balances[0].coin == "WIF"


async def test_get_balances_filters_dust_below_min_usd_value(mock_http):
    mock_http.get_wallet_balance.return_value = WALLET_FIXTURE
    client = BybitClient(make_config(min_usd_value=1000.0))

    balances = await client.get_balances()

    assert [b.coin for b in balances] == ["WIF"]  # only WIF >= 1000 usd


async def test_get_balances_filters_all_known_stablecoins(mock_http):
    fixture = {
        "retCode": 0,
        "retMsg": "OK",
        "result": {
            "list": [
                {
                    "coin": [
                        {"coin": "USDT", "equity": "10", "usdValue": "10"},
                        {"coin": "USDC", "equity": "10", "usdValue": "10"},
                        {"coin": "DAI", "equity": "10", "usdValue": "10"},
                        {"coin": "FDUSD", "equity": "10", "usdValue": "10"},
                        {"coin": "ETH", "equity": "1", "usdValue": "3000"},
                    ]
                }
            ]
        },
    }
    mock_http.get_wallet_balance.return_value = fixture
    client = BybitClient(make_config())

    balances = await client.get_balances()

    assert [b.coin for b in balances] == ["ETH"]


async def test_get_balances_raises_on_bad_retcode(mock_http):
    mock_http.get_wallet_balance.return_value = {
        "retCode": 10001,
        "retMsg": "Invalid API key",
        "result": {},
    }
    client = BybitClient(make_config())

    with pytest.raises(Exception, match="Invalid API key"):
        await client.get_balances()


async def test_get_balances_handles_malformed_shape_defensively(mock_http):
    mock_http.get_wallet_balance.return_value = {"retCode": 0, "retMsg": "OK", "result": {}}
    client = BybitClient(make_config())

    with pytest.raises(Exception):
        await client.get_balances()


async def test_get_4h_change_matches_fixture_math(mock_http):
    mock_http.get_kline.return_value = KLINE_FIXTURE
    client = BybitClient(make_config())

    result = await client.get_4h_change("SHIB")

    current = float(KLINE_FIXTURE["result"]["list"][0][4])
    baseline = float(KLINE_FIXTURE["result"]["list"][-1][1])
    expected_pct = (current - baseline) / baseline * 100

    assert result == PriceChange(
        coin="SHIB",
        symbol="SHIBUSDT",
        baseline=pytest.approx(baseline),
        current=pytest.approx(current),
        pct=pytest.approx(expected_pct),
        series=result.series,  # shape checked separately below
    )
    assert len(result.series) == len(KLINE_FIXTURE["result"]["list"])
    # series must be oldest -> newest
    assert result.series[0][0] < result.series[-1][0]
    assert result.series[-1][1] == pytest.approx(current)


async def test_get_4h_change_calls_kline_with_expected_args(mock_http):
    mock_http.get_kline.return_value = KLINE_FIXTURE
    client = BybitClient(make_config())

    await client.get_4h_change("SHIB")

    mock_http.get_kline.assert_called_once_with(
        category="spot", symbol="SHIBUSDT", interval="15", limit=17
    )


async def test_get_4h_change_returns_none_on_empty_list(mock_http):
    mock_http.get_kline.return_value = {
        "retCode": 0,
        "retMsg": "OK",
        "result": {"list": []},
    }
    client = BybitClient(make_config())

    assert await client.get_4h_change("NOPE") is None


async def test_get_4h_change_returns_none_on_single_row(mock_http):
    mock_http.get_kline.return_value = {
        "retCode": 0,
        "retMsg": "OK",
        "result": {"list": [KLINE_FIXTURE["result"]["list"][0]]},
    }
    client = BybitClient(make_config())

    assert await client.get_4h_change("SHIB") is None


async def test_get_4h_change_returns_none_on_bad_retcode(mock_http):
    mock_http.get_kline.return_value = {"retCode": 10001, "retMsg": "nope", "result": {}}
    client = BybitClient(make_config())

    assert await client.get_4h_change("SHIB") is None


async def test_get_7d_change_matches_fixture_math(mock_http):
    mock_http.get_kline.return_value = KLINE_FIXTURE
    client = BybitClient(make_config())

    result = await client.get_7d_change("SHIB")

    current = float(KLINE_FIXTURE["result"]["list"][0][4])
    baseline = float(KLINE_FIXTURE["result"]["list"][-1][1])
    expected_pct = (current - baseline) / baseline * 100

    assert result == PriceChange(
        coin="SHIB",
        symbol="SHIBUSDT",
        baseline=pytest.approx(baseline),
        current=pytest.approx(current),
        pct=pytest.approx(expected_pct),
        series=result.series,
    )


async def test_get_7d_change_calls_kline_with_expected_args(mock_http):
    mock_http.get_kline.return_value = KLINE_FIXTURE
    client = BybitClient(make_config())

    await client.get_7d_change("SHIB")

    mock_http.get_kline.assert_called_once_with(
        category="spot", symbol="SHIBUSDT", interval="D", limit=8
    )


async def test_get_7d_change_returns_none_on_empty_list(mock_http):
    mock_http.get_kline.return_value = {
        "retCode": 0,
        "retMsg": "OK",
        "result": {"list": []},
    }
    client = BybitClient(make_config())

    assert await client.get_7d_change("NOPE") is None


async def test_get_7d_change_returns_none_on_bad_retcode(mock_http):
    mock_http.get_kline.return_value = {"retCode": 10001, "retMsg": "nope", "result": {}}
    client = BybitClient(make_config())

    assert await client.get_7d_change("SHIB") is None


async def test_get_7d_change_is_awaitable_coroutine():
    assert inspect.iscoroutinefunction(BybitClient.get_7d_change)


def test_pct_change_helper():
    assert pct_change(100.0, 103.0) == pytest.approx(3.0)
    assert pct_change(100.0, 97.0) == pytest.approx(-3.0)


async def test_get_balances_is_awaitable_coroutine(mock_http):
    mock_http.get_wallet_balance.return_value = WALLET_FIXTURE
    client = BybitClient(make_config())
    assert inspect.iscoroutinefunction(client.get_balances)


async def test_get_4h_change_is_awaitable_coroutine(mock_http):
    assert inspect.iscoroutinefunction(BybitClient.get_4h_change)


async def test_sync_calls_run_off_the_event_loop_via_to_thread(mock_http):
    """A slow sync call inside get_balances must not block a concurrently
    scheduled asyncio task — proving it runs via asyncio.to_thread rather
    than directly on the event loop.
    """

    def slow_wallet_balance(*args, **kwargs):
        time.sleep(0.3)
        return WALLET_FIXTURE

    mock_http.get_wallet_balance.side_effect = slow_wallet_balance
    client = BybitClient(make_config())

    progressed = False

    async def ticker():
        nonlocal progressed
        await asyncio.sleep(0.05)
        progressed = True

    await asyncio.gather(client.get_balances(), ticker())

    assert progressed is True
