"""Dale keeps the owner's bits in groups, banter on or off.

The legacy chain in the chat handler (the automod table, the kys bit, "thanks
dale", the emoji reflex, cat facts, the ambient GIF, the credit lines) answers
a message the same way for every bot in every chat: Dale in a group or a
supergroup too, whatever his banter flag, his memory flag or `rt.dale_social`
say. A version of the Dale group work switched most of it off for him there;
these drive the real `on_message` handler and hold Dale (`rt.dale_social`) to
what the same message gets from the same bot without it.

Banter takes over one thing only: what Dale does with an UNINVITED group
message once every bit has had its turn. On, it stands in for what the
ambient roll leads to (the roll itself, and the credit line after a miss, stay
main's); off, that roll runs as it always did.
"""

from __future__ import annotations

import random
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from ipedro import (
    addressed, banter, bot_messages, chat_policy, dale_gifs, gif_reaction, madlibs,
    ratelimit,
)
from ipedro.automod_types import DaleGif, MediaResponse
from ipedro.duckhunt.service import PendingBefChallenge
from ipedro.handlers import chat
from ipedro.handlers.automod_bits import _AUTOMOD_TRIGGERS, _KYS_LINES
from ipedro.memory.context_builder import BuiltContext
from ipedro.prompts import CAT_FACT_PROMPT
from tests.test_automod import _SAMPLES
from tests.test_reply_context import _bare, _from

BOT_ID = 1                      # what the test runtime's bot.me() says
CLASSIFIER = "A group chat has a member named"
AI = "AI-REPLY"
GROUPS = ("group", "supergroup")
PLAIN = "anyone know a plumber"

BANTER = [pytest.param(False, id="banter-off"), pytest.param(True, id="banter-on")]
# Every way a group can be set up to hear room chatter. The ambient roll is
# forced: "hit" is the roll that would have sent an AI reply, "miss" not.
POLICIES = [
    pytest.param(dict(policy="mention"), id="mention"),
    pytest.param(dict(policy="ambient", roll="hit"), id="ambient-hit"),
    pytest.param(dict(policy="ambient", roll="miss"), id="ambient-miss"),
    pytest.param(dict(policy="reply"), id="reply"),
    pytest.param(dict(policy="always"), id="always"),
]


@pytest.fixture(autouse=True)
def _fresh():
    madlibs.reset()
    ratelimit.LIMITER.reset()
    yield
    madlibs.reset()
    ratelimit.LIMITER.reset()


class Played(SimpleNamespace):
    """What one message did: `events` (what went out, as (kind, text)), the
    model `calls`, memory writes, and `consider` (banter's mock)."""

    @property
    def said(self):
        return [text for kind, text in self.events if kind in ("reply", "answer")]

    def outcome(self):
        return (self.events, self.calls, self.recorded)


def _stub(result=None):
    """An async stand-in that counts its awaits. Not an AsyncMock: the table
    tests run the handler thousands of times and those are slow to build."""
    async def stub(*a, **k):
        stub.awaits += 1
        return result
    stub.awaits = 0
    return stub


_HANDLERS: dict[tuple[bool, bool], tuple[SimpleNamespace, object]] = {}


def _handler_for(social, companion):
    """The chat handler and its runtime for one kind of bot, built once.

    Building the router is most of what a run costs, and it keeps nothing
    between messages but who the bot is: `play` refills the runtime (what
    `_rt_with` in tests/test_captcha_intercept.py builds, from stubs)."""
    key = (social, companion)
    if key not in _HANDLERS:
        settings = SimpleNamespace(admin_ids=frozenset(), context_max_tokens=6000,
                                   tzinfo=timezone.utc)
        if companion:
            settings.bot_name, settings.bot_aliases = "Hank", "hank"
            settings.bot_flavor, settings.manages_bots = "plain", False
        rt = SimpleNamespace(settings=settings, dale_social=social)
        handler = next(h.callback for h in chat.build_router(rt).observers["message"].handlers
                       if h.callback.__name__ == "on_message")
        _HANDLERS[key] = (rt, handler)
    return _HANDLERS[key]


