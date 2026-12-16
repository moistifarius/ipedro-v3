"""Behavior at the chat boundary and inside the real Postgres query."""
import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest

from ipedro import history, relay
from tests.test_dale_v4 import group
from tests.test_reply_context import _bare, _from, _group_rt, _handler, _reply


@pytest.mark.parametrize("question, expected", [
    ("dale whats the earliest thing you remember", "all"),
    ("Dale, what's your earliest memory in this chat?", "all"),
    ("What is the first message here?", "all"),
    ("What was my first message?", "me"),
    ("Dale what's the first thing I ever said in here?", "me"),
    ("Dale what was the first thing I said about cheese?", None),
    ("What's your earliest memory of baseball?", None),
    ("Who said first message?", None),
    ("Dale what was your first message?", "dale"),
    ("What was the first thing anyone said here?", "members"),
])
def test_first_request(question, expected):
    assert history.first_request(question) == expected


@pytest.fixture
async def archive(group):
    db = group.db
    await db.execute("""
        INSERT INTO users (user_id, first_name, username) VALUES
        (7,'Sam','sammy'),(8,'Pat','pats'),(9,'Pat','pat2')
    """)
    # Deliberately put some records out of insertion order.
    for cid, mid, uid, body, ts in [
        (-7655, 1, 7, "other room", "2024-01-01"),
        (-7654, None, 7, "synthetic", "2024-01-01"),
        (-7654, 1, None, "rejected", "2024-02-01"),
        (-7654, 3, 8, "I built a walnut desk.", "2026-06-29T03:45"),
        (-7654, 2, 7, "First message on file.", "2026-06-28T21:39"),
        (-7654, 4, None, "I dislike walnut desks.", "2026-06-29T04:00"),
        (-7654, 5, 9, "the walnut desk was my idea", "2026-09-01"),
        (-7654, 6, None, "Walnut desks won me over.", "2026-10-01"),
        (-7654, 7, 7, "Recent distraction", "2026-12-07"),
        (-7654, 100, 7, "question about walnut", "2026-12-16"),
        (-7654, 101, 8, "late walnut reply", "2026-12-17"),
    ]:
        await db.execute("""
            INSERT INTO messages(chat_id,message_id,user_id,content,role,created_at,dale_rejected)
            VALUES($1,$2,$3,$4,$5,$6,$7)
        """, cid, mid, uid, body, "user" if uid else "assistant",
            datetime.fromisoformat(ts).replace(tzinfo=timezone.utc), mid == 1)
    msg = _reply("dale whats the earliest thing you remember",
                 quoted=_bare(text="a recent distraction", from_user=_from(1)))
    msg.chat.id = -7654
    rt = SimpleNamespace(db=db, settings=SimpleNamespace(tzinfo=ZoneInfo("America/Los_Angeles")))
    return history.GroupHistory(rt, msg), msg


async def hits(search, **args):
    text, error = await search.lookup(args)
    assert not error, text
    return json.loads(text.split("\n", 1)[1])


async def test_first_and_neighborhood(archive):
    search, _ = archive
    direct = await search.first_reply("all")
    assert "June 28, 2026" in direct and "First message on file" in direct
    assert "Sam" in direct and "Recent distraction" not in direct
    first = await hits(search, order="oldest", speaker="members", query="walnut desk")
    assert first[0]["speaker"] == "Pat"
    nearby = await hits(search, around=first[0]["ref"])
    assert [r["role"] for r in nearby][:3] == ["user", "user", "assistant"]
    assert nearby[0]["excerpt"] == "First message on file."
    assert not any("other room" in r["excerpt"] for r in nearby)


async def test_dates_people_and_views(archive):
    search, _ = archive
    rows = await hits(search, speaker="@pats", since="2026-06-28", until="2026-06-28")
    assert len(rows) == 1 and "walnut" in rows[0]["excerpt"]
    assert (await hits(search, speaker="me"))[0]["excerpt"] == "Recent distraction"
    then = await hits(search, speaker="dale", query="walnut desk", order="oldest")
    now = await hits(search, speaker="dale", query="walnut desk", order="newest")
    assert len(then) == 2 and "dislike" in then[0]["excerpt"] and "won" in now[0]["excerpt"]
    assert (await search.lookup({}))[1]


