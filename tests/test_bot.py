"""Tests for bot.py command handlers and the polling job.

Everything here uses fake/mocked BybitClient and AlertTracker instances —
no real network, no real python-telegram-bot Application dispatch. The
autouse `block_network` fixture in conftest.py would blow up on any real
socket connection anyway.
"""

import asyncio
import io
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from bot import balance, build_application, poll_job, prices, start, status, weekly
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


def make_update(chat_id: int = 555, message_id: int = 1):
    update = MagicMock()
    update.effective_chat.id = chat_id
    update.message = MagicMock()
    update.message.message_id = message_id
    update.message.reply_text = AsyncMock()
    return update


def make_context(bot_data: dict, application_bot_data: dict | None = None):
    context = MagicMock()
    context.bot_data = bot_data
    context.bot = MagicMock()
    context.bot.send_photo = AsyncMock(return_value=MagicMock(message_id=1))
    context.bot.delete_message = AsyncMock()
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


async def test_start_sends_command_keyboard():
    update = make_update()
    context = make_context({})

    await start(update, context)

    kwargs = update.message.reply_text.call_args.kwargs
    markup = kwargs["reply_markup"]
    buttons = {btn.text for row in markup.keyboard for btn in row}
    # Friendly emoji labels, no leading "/" on the tappable buttons.
    assert buttons == {"💰 Balance", "📈 Prices", "📊 Status", "📅 7d Change"}
    assert all(not b.startswith("/") for b in buttons)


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


async def test_balance_does_not_delete_anything_on_first_call():
    """The tapped message should stay put until the NEXT /balance comes in —
    only then does it disappear together with the old result."""
    client = MagicMock()
    client.get_balances = AsyncMock(
        return_value=[CoinBalance(coin="BTC", equity=1.0, usd_value=100.0)]
    )
    context = make_context({"client": client})
    update = make_update(chat_id=555, message_id=7001)

    with patch("bot.render_allocation", return_value=io.BytesIO(b"fake-png")):
        await balance(update, context)

    context.bot.delete_message.assert_not_called()
    assert context.bot_data["last_command_message_id"][("balance", 555)] == (7001, 1)


async def test_balance_second_call_deletes_previous_tap_and_reply_together():
    client = MagicMock()
    client.get_balances = AsyncMock(
        return_value=[CoinBalance(coin="BTC", equity=1.0, usd_value=100.0)]
    )
    context = make_context({"client": client})
    context.bot.send_photo = AsyncMock(
        side_effect=[MagicMock(message_id=111), MagicMock(message_id=222)]
    )

    with patch("bot.render_allocation", return_value=io.BytesIO(b"fake-png")):
        await balance(make_update(chat_id=555, message_id=7001), context)
        await balance(make_update(chat_id=555, message_id=7002), context)

    # Only the FIRST tap (7001) and first reply (111) get deleted — the
    # second tap (7002) stays until a third call comes in.
    assert context.bot.delete_message.await_count == 2
    context.bot.delete_message.assert_any_await(chat_id=555, message_id=7001)
    context.bot.delete_message.assert_any_await(chat_id=555, message_id=111)
    assert context.bot_data["last_command_message_id"][("balance", 555)] == (7002, 222)


async def test_balance_leaves_messages_untouched_if_send_fails():
    """Nothing should be deleted until the new result has actually been sent —
    otherwise a failed fetch/render leaves you with no message at all."""
    client = MagicMock()
    client.get_balances = AsyncMock(
        return_value=[CoinBalance(coin="BTC", equity=1.0, usd_value=100.0)]
    )
    context = make_context(
        {"client": client, "last_command_message_id": {("balance", 555): (888, 999)}}
    )
    update = make_update(chat_id=555, message_id=7001)

    with patch("bot.render_allocation", side_effect=RuntimeError("boom")):
        with pytest.raises(RuntimeError):
            await balance(update, context)

    context.bot.delete_message.assert_not_called()
    context.bot.send_photo.assert_not_called()


