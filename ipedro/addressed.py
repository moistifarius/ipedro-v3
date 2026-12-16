"""Is this message for the bot, when nobody said its name?

The response policy knows two ways of being addressed: the bot's name in
the text, or a Telegram reply to one of its messages. Real conversation
has a third. Dale says something, and the next line is "why?" or "you're
making that up" or "source?" — aimed squarely at him, naming nobody.
Under a `mention` policy those went unanswered, which reads as the bot
ignoring people.

Three layers, cheapest first:

  * after checking for a switch to another addressee, give the person
    he just answered the next turn for free. A thanks, a correction ("i was
    being sarcastic asshole"), a flat "fuck off" carry no opener, no
    "you", often no question either, so this is the one case worth
    tracking by WHO he was just talking to, not by pattern-matching what
    they said back;
  * a conversation window: for a few messages after the bot last replied,
    it's fair game for anything that isn't obviously aimed at someone
    else. A crisp follow-up opener ("why", "what do you mean", "prove
    it") resolves as a reply to him for free; everything else in the
    window goes to the classifier rather than risk missing a real one;
  * outside the window, only an explicit reference to him or a question
    plainly put to the room is worth a look — anything less and a busy
    chat where Dale is quiet spends nothing.

The classifier is the only part that costs anything, and a cheap model
call is a lot less than the cost of the reply it might trigger, so the
window stays short and closes fast once the conversation moves on.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

# What the persona answers to when the caller doesn't say otherwise. The
# deployment's identity (ipedro/identity.py) holds the full alias list;
# the classifier only needs the one name people actually use.
BOT_NAME = "Dale"

# The bot is "in the conversation" this long after its last reply, and only
# for this many messages since — after that many lines between two other
# people, staying eligible for every message would mean tax on a chat
# that's plainly moved on.
_WINDOW_SECONDS = 600
_WINDOW_MESSAGES = 5


@dataclass
class _ChatWindow:
    last_reply_at: float = 0.0
    since_reply: int = field(default=0)
    addressed_user_id: int | None = None


_windows: dict[int, _ChatWindow] = {}


def reset() -> None:
    """Forget every window (tests)."""
    _windows.clear()


def note_bot_reply(
    chat_id: int, *, now: float | None = None,
    replied_to_user_id: int | None = None,
) -> None:
    """The bot just said something in this chat: open the window.

    `replied_to_user_id` is only meaningful for a genuine answer to one
    specific person (the main AI reply) — every other kind of send (a
    canned line, an ambient GIF) leaves it unset, which is exactly the
    point: those don't put anyone specific back on the hook.
    """
    w = _windows.setdefault(chat_id, _ChatWindow())
    w.last_reply_at = time.time() if now is None else now
    w.since_reply = 0
    w.addressed_user_id = replied_to_user_id


def note_user_message(chat_id: int) -> None:
    """One more line has gone by since the bot last spoke."""
    w = _windows.get(chat_id)
    if w is not None:
        w.since_reply += 1


def in_conversation(chat_id: int, *, now: float | None = None) -> bool:
    w = _windows.get(chat_id)
    if w is None or not w.last_reply_at:
        return False
    now = time.time() if now is None else now
    return (
        now - w.last_reply_at <= _WINDOW_SECONDS
        and w.since_reply <= _WINDOW_MESSAGES
    )


def lines_since_reply(chat_id: int) -> int:
    """How many lines have gone by since he last spoke, counting the one
    being looked at: 1 means it is the very next line in the chat."""
    w = _windows.get(chat_id)
    return w.since_reply if w is not None else 0


def _is_next_line(chat_id: int) -> bool:
    """Is this message the very next one after his reply? Callers that note
    the incoming message first (chat.py does) see 1; ones that don't see 0."""
    return lines_since_reply(chat_id) <= 1


def is_his_turn(chat_id: int, user_id: int | None) -> bool:
    """He just personally replied to THIS person — it's their turn.

    After excluding explicit changes of addressee, presume a reply: a
    thanks, a correction, a flat "fuck off". No regex, no classifier, no
    gamble. This is the case free-layer patterns keep missing — a real
    reaction carries no opener, no "you", often not even a question of
    its own, so it read as ordinary chatter every time. Tracking WHO he
    was just talking to, instead of pattern-matching what they say back,
    catches all of it — not just the cases that happen to ask him
    something.
    """
    if user_id is None:
        return False
    w = _windows.get(chat_id)
    if w is None or w.addressed_user_id != user_id:
        return False
    return in_conversation(chat_id)


