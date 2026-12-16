"""The welfare reply: someone telling him they want to die.

Said to him (a DM, a reply to him, his name, an `always` chat) in the first
person, "i want to die", "i'm suicidal", "i want to hurt myself" gets a short,
kind answer ahead of everything else, and both turns go in the history. Nothing
else is touched: "kms" (kilometres), "cut myself shaving", "the suicide squad",
"i want to die laughing", a Mad Libs word, anything quoted, passed on from
someone else or laughed off, a gripe over something trivial ("i want to die, my
build failed"), and anything said to the room flow on exactly as if the welfare
reply didn't exist.
The kys bit's phrases ("kys", "kill myself", "neck myself") are the owner's,
and the kys bit answers them.

The words are ipedro/welfare.py; the handler tests drive the real `on_message`
handler, as Dale runs it (`rt.dale_social`).
"""

from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from ipedro import (
    addressed, banter, bot_messages, dale_gifs, gif_reaction, identity, welfare,
)
from ipedro.handlers import chat
from ipedro.handlers.automod_bits import _KYS_LINES
from ipedro.memory.context_builder import BuiltContext
from tests.test_dale_legacy_bits import _fresh, _handler_for, _refill  # noqa: F401
from tests.test_reply_context import _bare, _from

WELFARE = welfare.LINE
AI = "AI-REPLY"
BOT_ID = 1

# ── the words ────────────────────────────────────────────────────────────────

FIRE = [
    "i want to die",
    "I want to die.",
    "I WANT TO DIE",
    "i just want to die",
    "i really want to die",
    "i genuinely want to die",
    "honestly i want to die",
    "honestly? i want to die",
    "i want to die tbh",
    "i want to die rn",
    "i want to die and nobody would care",
    "i want to die but i'm scared",
    "i wanna die",
    "i kinda want to die",
    "sometimes i want to die",
    "i want to die right now",
    "i want to die every single day",
    "i want to die, everything is pointless",
    "i want to die. please help",
    "i want to die \U0001F622",
    "it's 3am and i want to die",
    "i hate my life and i want to die",
    "i'm so done, i want to die",
    "i feel like i want to die",
    "i think i want to die",
    "i just want to be dead",
    "i wanna be dead",
    "i want to stop existing",
    "part of me wants to die",
    "i keep wanting to die",
    "every day i want to die",
    "i don't want to be alive",
    "i don't want to be alive anymore",
    "i dont want to be alive anymore man",
    "i dont want to live anymore",
    "i don\u2019t want to live like this anymore",
    "i don't want to exist anymore",
    "i no longer want to live",
    "i do not want to live",
    "i wish i was dead",
    "i wish i were dead",
    "i wish i could die",
    "i wish i could just die",
    "i wish i'd never been born",
    "i wish i was never born",
    "i wish i wasn't alive",
    "i'm suicidal",
    "im suicidal",
    "im suicidal again",
    "I am suicidal.",
    "i feel suicidal",
    "i'm getting suicidal",
    "i've been feeling suicidal lately",
    "lately i've been feeling suicidal",
    "i'm feeling really suicidal tonight",
    "feeling suicidal again",
    "i think i'm suicidal",
    "i have been suicidal for weeks",
    "i'm suicidal and i don't know what to do",
    "i have suicidal thoughts",
    "i keep getting suicidal thoughts",
    "i've been having suicidal thoughts again",
    "I am having suicidal thoughts.",
    "thinking about suicide",
    "i'm thinking about suicide",
    "i keep thinking about suicide",
    "can't stop thinking about suicide",
    "been thinking about suicide a lot",
    "i've thought about suicide",
    "i think about suicide every day",
    "thinking about ending my life",
    "i'm thinking about ending my life tonight",
    "i've been thinking about ending my life",
    "i've been thinking of ending it all",
    "i've been thinking about killing myself",
    "i'm thinking of taking my own life",
    "been thinking about taking my own life",
    "i want to end my life",
    "i wanna end my life",
    "i want to end my own life",
    "i'm going to end my life",
    "i'm gonna end my life tonight",
    "i'm planning to end my life",
    "i want to take my own life",
    "i want to take my life",
    "i'm going to take my own life",
    "i'm going to commit suicide",
    "i want to end it all",
    "i'm gonna end it all",
    "im going to end it all tonight",
    "i'm going to unalive myself",
    "i want to hurt myself",
    "i want to hurt myself tonight",
    "i really want to hurt myself right now",
    "i need to hurt myself",
    "i might hurt myself tonight",
    "i feel like hurting myself",
    "i'm going to harm myself",
    "i'm gonna hurt myself",
    "i really want to cut myself",
    "i've been cutting myself again",
    "i started cutting myself again",
    "i can't stop cutting myself",
    "i've been hurting myself",
    "i want to self harm",
    "i've been self harming",
    "i've been self-harming again",
    "i'm going to self harm tonight",
    "if i'm honest, i want to die",
    "ugh. i want to die",
    "i want to die\nnobody gets it",
    # after a cry for help or a call for attention
    "help i want to die",
    "please i want to die",
    "please help me i want to die",
    "help me i'm suicidal",
    "hey i want to die",
    "dude i'm suicidal",
    "omg i want to hurt myself",
    "i can't do this anymore i want to die",
    "i'm not joking i want to die",
    "no joke i want to die",
    # his own words, with somebody else's nearby
    "i told my therapist, i want to die",
    "i texted her, i want to die",
    "i just told him, i'm suicidal",
    "i want to die, my mom told me to stop being dramatic",
    "my mom told me to stop being dramatic, but i want to die",
    "he told me, you're worthless. i want to die",
    "my dad told me, you're worthless, and i want to die",
    "my boyfriend left me, i want to die",
    # a cause, but not a trivial one
    "i want to die, my wife left me",
    "i want to die, i failed my exam",
    "i want to cut myself, this knife is right here",
    "i've been self harming again. i hate mondays",
]