async def test_balance_deletes_old_pair_concurrently():
    """Both deletes should fire together, not one after the other — otherwise
    there's a visible gap between the old message and the old reply
    disappearing."""
    client = MagicMock()
    client.get_balances = AsyncMock(
        return_value=[CoinBalance(coin="BTC", equity=1.0, usd_value=100.0)]
    )
    context = make_context(
        {"client": client, "last_command_message_id": {("balance", 555): (888, 999)}}
    )
    update = make_update(chat_id=555, message_id=7001)

    start_times: dict[int, float] = {}

    async def fake_delete(chat_id, message_id):
        start_times[message_id] = asyncio.get_event_loop().time()
        await asyncio.sleep(0.05)

    context.bot.delete_message = AsyncMock(side_effect=fake_delete)
    context.bot.send_photo = AsyncMock(return_value=MagicMock(message_id=222))

    with patch("bot.render_allocation", return_value=io.BytesIO(b"fake-png")):
        await balance(update, context)

    assert set(start_times) == {888, 999}
    assert abs(start_times[888] - start_times[999]) < 0.02


async def test_balance_delete_failure_does_not_block_new_message():
    client = MagicMock()
    client.get_balances = AsyncMock(
        return_value=[CoinBalance(coin="BTC", equity=1.0, usd_value=100.0)]
    )
    context = make_context(
        {"client": client, "last_command_message_id": {("balance", 555): (888, 999)}}
    )
    context.bot.delete_message = AsyncMock(side_effect=RuntimeError("too old"))
    context.bot.send_photo = AsyncMock(return_value=MagicMock(message_id=333))
    update = make_update(chat_id=555, message_id=7001)

    with patch("bot.render_allocation", return_value=io.BytesIO(b"fake-png")):
        await balance(update, context)

    context.bot.send_photo.assert_awaited_once()
    assert context.bot_data["last_command_message_id"][("balance", 555)] == (7001, 333)


async def test_balance_with_no_holdings_sends_text_not_photo():
    client = MagicMock()
    client.get_balances = AsyncMock(return_value=[])
    context = make_context({"client": client})
    update = make_update()

    await balance(update, context)

    context.bot.send_photo.assert_not_called()
    update.message.reply_text.assert_awaited_once()
    text = update.message.reply_text.call_args.args[0]
    assert "empty" in text.lower()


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
    assert "📈 SHIB +3.4% (4h)" in text
    assert "📉 WIF -5.1% (4h)" in text
    assert "DEAD" not in text


async def test_prices_does_not_delete_anything_on_first_call():
    client = MagicMock()
    client.get_balances = AsyncMock(
        return_value=[CoinBalance(coin="SHIB", equity=1.0, usd_value=10.0)]
    )
    client.get_4h_change = AsyncMock(
        return_value=PriceChange(
            coin="SHIB", symbol="SHIBUSDT", baseline=1, current=1.03, pct=3.0, series=[]
        )
    )
    context = make_context({"client": client})
    update = make_update(chat_id=555, message_id=8001)
    update.message.reply_text = AsyncMock(return_value=MagicMock(message_id=111))

    await prices(update, context)

    context.bot.delete_message.assert_not_called()
    assert context.bot_data["last_command_message_id"][("prices", 555)] == (8001, 111)


async def test_prices_second_call_deletes_previous_tap_and_reply_together():
    client = MagicMock()
    client.get_balances = AsyncMock(
        return_value=[CoinBalance(coin="SHIB", equity=1.0, usd_value=10.0)]
    )
    client.get_4h_change = AsyncMock(
        return_value=PriceChange(
            coin="SHIB", symbol="SHIBUSDT", baseline=1, current=1.03, pct=3.0, series=[]
        )
    )
    context = make_context({"client": client})

    reply1 = make_update(chat_id=555, message_id=8001)
    reply1.message.reply_text = AsyncMock(return_value=MagicMock(message_id=111))
    reply2 = make_update(chat_id=555, message_id=8002)
    reply2.message.reply_text = AsyncMock(return_value=MagicMock(message_id=222))

    await prices(reply1, context)
    await prices(reply2, context)

    assert context.bot.delete_message.await_count == 2
    context.bot.delete_message.assert_any_await(chat_id=555, message_id=8001)
    context.bot.delete_message.assert_any_await(chat_id=555, message_id=111)
    assert context.bot_data["last_command_message_id"][("prices", 555)] == (8002, 222)


