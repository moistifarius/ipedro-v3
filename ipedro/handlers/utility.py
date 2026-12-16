"""General-purpose user commands.

/remind, /poll, /whatdid, /quote(s), /unquote, /tldr,
/birthday, /anniversary, /dates, /catchphrases, /lexicon, /heatmap.
"""

from __future__ import annotations

import asyncio
import html
import logging
import re
from collections import Counter
from datetime import datetime, timedelta, timezone

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import (
    BufferedInputFile, CallbackQuery, InlineKeyboardButton,
    InlineKeyboardMarkup, Message,
)

from ipedro import madlibs, poll_maker, reverser
from ipedro.bot_messages import track
from ipedro.auth import is_admin_user
from ipedro.handlers.common import (
    display_name, get_or_create_chat_config, over_limit, require_memory,
)
from ipedro.on_this_day import build_on_this_day, render_on_this_day
from ipedro.meme_finder import find_relevant_meme
from ipedro.reddit import build_caption, download_media, fetch_meme
from ipedro.prompts import (
    COMPLIMENT_PROMPT, ECHO_PROMPT, HAIKU_PROMPT, MISHEARD_LYRIC_PROMPT,
    ROAST_PROMPT, THIS_OR_THAT_PROMPT, TLDR_PROMPT,
)
from ipedro.reminders import add_reminder, parse_duration
from ipedro.runtime import Runtime

log = logging.getLogger(__name__)

_WHATDID_PROMPT = (
    "Generate a confident, slightly exaggerated 2-3 sentence summary of "
    "what {name} has been up to in this chat lately, based ONLY on the "
    "messages below. Be playful, slightly suspicious, and present small "
    "things as if they were big deals. Do NOT quote the messages directly; "
    "synthesize. If there is nothing in the messages, invent a single "
    "absurd theory about what they've been up to elsewhere.\n\n"
    "Messages from {name}:\n{messages}"
)

# English-ish stopwords for /lexicon and /catchphrases.
_STOPWORDS = frozenset((
    "the a an and or but if then so of to in on at for with by from as is are "
    "was were be been being have has had do does did will would could should "
    "i you he she it we they me him her them my your his its our their this "
    "that these those there here what when where why how who which not no yes "
    "just like get got go going make made one two too also very really only "
    "can may might must about into out up down over under more most some any "
    "im ive id youre dont didnt wont cant couldnt shouldnt thats whats hes "
    "shes were arent isnt wasnt werent havent hasnt hadnt ill youll well "
    "theyll theres heres lol lmao haha ok okay yeah yep nope nah"
).split())

_WORD_RE = re.compile(r"[A-Za-z']+")
_DATE_FORMATS = (
    "%Y-%m-%d", "%m-%d-%Y", "%m/%d/%Y", "%m-%d", "%m/%d", "%d %b", "%b %d",
    "%B %d", "%d %B",
)


def _parse_user_date(raw: str) -> tuple[int, int, int | None] | None:
    raw = raw.strip()
    for fmt in _DATE_FORMATS:
        try:
            if "%Y" in fmt:
                dt = datetime.strptime(raw, fmt)
                return dt.month, dt.day, dt.year
            # No year given: parse inside a leap year. strptime defaults the
            # year to 1900, which isn't one, so Feb 29 (a real birthday)
            # could never be set.
            dt = datetime.strptime(f"2000 {raw}", f"%Y {fmt}")
            return dt.month, dt.day, None
        except ValueError:
            continue
    return None


async def _can_edit_config(
    rt: Runtime, user_id: int | None, host_chat, target_chat_id: int,
) -> bool:
    """Authorization for editing chat_config via /config or the cfg: wizard.

    Allowed: bot admins (anywhere, any target — they drive /config_for from
    their DM), OR a chat admin/creator editing THEIR OWN chat. Non-bot-admins
    may only touch the chat the wizard lives in (target must equal the host
    chat), so a hand-crafted 'cfg:<other_chat>:…' callback can't mutate a
    different chat's settings."""
    if user_id is None:
        return False
    if user_id in rt.settings.admin_ids:
        return True
    if host_chat is None or target_chat_id != host_chat.id:
        return False
    if getattr(host_chat, "type", None) == "private":
        return False
    try:
        member = await rt.bot.get_chat_member(host_chat.id, user_id)
    except Exception:
        return False
    return getattr(member, "status", None) in ("creator", "administrator")


async def _may_correct_notes(rt: Runtime, msg: Message) -> bool:
    """Who may rewrite the bot's notes with /fixname: a bot admin, a chat
    admin of THIS chat, or the person in a private chat with the bot (it's
    their own conversation). A plain group member may not: the rewrite
    reaches every summary and fact, which sit in the bot's system prompt for
    everyone, and there is no undo."""
    user_id = msg.from_user.id if msg.from_user else None
    if user_id is None:
        return False
    if msg.chat.type == "private":
        return True
    return await _can_edit_config(rt, user_id, msg.chat, msg.chat.id)


_NAME_MAX_CHARS = 40
_NAME_MAX_WORDS = 4
_REMINDER_MAX_CHARS = 1000


def _looks_like_a_name(text: str) -> bool:
    """A name, not a sentence: this text is pasted verbatim into the bot's
    summaries and facts, which are part of its system prompt. Letters,
    digits, spaces and the few marks names carry; short; one line."""
    return (
        0 < len(text) <= _NAME_MAX_CHARS
        and len(text.split()) <= _NAME_MAX_WORDS
        and all(ch.isalnum() or ch in " '’.-" for ch in text)
    )


async def _answer_reddit_media(
    msg: Message, data: bytes, kind: str, caption: str | None,
):
    """Send downloaded Reddit media as the right Telegram type. Shared by
    the meme post and its (possibly gif) top comment."""
    if kind == "photo":
        return await msg.answer_photo(
            BufferedInputFile(data, filename="meme.jpg"),
            caption=caption, disable_notification=True,
        )
    if kind == "animation":
        return await msg.answer_animation(
            BufferedInputFile(data, filename="meme.gif"),
            caption=caption, disable_notification=True,
        )
    return await msg.answer_video(
        BufferedInputFile(data, filename="meme.mp4"),
        caption=caption, disable_notification=True,
    )



async def _with_chat_action(bot, chat_id: int, action: str, coro):
    """Await ``coro`` while re-sending a chat action every ~4s.

    Telegram's typing/upload indicator expires after ~5s; a judged meme
    hunt can take 30-60s and used to look like the bot went dead."""
    async def _pinger():
        while True:
            try:
                await bot.send_chat_action(chat_id, action)
            except Exception:
                pass
            await asyncio.sleep(4)

    task = asyncio.create_task(_pinger())
    try:
        return await coro
    finally:
        task.cancel()


