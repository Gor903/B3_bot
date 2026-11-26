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

from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

from alerts import AlertTracker
from bybit_client import BybitClient
from charts import render_allocation, render_price_trend
from config import Config

logger = logging.getLogger(__name__)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = update.effective_chat.id
    await update.message.reply_text(
        f"Hi! I'm alive. Your chat id is {chat_id} (use this as TG_CHAT_ID)."
    )


async def balance(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    client: BybitClient = context.bot_data["client"]
    balances = await client.get_balances()

    if not balances:
        await update.message.reply_text("No holdings found.")
        return

    total = sum(b.usd_value for b in balances)
    buf = await asyncio.to_thread(render_allocation, balances)
    await context.bot.send_photo(
        chat_id=update.effective_chat.id,
        photo=buf,
        caption=f"Total: ${total:.2f}",
    )


async def prices(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    client: BybitClient = context.bot_data["client"]
    balances = await client.get_balances()

    if not balances:
        await update.message.reply_text("No holdings found.")
        return

    async def _safe_fetch(coin: str):
        try:
            return await client.get_4h_change(coin)
        except Exception:
            logger.exception("get_4h_change failed for %s", coin)
            return None

    changes = await asyncio.gather(*(_safe_fetch(b.coin) for b in balances))

    lines = []
    for change in changes:
        if change is None:
            continue
        sign = "+" if change.pct > 0 else ""
        lines.append(f"{change.coin} {sign}{change.pct:.1f}% (4h)")

    if not lines:
        await update.message.reply_text("No price data available.")
        return

    await update.message.reply_text("\n".join(lines))


async def status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    last_poll = context.bot_data.get("last_poll")
    monitored = context.bot_data.get("monitored_coins", 0)

    if last_poll is None:
        text = f"No poll has run yet. Monitored coins: {monitored}"
    else:
        text = f"Last poll: {last_poll.isoformat()}\nMonitored coins: {monitored}"

    await update.message.reply_text(text)


async def poll_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    bot_data = context.application.bot_data
    client: BybitClient = bot_data["client"]
    tracker: AlertTracker = bot_data["tracker"]
    config: Config = bot_data["config"]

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

            buf = await asyncio.to_thread(render_price_trend, change)
            sign = "+" if change.pct > 0 else ""
            await context.bot.send_photo(
                chat_id=config.tg_chat_id,
                photo=buf,
                caption=f"{b.coin} {sign}{change.pct:.1f}% (4h)",
            )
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

    application.job_queue.run_repeating(
        poll_job, interval=config.poll_interval_seconds, first=0
    )

    return application