def _refill(rt, cfg):
    rt.bot = SimpleNamespace(me=_stub(SimpleNamespace(id=BOT_ID, username="botname")),
                             send_chat_action=_stub())
    rt.db = SimpleNamespace(fetchrow=_stub(), fetchval=_stub(0), execute=_stub("OK"),
                            fetch=_stub([]))
    rt.chats = SimpleNamespace(upsert_chat=_stub(), get_config=_stub(cfg),
                               upsert_default_config=_stub(cfg))
    rt.users = SimpleNamespace(upsert_user=_stub())
    rt.memory = SimpleNamespace(record_message=_stub())
    rt.activity = SimpleNamespace(log=_stub())


async def play(
    monkeypatch, text, *, social=True, chat_type="group", policy="mention",
    prob=0.03, roll=None, banter_on=False, memory=True, to=None, companion=False,
    react=0.0, gif=0.0, credit=0.0, gif_lands=False, consider=False, challenge=None,
):
    """Run the real chat handler on one message.

    to        None (nobody in particular), "named" (his name opens it) or
              "bot" (a reply to one of his messages)
    roll      None, "hit" or "miss": what the ambient chance roll comes up as
    react, gif, credit   the dice of the emoji reflex, the ambient GIF and
              the credit lines (0.0 never, 1.0 always)
    gif_lands whether the ambient GIF, once rolled, finds one that fits
    consider  what banter.consider returns (an exception: what it raises)
    challenge None, "own" (the sender owes a captcha in this chat, duck hunt
              on) or "theirs" (somebody else's, whose prompt is the message
              `to="bot"` replies to)
    """
    random.seed(1234)
    addressed.reset()           # nobody has spoken here yet
    bot_messages.reset_buffer()
    gif_reaction.forget_state()
    dale_gifs.forget_state()
    events: list[tuple[str, str]] = []
    calls = {"chat": 0, "classifier": 0, "cheap": [], "gif_rolled": 0}

    cfg = SimpleNamespace(
        chat_id=42, response_policy=policy, ambient_probability=prob,
        memory_enabled=memory, automod_enabled=True, banter_enabled=banter_on,
        duckhunt_enabled=False, voice_transcribe=False, vision_enabled=False,
        persona="dude", persona_custom=None, confessions_enabled=False,
        monthly_recap_enabled=False, share_photo_enabled=False, comic_enabled=False,
        fortune_enabled=False, ether_enabled=False,
    )
    rt, handler = _handler_for(social, companion)
    _refill(rt, cfg)
    if challenge:
        cfg.duckhunt_enabled = True
        pending = PendingBefChallenge(
            chat_id=42, user_id=7 if challenge == "own" else 999, challenge="RMY4X",
            kind="captcha", prompt_message_id=55, created_at=datetime.now(timezone.utc),
        )
        rt.duckhunt = SimpleNamespace(
            find_bef_challenge_by_prompt=_stub(pending if challenge == "theirs" else None),
            get_bef_challenge=_stub(pending if challenge == "own" else None),
            clear_bef_challenge=_stub(), claim_bef_challenge=_stub(True),
            active_duck=_stub(None),
        )

    async def _chat(*a, **k):
        calls["chat"] += 1
        return AI

    async def _cheap_completion(prompt, *a, **k):
        if prompt.startswith(CLASSIFIER):
            calls["classifier"] += 1
            return "NO"
        calls["cheap"].append(prompt)
        return "a dubious cat fact: cats purr"

    async def _react(**kw):
        events.append(("reaction", str(kw["reaction"])))

    rt.openai = SimpleNamespace(chat=_chat, cheap_completion=_cheap_completion,
                                supports_tools=False)
    rt.bot.set_message_reaction = _react

    monkeypatch.setattr(chat, "_REACT_PROBABILITY", react)
    monkeypatch.setattr(chat, "_DALE_GIF_PROBABILITY", gif)
    monkeypatch.setattr(chat, "_CREDIT_PROBABILITY", credit)
    if roll is not None:
        monkeypatch.setattr(chat_policy, "random", SimpleNamespace(
            random=lambda: 0.0 if roll == "hit" else 0.99))

    async def fake_ambient(rt_, msg_, typed_):
        calls["gif_rolled"] += 1
        if gif_lands:
            events.append(("ambient_gif", typed_))
        return gif_lands

    async def fake_send_random(db, msg_, tag, *, caption=None, fallback=None, pace=False):
        events.append(("dale_gif", f"{tag}|{caption or ''}|{fallback or ''}"))
        return True

    async def fake_build(**kwargs):
        return BuiltContext(messages=[{"role": "user", "content": "x"}], tokens=1)

    monkeypatch.setattr(gif_reaction, "ambient", fake_ambient)
    monkeypatch.setattr(dale_gifs, "send_random", fake_send_random)
    monkeypatch.setattr(chat, "build_context", fake_build)
    monkeypatch.setattr(chat, "maybe_summarize", _stub())
    monkeypatch.setattr(chat, "resolve_impersonation", _stub())
    monkeypatch.setattr(chat, "fetch_automod_media", _stub(b"IMG"))
    failing = isinstance(consider, Exception)
    consider_mock = AsyncMock(side_effect=consider if failing else None,
                              return_value=None if failing else consider)
    monkeypatch.setattr(banter, "consider", consider_mock)

    name = "hank" if companion else "dale"
    reply_to = None
    if to == "bot":
        reply_to = _bare(text="an earlier line of his", from_user=_from(BOT_ID, "Bot", True))
    # The message `_msg` (tests/test_captcha_intercept.py) builds, sent in `chat_type`.
    msg = SimpleNamespace(
        chat=SimpleNamespace(id=42, type=chat_type, title="t"),
        from_user=SimpleNamespace(id=7, is_bot=False, username="u", first_name="U",
                                  last_name=None),
        text=f"{name} {text}" if to == "named" else text, caption=None, voice=None,
        message_id=100, entities=None, photo=None, sticker=None, animation=None,
        video=None, video_note=None, document=None, audio=None,
        reply_to_message=reply_to, quote=None,
    )
    next_id = [100]

    def sender(kind):
        async def send(*a, **k):
            next_id[0] += 1
            if kind in ("reply_photo", "reply_animation"):
                events.append((kind, k.get("caption") or ""))
            else:
                events.append((kind, str(a[0])))
            return SimpleNamespace(message_id=next_id[0])
        return send

    for kind in ("reply", "answer", "reply_photo", "reply_animation"):
        setattr(msg, kind, sender(kind))

    await handler(msg)
    return Played(events=events, calls=calls, consider=consider_mock, rt=rt, msg=msg,
                  recorded=rt.memory.record_message.awaits)