async def post_meme_to_chat(rt: Runtime, msg: Message, meme) -> str | None:
    """Download a fetched Meme's media and post it (caption = verbatim top
    comment via build_caption), plus the gif follow-up when the top comment
    is itself media. Returns the posted caption on success (so callers can
    record the bot's turn into memory), None on failure. Shared by
    /redditmeme and the natural-language 'meme about X' trigger."""
    ua = rt.settings.reddit_user_agent
    data = await download_media(meme.media, user_agent=ua)
    if not data:
        return None
    caption = build_caption(meme)
    replied_to_user_id = msg.from_user.id if msg.from_user else None
    try:
        sent = await _answer_reddit_media(msg, data, meme.media.kind, caption)
        track(
            msg.chat.id, sent.message_id, caption,
            replied_to_user_id=replied_to_user_id,
        )
    except Exception as exc:
        log.warning("reddit meme send failed in %s: %s", msg.chat.id, exc)
        return None
    # When the top comment is itself a gif/image, post it as a follow-up
    # so the reply reads as the actual gif — not raw '![gif](...)' text.
    if meme.comment_media is not None:
        cdata = await download_media(meme.comment_media, user_agent=ua)
        if cdata:
            try:
                gsent = await _answer_reddit_media(
                    msg, cdata, meme.comment_media.kind, None,
                )
                track(
                    msg.chat.id, gsent.message_id, "[reddit comment gif]",
                    replied_to_user_id=replied_to_user_id,
                )
            except Exception as exc:
                log.info(
                    "reddit comment-media send failed in %s: %s",
                    msg.chat.id, exc,
                )
    return caption


async def _resolve_target_user(
    rt: Runtime, msg: Message,
) -> tuple[int | None, str]:
    """Reply-to wins; else @username; else None. Returns (user_id, display)."""
    if msg.reply_to_message and msg.reply_to_message.from_user:
        u = msg.reply_to_message.from_user
        return u.id, display_name(u)
    parts = (msg.text or "").split(None, 2)
    if len(parts) >= 2:
        arg = parts[1].strip().lstrip("@")
        row = await rt.db.fetchrow(
            "SELECT user_id, first_name, last_name, username "
            "  FROM users WHERE LOWER(username) = LOWER($1) LIMIT 1",
            arg,
        )
        if row:
            name = (
                f"{row['first_name'] or ''} {row['last_name'] or ''}"
            ).strip() or row["username"] or arg
            return row["user_id"], name
        # An @arg was given but nobody matched: hand the arg back so the
        # caller can say "unknown user" instead of implying bad syntax.
        return None, arg
    return None, ""