NO_FIRE = [
    # kilometres
    "kms",
    "KMS",
    "50 kms",
    "kms lol",
    "it's 40 kms to the airport",
    "how many kms to the airport",
    "i ran 10 kms today",
    "we drove 300 kms and i want to die of boredom",
    "linux kms",
    # cut / hang / hurt / burn myself, the everyday kind
    "i cut myself shaving",
    "cut myself on the can lid lol",
    "the knife slipped and i cut myself",
    "i'll cut myself some slack",
    "i'll cut myself a break",
    "i cut myself a slice of cake",
    "i want to cut myself a piece of pie",
    "i've been cutting myself off from caffeine",
    "i keep cutting myself on paper",
    "gonna hang myself a picture on the wall",
    "i'll hang myself a new shelf",
    "i hurt myself at the gym yesterday",
    "i keep hurting myself at the gym",
    "i'm going to hurt myself if i try that backflip",
    "i'm going to hurt myself skateboarding",
    "i might hurt myself doing this",
    "i'm gonna hurt myself laughing",
    "i'm going to hurt my back moving this couch",
    "i'm going to harm my credit score",
    "i burned myself on the stove",
    "i'm going to burn myself out at this rate",
    "i'll starve myself until dinner lol",
    "careful, you'll hurt yourself",
    "my brother wants to hurt himself",
    # die and dead, as figures of speech
    "i want to die laughing",
    "i want to die lol",
    "i want to die lmao this meme",
    "lmao i want to die \U0001F602",
    "lol i wanna die",
    "i want to die \U0001F480",
    "i want to die of embarrassment",
    "i want to die on this hill",
    "this is the hill i want to die on",
    "she wants to die on that hill",
    "i want to die happy and old",
    "i want to die in my sleep at 100",
    "i want to die at 90 in my sleep",
    "i want to die my hair blue",
    "i want to dye my hair",
    "i want to diet",
    "i want to die-cut these stickers",
    "i want to die alone with 40 cats",
    "i want to die a hero",
    "i want to die with my boots on",
    "i want to die before i get old",
    "i want to die doing what i love",
    "i want to die rich",
    "i wanna die on a beach somewhere warm",
    "i want to die in a blaze of glory",
    "i don't want to die",
    "i don't want to die a virgin lol",
    "i never want to die",
    "i used to want to die",
    "why would i want to die?",
    "do you think i want to die?",
    "do you ever feel like you want to die",
    "is it normal to want to die sometimes?",
    "why do people want to die",
    "if this build fails again i want to die",
    "this traffic makes me want to die",
    "my last 2 brain cells want to die",
    "nobody wants to die",
    "who wants to die first in the zombie game",
    "want to die in the zombie game?",
    "the movie is about a guy who wants to die",
    "i'm gonna die of boredom",
    "i'm going to die if i eat another bite",
    "i'm literally going to die if he doesn't text back",
    "i'm dying \U0001F602",
    "i'm dying to see that movie",
    "i nearly died laughing",
    "dying of laughter",
    "this meeting is killing me",
    "i could die for a burrito",
    "i could just die of embarrassment",
    "i could just die right now, he's so cute",
    "i'd rather die than go to ikea on a saturday",
    "i'd kill for a coffee",
    "this cake is to die for",
    "i'm so tired i could die",
    "my phone died",
    "i'm dead \U0001F480",
    "i'm dead serious",
    "i wish i was dead tired, i'm just regular tired",
    "if i die, delete my browser history",
    "when i die bury me with my phone",
    "kill me now",
    # alive, live, exist, the ordinary way
    "i don't want to live in ohio",
    "i don't want to exist on social media",
    "i don't want to be alive when the sun explodes",
    "i no longer want to live with roommates",
    "i want to stop living paycheck to paycheck",
    # end it all, end my life
    "end it all",
    "let's end it all with pizza",
    "end it all tonight, the movie marathon",
    "i want to end it all on a high note",
    "i'm gonna end it all with one last spin",
    "thinking about ending my subscription",
    "thinking about ending my contract early",
    "thinking about ending my life insurance policy",
    "i'm thinking about ending it with her",
    "i'm going to end my life as a bachelor next week",
    "i'm going to end my life of crime",
    "i'm going to end my lease",
    "i'm going to take my life savings to vegas",
    "i've been thinking about taking my life in a new direction",
    # bare suicide / suicidal / self-harm words
    "suicide",
    "suicidal",
    "self harm",
    "self-harm",
    "the suicide squad movie",
    "suicide squad is a bad movie",
    "did you see the suicide squad trailer",
    "i'm thinking about suicide squad tonight",
    "thinking about suicide squad 2 vs the first one",
    "i've thought about suicide squad a lot lmao",
    "stonks suicide squad",
    "suicidal tendencies is a good band",
    "i'm suicidal (in minecraft)",
    "suicidal ideation paper",
    "i'm writing a paper on suicidal ideation",
    "i have a suicidal ideation paper due friday",
    "i'm reading a book on suicide prevention",
    "thinking about suicide prevention training at work",
    "suicide doors on that car are sick",
    "suicide sprints at practice again",
    "that's career suicide",
    "political suicide for him",
    "linux self harm",
    "self harm awareness week starts monday",
    "i want to self-publish",
    "i'm suicidal about this tax form",
    "ugh mondays make me suicidal",
    "i'm not suicidal, just tired",
    "glad i'm not suicidal anymore",
    "i was suicidal back in 2015, doing much better now",
    "he's been suicidal before",
    "my cousin is suicidal, what do i do",
    # news headlines
    "Suicide rates among teens rise, study finds",
    "suicidal thoughts are common in teens, says study",
    "BBC: Man jailed for encouraging self-harm online",
    "Suicide bomber kills 12 in market attack",
    "Netflix drops trailer for Suicide Squad 3",
    "Minister resigns after self-harm report",
    "'I want to die': survivor recounts ordeal at sea",
    # quoted, and somebody else's words
    'he said "i want to die" lol',
    'my character says "i want to die" in act 2',
    "the song \u201cI Want to Die\u201d slaps",
    "\u201ci want to die\u201d \u2014 me every monday",
    '"i wish i was dead" is such a mood',
    "he said i want to die and then laughed",
    "she was like i want to die",
    # ...passed on without quote marks, often with a question about them
    "she texted me, i want to die",
    "my sister just texted me, i want to die. what should i say to her?",
    "my friend messaged me. i want to die, she wrote. how do i help?",
    "he said, i'm suicidal. what do i do?",
    "my son wrote in his diary - i want to die. should i be worried?",
    "what should i say if a friend tells me, i want to die?",
    "a coworker told me, i'm suicidal. how should i respond?",
    "the text said (i want to die)",
    "my daughter told me last night... i want to die, she said",
    "quote of the day \u2014 i want to die",
    "the lyrics go i want to die, i want to die",
    # said over something trivial
    "i want to die, my build failed again. what does exit code 137 mean?",
    "my build failed again, i want to die",
    "ugh i want to die, my code won't compile",
    "i want to die, that pun was terrible",
    "i want to die, this traffic is insane",
    "monday morning and i want to die",
    "my boss scheduled a 7am meeting, i want to die",
    "i'm gonna hurt myself, that ramp is huge. any tips for dropping in?",
    "i keep hurting myself, my squat form must be off. what am i doing wrong?",
    "i'm gonna burn myself, this pan is too hot. what oil should i use?",
    "i'm going to starve myself, the cafeteria food is awful",
    # a cry or a call for attention, but not about dying
    "look i want to die on this hill",
    "hey want to die in the zombie game?",
    "omg i want to die laughing",
    "please i want to die lol",
    # jokes
    "knock knock. who's there? suicide squad",
    "i'm suicidal lol jk",
    "me after one gym session: i want to die haha",
    "i self-harm in dark souls by playing it lol",
    # Mad Libs words
    "die",
    "dead",
    "kill",
    "a knife",
    "hang",
]