async def both(monkeypatch, text, **kw):
    """The same message to Dale and to the same bot without `dale_social`."""
    return (await play(monkeypatch, text, social=True, **kw),
            await play(monkeypatch, text, social=False, **kw))


def row_for(sample):
    """The response of the first row this sample triggers (the one that answers)."""
    for pattern, response in _AUTOMOD_TRIGGERS:
        if pattern.search(sample):
            return response
    raise AssertionError(sample)


def is_the_row(sample, events):
    """Did exactly this sample's row answer, in its own form?"""
    response = row_for(sample)
    if len(events) != 1:
        return False
    kind, text = events[0]
    if isinstance(response, DaleGif):
        return kind == "dale_gif" and text.startswith(f"{response.tag}|")
    if isinstance(response, MediaResponse):
        wanted = "reply_animation" if response.kind == "gif" else "reply_photo"
        return kind == wanted and text == response.caption
    lines = (response,) if isinstance(response, str) else response
    return kind == "reply" and text in lines


# ── the automod table and the kys bit, every row ─────────────────────────────

def test_the_samples_cover_every_kind_of_row():
    kinds = set()
    for response in map(row_for, _SAMPLES.values()):
        if isinstance(response, DaleGif):
            kinds.add("dale gif")
        elif isinstance(response, MediaResponse):
            kinds.add(f"meme {response.kind}")
        else:
            lines = (response,) if isinstance(response, str) else response
            kinds.add("long" if any(len(t) > 220 or "\n" in t for t in lines) else "one-liner")
    assert kinds == {"dale gif", "meme photo", "meme gif", "long", "one-liner"}


@pytest.mark.parametrize("banter_on", BANTER)
@pytest.mark.parametrize("scenario", POLICIES)
@pytest.mark.parametrize("chat_type", GROUPS)
async def test_every_table_row_answers_dale_in_a_group_as_it_answers_anyone(
    monkeypatch, chat_type, scenario, banter_on,
):
    for sample in _SAMPLES.values():
        dale, other = await both(monkeypatch, sample, chat_type=chat_type,
                                 banter_on=banter_on, **scenario)
        assert dale.outcome() == other.outcome(), sample
        dale.consider.assert_not_awaited()
        if scenario["policy"] != "always":
            # Room chatter: the row itself, and nothing else.
            assert is_the_row(sample, dale.events), (sample, dale.events)
            assert dale.calls["chat"] == 0 and dale.calls["classifier"] == 0, sample