# ── the free layer ───────────────────────────────────────────────────────────

# Openers that only make sense as a reply to whoever spoke last. Inside the
# window that is the bot.
_FOLLOW_UP_RE = re.compile(
    r"^\W*(?:"
    r"why|how|how so|how come|what|wat|wut|huh|wdym|what do you mean|"
    r"since when|says who|source|sauce|proof|prove it|citation needed|"
    r"really|for real|fr|no way|nah|nope|wrong|false|cap|"
    r"explain|elaborate|go on|and|so|"
    r"is that true|are you sure|you sure|u sure|"
    r"lol what|lmao what|"
    # blunt disagreement and prompting — only ever aimed at whoever just
    # spoke, which inside the window is him
    r"bullshit|bs|liar|lies|nonsense|rubbish|garbage|"
    r"that'?s not (?:true|right|what happened)|not true|"
    r"thoughts|opinions|agreed|exactly|go ahead|continue|meaning"
    r")[\s?!.]*$"
    r"|^\W*\?+\W*$",
    re.IGNORECASE,
)

# "the bot" is explicit enough to earn a look even when he's been quiet.
# Everything softer than this (a bare "he", a "you" that might mean him) is
# only checked while he's in the conversation, where the window already
# sends the message to the classifier regardless — no separate regex needed.
_BOT_NOUN_RE = re.compile(
    r"\b(?:the|that|this|your|ur)\s+(?:bot|robot)\b|\bthe\s+ai\b",
    re.IGNORECASE,
)

# A question thrown to the room. Dale is a member of the room.
_ROOM_QUESTION_RE = re.compile(
    r"\b(?:"
    r"any(?:one|body)(?: here)? (?:know|remember|seen|got|have)|"
    r"does any(?:one|body)|do any of you|"
    r"can (?:some|any)(?:one|body)|could (?:some|any)(?:one|body)|"
    r"(?:some|any)(?:one|body) (?:tell|explain|remind)|"
    r"what do (?:we|people) think|"
    r"who (?:knows|remembers|can)"
    r")(?!\w)"
    r"|\b(?:thoughts|opinions)\?",
    re.IGNORECASE,
)

# "@someone …" — aimed at a named person who is not the bot (an @ of the
# bot itself is caught upstream by the mention check).
_AT_SOMEONE_RE = re.compile(r"^\s*@\w+")


# A name followed by a request, a question or a vocative comma. Check only
# plausible addresses against this group's speakers. "Michael sent a video"
# is a statement about him, not a request to him.
_NAMED_TURN = re.compile(
    r"^(?:(?:hey|yo|ok|okay)[,\s]+)?(?P<name>[^\W\d_][\w'’-]{0,39})"
    r"(?:\s*[,!:]\s*|\s+(?:(?:please|pls|plz)\s+)?"
    r"(?:send|show|give|post|share|drop|tell|find|grab|get|take|film|record|"
    r"check|look|try|call|text|stop|help|can|could|would|will|should|do|"
    r"did|are|have|what|whats|when|where|how|why|you|your|thoughts)\b)",
    re.IGNORECASE,
)


async def aimed_elsewhere(db, chat_id: int, text: str, *, memory_enabled: bool) -> bool:
    """Run before both the personal follow-up shortcut and ambient banter."""
    text = text.removeprefix("[voice transcript] ").strip()
    if _AT_SOMEONE_RE.match(text):
        return True
    match = _NAMED_TURN.match(text)
    if not match or not memory_enabled:
        return False
    try:
        return bool(await db.fetchval("""
            SELECT EXISTS (
                SELECT 1 FROM users u
                WHERE NOT u.is_bot AND (lower(split_part(trim(u.first_name), ' ', 1))=lower($2)
                    OR lower(u.username)=lower($2))
                  AND EXISTS (SELECT 1 FROM messages m WHERE m.chat_id=$1
                              AND m.role='user' AND m.user_id=u.user_id)
            )
        """, chat_id, match["name"]))
    except Exception:
        # Don't interrupt a possible direct exchange if we couldn't check.
        log.warning("Could not check group addressee")
        return True


