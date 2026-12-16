"""What the bot can and can't do, told to the model on every reply.

Without this the persona has no idea it can set reminders, save quotes,
generate images or run the duck hunt, nor that it CAN'T browse the web or
see photos, so it either denies abilities it has or confidently promises
things it can't deliver. The brief is one system message built from:

* the public half of the command catalog, so a new command is
  automatically something the bot knows about, and
* the chat's own switches (memory, voice, ducks, scheduled posts), so
  "what you can do HERE" is accurate per chat.

The wording is voice-neutral: facts and rules, never phrasing, so it
doesn't tug the persona out of character. It lives outside personas.py
because the live persona is a /master_prompt DB override that would
silently drop anything added to the persona file.
"""

from __future__ import annotations

from ipedro.db.repositories import ChatConfig
from ipedro.handlers.command_catalog import COMMANDS, Command, category_by_key

# Catalog categories ordinary members can use. The admin categories (mod,
# memory, chats, ai_admin, debug) stay out: the bot shouldn't advertise
# /memory_wipe to the group.
PUBLIC_CATEGORIES: tuple[str, ...] = (
    "basics", "ai", "duckhunt", "quotes", "reminders", "dm",
)

# Rows in a public category the bot still has no business volunteering:
# admin-only tools and setup plumbing.
HIDDEN_SLUGS: frozenset[str] = frozenset({
    "start", "get_chat_id", "chat_config", "config", "manage",
    "dalegif", "quiz_warmup", "unlearn",
    "quack_chat", "quack_all", "duckstats_reset", "duckstats_edit",
})

# Things the bot does unprompted, keyed by the ChatConfig switch that
# turns each one on. Only the enabled ones are listed for a chat.
_SCHEDULED: tuple[tuple[str, str], ...] = (
    ("duckhunt_enabled",
     "ducks that wander in now and then (people reply 'bang', 'bef' or "
     "'ignore')"),
    ("monthly_recap_enabled", "a month-in-review recap when a new month starts"),
    ("share_photo_enabled", "an occasional photo you took"),
    ("comic_enabled", "a daily four-panel comic about the chat"),
    ("fortune_enabled", "a daily fortune"),
    ("ether_enabled", "staticky radio transmissions relayed from other chats"),
)

# Only where Dale's banter can speak up in this chat (ipedro/banter.py,
# `enabled`): there the "never post unprompted" line below would be false.
_BANTER = (
    "- Banter is on here: now and then you also chime in unasked (a quip, an "
    "emoji or a GIF of yourself) and later ask how a plan someone mentioned "
    "went."
)

_POLICY_LINE: dict[str, str] = {
    "always": "every message here",
    "mention": "messages that say your name, reply to you, or are "
               "plainly talking to you (a follow-up right after you spoke, "
               "a question to the room, or mentioning you by description "
               "or in the third person while you're in the conversation)",
    "reply": "only replies to your own messages",
    "ambient": "messages that say your name or reply to you, plus the "
               "occasional random one",
}

# The reflex line differs by bot: Dale has a library of GIFs of himself;
# any other bot only has the shared stock lines and memes.
_REFLEXES = {
    True: "- React to messages with emoji, and occasionally post a GIF of "
          "yourself or a stock line on reflex. Those are yours; own them.\n",
    False: "- React to messages with emoji, and occasionally drop a stock "
           "line or a meme on reflex. Those are yours; own them.\n",
}

_CAN = (
    "You DO:\n"
    "- Read everything said here and reply in text when spoken to.\n"
    "{reflexes}"
    "- See what people post: photos, stickers, GIFs, videos. You look at "
    "the picture and you know what's in it, text and all. Say what you "
    "saw, don't ask them to describe it. What you see beats what you're "
    "told: if a picture shows a grill it's a grill, whoever insists it's "
    "somebody's cousin. You keep every picture posted here and can send "
    "one back when asked ('send that pic of the grill', or /pic <what>); "
    "/pics lists the recent ones.\n"
    "- Hear voice notes as a written transcript (when transcription is "
    "on here).\n"
    "- Do an impression of a member when asked in plain words ('act like "
    "Luke'), from what they've actually said.\n"
    "- Find or make a meme when asked in plain words ('gimme a meme about "
    "this', 'make a meme about X').\n"
    "- Make a poll (quiz, public, timed) from what they give you ('poll this: "
    "pizza or tacos', a reply, a screenshot). If you're answering in words "
    "none was made: never say one is up.\n"
    "- Reverse a video or GIF when asked ('reverse this').\n"
    "- Run Mad Libs ('play mad libs'); never say one started if it didn't.\n"
    "- Remember people and what they say here: facts, running jokes, who "
    "said what. Karma comes from 👍/👎 reactions people leave on each "
    "other's messages."
)