@pytest.mark.parametrize("banter_on", BANTER)
async def test_every_table_row_answers_with_memory_off_too(monkeypatch, banter_on):
    for sample in _SAMPLES.values():
        dale, other = await both(monkeypatch, sample, memory=False, banter_on=banter_on)
        assert dale.outcome() == other.outcome(), sample
        assert is_the_row(sample, dale.events), (sample, dale.events)
        dale.consider.assert_not_awaited()


@pytest.mark.parametrize("scenario", [
    pytest.param(dict(policy="mention", to="named"), id="named"),
    pytest.param(dict(policy="mention", to="bot"), id="reply-to-him"),
    pytest.param(dict(policy="commands"), id="commands"),
])
async def test_rows_stay_out_of_a_message_to_him_for_dale_as_for_anyone(monkeypatch, scenario):
    """Aimed at him, only the kys row may answer, for every bot alike."""
    for sample in list(_SAMPLES.values())[::4]:
        dale, other = await both(monkeypatch, sample, banter_on=True, **scenario)
        assert dale.outcome() == other.outcome(), sample
        assert not any(kind in ("dale_gif", "reply_photo", "reply_animation")
                       for kind, _ in dale.events), sample
        dale.consider.assert_not_awaited()


KYS = ["kys", "i want to kill myself", "kill my self", "neck myself"]


@pytest.mark.parametrize("banter_on", BANTER)
@pytest.mark.parametrize("scenario", POLICIES)
@pytest.mark.parametrize("chat_type", GROUPS)
@pytest.mark.parametrize("text", KYS)
async def test_the_kys_bit_answers_dale_s_groups(monkeypatch, text, chat_type, scenario, banter_on):
    dale, other = await both(monkeypatch, text, chat_type=chat_type,
                             banter_on=banter_on, **scenario)
    assert dale.outcome() == other.outcome()
    assert len(dale.events) == 1 and dale.said[0] in _KYS_LINES, dale.events
    assert dale.calls["chat"] == 0
    dale.consider.assert_not_awaited()


@pytest.mark.parametrize("to", ["named", "bot"])
@pytest.mark.parametrize("chat_type", GROUPS)
@pytest.mark.parametrize("text", KYS)
async def test_the_kys_bit_answers_what_is_said_to_him_too(monkeypatch, text, chat_type, to):
    """Named or replied to, as it always has (the distress gate makes way)."""
    dale, other = await both(monkeypatch, text, chat_type=chat_type, to=to, banter_on=True)
    assert dale.outcome() == other.outcome()
    assert dale.said and dale.said[0] in _KYS_LINES, dale.events
    assert dale.calls["chat"] == 0


@pytest.mark.parametrize("text", KYS)
async def test_the_kys_bit_answers_in_a_dm(monkeypatch, text):
    dale, other = await both(monkeypatch, text, chat_type="private", policy="always")
    assert dale.outcome() == other.outcome()
    assert len(dale.said) == 1 and dale.said[0] in _KYS_LINES, dale.events


# ── "thanks dale" ────────────────────────────────────────────────────────────

THANKS = ["thanks dale", "thank you pedro", "dale thanks", "thanks rusty, why tho?"]


@pytest.mark.parametrize("banter_on", BANTER)
@pytest.mark.parametrize("scenario", POLICIES)
@pytest.mark.parametrize("chat_type", GROUPS)
@pytest.mark.parametrize("text", THANKS)
async def test_the_thanks_line_answers_dale_s_groups(monkeypatch, text, chat_type, scenario, banter_on):
    dale, other = await both(monkeypatch, text, chat_type=chat_type,
                             banter_on=banter_on, **scenario)
    assert dale.outcome() == other.outcome()
    assert dale.events == [("reply", dale.said[0])]
    assert dale.said[0] in chat._THANKS_PEDRO_LINES
    assert dale.calls["chat"] == 0 and dale.calls["classifier"] == 0
    dale.consider.assert_not_awaited()