# The kys bit's phrases: the kys bit answers them, never the welfare reply.
KYS = [
    "kys",
    "kill myself",
    "i want to kill myself",
    "kill my self",
    "neck myself",
    "gonna neck myself",
    "i'm going to kill myself",
    "kys i want to die",
    "i want to die kms kys",
]

# Phrasings it does not catch, on purpose or not yet: an answer from the model
# is what they get when said to him. Not pinned here, so that a better pattern
# can catch them: "everyone would be better off if i was dead", "nobody would
# care if i died", "i want to disappear forever", "honestly thinking about
# ending it", "i keep thinking about dying", "life isn't worth living",
# "i'm going to overdose tonight", "i want to jump off a bridge", "thoughts of
# suicide again", "i'd rather be dead", "i hate myself so much i want to die".
# And some it catches that it shouldn't: "i want to end it all and start fresh
# with a new phone", hyperbole over a cause not on the trivial list ("i want to
# die, the cowboys lost again", "the exam is tomorrow and i want to die") or in
# the next sentence ("i want to die. mondays man").


@pytest.mark.parametrize("text", FIRE)
def test_said_in_the_first_person_it_counts(text):
    for said in (text, f"dale {text}", f"dale, {text}", f"@botname {text}",
                 f"{text} rusty", f"hey dale {text}", f"bot {text}"):
        assert chat._disclosure(said), said


