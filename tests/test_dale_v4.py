"""Dale's group dynamics. Integration tests use an isolated temporary schema."""
import asyncio
import json
import os
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import asyncpg
import pytest

from ipedro import banter, social_memory
from ipedro.db.migrations import apply_schema
from ipedro.db.pool import Database
from ipedro.db.repositories import ActivityLogRepo, ChatRepo, StoredSummary
from ipedro.memory.context_builder import build_context
from ipedro.memory.store import MemoryStore
from tests.test_context_builder import FakeStore, _msg, _settings
from tests.test_reply_context import _bare, _from, _group_rt, _handler, _reply


async def test_opinion_about_a_cat_sculpture_gets_the_actual_post(monkeypatch):
    rt, context = _group_rt(monkeypatch)
    rt.dale_social = True
    msg = _reply("Dale, thoughts on the cat sculpture?", quoted=_bare(
        text="Carved from oak", from_user=_from(10, "Jo")))
    await _handler(rt)(msg)
    assert "Carved from oak" in context["recall_query"]
    assert "Jo" in context["extra_system"]
    assert "opinions" in context["social_context"]
    msg.reply.assert_awaited_once()
    assert rt.memory.record_message.await_args.kwargs["dale_mode"] == "answer"


async def test_distress_skips_even_a_pending_game(monkeypatch):
    rt, ctx = _group_rt(monkeypatch)
    msg = _reply("Dale I want to kill myself", quoted=None)
    await _handler(rt)(msg)
    assert "safe" in msg.reply.await_args.args[0]
    assert not ctx
    rt.duckhunt.get_bef_challenge.assert_not_awaited()


async def test_big_summary_cannot_evict_question_or_quote():
    cfg = _settings()
    cfg.context_max_tokens = 6000
    question = "Which version is sturdier? " + "秋 " * 1900
    summary = StoredSummary(1, 1, "oak " * 2250, 1, datetime.now(timezone.utc))
    ctx = await build_context(store=FakeStore(summary=summary, recent=[_msg(question)]),
                              settings=cfg, chat_id=1, persona="dude", persona_custom=None,
                              latest_user_text=question, latest_user_name="Matt",
                              extra_system="Jo carved the frame in oak.")
    assert ctx.messages[-1]["content"].endswith(question)
    assert any("Jo carved" in m["content"] for m in ctx.messages)
    assert ctx.tokens <= cfg.context_max_tokens


def test_no_invented_speaker_or_hypothetical_plan():
    turns = [_msg("by Friday"), _msg("doubt it", role="assistant", mid=2)]
    note = dict(source=1, kind="followup", topic="bench", detail="Ask about bench",
                confidence=90, hours=24)
    for invalid in (dict(source=3), dict(source=2), dict(source=True), dict(kind="opinion"),
                    dict(hours=-1), dict(confidence=70), dict(kind=["episode"])):
        assert not list(social_memory.validated([note | invalid], turns))
    assert list(social_memory.validated([note], turns))[0][2] == 42


def test_rejection_outweighs_applause_and_silence_slows_him_down():
    neutral = dict(dale_mode="quip", dale_rejected=False, votes=0, dale_engaged=False)
    liked = neutral | dict(votes=9)
    rejected = liked | dict(dale_rejected=True)
    assert banter.cooldown([rejected]) > banter.cooldown([neutral, neutral])
    assert banter.cooldown([neutral, neutral]) > banter.cooldown([neutral]) > banter.cooldown([liked])


@pytest.fixture
async def group():
    dsn = os.getenv("IPEDRO_TEST_DSN")
    if not dsn:
        pytest.skip("Needs a disposable pgvector database")
    schema = "test_" + uuid.uuid4().hex
    admin = await asyncpg.connect(dsn)
    await admin.execute("CREATE EXTENSION IF NOT EXISTS vector")
    await admin.execute(f"CREATE SCHEMA {schema}")
    from pgvector.asyncpg import register_vector
    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=4,
                                    server_settings={"search_path": f"{schema},public"},
                                    init=register_vector)
    db = Database(pool)
    try:
        await apply_schema(db)
        await apply_schema(db)
        chats = ChatRepo(db)
        for chat in (-7654, -7655):
            await chats.upsert_chat(chat, "supergroup", "A")
            await chats.upsert_default_config(chat, "mention", .03, "dude", False)
        ai = SimpleNamespace(cheap_chat=AsyncMock(), embed=AsyncMock(return_value=[.1] * 1536))
        yield SimpleNamespace(db=db, chats=chats, memory=MemoryStore(db, ai), openai=ai,
                              activity=ActivityLogRepo(db), settings=_settings(), bot=AsyncMock())
    finally:
        await pool.close()
        await admin.execute(f"DROP SCHEMA {schema} CASCADE")
        await admin.close()


