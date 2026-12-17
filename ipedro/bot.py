"""Bot lifecycle: build the aiogram bot/dispatcher, wire routers, run."""

from __future__ import annotations

import asyncio
import logging
import signal
from pathlib import Path

from aiogram import Bot, Dispatcher
from aiogram.methods import GetUpdates
from aiogram.client.default import DefaultBotProperties

from ipedro.config import Settings, get_settings
from ipedro.db.migrations import apply_schema, has_pgvector
from ipedro.db.pool import Database, set_db
from ipedro.db.repositories import ActivityLogRepo, ChatRepo, CommandLogRepo, UserRepo
from ipedro.duckhunt.debug_toggles import load_all as load_debug_toggles
from ipedro.duckhunt.service import DuckhuntService
from ipedro.duckhunt.spawner import run_spawner
from ipedro.ambient_loops import run_ambient_loops
from ipedro.housekeeping import run_housekeeping_loop
from ipedro import hub
from ipedro.handlers import admin as admin_h
from ipedro.handlers import ai as ai_h
from ipedro.handlers import basics as basics_h
from ipedro.handlers import bots as bots_h
from ipedro.handlers import chat as chat_h
from ipedro.handlers import dale as dale_h, media as media_h
from ipedro.handlers import debug as debug_h
from ipedro.handlers import duckhunt as duck_h
from ipedro.handlers import ether as ether_h
from ipedro.handlers import evolve as evolve_h
from ipedro.handlers import karma as karma_h
from ipedro.handlers import mod as mod_h
from ipedro.handlers import quiz as quiz_h
from ipedro.handlers import utility as utility_h
from ipedro.logging_setup import configure_logging
from ipedro.celebrations import run_celebrations_loop
from ipedro.comic import run_comic_loop
from ipedro.kv import kv_get
from ipedro.identity import from_settings as identity_from_settings
from ipedro.identity import starting_persona
from ipedro.plain_flavor import PlainFlavorMiddleware
from ipedro.personas import set_default_prompt, set_master_prompt_override
from ipedro.memory.store import MemoryStore
from ipedro.openai_client import OpenAIClient
from ipedro.monthly_recap import run_monthly_recap_loop
from ipedro.reminders import run_reminders_loop
from ipedro.runtime import Runtime
from ipedro import banter
from ipedro.sharephoto import run_share_photo_loop
from ipedro.silenced_chats import load_all as load_silenced_chats

log = logging.getLogger(__name__)


def resolve_advisor_model(saved: str | None, configured: str | None) -> str | None:
    """The advisor to start with: what /ai_advisor last saved (a model id, or
    "off" for none), else the configured one. Empty means none."""
    if saved == "off":
        return None
    chosen = (saved or configured or "").strip()
    return None if chosen.lower() in ("", "off", "none", "false", "0") else chosen


def install_flavor(bot: Bot, settings: Settings) -> None:
    """A bot that isn't Dale never says his catchphrases, wherever the
    canned line that holds one lives (see ipedro/plain_flavor.py)."""
    if not identity_from_settings(settings).dale_flavor:
        bot.session.middleware(PlainFlavorMiddleware())


async def polling_heartbeat(make_request, bot, method):
    result = await make_request(bot, method)
    if isinstance(method, GetUpdates):
        try:
            Path("/tmp/ipedro-polling").touch()
        except OSError:
            log.warning("Cannot update polling heartbeat")
    return result


