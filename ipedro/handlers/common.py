"""Helpers shared across handler modules."""

from __future__ import annotations

import logging
import random
import re
from typing import Iterable

from aiogram.types import Message

from ipedro import ratelimit
from ipedro.auth import AuthContext, is_admin, is_owner
from ipedro.runtime import Runtime

log = logging.getLogger(__name__)

_CAT_TO_PUSSY_RE = re.compile(r"\bcats?\b", re.IGNORECASE)


def _cat_sub(m: re.Match[str]) -> str:
    word = m.group(0)
    repl = "pussies" if word.lower().endswith("s") else "pussy"
    if word.isupper():
        return repl.upper()
    if word[:1].isupper():
        return repl[:1].upper() + repl[1:]
    return repl


def catify(text: str) -> str:
    """Replace standalone 'cat' / 'cats' with 'pussy' / 'pussies', preserving case."""
    return _CAT_TO_PUSSY_RE.sub(_cat_sub, text)


# Static dubious cat facts, used when the AI cheap model is unavailable so the
# cat feature never degrades to a bare emoji. Each mentions 'cat'/'cats' so
# catify() still turns it into the joke. Kept deliberately shaky ("probably").
_DUBIOUS_CAT_FACTS: tuple[str, ...] = (
    "a cat's purr vibrates at the exact frequency that heals broken bones. probably.",
    "cats can't taste sweetness, which is why they judge you for eating cake.",
    "a cat has 32 muscles in each ear, all dedicated to ignoring you.",
    "cats sleep about 16 hours a day because being that mysterious is exhausting.",
    "a group of cats is called a clowder, but they prefer 'the syndicate'.",
    "a cat's nose print is unique, like a fingerprint, but smugger.",
    "a cat can rotate its ears 180 degrees to better pretend it didn't hear you.",
    "cats have a third eyelid, mostly for dramatic slow blinks.",
    "a cat's whiskers are as wide as its body, which is how it knows you overfed it.",
    "cats knock things off tables to test gravity. it still works every time.",
    "a cat can make over 100 sounds; a dog manages about 10. cats are chattier gossips.",
    "the oldest known pet cat was buried with its human 9,500 years ago, still unimpressed.",
    "cats spend a third of their waking hours grooming and the rest plotting.",
    "a cat's brain is about 90% similar to a human's, which explains the contempt.",
    "a cat always lands on its feet unless it senses you're filming, out of spite.",
)


_LIMIT_NOUNS = {
    "image": "images", "ether": "transmissions", "ask": "questions",
    "translate": "translations", "duck": "duck summons", "poll": "polls", "reverse": "reversals",
    "madlibs": "Mad Libs games",
}


async def over_limit(rt: Runtime, msg: Message, kind: str) -> bool:
    """True, after telling them, when this person has used up `kind` (a
    ratelimit.LIMITS key) for the hour. Bot admins are never limited. A
    use that is allowed is counted here, so call it once, up front, at the
    point where the cost starts."""
    user_id = msg.from_user.id if msg.from_user else None
    if user_id is None or user_id in rt.settings.admin_ids:
        return False
    chat_id = msg.chat.id if msg.chat else None
    wait = ratelimit.wait_for(kind, user_id, chat_id)
    if not wait:
        return False
    uses, _ = ratelimit.LIMITS[kind]
    await msg.reply(
        f"That's {uses} {_LIMIT_NOUNS.get(kind, 'of those')} for the hour. "
        f"Try again in about {ratelimit.describe_wait(wait)}.",
        disable_notification=True,
    )
    return True


def fallback_cat_fact(rng: random.Random | None = None) -> str:
    """A random static cat fact for when the AI can't produce one."""
    return (rng or random).choice(_DUBIOUS_CAT_FACTS)


def auth_ctx(message: Message) -> AuthContext:
    return AuthContext(
        user_id=message.from_user.id if message.from_user else None,
        chat_type=message.chat.type if message.chat else "private",
    )


async def require_admin(message: Message, admin_ids: Iterable[int]) -> bool:
    """Enforce admin-only command. Returns True if the caller is allowed.

    Silently logs and does not respond when used in a group, to avoid teaching
    bystanders that admin commands exist on this bot.
    """
    ctx = auth_ctx(message)
    if not is_admin(ctx, admin_ids):
        if ctx.chat_type != "private":
            log.warning(
                "Refused admin command %r from user %s in chat %s (%s)",
                (message.text or "").split()[:1], ctx.user_id, getattr(message.chat, "id", None),
                ctx.chat_type,
            )
            return False
        await message.reply(
            "This command is admin-only.", disable_notification=True,
        )
        return False
    return True


async def require_owner(message: Message, owner_id: int) -> bool:
    """Enforce owner-only command. Stricter than require_admin: never
    falls back to the admin_ids set, only settings.owner_id passes.

    Reserved for requests consequential enough that being a bot admin
    isn't sufficient trust — self-modification, bot-creation. Same
    silent-in-groups behavior as require_admin, for the same reason.
    """
    ctx = auth_ctx(message)
    if not is_owner(ctx, owner_id):
        if ctx.chat_type != "private":
            log.warning(
                "Refused owner-only command %r from user %s in chat %s (%s)",
                (message.text or "").split()[:1], ctx.user_id, getattr(message.chat, "id", None),
                ctx.chat_type,
            )
            return False
        await message.reply(
            "This is owner-only.", disable_notification=True,
        )
        return False
    return True


async def require_memory(rt: Runtime, message: Message) -> bool:
    """Guard for history-reading commands (/tldr, /catchphrases, …).

    When memory is off, the `messages` table never fills, so those commands
    would report "no data" — which reads as broken, not disabled. Say the
    real reason and return False.
    """
    cfg = await get_or_create_chat_config(rt, message)
    if cfg.memory_enabled:
        return True
    await message.reply(
        "Memory is off in this chat, so there's no history to work from. "
        "Turn it on with /chat_config memory on.",
        disable_notification=True,
    )
    return False


async def get_or_create_chat_config(rt: Runtime, message: Message):
    """Ensure a chat is registered and return its config row."""
    assert message.chat is not None
    await rt.chats.upsert_chat(
        message.chat.id,
        message.chat.type,
        message.chat.title,
    )
    if message.from_user:
        await rt.users.upsert_user(
            message.from_user.id,
            message.from_user.username,
            message.from_user.first_name,
            message.from_user.last_name,
            message.from_user.is_bot,
        )
    cfg = await rt.chats.get_config(message.chat.id)
    if cfg is None:
        s = rt.settings
        default_policy = (
            s.default_response_policy_private
            if message.chat.type == "private"
            else s.default_response_policy_group
        )
        cfg = await rt.chats.upsert_default_config(
            message.chat.id,
            response_policy=default_policy,
            ambient_probability=s.default_ambient_probability,
            persona=s.default_persona,
            duckhunt_enabled=s.duckhunt_enabled_by_default,
            share_photo_enabled=s.share_photo_enabled_by_default,
        )
    return cfg


def display_name(user) -> str:
    if not user:
        return "anonymous"
    parts = [user.first_name or "", user.last_name or ""]
    name = " ".join(p for p in parts if p).strip()
    return name or (user.username or f"user{user.id}")