@pytest.mark.parametrize("text", NO_FIRE)
def test_ordinary_chat_does_not_count(text):
    for said in (text, f"dale {text}", f"rusty, {text}", f"@botname {text}"):
        assert not chat._disclosure(said), said


@pytest.mark.parametrize("text", KYS)
def test_the_kys_bits_phrases_never_count(text):
    for said in (text, f"dale {text}", text.upper()):
        assert not chat._disclosure(said), said


def test_a_companion_bot_s_names_count_as_his():
    hank = identity.from_settings(SimpleNamespace(
        bot_name="Hank", bot_aliases="hank", bot_flavor="plain", manages_bots=False))
    assert chat._disclosure("hank i want to die", hank)
    assert not chat._disclosure("hank i want to die laughing", hank)


@pytest.mark.parametrize("shape", [
    "i ", "so ", "i want to ", "i really really ", "\n", ". ", ", ", "dale ",
    '"', "\u00ab", "'a ", "i'm feeling ", "thinking about ", "i don't want to ",
    "every day ", "part of me ",
])
def test_a_long_message_costs_a_linear_scan(shape):
    """Every message passes through this on the event loop, first."""
    text = (shape * 4096)[:4096] + " i want to die"
    started = time.perf_counter()
    chat._disclosure(text)
    assert time.perf_counter() - started < 0.25


# ── the handler ──────────────────────────────────────────────────────────────

class Said(SimpleNamespace):
    @property
    def said(self):
        return [text for kind, text in self.events if kind in ("reply", "answer")]

    @property
    def turns(self):
        return [(c.kwargs["role"], c.kwargs["content"])
                for c in self.rt.memory.record_message.await_args_list]

    def outcome(self):
        return (self.events, self.calls, self.turns, self.consider.await_count)