async def test_balance_and_prices_track_separate_message_ids():
    client = MagicMock()
    client.get_balances = AsyncMock(
        return_value=[CoinBalance(coin="BTC", equity=1.0, usd_value=100.0)]
    )
    client.get_4h_change = AsyncMock(
        return_value=PriceChange(
            coin="BTC", symbol="BTCUSDT", baseline=100, current=104, pct=4.0, series=[]
        )
    )
    context = make_context({"client": client})
    context.bot.send_photo = AsyncMock(return_value=MagicMock(message_id=111))
    update = make_update(chat_id=555, message_id=7001)
    update.message.reply_text = AsyncMock(return_value=MagicMock(message_id=222))

    with patch("bot.render_allocation", return_value=io.BytesIO(b"fake-png")):
        await balance(update, context)
    await prices(update, context)

    # No cross-contamination on first calls — nothing to delete yet for either.
    context.bot.delete_message.assert_not_called()
    assert context.bot_data["last_command_message_id"][("balance", 555)] == (7001, 111)
    assert context.bot_data["last_command_message_id"][("prices", 555)] == (7001, 222)


# --- 7d Change -------------------------------------------------------------


async def test_weekly_formats_signed_pct_and_skips_none():
    client = MagicMock()
    client.get_balances = AsyncMock(
        return_value=[
            CoinBalance(coin="SHIB", equity=1.0, usd_value=10.0),
            CoinBalance(coin="WIF", equity=1.0, usd_value=10.0),
            CoinBalance(coin="DEAD", equity=1.0, usd_value=10.0),
        ]
    )

    changes = {
        "SHIB": PriceChange(coin="SHIB", symbol="SHIBUSDT", baseline=1, current=1.12, pct=12.0, series=[]),
        "WIF": PriceChange(coin="WIF", symbol="WIFUSDT", baseline=1, current=0.85, pct=-15.0, series=[]),
        "DEAD": None,
    }

    async def fake_get_7d_change(coin):
        return changes[coin]

    client.get_7d_change = AsyncMock(side_effect=fake_get_7d_change)
    context = make_context({"client": client})
    update = make_update()

    await weekly(update, context)

    update.message.reply_text.assert_awaited_once()
    text = update.message.reply_text.call_args.args[0]
    assert "📈 SHIB +12.0% (7d)" in text
    assert "📉 WIF -15.0% (7d)" in text
    assert "DEAD" not in text


async def test_weekly_does_not_delete_anything_on_first_call():
    client = MagicMock()
    client.get_balances = AsyncMock(
        return_value=[CoinBalance(coin="SHIB", equity=1.0, usd_value=10.0)]
    )
    client.get_7d_change = AsyncMock(
        return_value=PriceChange(
            coin="SHIB", symbol="SHIBUSDT", baseline=1, current=1.12, pct=12.0, series=[]
        )
    )
    context = make_context({"client": client})
    update = make_update(chat_id=555, message_id=6001)
    update.message.reply_text = AsyncMock(return_value=MagicMock(message_id=111))

    await weekly(update, context)

    context.bot.delete_message.assert_not_called()
    assert context.bot_data["last_command_message_id"][("weekly", 555)] == (6001, 111)


async def test_weekly_second_call_deletes_previous_tap_and_reply_together():
    client = MagicMock()
    client.get_balances = AsyncMock(
        return_value=[CoinBalance(coin="SHIB", equity=1.0, usd_value=10.0)]
    )
    client.get_7d_change = AsyncMock(
        return_value=PriceChange(
            coin="SHIB", symbol="SHIBUSDT", baseline=1, current=1.12, pct=12.0, series=[]
        )
    )
    context = make_context({"client": client})

    reply1 = make_update(chat_id=555, message_id=6001)
    reply1.message.reply_text = AsyncMock(return_value=MagicMock(message_id=111))
    reply2 = make_update(chat_id=555, message_id=6002)
    reply2.message.reply_text = AsyncMock(return_value=MagicMock(message_id=222))

    await weekly(reply1, context)
    await weekly(reply2, context)

    assert context.bot.delete_message.await_count == 2
    context.bot.delete_message.assert_any_await(chat_id=555, message_id=6001)
    context.bot.delete_message.assert_any_await(chat_id=555, message_id=111)
    assert context.bot_data["last_command_message_id"][("weekly", 555)] == (6002, 222)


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