def quick_verdict(
    text: str, *, in_conversation: bool, next_line: bool = True,
    bot_word: bool = True,
) -> bool | None:
    """True / False when the text settles it, None when a model should look.

    ``next_line``: this message came straight after his reply, with nobody
    in between. Only then is a bare "nah" / "so" / "why" certainly a
    reaction to HIM; a few lines later it may be aimed at whoever spoke in
    between, so it goes to the classifier, which can see the lines.

    ``bot_word``: "the bot" is an explicit reference to THIS bot. False for
    a bot that shares its groups with others (see Identity.answers_to_bot_word),
    where "the bot" could be any of them.

    Every wrong True is the bot butting in, so nothing here ever guesses
    True except a crisp follow-up opener. Every None costs a classifier
    call, so outside the window that's spent only on an explicit
    reference to him or a question to the room. Inside it the bar drops
    to the floor — he was just talking, so anything not plainly aimed at
    someone else goes to the classifier.
    """
    text = (text or "").strip()
    if not text:
        return False
    if _AT_SOMEONE_RE.match(text):
        return False
    if in_conversation:
        if next_line and _FOLLOW_UP_RE.match(text):
            return True
        return None
    # Quiet: only an explicit reference to him, or a question plainly put
    # to the room, is worth the price of a look.
    if (bot_word and _BOT_NOUN_RE.search(text)) or _ROOM_QUESTION_RE.search(text):
        return None
    return False


# ── the model layer ──────────────────────────────────────────────────────────

_CLASSIFY_PROMPT = (
    "A group chat has a member named {bot}. Decide whether the NEW message "
    "is talking to {bot} or asking for {bot}'s input: a follow-up to "
    "something {bot} just said, a question only {bot} would answer, a "
    "question to the whole room, or a 'you' that means {bot}. A message "
    "aimed at some other named person, or ordinary chatter between other "
    "people, is NO.\n\n"
    "Recent messages, oldest first ({bot}'s own lines are marked):\n"
    "{recent}\n\n"
    "NEW message from {speaker}: {text}\n\n"
    "Answer with exactly one word: YES or NO."
)


def _parse_yes(answer: str | None) -> bool:
    return bool(answer) and answer.strip().upper().startswith("YES")


async def classify(
    openai, *, speaker: str, text: str, recent: list[tuple[str, str]],
    chat_id: int | None = None, bot: str = BOT_NAME,
) -> bool:
    """One cheap yes/no. Fails closed: no answer means not addressed."""
    lines = "\n".join(
        f"[{who}]: {what[:200]}" for who, what in recent[-6:]
    ) or "(nothing yet)"
    prompt = _CLASSIFY_PROMPT.format(
        bot=bot, recent=lines, speaker=speaker or "someone", text=text[:500],
    )
    try:
        answer = await openai.cheap_completion(
            prompt, max_tokens=3, temperature=0.0, chat_id=chat_id,
        )
    except Exception as exc:                      # pragma: no cover - defensive
        log.info("addressed classifier failed in %s: %s", chat_id, exc)
        return False
    return _parse_yes(answer)


async def wants_reply(
    rt, chat_id: int, *, speaker: str | None, text: str, memory_enabled: bool,
    user_id: int | None = None, bot_name: str = BOT_NAME, bot_word: bool = True,
) -> bool:
    """Does this un-named, un-replied message want the bot to answer?"""
    stripped = (text or "").strip()
    next_line = _is_next_line(chat_id)
    # His turn, but only while it is still the next line: later than that,
    # whoever he answered may be talking to someone else, and re-arming on
    # every reply made this a chain that answered everything they typed.
    if (
        stripped and next_line and not _AT_SOMEONE_RE.match(stripped)
        and is_his_turn(chat_id, user_id)
    ):
        return True
    verdict = quick_verdict(
        text, in_conversation=in_conversation(chat_id), next_line=next_line,
        bot_word=bot_word,
    )
    if verdict is not None:
        return verdict
    recent: list[tuple[str, str]] = []
    if memory_enabled:
        try:
            rows = await rt.memory.recent_messages(chat_id, _WINDOW_MESSAGES)
        except Exception as exc:                  # pragma: no cover - defensive
            log.info("addressed: recent_messages failed in %s: %s", chat_id, exc)
            rows = []
        for m in rows:
            who = bot_name if m.role == "assistant" else (m.author_name or "someone")
            recent.append((who, m.content))
    hit = await classify(
        rt.openai, speaker=speaker or "someone", text=text, recent=recent,
        chat_id=chat_id, bot=bot_name,
    )
    log.debug("addressed classifier in %s: %r -> %s", chat_id, text[:60], hit)
    return hit
