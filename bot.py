"""Wires Config, BybitClient, AlertTracker, and charts into a PTB Application.

Shared state (client/tracker/config, plus poll bookkeeping) lives in
Application.bot_data so handlers and the job callback can reach it without
globals. See ~/.claude-gor903/skills (dataviz) for the chart styling that
charts.py already applies — this module only calls into it.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from telegram import ReplyKeyboardMarkup, Update
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

from alerts import AlertTracker
from bybit_client import BybitClient
from charts import render_allocation, render_price_trend
from config import Config

logger = logging.getLogger(__name__)

BTN_BALANCE = "💰 Balance"
BTN_PRICES = "📈 Prices"
BTN_STATUS = "📊 Status"
BTN_WEEKLY = "📅 7d Change"

COMMAND_KEYBOARD = ReplyKeyboardMarkup(
    [[BTN_BALANCE, BTN_PRICES], [BTN_STATUS, BTN_WEEKLY]], resize_keyboard=True
)


def _trend_emoji(pct: float) -> str:
    return "📈" if pct > 0 else "📉"


async def _safe_delete(context: ContextTypes.DEFAULT_TYPE, chat_id: int, message_id: int) -> None:
    try:
        await context.bot.delete_message(chat_id=chat_id, message_id=message_id)
    except Exception:
        logger.warning("Could not delete message %s in chat %s", message_id, chat_id)


async def _replace_previous_message(update: Update, context, key, send_coro):
    """Send a new message, keeping this tap's own command message visible.
    Only once the NEXT call for the same `key` comes in do we delete the
    previous tap and its reply — together, concurrently — so there's never a
    gap where nothing is shown, and the old pair vanishes as one unit."""
    chat_id = update.effective_chat.id
    last_pairs: dict[tuple[str, int], tuple[int, int]] = context.bot_data.setdefault(
        "last_command_message_id", {}
    )
    old_pair = last_pairs.get(key)
    message = await send_coro()

    if old_pair is not None:
        await asyncio.gather(*(_safe_delete(context, chat_id, mid) for mid in old_pair))

    last_pairs[key] = (update.message.message_id, message.message_id)
    return message


async def _format_changes(balances, fetch_change, window_label: str, header: str) -> str:
    async def _safe_fetch(coin: str):
        try:
            return await fetch_change(coin)
        except Exception:
            logger.exception("price fetch failed for %s", coin)
            return None

    changes = await asyncio.gather(*(_safe_fetch(b.coin) for b in balances))

    lines = []
    for change in changes:
        if change is None:
            continue
        sign = "+" if change.pct > 0 else ""
        lines.append(
            f"{_trend_emoji(change.pct)} {change.coin} {sign}{change.pct:.1f}% ({window_label})"
        )

    if not lines:
        return "🤔 No price data available right now, try again soon."
    return header + "\n\n" + "\n".join(lines)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = update.effective_chat.id
    await update.message.reply_text(
        "👋 Hey, I'm your portfolio buddy!\n\n"
        "I'll keep an eye on your Bybit holdings and ping you with a chart "
        "whenever a coin moves more than a few percent.\n\n"
        f"Your chat id is {chat_id} (use this as TG_CHAT_ID).\n\n"
        "Tap a button below whenever you want a check-in 👇",
        reply_markup=COMMAND_KEYBOARD,
    )


async def balance(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    client: BybitClient = context.bot_data["client"]
    chat_id = update.effective_chat.id
    balances = await client.get_balances()

    if not balances:
        async def _send():
            return await update.message.reply_text(
                "🤷 Looks like your wallet's empty right now!"
            )
    else:
        total = sum(b.usd_value for b in balances)
        buf = await asyncio.to_thread(render_allocation, balances)

        async def _send():
            return await context.bot.send_photo(
                chat_id=chat_id,
                photo=buf,
                caption=f"💰 Your portfolio is worth ${total:.2f}",
            )

    await _replace_previous_message(update, context, ("balance", chat_id), _send)


async def prices(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    client: BybitClient = context.bot_data["client"]
    chat_id = update.effective_chat.id
    balances = await client.get_balances()

    if not balances:
        text = "🤷 Looks like your wallet's empty right now!"
    else:
        text = await _format_changes(
            balances, client.get_4h_change, "4h", "Here's how things are moving 👇"
        )

    async def _send():
        return await update.message.reply_text(text)

    await _replace_previous_message(update, context, ("prices", chat_id), _send)


async def weekly(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    client: BybitClient = context.bot_data["client"]
    chat_id = update.effective_chat.id
    balances = await client.get_balances()

    if not balances:
        text = "🤷 Looks like your wallet's empty right now!"
    else:
        text = await _format_changes(
            balances,
            client.get_7d_change,
            "7d",
            "Here's how things looked over the past 7 days 👇",
        )

    async def _send():
        return await update.message.reply_text(text)

    await _replace_previous_message(update, context, ("weekly", chat_id), _send)


async def status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = update.effective_chat.id
    last_poll = context.bot_data.get("last_poll")
    monitored = context.bot_data.get("monitored_coins", 0)

    if last_poll is None:
        text = f"⏳ Haven't checked the market yet — give me a few minutes!\n👀 Watching {monitored} coin(s)"
    else:
        text = f"🕒 Last check: {last_poll.isoformat()}\n👀 Watching {monitored} coin(s)"

    async def _send():
        return await update.message.reply_text(text)

    await _replace_previous_message(update, context, ("status", chat_id), _send)


async def poll_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    bot_data = context.application.bot_data
    client: BybitClient = bot_data["client"]
    tracker: AlertTracker = bot_data["tracker"]
    config: Config = bot_data["config"]

    last_alert_ids: dict[str, int] = bot_data.setdefault("last_alert_message_id", {})

    balances = await client.get_balances()
    tracker.prune({b.coin for b in balances})

    for b in balances:
        try:
            change = await client.get_4h_change(b.coin)
            if change is None:
                logger.warning("No price data for %s, skipping this poll", b.coin)
                continue

            alert = tracker.evaluate(b.coin, change.pct)
            if alert is None:
                continue

            old_message_id = last_alert_ids.get(b.coin)
            if old_message_id is not None:
                await _safe_delete(context, config.tg_chat_id, old_message_id)

            buf = await asyncio.to_thread(render_price_trend, change)
            sign = "+" if change.pct > 0 else ""
            emoji = "🚀" if change.pct > 0 else "⚠️"
            message = await context.bot.send_photo(
                chat_id=config.tg_chat_id,
                photo=buf,
                caption=f"{emoji} {b.coin} {sign}{change.pct:.1f}% (4h)",
            )
            last_alert_ids[b.coin] = message.message_id
        except Exception:
            logger.exception("poll_job failed to process %s, continuing", b.coin)
            continue

    bot_data["last_poll"] = datetime.now(timezone.utc)
    bot_data["monitored_coins"] = len(balances)


def build_application(
    config: Config,
    client: BybitClient | None = None,
    tracker: AlertTracker | None = None,
) -> Application:
    client = client if client is not None else BybitClient(config)
    tracker = tracker if tracker is not None else AlertTracker(
        threshold=config.alert_threshold_pct, reset=config.alert_reset_pct
    )

    application = Application.builder().token(config.tg_bot_token).build()
    application.bot_data["client"] = client
    application.bot_data["tracker"] = tracker
    application.bot_data["config"] = config

    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("balance", balance))
    application.add_handler(CommandHandler("prices", prices))
    application.add_handler(CommandHandler("status", status))
    application.add_handler(CommandHandler("week", weekly))

    # Keyboard buttons send plain text (no "/"), so route those too.
    application.add_handler(MessageHandler(filters.Text([BTN_BALANCE]), balance))
    application.add_handler(MessageHandler(filters.Text([BTN_PRICES]), prices))
    application.add_handler(MessageHandler(filters.Text([BTN_STATUS]), status))
    application.add_handler(MessageHandler(filters.Text([BTN_WEEKLY]), weekly))

    application.job_queue.run_repeating(
        poll_job, interval=config.poll_interval_seconds, first=0
    )

    return application