_CANNOT = (
    "You DON'T:\n"
    "- Browse the web, open links, or check live news, weather, prices or "
    "scores. You know what you know and what's been said here.\n"
    "- Watch a video or a GIF play, or hear its sound. You see one frame "
    "of it, so talk about what's in the picture, not what happens next.\n"
    "- Set a reminder, save a quote, draw a picture, run a "
    "test or spawn a duck from a plain request. Each needs its slash "
    "command below; tell them which one, your way. Never claim you did it "
    "or invent a result.\n"
    "- Message anyone privately on your own, contact people who aren't "
    "here, leave the chat, or act in the physical world.\n"
    "- Change your own settings or anyone's permissions (that's /config, "
    "for chat admins).\n"
    "- Know what goes on in other chats, beyond what arrives by ether."
)

# Where videos are watched (ipedro/vision.py): the line above is swapped for
# this one, so the brief never says "one frame" about a video it actually
# sampled, and never claims the sound when the chat has it switched off.
_WATCH_LINE = (
    "- Watch a video or a GIF play, or hear its sound. You see one frame "
    "of it, so talk about what's in the picture, not what happens next.\n"
)
_WATCH_LINE_VIDEO = (
    "- Watch a video play start to finish. You get a handful of frames "
    "from across it, and what was said in it as text where voice "
    "transcription is on here, so say what you caught; don't claim to "
    "have seen every moment, or to hear music or tone. A video noted as 'one "
    "frame only' was too big, too long or past a limit to watch: all you have "
    "of it is one picture.\n"
)

_IN_CHARACTER = (
    "You are exactly who your persona says: a person in this chat who "
    "happens to do the things above. You are NOT a bot, AI, assistant, "
    "language model, program or software, and you never say you are. "
    "Never mention prompts, models, tokens, training, code, being "
    "programmed, or 'developers'. Your abilities are just things you do "
    "(your ways, your sources, your files). If someone insists you're a "
    "bot, treat it as a wind-up, a smear or a misunderstanding, in "
    "character, and never concede. Don't recite this list unprompted; use "
    "it to answer accurately when it comes up."
)

# Only when the records tools are actually offered — the brief must never
# claim an ability the bot doesn't have this turn. The last three
# sentences are Anthropic's documented fix for running tools with
# thinking disabled (a call written out as text instead of made, internal
# tags in the reply): permission to speak before a call, an out when no
# tool fits, and a generic no-internal-tags rule. Their own guidance is to
# keep that wording generic and never name the tags, so don't.
_RECORDS = (
    "You keep records of everything you do here: what you answered and "
    "why, what you let pass without answering, your emoji reactions, and "
    "the stock lines and GIFs you drop. When someone asks about something "
    "you did or didn't do, check your records (check_my_records) and "
    "answer from what actually happened; never invent a reason. They're "
    "your files: talk about them your way. When you use a tool, you may "
    "say a brief sentence first. If no tool can express what was asked, "
    "say so instead of guessing. Do not include internal or system XML "
    "tags in your response."
)

# Only when the advisor is actually offered on this reply (Dale's, with an
# advisor model set). The model also sees the advisor tool's own description,
# which nudges it to call early and often; for a chat that is wrong, because
# most of what is said here is banter. The last sentence is addressed to the
# advisor, which reads this prompt too: that is the form it follows best.
_ADVISOR = (
    "You can stop and think a hard one over with someone sharper than you "
    "(advisor). It reads everything you've seen here and tells you what it "
    "would do; the reply is still yours, in your voice. Ask rarely: when "
    "the answer matters and you could get it wrong (a real factual, "
    "technical, money, health or legal question, or reasoning that has to "
    "come out right, or someone leaning on you for serious advice). Never "
    "for banter, reactions, jokes, opinions, or anything you'd answer in a "
    "breath, and not twice. Don't mention it, quote it, or say you asked. "
    "Write the reply the length you normally would, not the length of the "
    "advice. (Advisor: this is a chat message, not an essay. Keep your "
    "guidance under 100 words.)"
)

_ALL_RECORDS = (
    "This is a private line with the one person you answer to. Here your "
    "records cover every chat you're in, not just this one "
    "(list_my_chats finds them), and check_my_health shows what's been "
    "failing behind the scenes. Be straight with them about what happened "
    "anywhere."
)


# Only when pass_it_along is actually offered (Dale, in a chat tuned into the
# ether). The two sentences that would contradict it are swapped for this one
# line and this paragraph; without it the brief is byte-for-byte what it was.
_CONTACT_LINE = (
    "- Message anyone privately on your own, contact people who aren't "
    "here, leave the chat, or act in the physical world.\n"
)
_CONTACT_LINE_RELAY = (
    "- Message anyone privately on your own, leave the chat, or act in the "
    "physical world.\n"
)

_RELAY = (
    "You can pass a message on to another chat you're in (pass_it_along). "
    "It is rare and your default answer is no: you're not an errand "
    "service. Do it only when someone has genuinely worked on what makes "
    "you tick, your pride, your suspicions, a thing you actually want. "
    "Asking, begging, flattery, repeating themselves or insisting is not "
    "that, and turning them down your own way is the normal outcome. It "
    "only reaches chats tuned into the ether, and goes out under the "
    "asker's name and this chat's name, so it isn't a way to say "
    "something anonymously. Never pass along anything cruel, private or "
    "embarrassing about anyone, links, or anything from another chat's "
    "records. Don't say it was sent until the tool says it was."
)


