"""AI command handlers: /a /askai /aigen /aitranslate /beneficiality /catfact."""

from __future__ import annotations

import io
import logging
import math

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import BufferedInputFile, Message

from ipedro.handlers.common import (
    catify, fallback_cat_fact, get_or_create_chat_config, over_limit,
)
from ipedro.memory.tokens import count_tokens
from ipedro.prompts import (
    BENEFICIALITY_PROMPT, CAT_FACT_PROMPT,
)
from ipedro.runtime import Runtime

log = logging.getLogger(__name__)

# Same cap as /master_prompt setfile (admin.py) — plenty for a persona
# prompt, small enough to never worry about memory while decoding it.
_PERSONA_FILE_MAX_BYTES = 64 * 1024


def _strip_command(text: str | None) -> str:
    if not text:
        return ""
    parts = text.split(None, 1)
    return parts[1].strip() if len(parts) == 2 else ""


async def _set_persona_from_file(rt: Runtime, msg: Message, name: str) -> None:
    """Set THIS chat's persona_custom from an attached/replied-to .txt file.

    Mirrors /master_prompt setfile (admin.py) — same size cap and UTF-8
    validation — but scoped to msg.chat.id instead of the global override,
    for persona prompts too long to fit in one Telegram message (4096
    chars) as inline /chat_config text."""
    doc = msg.document or (
        msg.reply_to_message.document if msg.reply_to_message else None
    )
    if doc is None:
        await msg.reply(
            "Send the new persona as a .txt file and either caption it "
            f"/chat_config persona {name} setfile or reply to the file "
            f"with /chat_config persona {name} setfile.",
            disable_notification=True,
        )
        return
    if doc.file_size and doc.file_size > _PERSONA_FILE_MAX_BYTES:
        await msg.reply(
            f"That file is {doc.file_size} bytes; cap is "
            f"{_PERSONA_FILE_MAX_BYTES}. Shorten the prompt.",
            disable_notification=True,
        )
        return
    try:
        file = await msg.bot.get_file(doc.file_id)
        buf = io.BytesIO()
        await msg.bot.download_file(file.file_path, destination=buf)
    except Exception as exc:
        log.warning("chat_config persona setfile download failed: %s", exc)
        await msg.reply(f"Couldn't download that file: {exc}",
                        disable_notification=True)
        return
    data = buf.getvalue()
    if len(data) > _PERSONA_FILE_MAX_BYTES:
        await msg.reply(
            f"File is {len(data)} bytes; cap is {_PERSONA_FILE_MAX_BYTES}.",
            disable_notification=True,
        )
        return
    try:
        new_text = data.decode("utf-8")
    except UnicodeDecodeError:
        await msg.reply(
            "File isn't valid UTF-8. Save it as plain UTF-8 text and "
            "try again.",
            disable_notification=True,
        )
        return
    new_text = new_text.strip()
    if not new_text:
        await msg.reply(
            "File is empty — refusing to clobber the persona.",
            disable_notification=True,
        )
        return
    await rt.chats.update_config(
        msg.chat.id, persona=name, persona_custom=new_text,
    )
    tokens = count_tokens(new_text)
    budget = rt.settings.context_max_tokens
    suffix = ""
    if tokens >= budget:
        suffix = (
            f"\n\n⚠️ {tokens} tokens exceeds context_max_tokens ({budget}); "
            "the persona will be dropped at runtime. Shorten the prompt."
        )
    elif tokens > budget * 0.75:
        suffix = (
            f"\n\n⚠️ {tokens} tokens uses >75% of the {budget}-token "
            "context budget; little room left for memory/history."
        )
    await msg.reply(
        f"Persona '{name}' updated for this chat ({len(new_text)} chars, "
        f"~{tokens} tokens).{suffix}",
        disable_notification=True,
    )


# /chat_config on|off fields: the names people type -> the column they set.
_SWITCHES = {
    "duckhunt": "duckhunt_enabled",
    "sharephoto": "share_photo_enabled", "share_photo": "share_photo_enabled",
    "comic": "comic_enabled",
    "fortune": "fortune_enabled",
    "voice": "voice_transcribe",
    "memory": "memory_enabled",
    "banter": "banter_enabled", "confessions": "confessions_enabled",
    "ether": "ether_enabled",
    "ducknames": "duck_names_public", "duck_names": "duck_names_public",
    "duck_names_public": "duck_names_public",
    "monthlyrecap": "monthly_recap_enabled", "monthly_recap": "monthly_recap_enabled",
    "monthly_recap_enabled": "monthly_recap_enabled",
    "onthisday": "on_this_day_enabled", "on_this_day": "on_this_day_enabled",
    "on_this_day_enabled": "on_this_day_enabled",
    "automod": "automod_enabled", "automod_enabled": "automod_enabled",
    "vision": "vision_enabled", "vision_enabled": "vision_enabled",
}
_ON = frozenset({"on", "true", "1", "yes", "enable", "enabled"})
_OFF = frozenset({"off", "false", "0", "no", "disable", "disabled"})