def build_router(rt: Runtime) -> Router:
    r = Router(name="utility")

    @r.message(Command("remind"))
    async def remind(msg: Message) -> None:
        """/remind <duration> <text> — e.g. /remind 1h30m feed the cats."""
        await get_or_create_chat_config(rt, msg)
        raw = msg.text or ""
        parts = raw.split(None, 2)
        if len(parts) < 3:
            await msg.reply(
                "Usage: /remind <duration> <text>\n"
                "Duration: 30s, 5m, 1h, 2h30m, 1d, 1w (any combo).",
                disable_notification=True,
            )
            return
        seconds = parse_duration(parts[1])
        if seconds is None:
            await msg.reply(
                "Couldn't parse the duration. Try things like '5m', '1h30m', '2d'.",
                disable_notification=True,
            )
            return
        body = parts[2].strip()
        if not body:
            await msg.reply("Empty reminder text.", disable_notification=True)
            return
        if len(body) > _REMINDER_MAX_CHARS:
            # It's sent back as one message with a prefix, and Telegram
            # drops anything over 4096 characters: a reminder this long
            # would be accepted now and silently lost when it fires.
            await msg.reply(
                f"That's too long for a reminder ({_REMINDER_MAX_CHARS} "
                "characters at most).",
                disable_notification=True,
            )
            return
        rid = await add_reminder(
            rt.db, msg.chat.id,
            msg.from_user.id if msg.from_user else None,
            body, seconds,
        )
        await msg.reply(
            f"⏰ Set. I'll remind you in {parts[1]} (#{rid}).",
            disable_notification=True,
        )

    @r.message(Command("whatdid"))
    async def whatdid(msg: Message) -> None:
        """Confidently summarize what a user has been up to."""
        if not await require_memory(rt, msg):
            return
        await get_or_create_chat_config(rt, msg)
        target_user_id, target_name = await _resolve_target_user(rt, msg)
        if target_user_id is None:
            if target_name:
                await msg.reply(
                    f"I don't know @{target_name} yet — they need to have "
                    "spoken here first.",
                    disable_notification=True,
                )
            else:
                await msg.reply(
                    "Usage: /whatdid @username  (or reply to someone with /whatdid).",
                    disable_notification=True,
                )
            return

        rows = await rt.db.fetch(
            "SELECT content FROM messages "
            " WHERE chat_id = $1 AND user_id = $2 "
            " ORDER BY id DESC LIMIT 30",
            msg.chat.id, target_user_id,
        )
        joined = "\n".join(f"- {r['content']}" for r in reversed(rows)) or "(none)"

        await rt.bot.send_chat_action(msg.chat.id, "typing")
        out = await rt.openai.cheap_completion(
            _WHATDID_PROMPT.format(name=target_name, messages=joined),
            max_tokens=200, chat_id=msg.chat.id,
        )
        await msg.reply(
            out or f"No idea what {target_name} has been doing.",
            disable_notification=True,
        )

    @r.message(Command("poll"))
    async def poll(msg: Message) -> None:
        """/poll Question | Option A | Option B | ... (2-10 options), or /poll
        alone on a reply, a screenshot or a small text file, or with a topic:
        the bot drafts the poll from it (and asks what it's about, or what
        kind, when that's missing). A kind can lead: /poll quiz, public: Q | A
        | B* (see poll_maker.split_kind_prefix)."""
        raw = (msg.text or msg.caption or "").split(None, 1)
        args = raw[1] if len(raw) > 1 else ""
        kinds, after = poll_maker.split_kind_prefix(args)
        if kinds or "|" not in args:
            cfg = await get_or_create_chat_config(rt, msg)
            await poll_maker.make_poll(
                rt, msg, poll_maker.clean_request(after, after_ask=False),
                ask_text=kinds,
                vision_ok=bool(getattr(cfg, "vision_enabled", True)),
            )
            return
        parts = [p.strip() for p in args.split("|") if p.strip()]
        if len(parts) < 3:
            await msg.reply(
                "Need a question and at least two options, separated by |.",
                disable_notification=True,
            )
            return
        question, options = parts[0], parts[1:11]  # Telegram caps at 10
        try:
            await rt.bot.send_poll(
                chat_id=msg.chat.id,
                question=question[:300],
                options=[o[:100] for o in options],
                is_anonymous=True,
            )
        except Exception as exc:
            await msg.reply(f"Poll failed: {exc}", disable_notification=True)

    @r.message(Command("reverse"))
    async def reverse(msg: Message) -> None:
        """/reverse on a video, GIF or round video (replied to, or sent with
        the command as its caption): it comes back played backwards.
        "/reverse mute" leaves the sound out."""
        words = (msg.text or msg.caption or "").lower().split()[1:]
        await reverser.make_reverse(
            rt, msg, mute=any(w in ("mute", "muted", "silent", "nosound") for w in words),
        )

    @r.message(Command("madlibs"))
    async def madlibs_cmd(msg: Message) -> None:
        """/madlibs [theme] starts a game of Mad Libs in this chat (the bot asks
        for words one at a time, then reads out the story); /madlibs stop ends
        it."""
        raw = (msg.text or msg.caption or "").split(None, 1)
        await madlibs.run_command(rt, msg, raw[1] if len(raw) > 1 else "")

    @r.message(Command("quote"))
    async def quote(msg: Message) -> None:
        """/quote (reply to a text message) saves it; /quote alone = random quote."""
        await get_or_create_chat_config(rt, msg)
        target = msg.reply_to_message
        if target is not None:
            # Saving mode. Reject two kinds of junk that used to sail through:
            #  1. The bot's own messages — replying /quote to my /quotes list
            #     used to save the whole list back into itself (quote-ception:
            #     "📜 #2 Dale: 📜 #12 Matt: …").
            #  2. Non-text messages (stickers, un-captioned photos) — these used
            #     to fall through to random-quote mode, so a user trying to save
            #     a sticker got a random old quote dumped on them instead.
            if target.from_user and target.from_user.is_bot:
                await msg.reply(
                    "I can only save what people say — not my own messages.",
                    disable_notification=True,
                )
                return
            body = (target.text or target.caption or "").strip()
            if not body:
                await msg.reply(
                    "Nothing to quote there — reply to a message with actual "
                    "words (plain text or a captioned photo).",
                    disable_notification=True,
                )
                return
            qname = display_name(target.from_user) if target.from_user else "anonymous"
            # Allocate the next per-chat number atomically inside the INSERT so
            # each chat gets contiguous #1, #2, #3… instead of the global id.
            # Serialized per chat: two /quote at once both read the same MAX
            # and saved the same number, and /unquote N then deleted both.
            seq = await rt.db.fetchval_serialized(
                msg.chat.id,
                "INSERT INTO quotes (chat_id, seq, quoted_user_id, quoted_name, "
                "                    text, saved_by, source_message_id) "
                "VALUES ($1, (SELECT COALESCE(MAX(seq), 0) + 1 FROM quotes "
                "             WHERE chat_id = $1), $2, $3, $4, $5, $6) "
                "RETURNING seq",
                msg.chat.id,
                target.from_user.id if target.from_user else None,
                qname, body[:2000],
                msg.from_user.id if msg.from_user else None,
                target.message_id,
            )
            snippet = body[:80] + ("…" if len(body) > 80 else "")
            await msg.reply(
                f"📜 Saved #{seq} — {qname}: \"{snippet}\"",
                disable_notification=True,
            )
            return
        # No reply → random quote
        row = await rt.db.fetchrow(
            "SELECT seq, quoted_name, text FROM quotes "
            " WHERE chat_id = $1 ORDER BY random() LIMIT 1",
            msg.chat.id,
        )
        if not row:
            await msg.reply(
                "No quotes saved yet. Reply to a message with /quote to save one.",
                disable_notification=True,
            )
            return
        await msg.reply(
            f"📜 #{row['seq']} — {row['quoted_name']}:\n\"{row['text']}\"",
            disable_notification=True,
        )

    @r.message(Command("quotes"))
    async def quotes_list(msg: Message) -> None:
        await get_or_create_chat_config(rt, msg)
        rows = await rt.db.fetch(
            "SELECT seq, quoted_name, text FROM quotes "
            " WHERE chat_id = $1 ORDER BY seq DESC LIMIT 20",
            msg.chat.id,
        )
        if not rows:
            await msg.reply(
                "No quotes yet. Reply to a message with /quote to save one.",
                disable_notification=True,
            )
            return
        lines = [f"📜 #{r['seq']} {r['quoted_name']}: {r['text'][:120]}" for r in rows]
        await msg.reply("\n".join(lines)[:4000], disable_notification=True)

    @r.message(Command("unquote"))
    async def unquote(msg: Message) -> None:
        await get_or_create_chat_config(rt, msg)
        parts = (msg.text or "").split()
        if len(parts) < 2:
            await msg.reply(
                "Usage: /unquote <#>  (the number shown in /quotes)",
                disable_notification=True,
            )
            return
        # Tolerate a leading "#" so users can paste "/unquote #3" straight from
        # the list.
        try:
            seq = int(parts[1].lstrip("#"))
        except ValueError:
            await msg.reply("Bad number. Try /unquote 3", disable_notification=True)
            return
        res = await rt.db.execute(
            "DELETE FROM quotes WHERE seq = $1 AND chat_id = $2",
            seq, msg.chat.id,
        )
        deleted = int(res.split()[-1]) if res else 0
        await msg.reply(
            f"🗑 Deleted #{seq}." if deleted else "No quote with that number here.",
            disable_notification=True,
        )

    @r.message(Command("tldr"))
    async def tldr(msg: Message) -> None:
        """/tldr [duration] — summarize the last window (default 24h)."""
        if not await require_memory(rt, msg):
            return
        await get_or_create_chat_config(rt, msg)
        parts = (msg.text or "").split()
        window_seconds = 86400
        if len(parts) >= 2:
            parsed = parse_duration(parts[1])
            if parsed is None:
                await msg.reply(
                    "Bad duration. Try /tldr 6h or /tldr 2d.",
                    disable_notification=True,
                )
                return
            window_seconds = parsed
        since = datetime.now(timezone.utc) - timedelta(seconds=window_seconds)
        rows = await rt.db.fetch(
            "SELECT role, content FROM messages "
            " WHERE chat_id = $1 AND created_at >= $2 "
            " ORDER BY id ASC LIMIT 300",
            msg.chat.id, since,
        )
        if not rows:
            await msg.reply(
                "Nothing to summarize in that window.",
                disable_notification=True,
            )
            return
        joined = "\n".join(f"{r['role']}: {r['content']}" for r in rows)
        await rt.bot.send_chat_action(msg.chat.id, "typing")
        out = await rt.openai.cheap_completion(
            TLDR_PROMPT.format(messages=joined[:12000]), max_tokens=400,
            chat_id=msg.chat.id,
        )
        await msg.reply(out or "(empty)", disable_notification=True)

    @r.message(Command("birthday"))
    async def birthday(msg: Message) -> None:
        await _set_date(rt, msg, label="birthday")

    @r.message(Command("anniversary"))
    async def anniversary(msg: Message) -> None:
        await _set_date(rt, msg, label="anniversary")

    @r.message(Command("dates"))
    async def dates(msg: Message) -> None:
        await get_or_create_chat_config(rt, msg)
        rows = await rt.db.fetch(
            "SELECT user_id, label, month, day, year, note "
            "  FROM chat_dates WHERE chat_id = $1 "
            " ORDER BY month, day",
            msg.chat.id,
        )
        if not rows:
            await msg.reply(
                "No dates tracked here yet. Use /birthday MM-DD or "
                "/anniversary <name> MM-DD-YYYY.",
                disable_notification=True,
            )
            return
        lines = []
        for r in rows:
            user_row = await rt.db.fetchrow(
                "SELECT first_name, username FROM users WHERE user_id = $1",
                r["user_id"],
            ) if r["user_id"] else None
            who = (
                (user_row and (user_row["first_name"] or user_row["username"]))
                or "—"
            )
            year_part = f"/{r['year']}" if r["year"] else ""
            note_part = f" ({r['note']})" if r["note"] else ""
            base_label = r["label"].split(":", 1)[0]   # anniversary:wedding → anniversary
            lines.append(
                f"{r['month']:02d}-{r['day']:02d}{year_part}  "
                f"{base_label:<12} {who}{note_part}"
            )
        await msg.reply("\n".join(lines)[:4000], disable_notification=True)

    @r.message(Command("catchphrases"))
    async def catchphrases(msg: Message) -> None:
        if not await require_memory(rt, msg):
            return
        await get_or_create_chat_config(rt, msg)
        user_id, name = await _resolve_target_user(rt, msg)
        if user_id is None:
            if name:
                await msg.reply(
                    f"I don't know @{name} yet — they need to have "
                    "spoken here first.",
                    disable_notification=True,
                )
                return
            await msg.reply(
                "Usage: /catchphrases @username (or reply to someone).",
                disable_notification=True,
            )
            return
        rows = await rt.db.fetch(
            "SELECT content FROM messages "
            " WHERE chat_id = $1 AND user_id = $2 "
            " ORDER BY id DESC LIMIT 1000",
            msg.chat.id, user_id,
        )
        if not rows:
            await msg.reply(
                f"No messages from {name} here.", disable_notification=True,
            )
            return
        phrases: Counter[str] = Counter()
        for r in rows:
            tokens = [t.lower() for t in _WORD_RE.findall(r["content"])]
            tokens = [t for t in tokens if t not in _STOPWORDS and len(t) > 2]
            for n in (3, 4):
                for i in range(len(tokens) - n + 1):
                    phrases[" ".join(tokens[i:i + n])] += 1
        top = [(p, c) for p, c in phrases.most_common(50) if c >= 3][:10]
        if not top:
            await msg.reply(
                f"{name} doesn't repeat any phrases noticeably.",
                disable_notification=True,
            )
            return
        body = "\n".join(f"  ×{c:<3} {p}" for p, c in top)
        await msg.reply(
            f"{name}'s catchphrases:\n{body}", disable_notification=True,
        )

    @r.message(Command("lexicon"))
    async def lexicon(msg: Message) -> None:
        if not await require_memory(rt, msg):
            return
        await get_or_create_chat_config(rt, msg)
        user_id, name = await _resolve_target_user(rt, msg)
        if user_id is None:
            if name:
                await msg.reply(
                    f"I don't know @{name} yet — they need to have "
                    "spoken here first.",
                    disable_notification=True,
                )
                return
            await msg.reply(
                "Usage: /lexicon @username (or reply to someone).",
                disable_notification=True,
            )
            return
        rows = await rt.db.fetch(
            "SELECT content FROM messages "
            " WHERE chat_id = $1 AND user_id = $2 "
            " ORDER BY id DESC LIMIT 2000",
            msg.chat.id, user_id,
        )
        if not rows:
            await msg.reply(
                f"No messages from {name} here.", disable_notification=True,
            )
            return
        counts: Counter[str] = Counter()
        for r in rows:
            for t in _WORD_RE.findall(r["content"]):
                t = t.lower()
                if len(t) <= 2 or t in _STOPWORDS:
                    continue
                counts[t] += 1
        top = counts.most_common(20)
        if not top:
            await msg.reply(
                f"{name} hasn't said much.", disable_notification=True,
            )
            return
        body = "\n".join(f"  ×{c:<4} {w}" for w, c in top)
        await msg.reply(
            f"{name}'s top words:\n{body}", disable_notification=True,
        )

    @r.message(Command("heatmap"))
    async def heatmap(msg: Message) -> None:
        if not await require_memory(rt, msg):
            return
        await get_or_create_chat_config(rt, msg)
        rows = await rt.db.fetch(
            "SELECT EXTRACT(HOUR FROM created_at AT TIME ZONE 'UTC')::int AS h, "
            "       COUNT(*) AS c "
            "  FROM messages WHERE chat_id = $1 "
            " GROUP BY h ORDER BY h",
            msg.chat.id,
        )
        if not rows:
            await msg.reply(
                "Not enough chat history.", disable_notification=True,
            )
            return
        by_hour = {int(r["h"]): int(r["c"]) for r in rows}
        peak = max(by_hour.values())
        lines = ["Hour-of-day activity (UTC):"]
        for h in range(24):
            c = by_hour.get(h, 0)
            bar_len = int((c / peak) * 24) if peak else 0
            lines.append(f"  {h:02d}  {'█' * bar_len}{'·' * (24 - bar_len)}  {c}")
        await msg.reply("\n".join(lines), disable_notification=True)

    @r.message(Command("haiku"))
    async def haiku(msg: Message) -> None:
        """/haiku — compose a haiku about the recent chat."""
        if not await require_memory(rt, msg):
            return
        await get_or_create_chat_config(rt, msg)
        rows = await rt.db.fetch(
            "SELECT role, content FROM messages "
            " WHERE chat_id = $1 ORDER BY id DESC LIMIT 20",
            msg.chat.id,
        )
        snippet = "\n".join(
            f"{r['role']}: {r['content']}" for r in reversed(rows)
        ) or "(silence)"
        await rt.bot.send_chat_action(msg.chat.id, "typing")
        out = await rt.openai.short_completion(
            HAIKU_PROMPT.format(messages=snippet[:4000]),
            max_tokens=120, chat_id=msg.chat.id,
        )
        await msg.reply(out or "🪷", disable_notification=True)

    @r.message(Command("onthisday"))
    async def onthisday(msg: Message) -> None:
        """/onthisday — resurface what people said on this calendar day in
        the past. On-demand pull; ignores the once-a-day auto-post stamp."""
        await get_or_create_chat_config(rt, msg)
        await rt.bot.send_chat_action(msg.chat.id, "typing")
        result = await build_on_this_day(
            rt.db, rt.openai, rt.settings, msg.chat.id,
        )
        if result is None:
            await msg.reply(
                "Sh-sha. Nothing in the archive for this day yet. "
                "Give it time — the record's still filling in.",
                disable_notification=True,
            )
            return
        await msg.reply(
            render_on_this_day(result), disable_notification=True,
        )

    @r.message(Command("redditmeme", "rmeme"))
    async def redditmeme(msg: Message) -> None:
        """/redditmeme [topic] (/rmeme) — no topic: a post from Reddit's
        r/popular; with a topic: search Reddit for a meme about it. Either
        way the caption is the post's top comment."""
        await get_or_create_chat_config(rt, msg)
        await rt.bot.send_chat_action(msg.chat.id, "upload_photo")
        parts = (msg.text or "").split(None, 1)
        topic = parts[1].strip() if len(parts) > 1 else ""
        creds = dict(
            user_agent=rt.settings.reddit_user_agent,
            client_id=rt.settings.reddit_client_id,
            client_secret=rt.settings.reddit_client_secret,
        )
        if topic:
            # Judged search: candidates from the topic's own subreddit,
            # the meme subs, sitewide, plus Giphy/Imgur when keys are
            # configured; the cheap model picks the one that is BOTH an
            # actual meme and about the topic — a judge rejection is an
            # honest miss, never a random post.
            meme = await _with_chat_action(
                rt.bot, msg.chat.id, "upload_photo",
                find_relevant_meme(
                    rt.openai, [topic], topic_label=topic,
                    chat_id=msg.chat.id,
                    giphy_api_key=rt.settings.giphy_api_key,
                    imgur_client_id=rt.settings.imgur_client_id,
                    **creds,
                ),
            )
        else:
            meme = await _with_chat_action(
                rt.bot, msg.chat.id, "upload_photo", fetch_meme(**creds),
            )
        if meme is None:
            if topic:
                await msg.reply(
                    f"Sh-sha. Swept the feeds for “{topic}” — nothing "
                    f"usable. Try different words.",
                    disable_notification=True,
                )
            else:
                await msg.reply(
                    "Sh-sha. Feeds are quiet or blocking me. Try again in "
                    "a bit. (Admin: /debug_redditmeme to see why.)",
                    disable_notification=True,
                )
            return
        if await post_meme_to_chat(rt, msg, meme) is None:
            await msg.reply(
                "Found one but couldn't deliver the media. Try again.",
                disable_notification=True,
            )

    @r.message(Command("this_or_that"))
    async def this_or_that(msg: Message) -> None:
        """/this_or_that A | B — Dale decides, dramatically."""
        await get_or_create_chat_config(rt, msg)
        raw = (msg.text or "").split(None, 1)
        if len(raw) < 2 or "|" not in raw[1]:
            await msg.reply(
                "Usage: /this_or_that option A | option B",
                disable_notification=True,
            )
            return
        a, b = (s.strip() for s in raw[1].split("|", 1))
        if not a or not b:
            await msg.reply(
                "Both options need to be non-empty.",
                disable_notification=True,
            )
            return
        await rt.bot.send_chat_action(msg.chat.id, "typing")
        out = await rt.openai.cheap_completion(
            THIS_OR_THAT_PROMPT.format(a=a, b=b),
            max_tokens=120, chat_id=msg.chat.id,
        )
        await msg.reply(out or "Both. No, neither.", disable_notification=True)

    @r.message(Command("echo"))
    async def echo(msg: Message) -> None:
        """/echo @user [topic] — Dale mimics that user's style."""
        if not await require_memory(rt, msg):
            return
        await get_or_create_chat_config(rt, msg)
        user_id, name = await _resolve_target_user(rt, msg)
        if user_id is None:
            if name:
                await msg.reply(
                    f"I don't know @{name} yet — they need to have "
                    "spoken here first.",
                    disable_notification=True,
                )
                return
            await msg.reply(
                "Usage: /echo @username [topic]  (or reply to someone).",
                disable_notification=True,
            )
            return
        # Topic = everything after the @user token. A reply-to target has no
        # @user token, so there the topic starts at the first word (it used
        # to be read from the third, dropping a word, or ignored entirely).
        parts = (msg.text or "").split(None, 2)
        if msg.reply_to_message is not None and msg.reply_to_message.from_user:
            words = (msg.text or "").split(None, 1)
            tail = words[1] if len(words) > 1 else ""
            if tail.startswith("@"):                  # /echo @bob tacos, as a reply
                tail = tail.split(None, 1)[1] if " " in tail.strip() else ""
            topic = tail.strip() or "literally anything they'd say"
        else:
            topic = parts[2] if len(parts) >= 3 else "literally anything they'd say"
        rows = await rt.db.fetch(
            "SELECT content FROM messages "
            " WHERE chat_id = $1 AND user_id = $2 "
            " ORDER BY id DESC LIMIT 40",
            msg.chat.id, user_id,
        )
        if not rows:
            await msg.reply(
                f"No messages from {name} to mimic.",
                disable_notification=True,
            )
            return
        examples = "\n".join(f"- {r['content']}" for r in rows)
        await rt.bot.send_chat_action(msg.chat.id, "typing")
        out = await rt.openai.cheap_completion(
            ECHO_PROMPT.format(name=name, topic=topic, messages=examples[:4000]),
            max_tokens=200, chat_id=msg.chat.id,
        )
        if not out:
            await msg.reply("(couldn't echo)", disable_notification=True)
            return
        await msg.reply(f"[{name} voice] {out}", disable_notification=True)

    @r.message(Command("unlearn"))
    async def unlearn(msg: Message) -> None:
        """/unlearn <the false belief> — scrub something the chat tricked
        the bot into believing, across facts, the summary, and the bot's
        own past messages; leaves a correction so it sticks. Bot admin."""
        if not (msg.from_user and is_admin_user(msg.from_user.id, rt.settings.admin_ids)):
            await msg.reply("Admin only.", disable_notification=True)
            return
        cfg = await get_or_create_chat_config(rt, msg)
        raw = (msg.text or "").split(None, 1)
        belief = raw[1].strip() if len(raw) > 1 else ""
        if not belief:
            await msg.reply(
                "Usage: /unlearn <the false belief, as a sentence>\n"
                "e.g. /unlearn every photo posted here is a photo of Michael",
                disable_notification=True,
            )
            return
        if not cfg.memory_enabled:
            await msg.reply("Memory's off in this chat; nothing stored to unlearn.",
                            disable_notification=True)
            return
        await rt.bot.send_chat_action(msg.chat.id, "typing")
        counts = await rt.memory.unlearn(msg.chat.id, belief)
        await rt.command_log.add(
            msg.chat.id, msg.from_user.id, "/unlearn", belief, True,
        )
        bits = []
        if counts["facts"]:
            bits.append(f"dropped {counts['facts']} fact(s)")
        if counts["summary"]:
            bits.append("rewrote the running summary")
        if counts["messages"]:
            bits.append(f"deleted {counts['messages']} of my own message(s)")
        done = ", ".join(bits) if bits else "found nothing derived from it"
        await msg.reply(
            f"Unlearned: {done}. Left myself a note so it doesn't creep back.",
            disable_notification=True,
        )

    @r.message(Command("fixname"))
    async def fixname(msg: Message) -> None:
        """/fixname <wrong> -> <right> — correct a name the bot keeps
        getting wrong, recursively across summaries, facts, and my own
        past messages. Use an arrow for multi-word names; otherwise the
        first two words are taken as <wrong> <right>."""
        cfg = await get_or_create_chat_config(rt, msg)
        if not await _may_correct_notes(rt, msg):
            await msg.reply(
                "Only chat admins can do that: it rewrites my notes for "
                "everyone here, and there's no undo.",
                disable_notification=True,
            )
            return
        raw = (msg.text or "").split(None, 1)
        if len(raw) < 2 or not raw[1].strip():
            await msg.reply(
                "Usage: /fixname <wrong> -> <right>   (chat admins)\n"
                "e.g. /fixname Matt -> Sarah   (or: /fixname Matt Sarah)\n"
                "Careful with names that are also common words (Will, "
                "Grace, Rose, ...) — this does a whole-word replace across "
                "every summary, fact, and my own past messages.",
                disable_notification=True,
            )
            return
        arg = raw[1].strip()
        if "->" in arg:
            wrong, right = (s.strip() for s in arg.split("->", 1))
        elif "→" in arg:
            wrong, right = (s.strip() for s in arg.split("→", 1))
        else:
            parts = arg.split()
            if len(parts) < 2:
                await msg.reply(
                    "Need both names: /fixname <wrong> -> <right>",
                    disable_notification=True,
                )
                return
            wrong, right = parts[0], parts[1]
        if not wrong or not right:
            await msg.reply(
                "Both names need to be non-empty.", disable_notification=True,
            )
            return
        if not (_looks_like_a_name(wrong) and _looks_like_a_name(right)):
            await msg.reply(
                f"Those need to be names: up to {_NAME_MAX_WORDS} words and "
                f"{_NAME_MAX_CHARS} characters, letters and numbers only. "
                "This pastes the new one into my notes word for word.",
                disable_notification=True,
            )
            return
        if not cfg.memory_enabled:
            await msg.reply(
                "Memory's off in this chat, so there's nothing stored to "
                "correct.",
                disable_notification=True,
            )
            return
        counts = await rt.memory.correct_name(msg.chat.id, wrong, right)
        total = counts["summaries"] + counts["facts"] + counts["messages"]
        await rt.command_log.add(
            msg.chat.id, msg.from_user.id if msg.from_user else None,
            "/fixname", f"{wrong} -> {right}", True,
        )
        if total == 0:
            await msg.reply(
                f"Couldn't find “{wrong}” anywhere in my notes — nothing to "
                f"fix. (I never rewrite what people actually typed, only my "
                f"own notes and summaries.)",
                disable_notification=True,
            )
            return
        await msg.reply(
            f"Fixed. Replaced “{wrong}” → “{right}” across "
            f"{counts['summaries']} summary, {counts['facts']} fact(s), and "
            f"{counts['messages']} of my own message(s). Sh-sha. The record's "
            f"straight now.",
            disable_notification=True,
        )

    @r.message(Command("roast"))
    async def roast(msg: Message) -> None:
        await _do_burn(rt, msg, prompt=ROAST_PROMPT, fallback="(couldn't roast)")

    @r.message(Command("compliment"))
    async def compliment(msg: Message) -> None:
        await _do_burn(rt, msg, prompt=COMPLIMENT_PROMPT, fallback="(couldn't compliment)")

    @r.message(Command("confess"))
    async def confess(msg: Message) -> None:
        """Submit an anonymous confession (DM only)."""
        if msg.chat and msg.chat.type != "private":
            try:
                await msg.delete()
            except Exception:
                pass
            try:
                if msg.from_user:
                    await rt.bot.send_message(
                        msg.from_user.id,
                        "Send /confess in this DM — never in a group, "
                        "or you defeat the anonymous part.",
                    )
            except Exception:
                # They've never DM'd the bot, so the explanation can't be
                # delivered — without this note their message just vanishes.
                try:
                    await msg.answer(
                        "(That /confess was removed — confessions only work "
                        "in my DM, so they stay anonymous.)",
                        disable_notification=True,
                    )
                except Exception:
                    pass
            return
        parts = (msg.text or "").split(None, 2)
        if len(parts) < 3 or parts[1].lower() != "send":
            await msg.reply(
                "Your message may appear in a random active group that opted in. "
                "Your name stays off the post. To submit up to 1,000 characters, "
                "use /confess send <text>.",
                disable_notification=True,
            )
            return
        body = parts[2].strip()
        if len(body) > 1000:
            await msg.reply("Please shorten the confession to 1,000 characters.")
            return
        if not body:
            return
        cid = await rt.db.fetchval(
            "INSERT INTO confessions (submitted_by, text) "
            "VALUES ($1, $2) RETURNING id",
            None, body,
        )
        await msg.reply(
            f"📩 Queued (#{cid}) for a random opted-in group. Your name stays off the post.",
            disable_notification=True,
        )

    @r.message(Command("lyric"))
    async def lyric(msg: Message) -> None:
        """/lyric <line> — Dale confidently mishears the lyric."""
        await get_or_create_chat_config(rt, msg)
        parts = (msg.text or "").split(None, 1)
        if len(parts) < 2:
            await msg.reply(
                "Usage: /lyric <a line of lyrics>",
                disable_notification=True,
            )
            return
        line = parts[1].strip()[:300]
        await rt.bot.send_chat_action(msg.chat.id, "typing")
        out = await rt.openai.cheap_completion(
            MISHEARD_LYRIC_PROMPT.format(line=line),
            max_tokens=120, chat_id=msg.chat.id,
        )
        if not out:
            await msg.reply("(my ears are clean today)", disable_notification=True)
            return
        await msg.reply(
            f"I'm pretty sure they actually say:\n\n\"{out}\"",
            disable_notification=True,
        )

    @r.message(Command("whoslurking"))
    async def whoslurking(msg: Message) -> None:
        """/whoslurking — users who've spoken here but not in the last 7 days."""
        if not await require_memory(rt, msg):
            return
        await get_or_create_chat_config(rt, msg)
        rows = await rt.db.fetch(
            """
            SELECT m.user_id,
                   MAX(m.created_at) AS last_seen,
                   COALESCE(MAX(u.first_name), MAX(u.username)) AS name
              FROM messages m
              LEFT JOIN users u ON u.user_id = m.user_id
             WHERE m.chat_id = $1 AND m.user_id IS NOT NULL
             GROUP BY m.user_id
            HAVING MAX(m.created_at) < NOW() - INTERVAL '7 days'
             ORDER BY last_seen DESC
             LIMIT 20
            """,
            msg.chat.id,
        )
        if not rows:
            await msg.reply(
                "No lurkers. Everyone's recently said something.",
                disable_notification=True,
            )
            return
        lines = ["👻 Lurkers (no messages in 7+ days):"]
        for r_ in rows:
            since = r_["last_seen"].strftime("%Y-%m-%d")
            lines.append(f"  {r_['name'] or r_['user_id']} — last seen {since}")
        await msg.reply("\n".join(lines), disable_notification=True)

    @r.message(Command("meme"))
    async def meme(msg: Message) -> None:
        """/meme top text | bottom text (or just a single line)."""
        await get_or_create_chat_config(rt, msg)
        raw = (msg.text or "").split(None, 1)
        if len(raw) < 2:
            await msg.reply(
                "Usage: /meme top text | bottom text",
                disable_notification=True,
            )
            return
        if await over_limit(rt, msg, "image"):
            return
        body = raw[1].strip()
        parts = [p.strip() for p in body.split("|", 1)]
        top = parts[0]
        bottom = parts[1] if len(parts) > 1 else ""
        prompt = (
            f"A classic impact-font meme image. Bold white text with black "
            f"outline. TOP TEXT: \"{top}\". BOTTOM TEXT: \"{bottom}\". "
            f"Choose a fitting absurd or iconic background image; keep the "
            f"text large, centered, all caps, legible."
            if bottom else
            f"A classic impact-font meme image with bold white-on-black "
            f"caption: \"{top}\". Bold absurd background that matches. "
            f"All caps, centered, legible text."
        )
        await rt.bot.send_chat_action(msg.chat.id, "upload_photo")
        data = await rt.openai.generate_image(prompt, chat_id=msg.chat.id)
        if not data:
            await msg.reply("Meme failed.", disable_notification=True)
            return
        await msg.reply_photo(
            BufferedInputFile(data, filename="meme.png"),
            caption=body[:200],
            disable_notification=True,
        )

    @r.message(Command("config"))
    async def config_wizard(msg: Message) -> None:
        await get_or_create_chat_config(rt, msg)
        if not await _can_edit_config(
            rt, msg.from_user.id if msg.from_user else None,
            msg.chat, msg.chat.id,
        ):
            await msg.reply(
                "Only chat admins can open the settings wizard.",
                disable_notification=True,
            )
            return
        cfg = await rt.chats.get_config(msg.chat.id)
        await msg.reply(
            _config_wizard_header(cfg, msg.chat.id, is_dm_scoped=False),
            reply_markup=_config_keyboard(cfg, target_chat_id=msg.chat.id),
            disable_notification=True,
            parse_mode="HTML",
        )

    @r.callback_query(F.data.startswith("cfg:"))
    async def on_cfg(cb: CallbackQuery) -> None:
        if not cb.data or not cb.message:
            return
        # New callback shape: ``cfg:<target_chat_id>:<rest>``. The target
        # chat id encoded in the callback drives the edits, NOT the chat
        # that hosts the wizard message — that lets the admin run the
        # wizard from their DM scoped to any chat (see /config_for).
        parts = cb.data.split(":", 2)
        if len(parts) < 3:
            await cb.answer("Stale wizard — re-open /config.", show_alert=True)
            return
        try:
            target_chat_id = int(parts[1])
        except ValueError:
            await cb.answer("Stale wizard — re-open /config.", show_alert=True)
            return
        field = parts[2]
        if not await _can_edit_config(
            rt, cb.from_user.id if cb.from_user else None,
            cb.message.chat, target_chat_id,
        ):
            await cb.answer("Only chat admins can change settings.",
                            show_alert=True)
            return
        cfg = await rt.chats.get_config(target_chat_id)
        if not cfg:
            await cb.answer("Run /config first.", show_alert=True)
            return
        toggles = {
            "duckhunt": ("duckhunt_enabled", not cfg.duckhunt_enabled),
            "sharephoto": ("share_photo_enabled", not cfg.share_photo_enabled),
            "comic": ("comic_enabled", not cfg.comic_enabled),
            "fortune": ("fortune_enabled", not cfg.fortune_enabled),
            "voice": ("voice_transcribe", not cfg.voice_transcribe),
            "memory": ("memory_enabled", not cfg.memory_enabled),
            "banter": ("banter_enabled", not getattr(cfg, "banter_enabled", False)),
            "confessions": ("confessions_enabled", not getattr(cfg, "confessions_enabled", False)),
            "ether": ("ether_enabled", not cfg.ether_enabled),
            "ducknames": ("duck_names_public", not cfg.duck_names_public),
            "monthlyrecap": ("monthly_recap_enabled", not cfg.monthly_recap_enabled),
            "automod": ("automod_enabled", not cfg.automod_enabled),
            "vision": ("vision_enabled", not cfg.vision_enabled),
        }
        if field in toggles:
            col, new_val = toggles[field]
            await rt.chats.update_config(target_chat_id, **{col: new_val})
        elif field.startswith("policy:"):
            new_policy = field.split(":", 1)[1]
            if new_policy in ("commands", "mention", "reply", "ambient", "always"):
                await rt.chats.update_config(
                    target_chat_id, response_policy=new_policy,
                )
        elif field.startswith("ambient:"):
            try:
                new_ambient = float(field.split(":", 1)[1])
            except ValueError:
                await cb.answer("Bad ambient value.", show_alert=True)
                return
            new_ambient = max(0.0, min(1.0, new_ambient))
            await rt.chats.update_config(
                target_chat_id, ambient_probability=new_ambient,
            )
        elif field.startswith("persona:"):
            new_persona = field.split(":", 1)[1]
            if new_persona in ("dude", "pedro", "neutral"):
                await rt.chats.update_config(
                    target_chat_id, persona=new_persona, persona_custom=None,
                )
        elif field == "custompersona:clear":
            # Back to a persona that exists. A custom persona's NAME is only a
            # label; keeping it with no text left the chat quietly running the
            # master prompt while the header still showed the old name.
            current = await rt.chats.get_config(target_chat_id)
            updates = {"persona_custom": None}
            if current is not None and (current.persona or "dude") not in (
                "dude", "pedro", "neutral",
            ):
                updates["persona"] = "dude"
            await rt.chats.update_config(target_chat_id, **updates)
        new_cfg = await rt.chats.get_config(target_chat_id)
        # DM-scoped means the cb.message.chat.id (where the wizard is shown)
        # differs from the target_chat_id (whose config we're editing).
        is_dm_scoped = cb.message.chat.id != target_chat_id
        try:
            await cb.message.edit_text(
                _config_wizard_header(
                    new_cfg, target_chat_id, is_dm_scoped=is_dm_scoped,
                ),
                reply_markup=_config_keyboard(
                    new_cfg, target_chat_id=target_chat_id,
                ),
                parse_mode="HTML",
            )
        except Exception:
            pass
        await cb.answer()

    return r


