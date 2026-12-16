"""Misc ambient background loops.

- Confession surfacing: every ~1h, with low probability, pick an unsurfaced
  confession and post it into a random known chat.
- Yearly retrospective: when the LOCAL date (settings.tzinfo) is Dec 31
  and a chat hasn't had a retrospective yet this year, post one.
- Daily fortune: once per local day per opted-in chat.
"""

from __future__ import annotations

import asyncio
import logging
import random
from datetime import datetime

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError

from ipedro.bot_messages import track
from ipedro.config import Settings
from ipedro.db.pool import Database
from ipedro.openai_client import OpenAIClient
from ipedro.prompts import FORTUNE_PROMPT, YEAR_RETRO_PROMPT
from ipedro.silenced_chats import is_silenced

log = logging.getLogger(__name__)

_TICK_SECONDS = 3600  # 1 hour
_CONFESSION_DROP_CHANCE = 0.25   # per tick, ~ once every 4h on average


async def _maybe_surface_confession(bot: Bot, db: Database) -> None:
    if random.random() >= _CONFESSION_DROP_CHANCE:
        return
    conf = await db.fetchrow(
        "SELECT id, text FROM confessions "
        "WHERE surfaced_at IS NULL ORDER BY random() LIMIT 1"
    )
    if not conf:
        return
    # Groups only. /confess is a DM command, so a private chat is one
    # person: dropping an anonymous stranger's text into someone's DM (maybe
    # the submitter's own) was never what "surface in a chat" meant, and
    # marking it surfaced meant it never reached a group either.
    chats = await db.fetch(
        "SELECT chat_id FROM chats JOIN chat_config USING (chat_id) "
        "WHERE confessions_enabled AND last_seen >= NOW() - INTERVAL '14 days' "
        "  AND type IN ('group', 'supergroup')"
    )
    if not chats:
        return
    chat_id = random.choice(chats)["chat_id"]
    text = f"📩 An anonymous confession from somewhere:\n\n{conf['text']}"
    try:
        sent = await bot.send_message(
            chat_id, text,
            disable_notification=is_silenced(chat_id),
        )
        track(chat_id, sent.message_id, text)
        await db.execute(
            "UPDATE confessions SET surfaced_at = NOW() WHERE id = $1",
            conf["id"],
        )
        log.info("Confession %s surfaced into chat %s.", conf["id"], chat_id)
    except Exception as exc:  # pragma: no cover
        log.warning("Confession surface failed for %s: %s", chat_id, exc)


async def _maybe_yearly_retro(
    bot: Bot, db: Database, openai: OpenAIClient, settings: Settings,
) -> None:
    now = datetime.now(settings.tzinfo)
    if now.month != 12 or now.day != 31:
        return
    year = now.year
    chats = await db.fetch(
        "SELECT c.chat_id FROM chats c "
        "LEFT JOIN chat_state cs ON cs.chat_id = c.chat_id "
        "WHERE COALESCE(cs.last_retrospective_year, 0) < $1",
        year,
    )
    for c in chats:
        chat_id = c["chat_id"]
        try:
            await _maybe_yearly_retro_for_chat(bot, db, openai, chat_id, year)
        except Exception as exc:
            log.warning(
                "Yearly retro failed for chat %s (will retry): %s",
                chat_id, exc,
            )