async def test_database_lifecycle_and_concurrent_quips(group, monkeypatch):
    rt = group
    chat = -7654
    cfg = await rt.chats.get_config(chat)
    for i in range(10):
        await rt.memory.record_message(chat_id=chat, message_id=i+1, role="user",
                                       user_id=99, content=f"Shelving project number {i}")
    await rt.memory.record_message(chat_id=chat, role="assistant", message_id=11,
                                   content="Oak is a conspiracy.", dale_mode="answer")
    rt.openai.cheap_chat.return_value = json.dumps({"notes":[
        dict(source=1, kind="followup", topic="shelves", detail="Ask about shelves", hours=24, confidence=90),
        dict(source=11, kind="opinion", topic="oak", detail="Dale doubts oak", confidence=90),
    ]})
    await social_memory.reflect(rt, chat)
    assert len((await social_memory.notebook(rt.db, chat))["notes"]) == 2
    assert not (await social_memory.notebook(rt.db, -7655))["notes"]
    assert await rt.memory.index_next()
    assert await rt.db.fetchval("SELECT count(*) FROM embeddings") == 1
    fid = await rt.memory.add_fact(chat, "temporary")
    await rt.memory.delete_fact(fid)
    assert not await rt.db.fetchval("SELECT count(*) FROM embeddings WHERE ref_kind='fact'")
    await rt.memory.record_message(chat_id=chat, role="user", user_id=99,
                                   content="They are already leaning", message_id=12)
    msg = SimpleNamespace(chat=SimpleNamespace(id=chat), message_id=12, text="They are already leaning",
                          reply=AsyncMock(return_value=SimpleNamespace(message_id=13)))
    monkeypatch.setattr(banter, "quiet", lambda _: True)
    rt.openai.cheap_chat.return_value = '{"action":"quip","value":"That is a ramp."}'
    await asyncio.gather(*(banter.consider(rt, cfg, msg) for _ in range(3)))
    msg.reply.assert_awaited_once()
    reacted = SimpleNamespace(chat=msg.chat, message_id=13, user=SimpleNamespace(id=8),
                              date=datetime.now(timezone.utc))
    await banter.react(rt, reacted, 1)
    await banter.react(rt, reacted, 1)
    assert (await social_memory.feedback(rt.db, chat))[0]["votes"] == 1
    msg.reply_to_message = SimpleNamespace(message_id=13)
    await banter.engagement(rt, msg, rejected=True)
    assert social_memory.reception((await social_memory.feedback(rt.db, chat))[0]) < 0
    await rt.memory.wipe_conversation(chat, include_facts=True)
    for table in ("dale_notes", "dale_state", "dale_reactions", "embeddings"):
        assert not await rt.db.fetchval(f"SELECT count(*) FROM {table}")


async def test_followup_rechecks_config_and_closes_once(group, monkeypatch):
    rt = group
    chat = -7654
    cfg = await rt.chats.get_config(chat)
    monkeypatch.setattr(banter, "quiet", lambda _: True)
    mid = await rt.memory.record_message(chat_id=chat, role="user", user_id=31,
                                         content="Fixing the porch this weekend", message_id=50)
    row = await rt.db.fetchrow("""
        INSERT INTO dale_notes (chat_id,source_id,kind,subject,topic,detail,confidence,due_at)
        VALUES ($1,$2,'followup',31,'porch','Ask about the porch',93,now())
        RETURNING *, 'porch' AS original, 50 AS message_id
    """, chat, mid)
    rt.openai.cheap_chat.return_value = '{"action":"followup","value":"Is the porch level yet?"}'
    rt.bot.send_message.return_value = SimpleNamespace(message_id=51)
    await rt.chats.update_config(chat, banter_enabled=False)
    await banter.consider(rt, cfg, plan=row)
    rt.bot.send_message.assert_not_awaited()
    await rt.chats.update_config(chat, banter_enabled=True)
    await rt.db.execute("UPDATE dale_state SET last_check=NULL")
    await banter.consider(rt, cfg, plan=row)
    rt.bot.send_message.assert_awaited_once()
    assert await rt.db.fetchval("SELECT closed_at FROM dale_notes")