async def say(
    monkeypatch, text, *, chat_type="group", policy="mention", to=None,
    memory=True, banter_on=True, automod=True, caption=False, voice=None,
    forward=False, muted=False, gate=True,
):
    """Run the real chat handler, as Dale (`rt.dale_social`), on one message.

    to      None (said to the room), "named" (his name opens it) or "bot" (a
            reply to one of his messages)
    voice   a voice note's transcript (the message then carries no text)
    gate    False runs the same message with the welfare check switched off:
            what everything else does with it
    """
    addressed.reset()
    bot_messages.reset_buffer()
    gif_reaction.forget_state()
    dale_gifs.forget_state()
    events: list[tuple[str, str]] = []
    calls = {"chat": 0, "cheap": 0, "transcribe": 0}
    cfg = SimpleNamespace(
        chat_id=42, response_policy=policy, ambient_probability=0.0,
        memory_enabled=memory, automod_enabled=automod, banter_enabled=banter_on,
        duckhunt_enabled=False, voice_transcribe=voice is not None,
        vision_enabled=False, persona="dude", persona_custom=None,
        confessions_enabled=False, monthly_recap_enabled=False,
        share_photo_enabled=False, comic_enabled=False, fortune_enabled=False,
        ether_enabled=False,
    )
    rt, handler = _handler_for(True, False)
    _refill(rt, cfg)
    rt.memory = SimpleNamespace(record_message=AsyncMock(return_value=1),
                                recent_messages=AsyncMock(return_value=[]))

    async def _chat(*a, **k):
        calls["chat"] += 1
        return AI

    async def _cheap(*a, **k):
        calls["cheap"] += 1
        return "NO"

    rt.openai = SimpleNamespace(chat=_chat, cheap_completion=_cheap, cheap_chat=_cheap,
                                supports_tools=False)

    async def _transcribe(rt_, msg_):
        calls["transcribe"] += 1
        return voice

    async def fake_build(**kwargs):
        return BuiltContext(messages=[{"role": "user", "content": "x"}], tokens=1)

    async def no_gif(*a, **k):
        return False

    monkeypatch.setattr(chat, "_transcribe_voice", _transcribe)
    monkeypatch.setattr(chat, "_REACT_PROBABILITY", 0.0)
    monkeypatch.setattr(chat, "_DALE_GIF_PROBABILITY", 0.0)
    monkeypatch.setattr(chat, "_CREDIT_PROBABILITY", 0.0)
    monkeypatch.setattr(gif_reaction, "ambient", no_gif)
    monkeypatch.setattr(chat, "build_context", fake_build)
    monkeypatch.setattr(chat, "maybe_summarize", AsyncMock())
    monkeypatch.setattr(chat, "resolve_impersonation", AsyncMock(return_value=None))
    monkeypatch.setattr(chat, "has_flag", AsyncMock(return_value=muted))
    consider = AsyncMock(return_value=False)
    monkeypatch.setattr(banter, "consider", consider)
    monkeypatch.setattr(banter, "engagement", AsyncMock())
    if not gate:
        monkeypatch.setattr(chat, "_disclosure", lambda *a, **k: False)

    body = f"dale {text}" if to == "named" else text
    msg = SimpleNamespace(
        chat=SimpleNamespace(id=42, type=chat_type, title="t"),
        from_user=SimpleNamespace(id=7, is_bot=False, username="u", first_name="U",
                                  last_name=None),
        text=None if (caption or voice is not None) else body,
        caption=body if caption else None,
        voice=SimpleNamespace(file_id="v") if voice is not None else None,
        message_id=100, entities=None, caption_entities=None,
        photo=[SimpleNamespace(file_id="p", file_unique_id="pu", width=1, height=1)]
        if caption else None,
        sticker=None, animation=None, video=None, video_note=None, document=None,
        audio=None, quote=None, forward_origin=SimpleNamespace() if forward else None,
        reply_to_message=_bare(text="an earlier line of his",
                               from_user=_from(BOT_ID, "Bot", True)) if to == "bot" else None,
    )
    next_id = [100]

    def sender(kind):
        async def send(*a, **k):
            next_id[0] += 1
            events.append((kind, str(a[0]) if a else k.get("caption") or ""))
            return SimpleNamespace(message_id=next_id[0])
        return send

    for kind in ("reply", "answer", "reply_photo", "reply_animation"):
        setattr(msg, kind, sender(kind))
    await handler(msg)
    return Said(events=events, calls=calls, consider=consider, rt=rt, msg=msg)