def _config_wizard_header(cfg, target_chat_id: int, *, is_dm_scoped: bool) -> str:
    """Build the multi-line status panel shown above the wizard keyboard.

    Displays every field on a ChatConfig row so the admin can see the full
    state of a chat in one glance. The format below is paired with the
    keyboard so a button-press → row refresh shows the new value in-line.
    DM-scoped renders include the target chat id in the title.
    """
    on, off = "✅", "⛔️"
    title = (
        f"⚙️ <b>Settings for chat <code>{target_chat_id}</code></b>"
        if is_dm_scoped else "⚙️ <b>Chat settings</b>"
    )

    custom = (cfg.persona_custom or "").strip()
    custom_line = (
        f"   custom override: <i>{html.escape(_truncate(custom, 80))}</i>"
        if custom else "   custom override: <i>(none)</i>"
    )

    # 'g' trims trailing zeros so 0.03→'3%', 0.075→'7.5%', 0.00→'0%'.
    ambient_pct = f"{cfg.ambient_probability * 100:g}%"

    return (
        f"{title}\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📡 <b>Response policy:</b> <code>{cfg.response_policy}</code>\n"
        f"   ambient probability: <code>{ambient_pct}</code> "
        f"(<code>{cfg.ambient_probability:.2f}</code>)\n"
        # The persona NAME is free text a chat admin typed (/chat_config
        # persona <name> ...). Unescaped under parse_mode=HTML, a '<' in it
        # made the whole panel unparseable and bricked /config for the chat.
        f"🎭 <b>Persona:</b> <code>{html.escape(str(cfg.persona))}</code>\n"
        f"{custom_line}\n"
        f"\n"
        f"<b>Features</b>\n"
        f"   {on if cfg.duckhunt_enabled else off} duckhunt"
        f"   {on if cfg.share_photo_enabled else off} sharephoto\n"
        f"   {on if cfg.comic_enabled else off} comic"
        f"   {on if cfg.fortune_enabled else off} fortune\n"
        f"   {on if cfg.voice_transcribe else off} voice"
        f"   {on if cfg.memory_enabled else off} memory\n"
        f"   {on if cfg.ether_enabled else off} ether"
        f"   {on if cfg.duck_names_public else off} duck-names public\n"
        f"   {on if cfg.monthly_recap_enabled else off} monthly-recap\n"
        f"   {on if cfg.automod_enabled else off} automod"
        f"   {on if cfg.vision_enabled else off} vision\n"
    )