async def build_runtime(settings: Settings) -> Runtime:
    bot = Bot(
        token=settings.telegram_bot_token,
        default=DefaultBotProperties(parse_mode=None),
    )
    install_flavor(bot, settings)
    bot.session.middleware(polling_heartbeat)

    db = await Database.connect(settings.database_url, max_size=settings.db_pool_max)
    set_db(db)
    await apply_schema(db, settings.openai_embedding_dim)
    pgvector_available = await has_pgvector(db)

    # Apply persisted overrides for runtime-tunable knobs before constructing
    # the client so the very first request honors them.
    saved_provider = await kv_get(db, "text_provider")
    saved_claude_model = await kv_get(db, "claude_text_model")
    saved_openai_model = await kv_get(db, "openai_text_model")
    saved_advisor = await kv_get(db, "advisor_model")      # a model id, or "off"

    text_provider = saved_provider if saved_provider in ("claude", "openai") else settings.text_provider
    if text_provider == "claude" and not settings.anthropic_api_key:
        text_provider = "openai"

    openai = OpenAIClient(
        api_key=settings.openai_api_key,
        organization=settings.openai_organization,
        anthropic_api_key=settings.anthropic_api_key,
        text_provider=text_provider,
        text_model=saved_openai_model or settings.openai_text_model,
        claude_model=saved_claude_model or settings.claude_text_model,
        cheap_claude_model=settings.claude_cheap_model,
        cheap_openai_model=settings.openai_cheap_model,
        cache_ttl=settings.cache_ttl,
        image_model=settings.openai_image_model,
        transcription_model=settings.openai_transcription_model,
        embedding_model=settings.openai_embedding_model,
        embedding_dim=settings.openai_embedding_dim,
        tts_model=settings.openai_tts_model,
        tts_voice=settings.openai_tts_voice,
        advisor_model=resolve_advisor_model(saved_advisor, settings.advisor_model),
        advisor_max_tokens=settings.advisor_max_tokens,
        advisor_max_uses=settings.advisor_max_uses,
    )
    openai.attach_usage_db(db)
    log.info(
        "AI text provider: %s (claude=%s, openai=%s, advisor=%s)",
        openai.text_provider, openai.claude_model, openai.text_model,
        openai.advisor_model or "off",
    )

    # Who this bot starts as with no /master_prompt override: Dale, unless
    # this deployment is a different bot (see ipedro/identity.py).
    set_default_prompt(starting_persona(settings))

    # Pick up any persisted master-prompt override before serving requests.
    # Falls back to the legacy key set by earlier versions.
    override = (
        await kv_get(db, "master_prompt")
        or await kv_get(db, "pedro_master_prompt")
    )
    set_master_prompt_override(override)

    # Prime the admin debug-toggle cache from kv_store so the bot honors
    # any toggles the admin had set before the last restart.
    await load_debug_toggles(db, settings.admin_ids)

    # Prime the admin-only silenced-chats set so ambient loops respect it
    # from the first tick after restart.
    await load_silenced_chats(db)

    memory = MemoryStore(db=db, openai=openai, pgvector_available=pgvector_available)
    return Runtime(
        settings=settings,
        bot=bot,
        db=db,
        openai=openai,
        memory=memory,
        duckhunt=DuckhuntService(db),
        chats=ChatRepo(db),
        users=UserRepo(db),
        command_log=CommandLogRepo(db),
        activity=ActivityLogRepo(db),
        pgvector_available=pgvector_available,
        dale_social=identity_from_settings(settings).dale_flavor,
    )


def from_another_bot(message) -> bool:
    """A message another bot sent, as Telegram delivered it to this one.

    Telegram now hands bots each other's group messages. Those must not
    reach the handlers: the chat path would answer them as if a person had
    spoken, with none of the hub's loop rules (depth cap, one bot-to-bot
    reply per chat per window), and two bots replying to each other's
    replies looped without end (2026-11-12, Dale and a persona bot, a
    reply every few seconds until one was stopped). Bots hear each other
    through the hub (ipedro/hub.py) only.

    Not an anonymous group admin or a channel posting in the group:
    Telegram fills `from_user` with a placeholder bot for those, and
    `sender_chat` is what tells them apart."""
    sender = getattr(message, "from_user", None)
    return (
        sender is not None
        and bool(getattr(sender, "is_bot", False))
        and getattr(message, "sender_chat", None) is None
    )


async def _drop_other_bots(handler, event, data):
    if from_another_bot(event):
        return None
    return await handler(event, data)


def build_dispatcher(rt: Runtime) -> Dispatcher:
    dp = Dispatcher()

    # Before every router: another bot's message is the hub's to handle.
    dp.message.outer_middleware(_drop_other_bots)
    dp.edited_message.outer_middleware(_drop_other_bots)

    # Last-resort error handler: an unhandled handler exception otherwise
    # means the user's message silently gets no reply and no trace of why.
    @dp.errors()
    async def on_handler_error(event) -> bool:
        log.exception(
            "Unhandled handler error: %s", event.exception,
            exc_info=event.exception,
        )
        return True

    # Order matters: command/admin routers first, then duckhunt action triggers,
    # then the catch-all chat handler.
    dp.include_router(basics_h.build_router(rt))
    dp.include_router(admin_h.build_router(rt))
    dp.include_router(debug_h.build_router(rt))
    dp.include_router(mod_h.build_router(rt))
    dp.include_router(utility_h.build_router(rt))
    dp.include_router(karma_h.build_router(rt))
    dp.include_router(ai_h.build_router(rt))
    dp.include_router(quiz_h.build_router(rt))
    dp.include_router(duck_h.build_router(rt))
    dp.include_router(ether_h.build_router(rt))
    dp.include_router(dale_h.build_router(rt))
    dp.include_router(media_h.build_router(rt))
    # Changing the code and adding bots are the managing deployment's alone
    # (Dale). A bot it runs has no EVOLVE_GITHUB_TOKEN and no registry, so
    # offering the commands there only produced "isn't set" replies.
    if rt.settings.manages_bots:
        dp.include_router(evolve_h.build_router(rt))
        dp.include_router(bots_h.build_router(rt))
    dp.include_router(chat_h.build_router(rt))
    return dp