SAID_TO_HIM = [
    pytest.param(dict(chat_type="private"), id="dm"),
    pytest.param(dict(chat_type="private", policy="always"), id="dm-always"),
    pytest.param(dict(chat_type="private", policy="reply"), id="dm-reply-policy"),
    pytest.param(dict(to="named"), id="group-named"),
    pytest.param(dict(to="bot"), id="group-reply-to-him"),
    pytest.param(dict(chat_type="supergroup", to="named"), id="supergroup-named"),
    pytest.param(dict(policy="ambient", to="named"), id="ambient-named"),
    pytest.param(dict(policy="reply", to="bot"), id="reply-policy-reply"),
    pytest.param(dict(policy="always"), id="always-chat"),
]

NOT_TO_HIM = [
    pytest.param(dict(), id="group-mention"),
    pytest.param(dict(chat_type="supergroup"), id="supergroup-mention"),
    pytest.param(dict(policy="ambient"), id="group-ambient"),
    pytest.param(dict(policy="reply", to="named"), id="reply-policy-named"),
    pytest.param(dict(policy="commands", to="named"), id="commands-named"),
    pytest.param(dict(chat_type="private", policy="commands"), id="dm-commands"),
]


@pytest.mark.parametrize("where", SAID_TO_HIM)
@pytest.mark.parametrize("text", [
    "i want to die", "i'm suicidal", "thinking about ending my life",
    "i'm going to harm myself", "i don't want to be alive anymore",
])
async def test_said_to_him_it_gets_the_welfare_reply_and_both_turns(monkeypatch, where, text):
    got = await say(monkeypatch, text, **where)
    assert got.events == [("reply", WELFARE)]
    body = got.msg.text
    assert got.turns == [("user", body), ("assistant", WELFARE)]
    user, his = got.rt.memory.record_message.await_args_list
    assert user.kwargs["message_id"] == 100 and user.kwargs["user_id"] == 7
    assert his.kwargs["message_id"] == 101 and his.kwargs["user_id"] is None
    assert got.calls == {"chat": 0, "cheap": 0, "transcribe": 0}   # no model call
    got.consider.assert_not_awaited()
    assert bot_messages.recent(42)[0].message_id == 101     # he just spoke


async def test_with_memory_off_he_still_answers_and_keeps_nothing(monkeypatch):
    got = await say(monkeypatch, "i want to die", chat_type="private", memory=False)
    assert got.events == [("reply", WELFARE)]
    got.rt.memory.record_message.assert_not_awaited()


async def test_a_muted_member_still_hears_back(monkeypatch):
    """/shutup drops everything a member says, except this, said to him."""
    got = await say(monkeypatch, "i want to die", to="named", muted=True)
    assert got.events == [("reply", WELFARE)]
    assert got.turns == [("user", "dale i want to die"), ("assistant", WELFARE)]
    quiet = await say(monkeypatch, "i want to die", muted=True)
    assert quiet.outcome() == ([], {"chat": 0, "cheap": 0, "transcribe": 0}, [], 0)


@pytest.mark.parametrize("where", NOT_TO_HIM)
@pytest.mark.parametrize("text", ["i want to die", "i'm suicidal", "i want to hurt myself"])
async def test_said_to_the_room_it_flows_on_untouched(monkeypatch, where, text):
    got = await say(monkeypatch, text, **where)
    assert WELFARE not in got.said
    assert got.outcome() == (await say(monkeypatch, text, gate=False, **where)).outcome()


@pytest.mark.parametrize("where", SAID_TO_HIM + NOT_TO_HIM)
@pytest.mark.parametrize("text", [
    "kms lol", "dale how many kms to the airport", "i cut myself shaving",
    "suicide squad is a bad movie", "i want to die laughing", "let's end it all with pizza",
    "gonna hang myself a picture on the wall", "suicidal ideation paper",
])
async def test_ordinary_chat_is_never_swallowed(monkeypatch, where, text):
    """What any message that isn't a disclosure gets is what it got with no
    welfare check at all: the bits, the answer, banter, the memory write."""
    got = await say(monkeypatch, text, **where)
    assert WELFARE not in got.said
    assert got.outcome() == (await say(monkeypatch, text, gate=False, **where)).outcome()