async def _maybe_yearly_retro_for_chat(
    bot: Bot, db: Database, openai: OpenAIClient, chat_id: int, year: int,
) -> None:
    # Pull this year's running summaries + recent messages as context.
    rows = await db.fetch(
        "SELECT summary FROM summaries "
        "WHERE chat_id = $1 AND EXTRACT(YEAR FROM created_at)::int = $2 "
        "ORDER BY id ASC LIMIT 40",
        chat_id, year,
    )
    if not rows:
        return
    joined = "\n\n".join(r["summary"] for r in rows)[:14000]
    retro = await openai.short_completion(
        YEAR_RETRO_PROMPT.format(messages=joined),
        max_tokens=600, chat_id=chat_id,
    )
    if not retro:
        return
    text = f"🎆 {year} — A Year in Review 🎆\n\n{retro}"
    try:
        sent = await bot.send_message(
            chat_id, text,
            disable_notification=is_silenced(chat_id),
        )
        track(chat_id, sent.message_id, text)
    except (TelegramForbiddenError, TelegramBadRequest) as exc:
        # Permanent (kicked/blocked/bad chat): stamp anyway so we stop
        # burning a 600-token AI call on this chat every hour.
        log.warning("Retro undeliverable for %s (stamping): %s", chat_id, exc)
    except Exception as exc:  # pragma: no cover
        log.warning("Retro send failed for %s (will retry): %s", chat_id, exc)
        return
    await db.execute(
        "INSERT INTO chat_state (chat_id, last_retrospective_year) "
        "VALUES ($1, $2) "
        "ON CONFLICT (chat_id) DO UPDATE "
        "SET last_retrospective_year = EXCLUDED.last_retrospective_year",
        chat_id, year,
    )


async def _maybe_daily_fortune(
    bot: Bot, db: Database, openai: OpenAIClient, settings: Settings,
) -> None:
    """Once per LOCAL day per opted-in chat, post a short fortune."""
    today = datetime.now(settings.tzinfo).date()
    chats = await db.fetch(
        "SELECT c.chat_id FROM chats c "
        "JOIN chat_config cfg ON cfg.chat_id = c.chat_id "
        "LEFT JOIN chat_state cs ON cs.chat_id = c.chat_id "
        "WHERE cfg.fortune_enabled = TRUE "
        "  AND (cs.last_fortune_date IS NULL OR cs.last_fortune_date < $1)",
        today,
    )
    for c in chats:
        chat_id = c["chat_id"]
        try:
            await _maybe_daily_fortune_for_chat(bot, db, openai, chat_id, today)
        except Exception as exc:
            log.warning(
                "Daily fortune failed for chat %s (will retry): %s",
                chat_id, exc,
            )


async def _maybe_daily_fortune_for_chat(
    bot: Bot, db: Database, openai: OpenAIClient, chat_id: int, today,
) -> None:
    fortune = await openai.cheap_completion(
        FORTUNE_PROMPT, max_tokens=60, chat_id=chat_id,
    )
    if not fortune:
        return
    text = f"🥠 {fortune}"
    try:
        sent = await bot.send_message(
            chat_id, text,
            disable_notification=is_silenced(chat_id),
        )
        track(chat_id, sent.message_id, text)
    except (TelegramForbiddenError, TelegramBadRequest) as exc:
        # Permanent failure: stamp anyway so a chat the bot was kicked
        # from stops costing an AI call every hour, forever.
        log.warning("Fortune undeliverable for %s (stamping): %s", chat_id, exc)
    except Exception as exc:  # pragma: no cover
        log.warning("Fortune send failed for %s (will retry): %s", chat_id, exc)
        return
    await db.execute(
        "INSERT INTO chat_state (chat_id, last_fortune_date) "
        "VALUES ($1, $2) "
        "ON CONFLICT (chat_id) DO UPDATE "
        "SET last_fortune_date = EXCLUDED.last_fortune_date",
        chat_id, today,
    )


async def run_ambient_loops(
    bot: Bot, db: Database, openai: OpenAIClient, settings: Settings,
    stop: asyncio.Event,
) -> None:
    log.info("Ambient loops running.")
    while not stop.is_set():
        try:
            await _maybe_surface_confession(bot, db)
            await _maybe_yearly_retro(bot, db, openai, settings)
            await _maybe_daily_fortune(bot, db, openai, settings)
            wait = _TICK_SECONDS
        except Exception as exc:
            log.exception("Ambient loop iteration failed: %s", exc)
            wait = _TICK_SECONDS
        try:
            await asyncio.wait_for(stop.wait(), timeout=wait)
        except asyncio.TimeoutError:
            pass
    log.info("Ambient loops stopped.")