async def test_scope_and_fail_closed(archive):
    search, _ = archive
    for args in ({"chat_id": -7655}, {"around": 1}, {"since": "not a date"}, {"speaker": "Pat"}):
        assert (await search.lookup(args))[1]


async def test_rechecks_memory_and_anchor(archive):
    search, msg = archive
    rows = await hits(search, query="walnut", literal=True)
    assert len(rows) == 4
    await search.db.execute("UPDATE chat_config SET memory_enabled=false")
    assert "walnut" not in (await search.lookup(dict(around=rows[0]["ref"])))[0]
    assert await search.first_reply("all") == history.MISS
    await search.db.execute("UPDATE chat_config SET memory_enabled=true")
    await search.db.execute("DELETE FROM messages WHERE message_id=100")
    assert await search.first_reply("all") == history.MISS


async def test_exact_reported_question_uses_database_without_model(archive, monkeypatch):
    search, msg = archive
    rt, captured = _group_rt(monkeypatch)
    rt.dale_social = True
    rt.db = search.db
    await _handler(rt)(msg)
    msg.reply.assert_awaited_once()
    answer = msg.reply.await_args.args[0]
    assert "June 28" in answer and "First message on file" in answer
    assert not captured
    rt.openai.chat.assert_not_awaited()


async def test_real_tool_loop_binding_and_relay_boundary(archive, monkeypatch):
    search, msg = archive
    msg.text = "Dale who first mentioned walnut?"
    rt, captured = _group_rt(monkeypatch)
    rt.dale_social = True
    rt.db = search.db
    rt.openai.supports_tools = True
    rt.settings.owner_id = 11

    async def model(messages, *, tools, run_tool, **kwargs):
        assert history.NAME in {t["name"] for t in tools}
        result, failed = await run_tool(history.NAME, {"order":"oldest","query":"walnut"})
        assert not failed and "Pat" in result and "other room" not in result
        assert (await run_tool(relay.TOOL_NAME, {}))[1]
        return "Pat, back in June."

    rt.openai.chat_with_tools = AsyncMock(side_effect=model)
    await _handler(rt)(msg)
    assert history.BRIEF in captured["extra_system"]
    assert msg.reply.await_args.args[0] == "Pat, back in June."


@pytest.mark.parametrize("question", [
    "Dale who first mentioned the blue chair?",
    "How have your opinions changed about walnut?",
    "Search the chat history for maple",
    "What did I say about maple?",
])
def test_explicit_questions_need_evidence(question):
    assert history.needs_evidence(question)


async def test_absence_beats_an_invented_answer(monkeypatch):
    rt, _ = _group_rt(monkeypatch)
    rt.settings.owner_id = 11
    rt.dale_social = True
    rt.openai.supports_tools = True
    rt.openai.chat_with_tools = AsyncMock(return_value="I definitely remember it was Jo.")
    msg = _reply("Who first mentioned the blue chair?", quoted=_bare(text="chair", from_user=_from(1)))
    await _handler(rt)(msg)
    assert msg.reply.await_args.args[0] == history.MISS


async def test_memory_off_prevents_lookup(monkeypatch):
    rt, _ = _group_rt(monkeypatch)
    rt.dale_social = True
    rt.chats.get_config.return_value.memory_enabled = False
    msg = _reply("Dale what's your earliest memory?", quoted=_bare(text="hi", from_user=_from(1)))
    await _handler(rt)(msg)
    assert "Memory's off" in msg.reply.await_args.args[0]
    rt.openai.chat.assert_not_awaited()


async def test_oldest_saved_reply_and_unknown_topic(archive):
    search, _ = archive
    assert "dislike walnut" in await search.first_reply("dale")
    assert "First message" in await search.first_reply("me")
    assert "No matching saved" in (await search.lookup({"query":"absent-phrase%_", "literal": True}))[0]


async def test_chat_type_rechecked_in_sql(archive):
    search, _ = archive
    await search.db.execute("UPDATE chats SET type='private'")
    assert await search.first_reply("all") == history.MISS