def parse_switch(raw: str) -> bool | None:
    """on/off as a person types it. None for anything else: a typo used to
    count as "off", so "/chat_config memory onn" quietly turned memory off."""
    word = raw.strip().lower()
    if word in _ON:
        return True
    if word in _OFF:
        return False
    return None


def build_router(rt: Runtime) -> Router:
    r = Router(name="ai")

    # /a and /askai - quick stateless AI answer (no memory write)
    @r.message(Command("a", "askai", "ask"))
    async def quick_ask(msg: Message) -> None:
        question = _strip_command(msg.text)
        if not question:
            await msg.reply(
                "Usage: /a <question>", disable_notification=True,
            )
            return
        if await over_limit(rt, msg, "ask"):
            return
        await msg.bot.send_chat_action(msg.chat.id, "typing")
        answer = await rt.openai.short_completion(
            question, max_tokens=400, chat_id=msg.chat.id,
        )
        await msg.reply(answer or "(no response)", disable_notification=True)

    @r.message(Command("aigen", "generate"))
    async def aigen(msg: Message) -> None:
        prompt = _strip_command(msg.text)
        if not prompt:
            await msg.reply("Usage: /aigen <prompt>", disable_notification=True)
            return
        if await over_limit(rt, msg, "image"):
            return
        await msg.bot.send_chat_action(msg.chat.id, "upload_photo")
        data = await rt.openai.generate_image(prompt, chat_id=msg.chat.id)
        if not data:
            await msg.reply("Image generation failed.", disable_notification=True)
            return
        await msg.reply_photo(
            BufferedInputFile(data, filename="aigen.png"),
            caption=prompt[:1000],
            disable_notification=True,
        )

    @r.message(Command("aitranslate"))
    async def aitranslate(msg: Message) -> None:
        if not msg.reply_to_message or not msg.reply_to_message.voice:
            await msg.reply(
                "Reply to a voice note with /aitranslate.",
                disable_notification=True,
            )
            return
        if await over_limit(rt, msg, "translate"):
            return
        voice = msg.reply_to_message.voice
        file = await msg.bot.get_file(voice.file_id)
        buf = io.BytesIO()
        await msg.bot.download_file(file.file_path, destination=buf)
        text = await rt.openai.translate_audio(
            buf, filename="voice.ogg", chat_id=msg.chat.id,
        )
        await msg.reply(text or "Translation failed.", disable_notification=True)

    @r.message(Command("catfact"))
    async def catfact(msg: Message) -> None:
        await msg.bot.send_chat_action(msg.chat.id, "typing")
        fact = await rt.openai.cheap_completion(
            CAT_FACT_PROMPT, max_tokens=120, chat_id=msg.chat.id,
        )
        await msg.reply(catify(fact or fallback_cat_fact()), disable_notification=True)

    @r.message(Command("beneficiality"))
    async def beneficiality(msg: Message) -> None:
        await get_or_create_chat_config(rt, msg)
        recent = await rt.memory.recent_messages(msg.chat.id, 10)
        if not recent:
            await msg.reply("Not enough context yet.", disable_notification=True)
            return
        conv = "\n".join(f"{m.role}: {m.content}" for m in recent)
        score = await rt.openai.cheap_completion(
            BENEFICIALITY_PROMPT.format(conversation=conv), max_tokens=10,
            chat_id=msg.chat.id,
        )
        await msg.reply(
            f"Beneficiality score: {score or '?'}",
            disable_notification=True,
        )

    @r.message(Command("chat_config"))
    async def chat_config_cmd(msg: Message) -> None:
        """Show or update this chat's config (group admins / DM only)."""
        cfg = await get_or_create_chat_config(rt, msg)
        # Command may arrive as msg.text or as msg.caption (when a persona
        # .txt file is uploaded with the command as its caption).
        args = (msg.text or msg.caption or "").split()
        if len(args) < 2:
            await msg.reply(
                f"Response policy: {cfg.response_policy}\n"
                f"Ambient probability: {cfg.ambient_probability}\n"
                f"Persona: {cfg.persona}\n"
                f"Duckhunt enabled: {cfg.duckhunt_enabled}\n"
                f"Share-photo enabled: {cfg.share_photo_enabled}\n"
                f"Comic enabled: {cfg.comic_enabled}\n"
                f"Fortune enabled: {cfg.fortune_enabled}\n"
                f"Voice transcribe: {cfg.voice_transcribe}\n"
                f"Memory enabled: {cfg.memory_enabled}\n"
                f"Banter: {getattr(cfg, 'banter_enabled', False)}\n"
                f"Receive confessions: {getattr(cfg, 'confessions_enabled', False)}\n"
                f"Ether enabled: {cfg.ether_enabled}\n"
                f"Duck names public: {cfg.duck_names_public}\n"
                f"Monthly recap: {cfg.monthly_recap_enabled}\n"
                f"Automod: {cfg.automod_enabled}\n"
                f"Vision: {cfg.vision_enabled}\n"
                f"On this day: {cfg.on_this_day_enabled}\n\n"
                "Set a field: /chat_config <field> <value>\n"
                "  policy     commands|mention|reply|ambient|always\n"
                "  ambient    <0.0-1.0>\n"
                "  persona    dude|pedro|neutral, or <name> <prompt text> for "
                "custom (or <name> setfile, replying to/captioning a .txt, "
                "for prompts over 4096 chars)\n"
                "  duckhunt   on|off\n"
                "  sharephoto on|off\n"
                "  comic      on|off\n"
                "  fortune    on|off\n"
                "  voice      on|off\n"
                "  memory     on|off\n"
                "  banter     on|off — Dale's notebook, jumping in and follow-ups (off by default)\n"
                "  confessions on|off — receive anonymous posts from other chats\n"
                "  ether      on|off\n"
                "  ducknames  on|off — share this chat's named ducks in /ducknames\n"
                "  automod    on|off — copypasta/meme canned responses\n"
                "  vision     on|off — look at photos, stickers, GIFs and videos\n"
                "  onthisday  on|off — the daily look back\n"
                "  monthlyrecap on|off — the monthly recap",
                disable_notification=True,
            )
            return
        # Only the admin user (or the chat creator in a group) gets to edit.
        if not msg.from_user or msg.from_user.id not in rt.settings.admin_ids:
            # Allow chat owners to edit too (best-effort).
            try:
                member = await rt.bot.get_chat_member(msg.chat.id, msg.from_user.id)
                if member.status not in ("creator", "administrator"):
                    await msg.reply("Only chat admins can edit config.", disable_notification=True)
                    return
            except Exception:
                await msg.reply("Only chat admins can edit config.", disable_notification=True)
                return

        if len(args) < 3:
            await msg.reply("Usage: /chat_config <field> <value>", disable_notification=True)
            return
        field, raw = args[1].lower(), args[2]
        updates: dict = {}
        if field in ("policy", "response_policy"):
            if raw not in ("commands", "mention", "reply", "ambient", "always"):
                await msg.reply("Invalid policy.", disable_notification=True)
                return
            updates["response_policy"] = raw
        elif field == "ambient":
            try:
                prob = float(raw)
            except ValueError:
                prob = float("nan")
            if not math.isfinite(prob):         # "nan" parses, and clamped to 1.0
                await msg.reply(
                    "Invalid ambient probability. A number from 0.0 to 1.0.",
                    disable_notification=True,
                )
                return
            updates["ambient_probability"] = max(0.0, min(1.0, prob))
        elif field == "persona":
            # Custom personas via the remaining argument tail, or a .txt
            # file (setfile) for prompts too long for one Telegram message.
            tail = (msg.text or msg.caption or "").split(None, 3)
            if raw in ("dude", "pedro", "neutral"):
                updates["persona"] = raw
                updates["persona_custom"] = None
            elif len(tail) == 4 and tail[3].strip().lower() == "setfile":
                await _set_persona_from_file(rt, msg, name=raw)
                return
            elif len(tail) == 4:
                updates["persona"] = raw
                updates["persona_custom"] = tail[3]
            else:
                # Unknown key with no custom text would silently resolve
                # to the default prompt — refuse instead of lying "Updated."
                await msg.reply(
                    f"Unknown persona '{raw}'. Use dude, pedro, or neutral — "
                    "or supply the custom prompt text after the name:\n"
                    "/chat_config persona <name> <prompt text>",
                    disable_notification=True,
                )
                return
        elif field in _SWITCHES:
            value = parse_switch(raw)
            if value is None:
                await msg.reply(
                    f"{field} takes on or off, not {raw[:30]!r}. Nothing changed.",
                    disable_notification=True,
                )
                return
            updates[_SWITCHES[field]] = value
        else:
            await msg.reply("Unknown field.", disable_notification=True)
            return

        await rt.chats.update_config(msg.chat.id, **updates)
        await msg.reply("Updated.", disable_notification=True)

    return r