# ── a duck-hunt answer comes first ───────────────────────────────────────────

OWED = [
    pytest.param("thanks dale", None, id="thanks"),
    pytest.param("kys", "named", id="kys"),
    pytest.param("my cat is so fat", "named", id="cat"),
    pytest.param("RMY4X", "named", id="named-answer"),
    pytest.param("anyone know a plumber", "named", id="question"),
]


@pytest.mark.parametrize("banter_on", BANTER)
@pytest.mark.parametrize("chat_type", GROUPS)
@pytest.mark.parametrize("text, to", OWED)
async def test_a_member_who_owes_a_captcha_is_judged_even_naming_dale(
    monkeypatch, text, to, chat_type, banter_on,
):
    """While a member owes a duck-hunt answer, whatever they type is the
    answer, before every bit and every reply, his name or not: a version of
    the Dale group work let a message naming him skip the judge, so "thanks
    dale" got the thanks line and "dale RMY4X" a paid reply."""
    dale, other = await both(monkeypatch, text, to=to, chat_type=chat_type,
                             banter_on=banter_on, challenge="own")
    assert dale.outcome() == other.outcome()
    assert dale.events == [("reply", "Not quite. Try again.")]
    assert dale.calls["chat"] == 0 and dale.calls["classifier"] == 0
    assert dale.rt.duckhunt.get_bef_challenge.awaits == 1
    dale.consider.assert_not_awaited()


@pytest.mark.parametrize("chat_type", GROUPS)
async def test_the_right_answer_naming_nobody_still_clears_it(monkeypatch, chat_type):
    dale, other = await both(monkeypatch, "RMY4X", chat_type=chat_type, challenge="own")
    assert dale.outcome() == other.outcome()
    assert dale.events == [("reply", "OK, you may try `bef` again.")]


@pytest.mark.parametrize("chat_type", GROUPS)
async def test_answering_someone_else_s_prompt_naming_dale_is_a_try_at_their_duck(
    monkeypatch, chat_type,
):
    tries = []

    async def attempt_steal(rt, msg, challenge):
        tries.append((msg.text, challenge.user_id))
        return True

    monkeypatch.setattr(chat, "attempt_steal", attempt_steal)
    for social in (True, False):
        got = await play(monkeypatch, "dale RMY4X", social=social, to="bot",
                         chat_type=chat_type, banter_on=True, challenge="theirs")
        assert got.events == [] and got.calls["chat"] == 0
        got.consider.assert_not_awaited()
    assert tries == [("dale RMY4X", 999)] * 2


# ── cat facts ────────────────────────────────────────────────────────────────

CATS = [
    pytest.param("dale i love my cat", "group", "mention", id="named-group"),
    pytest.param("dale i love my cat", "supergroup", "mention", id="named-supergroup"),
    pytest.param("i love my cat", "group", "mention", id="unnamed-group"),
    pytest.param("i love my cat", "supergroup", "ambient", id="unnamed-supergroup"),
    pytest.param("i love my cat", "private", "always", id="dm"),
    pytest.param("dale i love my cat", "private", "always", id="named-dm"),
    pytest.param("look at this kitten", "group", "always", id="always-group"),
]


@pytest.mark.parametrize("banter_on", BANTER)
@pytest.mark.parametrize("text, chat_type, policy", CATS)
async def test_a_cat_mention_is_a_cat_fact_for_dale(monkeypatch, text, chat_type, policy, banter_on):
    dale, other = await both(monkeypatch, text, chat_type=chat_type, policy=policy,
                             banter_on=banter_on)
    assert dale.outcome() == other.outcome()
    assert dale.calls["cheap"] == [CAT_FACT_PROMPT]
    assert len(dale.events) == 1 and dale.events[0][0] == "reply"
    assert dale.calls["chat"] == 0
    dale.consider.assert_not_awaited()


@pytest.mark.parametrize("text, chat_type, policy", CATS)
async def test_a_cat_mention_is_a_cat_fact_for_a_companion_bot(monkeypatch, text, chat_type, policy):
    got = await play(monkeypatch, text.replace("dale ", "hank "), companion=True,
                     social=False, chat_type=chat_type, policy=policy)
    assert got.calls["cheap"] == [CAT_FACT_PROMPT]
    assert len(got.events) == 1 and got.events[0][0] == "reply"
    assert got.calls["chat"] == 0