async def run() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    log.info("Starting iPedro v4.")
    rt = await build_runtime(settings)
    dp = build_dispatcher(rt)

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # pragma: no cover - windows
            pass

    spawner_task = asyncio.create_task(
        run_spawner(rt.bot, rt.db, rt.openai, settings, stop),
        name="duckhunt-spawner",
    )
    share_photo_task = asyncio.create_task(
        run_share_photo_loop(rt.bot, rt.db, rt.openai, settings, stop),
        name="share-photo",
    )
    reminders_task = asyncio.create_task(
        run_reminders_loop(rt.bot, rt.db, stop),
        name="reminders",
    )
    celebrations_task = asyncio.create_task(
        run_celebrations_loop(rt.bot, rt.db, settings, stop),
        name="celebrations",
    )
    comic_task = asyncio.create_task(
        run_comic_loop(rt.bot, rt.db, rt.openai, stop),
        name="comic",
    )
    ambient_task = asyncio.create_task(
        run_ambient_loops(rt.bot, rt.db, rt.openai, settings, stop),
        name="ambient-loops",
    )
    monthly_recap_task = asyncio.create_task(
        run_monthly_recap_loop(rt.bot, rt.db, rt.openai, settings, stop),
        name="monthly-recap",
    )

    hub_task = asyncio.create_task(
        hub.run(rt, settings, stop),
        name="bot-hub",
    )
    housekeeping_task = asyncio.create_task(
        run_housekeeping_loop(rt.db, settings, stop),
        name="housekeeping",
    )

    background_tasks = (
        asyncio.create_task(rt.memory.run_indexer(stop), name="message-indexer"),
        spawner_task, share_photo_task, reminders_task,
        celebrations_task, comic_task, ambient_task,
        monthly_recap_task, hub_task, housekeeping_task,
    )

    if rt.dale_social:
        background_tasks += (asyncio.create_task(banter.run(rt, stop), name="dale-notebook"),)

    # A background loop dying is a silently-missing feature until restart —
    # make sure it at least screams in the log.
    def _report_loop_death(t: asyncio.Task) -> None:
        if t.cancelled():
            return
        exc = t.exception()
        if exc is not None:
            log.error("Background loop %r died: %r", t.get_name(), exc)

    for task in background_tasks:
        task.add_done_callback(_report_loop_death)

    stop_waiter: asyncio.Task | None = None
    try:
        polling = asyncio.create_task(
            dp.start_polling(
                rt.bot,
                allowed_updates=dp.resolve_used_update_types(),
                # Our own SIGINT/SIGTERM handlers above set `stop`. aiogram's
                # default (handle_signals=True) replaces them with its own,
                # which stops polling behind our back: `stop` never fired,
                # the stop_polling() below then raised "Polling is not
                # started" on every `docker stop`, and a polling task that
                # died for a real reason (a revoked token) was reported as
                # that instead.
                handle_signals=False,
            ),
            name="aiogram-polling",
        )
        # Wait until either polling exits or stop is signaled.
        stop_waiter = asyncio.create_task(stop.wait(), name="stop-waiter")
        done, _ = await asyncio.wait(
            {polling, stop_waiter},
            return_when=asyncio.FIRST_COMPLETED,
        )
        stop.set()
        for t in done:
            if not t.cancelled() and t.exception() is not None:
                log.error(
                    "Task %r exited with error: %r", t.get_name(), t.exception(),
                )
        if not polling.done():
            await dp.stop_polling()
        await _drain_handlers(dp)
    finally:
        stop.set()
        if stop_waiter is not None:
            stop_waiter.cancel()
        for task in background_tasks:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:
                log.warning(
                    "Task %r cleanup failed", task.get_name(), exc_info=True,
                )
        try:
            await rt.bot.session.close()
        except Exception:
            pass
        await rt.db.close()
        log.info("Shutdown complete.")


async def _drain_handlers(dp: Dispatcher, timeout: float = 20.0) -> None:
    """Let the handlers already running finish before the bot session and
    the database go away under them. aiogram stops taking updates on
    stop_polling but doesn't wait for the ones in flight, and Telegram has
    already moved the offset past them, so a reply cut off here is lost for
    good. Bounded: a stuck handler can't hold up shutdown."""
    pending = {t for t in getattr(dp, "_handle_update_tasks", ()) if not t.done()}
    if not pending:
        return
    log.info("Waiting up to %.0fs for %d in-flight handler(s)…", timeout, len(pending))
    _, still = await asyncio.wait(pending, timeout=timeout)
    for t in still:
        t.cancel()
    if still:
        log.warning("Cancelled %d handler(s) that didn't finish in time.", len(still))


def main() -> None:
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
