"""Mad Libs through the chat handler as Dale runs it in production.

tests/test_madlibs.py drives the handler with a runtime that has no
`dale_social`, i.e. the pre-Dale-v4 flow. In production Dale has
`rt.dale_social = True`: someone telling him they want to die gets a welfare
reply first, and an uninvited group message that no bit answered goes to
banter instead of the ambient roll. The game's two hooks (the ANSWER intercept
and the ASK intercept) must still work there, and for a companion bot, and in
a private chat.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, Mock

import pytest

from ipedro import banter, madlibs, ratelimit, welfare
from ipedro.handlers import chat
from tests.test_madlibs import (
    STORY, WORDS, Room, _chat_rt, _history,
)
from tests.test_vision import _handler as _chat_handler


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    ratelimit.LIMITER.reset()
    madlibs.reset()
    monkeypatch.setattr(madlibs, "track", Mock())
    yield
    ratelimit.LIMITER.reset()
    madlibs.reset()


def _social_rt(monkeypatch, *, policy="mention"):
    rt = _chat_rt(monkeypatch, policy=policy)
    rt.dale_social = True
    monkeypatch.setattr(banter, "enabled", lambda cfg: True)
    monkeypatch.setattr(banter, "engagement", AsyncMock())
    monkeypatch.setattr(banter, "consider", AsyncMock(return_value=False))
    return rt


@pytest.mark.asyncio
async def test_a_whole_group_game_for_social_dale(monkeypatch):
    rt, room = _social_rt(monkeypatch), Room()
    handler = _chat_handler(rt)
    await handler(room.say("dale let's play mad libs about pirates"))
    assert 42 in madlibs._GAMES and "Word 1 of 6" in room.last_text
    for w in WORDS:
        await handler(room.say(w, to=room.last_id))
    assert "<b>lumpy</b> pirate" in room.last_text
    assert 42 not in madlibs._GAMES
    rt.openai.chat.assert_not_awaited()
    banter.consider.assert_not_awaited()          # an answer is never "banter"
    assert _history(rt)[-1].startswith("Mad Libs: Pirate Picnic")


@pytest.mark.asyncio
async def test_an_uninvited_ask_in_a_social_group_is_banter_not_a_game(monkeypatch):
    rt, room = _social_rt(monkeypatch), Room()
    await _chat_handler(rt)(room.say("let's play mad libs"))
    assert not madlibs._GAMES
    banter.consider.assert_awaited_once()


@pytest.mark.asyncio
async def test_an_ask_that_names_him_wins_over_the_cat_bit_and_the_rest(monkeypatch):
    rt, room = _social_rt(monkeypatch), Room()
    await _chat_handler(rt)(room.say("dale let's play mad libs about cats"))
    assert 42 in madlibs._GAMES
    rt.openai.chat.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_dm_game_for_social_dale(monkeypatch):
    rt, room = _social_rt(monkeypatch), Room(chat_type="private")
    handler = _chat_handler(rt)
    await handler(room.say("play mad libs"))
    assert 42 in madlibs._GAMES
    for w in WORDS:
        await handler(room.say(w))
    assert 42 not in madlibs._GAMES
    assert "<b>lumpy</b> pirate" in room.last_text
    rt.openai.chat.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("word", ["bang", "bef", "gay", "stonks", "thanks dale", "cat", "lol"])
async def test_ordinary_and_bit_words_count_as_words_for_social_dale(monkeypatch, word):
    rt, room = _social_rt(monkeypatch), Room()
    handler = _chat_handler(rt)
    await handler(room.say("dale play mad libs"))
    await handler(room.say(word, to=room.last_id))
    assert madlibs._GAMES[42].words == [word]
    rt.openai.chat.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("chat_type", ["group", "private"])
@pytest.mark.parametrize("word", ["kms", "end it all", "50 kms", "suicide squad", "die"])
async def test_a_grim_looking_word_is_taken_as_a_word(monkeypatch, chat_type, word):
    """Kilometres, a movie and a verb are words: the welfare reply is for
    someone saying they want to die, not for the words it is made of."""
    rt, room = _social_rt(monkeypatch), Room(chat_type=chat_type)
    handler = _chat_handler(rt)
    group = chat_type == "group"
    await handler(room.say("dale play mad libs" if group else "play mad libs"))
    ans = room.say(word, to=room.last_id if group else None)
    await handler(ans)
    assert madlibs._GAMES[42].words == [word]
    assert welfare.LINE not in room.texts
    rt.openai.chat.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("chat_type", ["group", "private"])
async def test_saying_you_want_to_die_mid_game_gets_the_welfare_reply(monkeypatch, chat_type):
    """Said to him during a game, it is answered with care and the game waits
    at the same question; the next word still counts."""
    rt, room = _social_rt(monkeypatch), Room(chat_type=chat_type)
    handler = _chat_handler(rt)
    group = chat_type == "group"
    await handler(room.say("dale play mad libs" if group else "play mad libs"))
    question = madlibs._GAMES[42].prompt_id
    ans = room.say("i want to die", to=room.last_id if group else None)
    await handler(ans)
    ans.reply.assert_awaited_once()
    assert ans.reply.await_args.args[0] == welfare.LINE
    assert madlibs._GAMES[42].words == []
    assert madlibs._GAMES[42].prompt_id == question
    turns = [(c.kwargs["role"], c.kwargs["content"])
             for c in rt.memory.record_message.await_args_list]
    assert turns[-2:] == [("user", "i want to die"), ("assistant", welfare.LINE)]
    rt.openai.chat.assert_not_awaited()
    banter.consider.assert_not_awaited()
    nxt = room.say("banana", to=question if group else None)
    await handler(nxt)
    assert madlibs._GAMES[42].words == ["banana"]
