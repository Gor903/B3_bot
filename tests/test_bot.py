"""Tests for bot.py command handlers and the polling job.

Everything here uses fake/mocked BybitClient and AlertTracker instances —
no real network, no real python-telegram-bot Application dispatch. The
autouse `block_network` fixture in conftest.py would blow up on any real
socket connection anyway.
"""

import io
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from bot import balance, poll_job, prices, start, status
from config import Config
from models import Alert, CoinBalance, PriceChange


def make_config(**overrides) -> Config:
    defaults = dict(
        tg_bot_token="t",
        tg_chat_id=999,
        bybit_api_key="k",
        bybit_api_secret="s",
    )
    defaults.update(overrides)
    return Config(**defaults)


def make_update(chat_id: int = 555):
    update = MagicMock()
    update.effective_chat.id = chat_id
    update.message = MagicMock()
    update.message.reply_text = AsyncMock()
    return update


def make_context(bot_data: dict, application_bot_data: dict | None = None):
    context = MagicMock()
    context.bot_data = bot_data
    context.bot = MagicMock()
    context.bot.send_photo = AsyncMock()
    context.application = MagicMock()
    context.application.bot_data = (
        application_bot_data if application_bot_data is not None else bot_data
    )
    return context


# --- /start -------------------------------------------------------------


async def test_start_echoes_chat_id():
    update = make_update(chat_id=424242)
    context = make_context({})

    await start(update, context)

    update.message.reply_text.assert_awaited_once()
    text = update.message.reply_text.call_args.args[0]
    assert "424242" in text


# --- /balance -------------------------------------------------------------


async def test_balance_with_holdings_sends_photo_with_total():
    client = MagicMock()
    client.get_balances = AsyncMock(
        return_value=[
            CoinBalance(coin="BTC", equity=1.0, usd_value=100.0),
            CoinBalance(coin="ETH", equity=2.0, usd_value=50.0),
        ]
    )
    context = make_context({"client": client})
    update = make_update(chat_id=555)

    with patch("bot.render_allocation", return_value=io.BytesIO(b"fake-png")) as mock_render:
        await balance(update, context)

    mock_render.assert_called_once()
    context.bot.send_photo.assert_awaited_once()
    kwargs = context.bot.send_photo.call_args.kwargs
    assert kwargs["chat_id"] == 555
    assert isinstance(kwargs["photo"], io.BytesIO)
    assert "150.00" in kwargs["caption"]


async def test_balance_with_no_holdings_sends_text_not_photo():
    client = MagicMock()
    client.get_balances = AsyncMock(return_value=[])
    context = make_context({"client": client})
    update = make_update()

    await balance(update, context)

    context.bot.send_photo.assert_not_called()
    update.message.reply_text.assert_awaited_once_with("No holdings found.")


# --- /prices -------------------------------------------------------------


async def test_prices_formats_signed_pct_and_skips_none():
    client = MagicMock()
    client.get_balances = AsyncMock(
        return_value=[
            CoinBalance(coin="SHIB", equity=1.0, usd_value=10.0),
            CoinBalance(coin="WIF", equity=1.0, usd_value=10.0),
            CoinBalance(coin="DEAD", equity=1.0, usd_value=10.0),
        ]
    )

    changes = {
        "SHIB": PriceChange(coin="SHIB", symbol="SHIBUSDT", baseline=1, current=1.034, pct=3.4, series=[]),
        "WIF": PriceChange(coin="WIF", symbol="WIFUSDT", baseline=1, current=0.949, pct=-5.1, series=[]),
        "DEAD": None,
    }

    async def fake_get_4h_change(coin):
        return changes[coin]

    client.get_4h_change = AsyncMock(side_effect=fake_get_4h_change)
    context = make_context({"client": client})
    update = make_update()

    await prices(update, context)

    update.message.reply_text.assert_awaited_once()
    text = update.message.reply_text.call_args.args[0]
    assert "SHIB +3.4% (4h)" in text
    assert "WIF -5.1% (4h)" in text
    assert "DEAD" not in text