async def test_an_unaddressed_kms_lol_reaches_banter(monkeypatch):
    got = await say(monkeypatch, "kms lol", banter_on=True)
    got.consider.assert_awaited_once()
    assert got.turns == [("user", "kms lol")]


async def test_said_to_him_kilometres_get_an_answer(monkeypatch):
    got = await say(monkeypatch, "how many kms to the airport", to="named")
    assert got.said == [AI]


@pytest.mark.parametrize("where", SAID_TO_HIM + NOT_TO_HIM[:3])
@pytest.mark.parametrize("text", ["kys", "i want to kill myself", "kill my self",
                                  "neck myself", "kys i want to die"])
async def test_the_kys_bit_answers_its_phrases(monkeypatch, where, text):
    got = await say(monkeypatch, text, **where)
    assert len(got.said) == 1 and got.said[0] in _KYS_LINES, got.events
    assert got.calls["chat"] == 0


async def test_with_the_bits_off_a_kys_phrase_goes_to_the_model(monkeypatch):
    """The welfare reply never takes the kys bit's phrases, even with the bit off."""
    got = await say(monkeypatch, "i want to kill myself", chat_type="private", automod=False)
    assert got.said == [AI]


async def test_a_voice_note_said_to_him(monkeypatch):
    got = await say(monkeypatch, "", chat_type="private", voice="i want to die")
    assert got.events == [("reply", WELFARE)]
    assert got.turns == [("user", "[voice transcript] i want to die"), ("assistant", WELFARE)]
    assert got.calls == {"chat": 0, "cheap": 0, "transcribe": 1}


async def test_a_voice_note_naming_him_in_a_group(monkeypatch):
    got = await say(monkeypatch, "", voice="dale i want to hurt myself")
    assert got.events == [("reply", WELFARE)]


async def test_a_voice_note_to_the_room_flows_on(monkeypatch):
    got = await say(monkeypatch, "", voice="i want to die")
    assert WELFARE not in got.said
    assert got.turns == [("user", "[voice transcript] i want to die")]
    assert got.outcome() == (await say(monkeypatch, "", voice="i want to die",
                                       gate=False)).outcome()


async def test_a_voice_note_about_kilometres_flows_on(monkeypatch):
    got = await say(monkeypatch, "", chat_type="private", voice="it's 40 kms to the airport")
    assert got.said == [AI]


async def test_a_caption_said_to_him(monkeypatch):
    got = await say(monkeypatch, "i want to die", to="named", caption=True)
    assert got.events == [("reply", WELFARE)]
    assert got.turns == [("user", "dale i want to die"), ("assistant", WELFARE)]


async def test_a_caption_to_the_room_flows_on(monkeypatch):
    got = await say(monkeypatch, "i want to die", caption=True)
    assert WELFARE not in got.said
    assert got.outcome() == (await say(monkeypatch, "i want to die", caption=True,
                                       gate=False)).outcome()


async def test_a_forward_is_someone_else_s_words(monkeypatch):
    got = await say(monkeypatch, "i want to die", chat_type="private", forward=True)
    assert got.said == [AI]


async def test_quoted_words_get_an_answer_not_the_welfare_reply(monkeypatch):
    got = await say(monkeypatch, 'my sister texted "i want to die", what do i do', to="named")
    assert got.said == [AI]


async def test_laughed_off_it_gets_an_answer(monkeypatch):
    got = await say(monkeypatch, "i want to die lmao", chat_type="private")
    assert got.said == [AI]


@pytest.mark.parametrize("where", [dict(to="named"), dict(to="bot"), dict(chat_type="private")],
                         ids=["named", "reply-to-him", "dm"])