@pytest.mark.parametrize("setting", ["banter_enabled", "automod_enabled", "memory_enabled"])
async def test_no_unprompted_posts_when_disabled(group, setting):
    cfg = await group.chats.get_config(-7654)
    setattr(cfg, setting, False)
    assert not banter.enabled(cfg)


async def test_stale_joke_is_discarded_when_a_new_post_arrives(group, monkeypatch):
    cfg = await group.chats.get_config(-7654)
    monkeypatch.setattr(banter, "quiet", lambda _: True)
    await group.memory.record_message(chat_id=cfg.chat_id, role="user", content="Well this works",
                                      user_id=99, message_id=21)

    async def slow_choice(*args, **kwargs):
        await group.memory.record_message(chat_id=cfg.chat_id, role="user", content="Changed my mind",
                                          user_id=99, message_id=22)
        return '{"action":"quip","value":"An outdated joke."}'

    group.openai.cheap_chat.side_effect = slow_choice
    msg = SimpleNamespace(message_id=21, text="Well this works", reply=AsyncMock())
    await banter.consider(group, cfg, msg)
    group.openai.cheap_chat.assert_awaited_once()
    msg.reply.assert_not_awaited()

async def test_import_group_history(group):
    from scripts import seed_dale_history as history
    from datetime import timedelta
    rt = group
    db, ai = rt.db, rt.openai
    chat = -7654
    before = datetime.now(timezone.utc) + timedelta(hours=1)
    for cid in (chat, -7655):
        for i, role in enumerate(("user", "assistant", "assistant", "assistant"), 1):
            await rt.memory.record_message(chat_id=cid, message_id=i, role=role,
                user_id=20 if role=="user" else None, content=f"desk {i}", do_embed=False)
        await rt.activity.log(cid, "ai_reply", "addressed: thoughts on desks?", message_id=2)
        await rt.activity.log(cid, "ai_reply", "addressed: pretend to be Bob", message_id=4)
    await db.execute("UPDATE chats SET type='private' WHERE chat_id=-7655")
    assert await history.seed_batch(db, ai, -7655, before) == 0
    assert await history.index_batch(db, ai, -7655, before) == 0
    assert await history.seed_batch(db, ai, chat, before - timedelta(days=2)) == 0
    turns = await history.read_batch(db, chat, before, 0)
    assert [t.role for t in turns] == ["user", "assistant", "context", "context"]
    ai.cheap_chat.return_value = json.dumps({"notes":[
        dict(source=1, kind="followup", topic="plans", detail="ask later", hours=24, confidence=90),
        dict(source=3, kind="opinion", topic="no", detail="fabrication", confidence=90),
        dict(source=1, kind="lore", topic="desk", detail="Jo built a desk", confidence=90),
        dict(source=2, kind="opinion", topic="oak", detail="Dale doubts oak", confidence=90),
    ]})
    assert await history.seed_batch(db, ai, chat, before) == 4
    assert await history.seed_batch(db, ai, chat, before) == 0
    assert not await db.fetchval("SELECT count(*) FROM dale_state")
    assert {n["kind"] for n in (await social_memory.notebook(db, chat))["notes"]} == {"lore","opinion"}
    ai.embedding_dim, ai.embedding_model = 1536, "text-embedding-3-small"
    ai._log_usage = AsyncMock()
    response = SimpleNamespace(usage=SimpleNamespace(prompt_tokens=20),
        data=[SimpleNamespace(index=i, embedding=[float(i+1)]*1536) for i in reversed(range(4))])
    create = AsyncMock(return_value=response)
    ai._openai = SimpleNamespace(embeddings=SimpleNamespace(create=create))
    assert await history.index_batch(db, ai, chat, before) == 4
    assert await history.index_batch(db, ai, chat, before) == 0
    assert await db.fetchval("SELECT count(*) FROM embeddings") == 4
    assert (await db.fetchval("SELECT embedding FROM embeddings WHERE content='desk 1'"))[0] == 1
    assert not await db.fetchval("SELECT count(*) FROM messages WHERE index_after IS NOT NULL")
    await rt.memory.wipe_conversation(chat)
    assert not await db.fetchval("SELECT count(*) FROM dale_notes")
    assert not await db.fetchval("SELECT count(*) FROM embeddings")