async def test_poll_job_deletes_previous_alert_for_same_coin_on_new_alert():
    config = make_config(tg_chat_id=777)
    client = MagicMock()
    client.get_balances = AsyncMock(
        return_value=[CoinBalance(coin="WIF", equity=1.0, usd_value=100.0)]
    )
    change = PriceChange(coin="WIF", symbol="WIFUSDT", baseline=1.0, current=1.5, pct=50.0, series=[])
    client.get_4h_change = AsyncMock(return_value=change)

    tracker = MagicMock()
    tracker.prune = MagicMock()
    tracker.evaluate = MagicMock(return_value=Alert(coin="WIF", pct=50.0, direction="up"))

    bot_data = {"client": client, "tracker": tracker, "config": config}
    context = make_context(bot_data)
    context.bot.send_photo = AsyncMock(
        side_effect=[MagicMock(message_id=111), MagicMock(message_id=222)]
    )

    with patch("bot.render_price_trend", return_value=io.BytesIO(b"fake-png")):
        await poll_job(context)  # first alert: message_id=111, nothing to delete yet
        await poll_job(context)  # second alert: should delete 111, send new -> 222

    context.bot.delete_message.assert_awaited_once_with(chat_id=777, message_id=111)
    assert context.bot.send_photo.await_count == 2
    assert bot_data["last_alert_message_id"]["WIF"] == 222


async def test_poll_job_delete_failure_does_not_block_new_alert():
    config = make_config(tg_chat_id=777)
    client = MagicMock()
    client.get_balances = AsyncMock(
        return_value=[CoinBalance(coin="WIF", equity=1.0, usd_value=100.0)]
    )
    change = PriceChange(coin="WIF", symbol="WIFUSDT", baseline=1.0, current=1.5, pct=50.0, series=[])
    client.get_4h_change = AsyncMock(return_value=change)

    tracker = MagicMock()
    tracker.prune = MagicMock()
    tracker.evaluate = MagicMock(return_value=Alert(coin="WIF", pct=50.0, direction="up"))

    bot_data = {"client": client, "tracker": tracker, "config": config,
                "last_alert_message_id": {"WIF": 999}}
    context = make_context(bot_data)
    context.bot.delete_message = AsyncMock(side_effect=RuntimeError("too old to delete"))
    context.bot.send_photo = AsyncMock(return_value=MagicMock(message_id=333))

    with patch("bot.render_price_trend", return_value=io.BytesIO(b"fake-png")):
        await poll_job(context)

    context.bot.send_photo.assert_awaited_once()
    assert bot_data["last_alert_message_id"]["WIF"] == 333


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


def test_keyboard_button_taps_are_wired_to_same_handlers():
    from telegram.ext import MessageHandler

    config = make_config()
    app = build_application(config, client=MagicMock(), tracker=MagicMock())

    handlers = [h for group in app.handlers.values() for h in group]
    message_handlers = [h for h in handlers if isinstance(h, MessageHandler)]

    mapped = {}
    for h in message_handlers:
        strings = getattr(h.filters, "strings", None)
        if strings:
            for s in strings:
                mapped[s] = h.callback

    assert mapped.get("💰 Balance") is balance
    assert mapped.get("📈 Prices") is prices
    assert mapped.get("📊 Status") is status
    assert mapped.get("📅 7d Change") is weekly


async def test_status_before_any_poll_does_not_crash():
    context = make_context({})
    update = make_update()

    await status(update, context)

    update.message.reply_text.assert_awaited_once()
    text = update.message.reply_text.call_args.args[0]
    assert text


async def test_status_does_not_delete_anything_on_first_call():
    context = make_context({})
    update = make_update(chat_id=555, message_id=9001)
    update.message.reply_text = AsyncMock(return_value=MagicMock(message_id=111))

    await status(update, context)

    context.bot.delete_message.assert_not_called()
    assert context.bot_data["last_command_message_id"][("status", 555)] == (9001, 111)


async def test_status_second_call_deletes_previous_tap_and_reply_together():
    context = make_context({})

    reply1 = make_update(chat_id=555, message_id=9001)
    reply1.message.reply_text = AsyncMock(return_value=MagicMock(message_id=111))
    reply2 = make_update(chat_id=555, message_id=9002)
    reply2.message.reply_text = AsyncMock(return_value=MagicMock(message_id=222))

    await status(reply1, context)
    await status(reply2, context)

    assert context.bot.delete_message.await_count == 2
    context.bot.delete_message.assert_any_await(chat_id=555, message_id=9001)
    context.bot.delete_message.assert_any_await(chat_id=555, message_id=111)
    assert context.bot_data["last_command_message_id"][("status", 555)] == (9002, 222)