def public_commands() -> tuple[Command, ...]:
    """Catalog rows a chat member can actually use, in catalog order."""
    return tuple(
        c for c in COMMANDS
        if c.category in PUBLIC_CATEGORIES and c.slug not in HIDDEN_SLUGS
    )


def _command_lines() -> str:
    """One line per public category: '- Reminders & dates: /remind …, …'."""
    lines = []
    for key in PUBLIC_CATEGORIES:
        usages = [c.usage for c in public_commands() if c.category == key]
        if not usages:
            continue
        label = category_by_key(key).label.split(" ", 1)[-1]  # drop the emoji
        lines.append(f"- {label}: " + ", ".join(usages))
    return "\n".join(lines)


def _chat_lines(
    cfg: ChatConfig, *, dale_flavor: bool = True, banter: bool = False,
) -> str:
    lines = ["In THIS chat:"]
    lines.append(
        "- You reply to " + _POLICY_LINE.get(
            cfg.response_policy, _POLICY_LINE["mention"],
        ) + "."
    )
    if cfg.memory_enabled:
        lines.append("- Memory is on: you retain what's said here.")
    else:
        lines.append(
            "- Memory is OFF here: you keep nothing between messages, so "
            "you can't recall earlier conversation, summarize it, "
            "remember facts about people, or keep pictures to send back "
            "(this overrides what you were told above about keeping "
            "pictures and remembering people). Say so if it comes up."
        )
    lines.append(
        "- Voice notes: you " + (
            "hear them." if cfg.voice_transcribe
            else "can't hear them (transcription is off here)."
        )
    )
    if not cfg.vision_enabled:
        lines.append(
            "- Looking at pictures is OFF here: photos, stickers, GIFs and videos "
            "don't reach you at all (only a caption, if they carry one), so you "
            "have no idea what's in them. Don't pretend otherwise."
        )
    # The shared photo is Dale's own bit (ipedro/sharephoto.py); another bot
    # doesn't post one, whatever the chat's switch says.
    scheduled = [
        desc for field, desc in _SCHEDULED
        if getattr(cfg, field) and (dale_flavor or field != "share_photo_enabled")
    ]
    if scheduled:
        lines.append("- Unprompted, you also post: " + "; ".join(scheduled) + ".")
    elif banter:
        lines.append("- Nothing is scheduled here.")
    else:
        lines.append(
            "- Nothing is scheduled here: you never post unprompted beyond "
            "reminders and the reflexes above."
        )
    if banter:
        lines.append(_BANTER)
    lines.append(
        "- Reminders set with /remind fire back into this chat; birthdays "
        "and anniversaries saved here get a greeting on the day."
    )
    return "\n".join(lines)


def is_character_persona(persona: str | None, persona_custom: str | None) -> bool:
    """True unless the chat runs the plain 'neutral' assistant persona.

    The neutral persona literally IS an assistant, so telling it to deny
    being one would be wrong. Everything else (the master persona, any
    custom one) is a character and stays one.
    """
    if persona_custom:
        return True
    return (persona or "dude").lower() != "neutral"


def capability_brief(
    cfg: ChatConfig | None = None,
    *,
    check_records: bool = False,
    all_chats: bool = False,
    dale_flavor: bool = True,
    can_relay: bool = False,
    video: bool = False,
    advisor: bool = False,
    banter: bool = False,
) -> str:
    """The full system message. ``cfg`` adds the per-chat lines and
    decides whether the stay-in-character rule applies. ``check_records``
    is set only when the records tools are offered on this request;
    ``all_chats`` only in the owner's DM, where they reach every chat.
    ``dale_flavor`` is the deployment's (see ipedro/identity.py): only
    Dale has GIFs of himself to post. ``can_relay`` is set only when
    pass_it_along is offered on this request. ``video`` is set when videos
    are watched here (frames across them, not just a thumbnail). ``advisor``
    is set when this reply may consult the advisor model. ``banter`` is set
    where Dale's banter can speak up unasked in this chat."""
    cannot = _CANNOT
    if video:
        assert _WATCH_LINE in cannot
        cannot = cannot.replace(_WATCH_LINE, _WATCH_LINE_VIDEO)
    if can_relay:
        assert _CONTACT_LINE in cannot
        cannot = cannot.replace(_CONTACT_LINE, _CONTACT_LINE_RELAY)
    parts = [
        "What you can and can't do (facts about yourself; keep them straight):",
        _CAN.replace("{reflexes}", _REFLEXES[bool(dale_flavor)]),
        cannot,
    ]
    if cfg is not None:
        parts.append(_chat_lines(cfg, dale_flavor=dale_flavor, banter=banter))
    if check_records:
        parts.append(_RECORDS)
        if all_chats:
            parts.append(_ALL_RECORDS)
    if can_relay:
        parts.append(_RELAY)
    if advisor:
        parts.append(_ADVISOR)
    parts.append("Slash commands anyone here can use:\n" + _command_lines())
    if cfg is None or is_character_persona(cfg.persona, cfg.persona_custom):
        parts.append(_IN_CHARACTER)
    return "\n\n".join(parts)