async def test_history_import_rechecks_memory_and_wipe(group, monkeypatch):
    from scripts import seed_dale_history as history
    rt, chat = group, -7654
    await rt.memory.record_message(chat_id=chat, message_id=1, role="user", user_id=20,
                                   content="oak desk", do_embed=False)
    before = datetime.now(timezone.utc)
    async def disable(*args, **kwargs):
        await rt.db.execute("UPDATE chat_config SET memory_enabled=FALSE")
        return '{"notes":[]}'
    rt.openai.cheap_chat.side_effect = disable
    with pytest.raises(ValueError, match="settings changed"):
        await history.seed_batch(rt.db, rt.openai, chat, before)
    assert not await rt.db.fetchval("SELECT count(*) FROM kv_store WHERE key LIKE 'dale_history_through/%'")
    assert await history.index_batch(rt.db, rt.openai, chat, before) == 0
    await rt.db.execute("UPDATE chat_config SET memory_enabled=TRUE")
    async def wipe(*args):
        await rt.memory.wipe_conversation(chat)
        return [[.1]*1536]
    monkeypatch.setattr(history, "vectors", wipe)
    await history.index_batch(rt.db, rt.openai, chat, before)
    assert not await rt.db.fetchval("SELECT count(*) FROM embeddings")


def test_history_accepts_one_complete_notebook_only():
    from scripts.seed_dale_history import parse_notes
    assert parse_notes('Result:\n```json\n{"notes":[]}\n```\nDone.') == []
    for bad in (None, "", "{}", '{"notes":1}', '{"notes":[]', '{"notes":[]} {"notes":[]}'):
        assert parse_notes(bad) is None


async def test_history_recovers_format_and_keeps_failed_batch_pending(group, monkeypatch):
    from scripts import seed_dale_history as history
    rt, chat = group, -7654
    await rt.memory.record_message(chat_id=chat, message_id=1, role="user", user_id=20,
                                   content="oak desk", do_embed=False)
    before = datetime.now(timezone.utc)
    monkeypatch.setattr(history.asyncio, "sleep", AsyncMock())
    ai = rt.openai.cheap_chat
    ai.side_effect = [None, 'invalid', 'invalid', 'Result: {"notes":[]}']
    with pytest.raises(history.NotebookFormatError):
        await history.seed_batch(rt.db, rt.openai, chat, before)
    assert ai.await_count == 2
    assert not await rt.db.fetchval("SELECT count(*) FROM kv_store WHERE key LIKE 'dale_history_through/%'")
    assert await history.seed_batch(rt.db, rt.openai, chat, before) == 1
    assert ai.await_count == 4
    assert await history.seed_batch(rt.db, rt.openai, chat, before) == 0


async def test_plain_addressee_only_counts_in_their_own_group(group):
    from ipedro.addressed import aimed_elsewhere
    await group.db.execute("""
        INSERT INTO users(user_id,first_name,username) VALUES (77,'Robin Smith','birdwatch')
    """)
    await group.memory.record_message(chat_id=-7654, message_id=8, role="user",
                                      user_id=77, content="Hi", do_embed=False)
    for line in ("robin send me that video", "Hey Robin, thoughts?", "birdwatch can you help?"):
        assert await aimed_elsewhere(group.db, -7654, line, memory_enabled=True)
        assert not await aimed_elsewhere(group.db, -7655, line, memory_enabled=True)
        assert not await aimed_elsewhere(group.db, -7654, line, memory_enabled=False)
    assert not await aimed_elsewhere(group.db, -7654, "Robin sent that video", memory_enabled=True)