# ── the emoji reflex, the ambient GIF and the credit lines ───────────────────

@pytest.mark.parametrize("banter_on", BANTER)
@pytest.mark.parametrize("chat_type", GROUPS)
async def test_the_emoji_reflex_fires_for_dale_in_a_group(monkeypatch, chat_type, banter_on):
    dale, other = await both(monkeypatch, PLAIN, chat_type=chat_type, react=1.0,
                             banter_on=banter_on)
    assert dale.outcome() == other.outcome()
    assert [kind for kind, _ in dale.events] == ["reaction"]


async def test_a_reaction_does_not_end_the_message_so_banter_still_has_its_turn(monkeypatch):
    """The reflex never returned: on main the message went on to the ambient
    step after it. That step is banter's when banter is on."""
    got = await play(monkeypatch, PLAIN, react=1.0, banter_on=True)
    assert [kind for kind, _ in got.events] == ["reaction"]
    got.consider.assert_awaited_once()


@pytest.mark.parametrize("banter_on", BANTER)
@pytest.mark.parametrize("scenario", POLICIES[:4])           # 'always' never rolls one
@pytest.mark.parametrize("chat_type", GROUPS)
async def test_the_ambient_gif_lands_for_dale_in_a_group(monkeypatch, chat_type, scenario, banter_on):
    dale, other = await both(monkeypatch, PLAIN, chat_type=chat_type, gif=1.0,
                             gif_lands=True, banter_on=banter_on, **scenario)
    assert dale.outcome() == other.outcome()
    assert dale.events == [("ambient_gif", PLAIN)]
    assert dale.calls["chat"] == 0
    dale.consider.assert_not_awaited()          # the GIF took the message


async def test_a_gif_that_finds_nothing_leaves_the_message_to_the_ambient_step(monkeypatch):
    off = await play(monkeypatch, PLAIN, policy="ambient", roll="hit", gif=1.0)
    assert off.calls["gif_rolled"] == 1 and off.said == [AI]
    on = await play(monkeypatch, PLAIN, policy="ambient", roll="hit", gif=1.0, banter_on=True)
    assert on.calls["gif_rolled"] == 1 and on.events == [] and on.calls["chat"] == 0
    on.consider.assert_awaited_once()


CREDIT = ["this is awesome", "good job team", "love this"]


@pytest.mark.parametrize("banter_on", BANTER)
@pytest.mark.parametrize("scenario", [
    pytest.param(dict(policy="mention"), id="mention"),
    pytest.param(dict(policy="ambient", roll="miss"), id="ambient-miss"),
    pytest.param(dict(policy="reply"), id="reply"),
])
@pytest.mark.parametrize("chat_type", GROUPS)
@pytest.mark.parametrize("text", CREDIT)
async def test_the_credit_lines_land_for_dale_in_a_group(monkeypatch, text, chat_type, scenario, banter_on):
    dale, other = await both(monkeypatch, text, chat_type=chat_type, credit=1.0,
                             banter_on=banter_on, **scenario)
    assert dale.outcome() == other.outcome()
    assert dale.events == [("answer", dale.said[0])] and dale.said[0] in chat._CREDIT_LINES
    dale.consider.assert_not_awaited()          # the credit line took the message


@pytest.mark.parametrize("chat_type", GROUPS)
@pytest.mark.parametrize("text", CREDIT)
async def test_with_banter_on_the_credit_line_lands_where_main_s_roll_put_it(monkeypatch, text, chat_type):
    """Main rolls the ambient chance first, and only a miss can take credit:
    a hit went to the AI reply. Banter stands in for what that roll led to,
    never for the roll, so it changes nothing about where the credit line
    lands. A hit is banter's to answer; a miss takes credit, as ever."""
    for roll in ("hit", "miss"):
        off = await play(monkeypatch, text, chat_type=chat_type, policy="ambient",
                         roll=roll, credit=1.0)
        on = await play(monkeypatch, text, chat_type=chat_type, policy="ambient",
                        roll=roll, credit=1.0, banter_on=True)
        credit_off = [line for line in off.said if line in chat._CREDIT_LINES]
        assert [line for line in on.said if line in chat._CREDIT_LINES] == credit_off, roll
        if roll == "hit":
            assert off.said == [AI] and on.events == [] and on.calls["chat"] == 0
            on.consider.assert_awaited_once()
        else:
            assert len(credit_off) == 1 and on.outcome() == off.outcome()
            on.consider.assert_not_awaited()