def _truncate(text: str, limit: int) -> str:
    """Shorten text to ``limit`` chars with an ellipsis when it overflows.
    Used by the wizard header for persona_custom previews."""
    text = text.replace("\n", " ").strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


# Ambient probability presets exposed in the wizard. Tuned so an admin can
# hit any reasonable spot (effectively-off → talkative) without having to
# drop to the /chat_config slash for a precise number; the slash command is
# still the way to set an arbitrary value like 0.07.
_AMBIENT_PRESETS: tuple[tuple[str, float], ...] = (
    ("0%",   0.00),
    ("1%",   0.01),
    ("3%",   0.03),
    ("10%",  0.10),
    ("25%",  0.25),
    ("50%",  0.50),
    ("100%", 1.00),
)


def _ambient_label(label: str, current: float, target: float) -> str:
    """Mark the currently-active ambient preset with a leading dot so the
    admin can see at a glance which preset (if any) matches the live value."""
    return f"• {label}" if abs(current - target) < 1e-6 else label


def _config_keyboard(cfg, *, target_chat_id: int) -> InlineKeyboardMarkup:
    """Build the /config wizard keyboard.

    Every chat_config field is reachable from this keyboard:
      - All 8 feature booleans (duckhunt, sharephoto, comic, fortune,
        voice, memory, ether, ducknames public).
      - response_policy (5 named options).
      - ambient_probability (preset row from 0% to 100%; slash command
        still owns the in-between values).
      - persona (built-in choices) + clear-custom button so a stale
        persona_custom override can be wiped in one tap.

    target_chat_id is encoded into every callback so the handler can edit
    the config row of an arbitrary chat (used by the DM-scoped
    /config_for flow).
    """

    def b(label: str, data: str) -> InlineKeyboardButton:
        return InlineKeyboardButton(
            text=label, callback_data=f"cfg:{target_chat_id}:{data}",
        )

    on = "ON"
    off = "off"

    rows: list[list[InlineKeyboardButton]] = [
        [
            b(f"Duckhunt: {on if cfg.duckhunt_enabled else off}", "duckhunt"),
            b(f"Sharephoto: {on if cfg.share_photo_enabled else off}",
              "sharephoto"),
        ],
        [
            b(f"Comic: {on if cfg.comic_enabled else off}", "comic"),
            b(f"Fortune: {on if cfg.fortune_enabled else off}", "fortune"),
        ],
        [
            b(f"Voice: {on if cfg.voice_transcribe else off}", "voice"),
            b(f"Memory: {on if cfg.memory_enabled else off}", "memory"),
        ],
        [
            b(f"📟 Ether: {on if cfg.ether_enabled else off}", "ether"),
            b(f"🦆 Duck names public: {on if cfg.duck_names_public else off}",
              "ducknames"),
        ],
        [
            b(f"🗓️ Monthly recap: {on if cfg.monthly_recap_enabled else off}",
              "monthlyrecap"),
        ],
        [
            b(f"🤖 Automod bits: {on if cfg.automod_enabled else off}",
              "automod"),
            b(f"👁 Sees pictures: {on if cfg.vision_enabled else off}",
              "vision"),
        ],
        [
            b(f"Banter: {on if getattr(cfg, 'banter_enabled', False) else off}", "banter"),
            b(f"Receive confessions: {on if getattr(cfg, 'confessions_enabled', False) else off}", "confessions"),
        ],
        [
            b("commands", "policy:commands"),
            b("mention", "policy:mention"),
            b("reply", "policy:reply"),
        ],
        [
            b("ambient", "policy:ambient"),
            b("always", "policy:always"),
        ],
    ]
    # Ambient probability presets: split into two rows of 4 + 3 so labels
    # stay readable on a narrow mobile screen.
    ambient_buttons = [
        b(_ambient_label(label, cfg.ambient_probability, target),
          f"ambient:{target:.2f}")
        for label, target in _AMBIENT_PRESETS
    ]
    rows.append(ambient_buttons[:4])
    rows.append(ambient_buttons[4:])
    # Persona row + clear-custom (only useful when an override is set, but
    # we show it always so the keyboard shape is stable).
    rows.append([
        b("dude", "persona:dude"),
        b("neutral", "persona:neutral"),
        b("🧹 clear custom", "custompersona:clear"),
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _do_burn(
    rt: Runtime, msg: Message, *, prompt: str, fallback: str,
) -> None:
    """Shared body for /roast and /compliment."""
    if not await require_memory(rt, msg):
        return
    user_id, name = await _resolve_target_user(rt, msg)
    if user_id is None:
        if name:
            await msg.reply(
                f"I don't know @{name} yet — they need to have spoken "
                "here first.",
                disable_notification=True,
            )
            return
        await msg.reply(
            "Usage: that command needs an @user (or reply to them).",
            disable_notification=True,
        )
        return
    rows = await rt.db.fetch(
        "SELECT content FROM messages "
        " WHERE chat_id = $1 AND user_id = $2 "
        " ORDER BY id DESC LIMIT 30",
        msg.chat.id, user_id,
    )
    examples = "\n".join(f"- {r['content']}" for r in rows) or "(no history)"
    await rt.bot.send_chat_action(msg.chat.id, "typing")
    out = await rt.openai.cheap_completion(
        prompt.format(name=name, messages=examples[:4000]),
        max_tokens=200, chat_id=msg.chat.id,
    )
    await msg.reply(out or fallback, disable_notification=True)


async def _set_date(rt: Runtime, msg: Message, *, label: str) -> None:
    """Shared body for /birthday and /anniversary.

    Forms:
      /birthday MM-DD                       — set caller's birthday
      /birthday @user MM-DD-YYYY            — set someone else's
      /anniversary "wedding" MM-DD-YYYY     — set chat-level anniversary
    """
    await get_or_create_chat_config(rt, msg)
    # No maxsplit: with one, a note of three words glued its last word to the
    # date ("date 06-12-2020") and the date was unparseable.
    parts = (msg.text or "").split()
    if len(parts) < 2:
        await msg.reply(
            f"Usage: /{label} MM-DD  (or /{label} @user MM-DD-YYYY)",
            disable_notification=True,
        )
        return
    target_user_id: int | None = msg.from_user.id if msg.from_user else None
    note: str | None = None
    arg_tokens: list[str] = []
    for tok in parts[1:]:
        if tok.startswith("@"):
            row = await rt.db.fetchrow(
                "SELECT user_id FROM users WHERE LOWER(username) = LOWER($1)",
                tok[1:],
            )
            if row is None:
                # Don't silently save an ownerless date and claim success.
                await msg.reply(
                    f"I don't know {tok} yet — they need to have spoken "
                    "here first.",
                    disable_notification=True,
                )
                return
            target_user_id = row["user_id"]
        else:
            arg_tokens.append(tok)
    if not arg_tokens:
        await msg.reply("Need a date.", disable_notification=True)
        return
    date_tok = arg_tokens[-1]
    if len(arg_tokens) > 1:
        note = " ".join(arg_tokens[:-1])[:60]
    parsed = _parse_user_date(date_tok)
    if not parsed:
        await msg.reply(
            "Couldn't parse the date. Try MM-DD or MM-DD-YYYY.",
            disable_notification=True,
        )
        return
    month, day, year = parsed
    # The uniqueness key is (chat_id, user_id, label). A birthday is truly
    # one-per-user, but named anniversaries must not overwrite each other —
    # fold the name into the stored label so "wedding" and "moving-day"
    # coexist. Display sites strip the suffix (label.split(':')[0]).
    stored_label = f"{label}:{note}" if label == "anniversary" and note else label
    await rt.db.execute(
        "INSERT INTO chat_dates (chat_id, user_id, label, month, day, year, note) "
        "VALUES ($1, $2, $3, $4, $5, $6, $7) "
        "ON CONFLICT (chat_id, user_id, label) DO UPDATE "
        "SET month = EXCLUDED.month, day = EXCLUDED.day, year = EXCLUDED.year, "
        "    note = EXCLUDED.note",
        msg.chat.id, target_user_id, stored_label, month, day, year, note,
    )
    await msg.reply(
        f"Got it: {label} on {month:02d}-{day:02d}"
        f"{f'/{year}' if year else ''}.",
        disable_notification=True,
    )