# --- poll_job -------------------------------------------------------------


async def test_poll_job_sends_photo_only_for_flagged_coin():
    config = make_config(tg_chat_id=777)
    client = MagicMock()
    client.get_balances = AsyncMock(
        return_value=[
            CoinBalance(coin="BTC", equity=1.0, usd_value=100.0),
            CoinBalance(coin="ETH", equity=1.0, usd_value=50.0),
        ]
    )

    btc_change = PriceChange(coin="BTC", symbol="BTCUSDT", baseline=100, current=104, pct=4.0, series=[])
    eth_change = PriceChange(coin="ETH", symbol="ETHUSDT", baseline=100, current=101, pct=1.0, series=[])

    async def fake_get_4h_change(coin):
        return {"BTC": btc_change, "ETH": eth_change}[coin]

    client.get_4h_change = AsyncMock(side_effect=fake_get_4h_change)

    tracker = MagicMock()
    tracker.prune = MagicMock()

    def fake_evaluate(coin, pct):
        if coin == "BTC":
            return Alert(coin="BTC", pct=pct, direction="up")
        return None

    tracker.evaluate = MagicMock(side_effect=fake_evaluate)

    context = make_context({"client": client, "tracker": tracker, "config": config})

    with patch("bot.render_price_trend", return_value=io.BytesIO(b"fake-png")):
        await poll_job(context)

    context.bot.send_photo.assert_awaited_once()
    kwargs = context.bot.send_photo.call_args.kwargs
    assert kwargs["chat_id"] == 777
    tracker.prune.assert_called_once_with({"BTC", "ETH"})


async def test_poll_job_one_coin_failure_does_not_abort_others():
    config = make_config(tg_chat_id=777)
    client = MagicMock()
    client.get_balances = AsyncMock(
        return_value=[
            CoinBalance(coin="BTC", equity=1.0, usd_value=100.0),
            CoinBalance(coin="ETH", equity=1.0, usd_value=50.0),
        ]
    )

    eth_change = PriceChange(coin="ETH", symbol="ETHUSDT", baseline=100, current=104, pct=4.0, series=[])

    async def fake_get_4h_change(coin):
        if coin == "BTC":
            raise RuntimeError("boom")
        return eth_change

    client.get_4h_change = AsyncMock(side_effect=fake_get_4h_change)

    tracker = MagicMock()
    tracker.prune = MagicMock()

    def fake_evaluate(coin, pct):
        if coin == "ETH":
            return Alert(coin="ETH", pct=pct, direction="up")
        return None

    tracker.evaluate = MagicMock(side_effect=fake_evaluate)

    context = make_context({"client": client, "tracker": tracker, "config": config})

    with patch("bot.render_price_trend", return_value=io.BytesIO(b"fake-png")):
        await poll_job(context)

    # ETH still processed and alerted despite BTC raising.
    context.bot.send_photo.assert_awaited_once()
    kwargs = context.bot.send_photo.call_args.kwargs
    assert "ETH" in kwargs["caption"]
    # evaluate should only have been called for the coin that succeeded.
    tracker.evaluate.assert_called_once_with("ETH", 4.0)


async def test_poll_job_updates_last_poll_timestamp():
    config = make_config()
    client = MagicMock()
    client.get_balances = AsyncMock(
        return_value=[CoinBalance(coin="BTC", equity=1.0, usd_value=100.0)]
    )
    client.get_4h_change = AsyncMock(return_value=None)

    tracker = MagicMock()
    tracker.prune = MagicMock()
    tracker.evaluate = MagicMock(return_value=None)

    bot_data = {"client": client, "tracker": tracker, "config": config}
    context = make_context(bot_data)

    await poll_job(context)

    assert isinstance(bot_data["last_poll"], datetime)
    assert bot_data["monitored_coins"] == 1


# --- /status -------------------------------------------------------------


async def test_status_before_any_poll_does_not_crash():
    context = make_context({})
    update = make_update()

    await status(update, context)

    update.message.reply_text.assert_awaited_once()
    text = update.message.reply_text.call_args.args[0]
    assert text