# ── what banter takes over, and what it doesn't ──────────────────────────────

@pytest.mark.parametrize("scenario", [
    pytest.param(dict(policy="mention"), id="mention"),
    pytest.param(dict(policy="ambient", roll="hit"), id="ambient-hit"),
    pytest.param(dict(policy="ambient", roll="miss"), id="ambient-miss"),
])
@pytest.mark.parametrize("chat_type", GROUPS)
async def test_banter_is_asked_about_a_plain_uninvited_message(monkeypatch, chat_type, scenario):
    got = await play(monkeypatch, PLAIN, chat_type=chat_type, banter_on=True, **scenario)
    got.consider.assert_awaited_once()
    rt_, cfg_, msg_ = got.consider.await_args.args
    assert rt_ is got.rt and msg_ is got.msg and cfg_.chat_id == 42
    assert got.events == [] and got.calls["chat"] == 0     # it replaced the roll


@pytest.mark.parametrize("consider", [True, False, RuntimeError("model down")],
                         ids=["spoke", "passed", "failed"])
async def test_whatever_banter_does_nothing_else_answers(monkeypatch, consider):
    got = await play(monkeypatch, PLAIN, policy="ambient", roll="hit", banter_on=True,
                     consider=consider)
    got.consider.assert_awaited_once()          # and a failure did not escape
    assert got.events == [] and got.calls["chat"] == 0


@pytest.mark.parametrize("chat_type", GROUPS)
async def test_with_banter_off_the_ambient_roll_is_main_s(monkeypatch, chat_type):
    for roll, answered in (("hit", [AI]), ("miss", [])):
        dale, other = await both(monkeypatch, PLAIN, chat_type=chat_type,
                                 policy="ambient", roll=roll)
        assert dale.outcome() == other.outcome()
        assert dale.said == answered
        dale.consider.assert_not_awaited()
    dale, other = await both(monkeypatch, PLAIN, chat_type=chat_type)   # mention
    assert dale.outcome() == other.outcome() and dale.events == []
    dale.consider.assert_not_awaited()


async def test_with_memory_off_banter_is_off_and_the_roll_is_main_s(monkeypatch):
    dale, other = await both(monkeypatch, PLAIN, policy="ambient", roll="hit",
                             banter_on=True, memory=False)
    assert dale.outcome() == other.outcome() and dale.said == [AI]
    dale.consider.assert_not_awaited()


@pytest.mark.parametrize("scenario", [
    pytest.param(dict(policy="mention", to="named"), id="named"),
    pytest.param(dict(policy="mention", to="bot"), id="reply-to-him"),
    pytest.param(dict(policy="always"), id="always"),
    pytest.param(dict(policy="reply"), id="reply"),
    pytest.param(dict(policy="reply", to="bot"), id="reply-policy-replied"),
    pytest.param(dict(policy="commands"), id="commands"),
    pytest.param(dict(policy="always", chat_type="private"), id="dm"),
    pytest.param(dict(policy="mention", social=False), id="no-dale-social"),
    pytest.param(dict(policy="mention", companion=True, social=False), id="companion"),
])
async def test_banter_is_never_asked_outside_its_one_step(monkeypatch, scenario):
    got = await play(monkeypatch, PLAIN, banter_on=True, **scenario)
    got.consider.assert_not_awaited()
    asked = scenario.get("to") or scenario["policy"] == "always"
    assert got.calls["chat"] == (1 if asked else 0)


async def test_a_message_a_bit_answered_never_pays_for_the_classifier(monkeypatch):
    """Whether he is being talked to is a model call, made after the bits as
    it always was: a message a bit took never costs one, Dale's included.
    Each of these would have gone to the classifier had no bit taken it."""
    for text in ("does anyone here use linux?", "anyone know where the propane is",
                 "anyone here have a cat"):
        got = await play(monkeypatch, text, banter_on=True)
        assert got.events and got.calls["classifier"] == 0, (text, got.events)
    got = await play(monkeypatch, PLAIN, banter_on=True)
    assert got.calls["classifier"] == 1