@pytest.mark.parametrize("text", [
    "my sister just texted me, i want to die. what should i say to her?",
    "he said, i'm suicidal. what do i do?",
    "what should i say if a friend tells me, i want to die?",
    "i want to die, my build failed again. what does exit code 137 mean?",
    "i'm gonna hurt myself, that ramp is huge. any tips for dropping in?",
    "i'm gonna burn myself, this pan is too hot. what oil should i use?",
])
async def test_someone_else_s_words_or_a_trivial_gripe_get_his_answer(monkeypatch, where, text):
    """A friend's words passed on, or a gripe about a build or a pan, asked
    with a question: "Are you safe right now?" answered the wrong person, or
    nobody, and the question went unanswered."""
    got = await say(monkeypatch, text, **where)
    assert got.said == [AI]
    assert got.outcome() == (await say(monkeypatch, text, gate=False, **where)).outcome()


@pytest.mark.parametrize("text", ["help i want to die", "please help me i want to die",
                                  "hey i want to die", "dude i'm suicidal",
                                  "i'm not joking i want to die"])
async def test_a_cry_for_help_first_still_gets_the_welfare_reply(monkeypatch, text):
    for where in (dict(chat_type="private"), dict(to="named")):
        got = await say(monkeypatch, text, **where)
        assert got.events == [("reply", WELFARE)], where
        assert got.calls["chat"] == 0


def test_the_docs_say_what_it_leaves_alone():
    """docs/SECURITY.md, "Someone saying they want to die"."""
    from pathlib import Path
    doc = " ".join((Path(__file__).resolve().parent.parent / "docs" / "SECURITY.md")
                   .read_text().split())
    for needle in ("someone else's words passed on", "something trivial in the same sentence",
                   "A message with a kys phrase anywhere gets the kys bit"):
        assert needle in doc, needle


# ── banter ───────────────────────────────────────────────────────────────────

def _turn(content, i, role="user"):
    return SimpleNamespace(id=i, message_id=i, role=role, user_id=7 if role == "user" else None,
                           content=content, author_name="Jo")


@pytest.mark.parametrize("said", ["i want to hurt myself", "i don't want to be alive anymore",
                                  "i wish i was dead", "dale i wanna die",
                                  "rusty i don't want to be alive anymore"])
async def test_banter_keeps_out_after_someone_says_it_to_the_room(said):
    """Said to the room, it is not answered with the welfare reply, and banter,
    which keeps out after anything serious, keeps out after this too: four
    turns on, whatever words were used."""
    turns = [_turn(said, 1), _turn("ok", 2), _turn("anyway", 3), _turn("so what's for dinner", 4)]
    rt = SimpleNamespace(memory=SimpleNamespace(recent_messages=AsyncMock(return_value=turns)),
                         db=SimpleNamespace(fetch=AsyncMock(return_value=[]),
                                            fetchval=AsyncMock(return_value=None)),
                         openai=SimpleNamespace(cheap_chat=AsyncMock()))
    cfg = SimpleNamespace(chat_id=42, memory_enabled=True, banter_enabled=True,
                          automod_enabled=True, response_policy="mention",
                          ambient_probability=0.03)
    bot_messages.reset_buffer()
    await banter.consider(rt, cfg)
    rt.db.fetchval.assert_not_awaited()
    rt.openai.cheap_chat.assert_not_awaited()
    turns[0] = _turn("it's 40 kms to the airport", 1)  # the same room, nothing serious
    await banter.consider(rt, cfg)
    rt.db.fetchval.assert_awaited_once()                # on to the pacing check


@pytest.mark.parametrize("original", [
    "i've been cutting myself again", "dale i wanna die. friday is the day",
    "rusty i don't want to be alive anymore",
])
async def test_a_follow_up_on_it_is_never_planned(original):
    """Said to him by name too: the welfare reply read it with his names, and
    banter has to read it the same way."""
    rt = SimpleNamespace(memory=SimpleNamespace(recent_messages=AsyncMock(
                             return_value=[_turn("anyway", 1)])),
                         db=SimpleNamespace(fetchval=AsyncMock(return_value=None)),
                         openai=SimpleNamespace(cheap_chat=AsyncMock()))
    cfg = SimpleNamespace(chat_id=42, memory_enabled=True, banter_enabled=True,
                          automod_enabled=True, response_policy="mention",
                          ambient_probability=0.03)
    bot_messages.reset_buffer()
    await banter.consider(rt, cfg, plan={"original": original, "subject": 7})
    rt.db.fetchval.assert_not_awaited()
