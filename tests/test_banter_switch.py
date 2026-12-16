"""Banter is opt-in, and off means off.

Dale's group personality (ipedro/banter.py, ipedro/social_memory.py, the
dale_* tables) is off in a chat until an admin turns it on. Off, or with
memory off, nothing of it runs there: no notebook pass, no feedback or
reaction scoring, nothing added to his replies, no unprompted turn. Also
here: the notebook pass never re-bills the same lines, open follow-ups
survive the notebook cap, and a telling-off is not counted as applause.

The database tests use an isolated temporary schema, like test_dale_v4.py.
"""
from __future__ import annotations

import json
import logging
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
from ipedro.db.repositories import ActivityLogRepo, ChatConfig, ChatRepo
from ipedro.memory.store import MemoryStore
from tests.test_context_builder import _settings
from tests.test_reply_context import _bare, _from, _group_rt, _handler, _reply

CHAT = -7654
MARKER = "schema/banter_opt_in"


@pytest.fixture(autouse=True)
def _no_backoff():
    social_memory._RETRY.clear()
    social_memory._STUCK.clear()
    yield
    social_memory._RETRY.clear()
    social_memory._STUCK.clear()


class Counting:
    """The real Database, counting the statements that could write and the
    transactions opened. A write that changed nothing still counts as issued;
    `changed` keeps the ones that did."""

    def __init__(self, db):
        self._db, self.issued, self.changed, self.transactions = db, 0, 0, 0
        outer = self

        class Pool:
            def acquire(self):
                outer.transactions += 1
                return db.pool.acquire()

        self.pool = Pool()

    @staticmethod
    def _writes(sql):
        return sql.lstrip().split()[0].upper() in ("INSERT", "UPDATE", "DELETE", "WITH")

    async def execute(self, sql, *args):
        status = await self._db.execute(sql, *args)
        if self._writes(sql):
            self.issued += 1
            self.changed += not status.endswith(" 0")
        return status

    async def fetchval(self, sql, *args):
        value = await self._db.fetchval(sql, *args)
        if self._writes(sql):
            self.issued += 1
            self.changed += value is not None
        return value

    async def fetch(self, sql, *args):
        return await self._db.fetch(sql, *args)

    async def fetchrow(self, sql, *args):
        return await self._db.fetchrow(sql, *args)


@pytest.fixture
async def room():
    """One supergroup with memory on and banter at its default (off)."""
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
        chats = ChatRepo(db)
        await chats.upsert_chat(CHAT, "supergroup", "A")
        await chats.upsert_default_config(CHAT, "mention", .03, "dude", False)
        ai = SimpleNamespace(cheap_chat=AsyncMock(return_value='{"notes":[]}'),
                             embed=AsyncMock(return_value=None))
        yield SimpleNamespace(db=db, chats=chats, memory=MemoryStore(db, ai), openai=ai,
                              activity=ActivityLogRepo(db), settings=_settings(),
                              bot=AsyncMock())
    finally:
        await pool.close()
        await admin.execute(f"DROP SCHEMA {schema} CASCADE")
        await admin.close()


async def _talk(rt, n=12, first=1):
    ids = []
    for i in range(first, first + n):
        ids.append(await rt.memory.record_message(
            chat_id=CHAT, message_id=i, role="user", user_id=99,
            content=f"Shelving project number {i}", do_embed=False))
    return ids


async def _cursor(rt):
    return await rt.db.fetchval("SELECT through_id FROM dale_state WHERE chat_id=$1", CHAT)


async def _snapshot(db):
    return await db.fetchrow("""
        SELECT (SELECT count(*) FROM dale_notes) AS notes,
               (SELECT count(*) FROM dale_state) AS state,
               (SELECT count(*) FROM dale_reactions) AS reactions,
               (SELECT count(*) FROM messages WHERE dale_engaged OR dale_rejected) AS flags
    """)


# ── opt-in: the default, and the one-time switch-off ─────────────────────────

def test_a_config_built_without_a_row_has_banter_off():
    cfg = ChatConfig(chat_id=1, response_policy="mention", ambient_probability=.03,
                     persona="dude", persona_custom=None, duckhunt_enabled=False,
                     voice_transcribe=True, memory_enabled=True)
    assert cfg.banter_enabled is False
    assert not banter.active(cfg) and not banter.enabled(cfg)


async def test_a_new_chat_starts_with_banter_off(room):
    cfg = await room.chats.get_config(CHAT)
    assert cfg.banter_enabled is False
    await room.chats.upsert_chat(-1, "group", "new")
    assert (await room.chats.upsert_default_config(-1, "mention", .03, "dude", False)
            ).banter_enabled is False


async def test_upgrading_from_before_banter_leaves_every_chat_off(room):
    # origin/main had no column and no marker.
    await room.db.execute("ALTER TABLE chat_config DROP COLUMN banter_enabled")
    await room.db.execute("DELETE FROM kv_store WHERE key=$1", MARKER)
    await apply_schema(room.db)
    await apply_schema(room.db)
    assert (await room.chats.get_config(CHAT)).banter_enabled is False


async def test_chats_the_earlier_build_switched_on_go_off_exactly_once(room):
    # What the earlier build left behind: a DEFAULT TRUE column, every row
    # on, and no marker.
    await room.chats.upsert_chat(-2, "group", "B")
    await room.chats.upsert_default_config(-2, "mention", .03, "dude", False)
    await room.db.execute("ALTER TABLE chat_config ALTER COLUMN banter_enabled SET DEFAULT TRUE")
    await room.db.execute("UPDATE chat_config SET banter_enabled=TRUE")
    await room.db.execute("DELETE FROM kv_store WHERE key=$1", MARKER)
    await apply_schema(room.db)
    await apply_schema(room.db)
    assert not await room.db.fetchval("SELECT bool_or(banter_enabled) FROM chat_config")
    # An admin turns one back on: it stays on through every later restart.
    await room.chats.update_config(CHAT, banter_enabled=True)
    await apply_schema(room.db)
    await apply_schema(room.db)
    assert (await room.chats.get_config(CHAT)).banter_enabled is True
    assert (await room.chats.get_config(-2)).banter_enabled is False
    await room.chats.upsert_chat(-3, "group", "C")
    await room.db.execute("INSERT INTO chat_config(chat_id) VALUES(-3)")
    assert (await room.chats.get_config(-3)).banter_enabled is False


# ── the kill switch ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("off", ["banter", "memory"])
async def test_off_nothing_of_it_runs(room, monkeypatch, off):
    rt = room
    if off == "memory":      # banter on, memory off: still nothing
        await rt.chats.update_config(CHAT, banter_enabled=True, memory_enabled=False)
    await _talk(rt)
    quip = await rt.memory.record_message(chat_id=CHAT, role="assistant", message_id=13,
                                          content="That is a ramp, not a shelf.",
                                          dale_mode="quip")
    await rt.db.execute("""
        INSERT INTO dale_notes(chat_id,source_id,kind,subject,topic,detail,confidence,due_at)
        VALUES($1,$2,'followup',99,'shelf','Ask about the shelf',90,now())
    """, CHAT, quip)
    before = await _snapshot(rt.db)
    counting = Counting(rt.db)
    rt.db = counting
    monkeypatch.setattr(banter, "quiet", lambda _: True)
    cfg = await rt.chats.get_config(CHAT)
    msg = SimpleNamespace(chat=SimpleNamespace(id=CHAT), message_id=12,
                          text="Shelving project number 12", caption=None,
                          reply_to_message=SimpleNamespace(message_id=13), reply=AsyncMock())
    event = SimpleNamespace(chat=msg.chat, message_id=13, user=SimpleNamespace(id=8),
                            date=datetime.now(timezone.utc))

    await banter.tick(rt)
    await social_memory.reflect(rt, CHAT)
    await banter.consider(rt, cfg, msg)
    await banter.react(rt, event, 1)
    await banter.engagement(rt, msg)
    await banter.engagement(rt, msg, rejected=True)

    rt.openai.cheap_chat.assert_not_awaited()
    msg.reply.assert_not_awaited()
    assert counting.changed == 0 and counting.transactions == 0
    # Only the two feedback statements are issued, and they are gated in SQL.
    assert counting.issued == 3
    assert await _snapshot(room.db) == before


async def test_the_switch_takes_effect_on_the_next_pass(room):
    rt = room
    await _talk(rt)
    await banter.tick(rt)
    rt.openai.cheap_chat.assert_not_awaited()
    await rt.chats.update_config(CHAT, banter_enabled=True)       # /chat_config banter on
    await banter.tick(rt)
    assert rt.openai.cheap_chat.await_count == 1
    cursor = await _cursor(rt)
    await _talk(rt, first=20)
    await rt.chats.update_config(CHAT, banter_enabled=False)      # /chat_config banter off
    await banter.tick(rt)
    await social_memory.reflect(rt, CHAT)
    assert rt.openai.cheap_chat.await_count == 1
    assert await _cursor(rt) == cursor


async def test_switched_off_during_the_notebook_call_nothing_is_saved(room):
    rt = room
    await rt.chats.update_config(CHAT, banter_enabled=True)
    await _talk(rt)

    async def admin_switches_off(*args, **kwargs):
        await rt.chats.update_config(CHAT, banter_enabled=False)
        return json.dumps({"notes": [dict(source=1, kind="lore", topic="shelves",
                                          detail="Jo builds shelves", confidence=90)]})

    rt.openai.cheap_chat.side_effect = admin_switches_off
    await social_memory.reflect(rt, CHAT)
    assert not await rt.db.fetchval("SELECT count(*) FROM dale_notes")
    assert await _cursor(rt) is None


def _social(monkeypatch, *, banter_on):
    rt, context = _group_rt(monkeypatch)
    rt.dale_social = True
    cfg = rt.chats.get_config.return_value
    cfg.chat_id, cfg.banter_enabled, cfg.ambient_probability = 42, banter_on, .03
    monkeypatch.setattr(banter, "engagement", AsyncMock())
    monkeypatch.setattr(banter, "voice", AsyncMock(return_value="REGULAR HERE"))
    monkeypatch.setattr(banter, "consider", AsyncMock(return_value=False))
    return rt, context


def _assistant_modes(rt):
    return [c.kwargs.get("dale_mode") for c in rt.memory.record_message.await_args_list
            if c.kwargs.get("role") == "assistant"]


async def test_off_his_replies_carry_nothing_of_it(monkeypatch):
    rt, context = _social(monkeypatch, banter_on=False)
    msg = _reply("Dale, thoughts on the garden sculpture?",
                 quoted=_bare(text="Carved from oak", from_user=_from(10, "Jo")))
    await _handler(rt)(msg)
    msg.reply.assert_awaited_once()
    assert context["social_context"] is None
    banter.voice.assert_not_awaited()
    banter.engagement.assert_not_awaited()
    banter.consider.assert_not_awaited()
    assert _assistant_modes(rt) == [None]


async def test_on_his_replies_get_the_regular_s_voice(monkeypatch):
    rt, context = _social(monkeypatch, banter_on=True)
    msg = _reply("Dale, thoughts on the garden sculpture?",
                 quoted=_bare(text="Carved from oak", from_user=_from(10, "Jo")))
    await _handler(rt)(msg)
    assert context["social_context"] == "REGULAR HERE"
    banter.engagement.assert_awaited_once()
    assert _assistant_modes(rt) == ["answer"]


async def test_off_an_unprompted_message_never_reaches_banter(monkeypatch):
    rt, _ = _social(monkeypatch, banter_on=False)
    msg = _reply("we finished the porch today", quoted=None)
    await _handler(rt)(msg)
    banter.consider.assert_not_awaited()
    banter.engagement.assert_not_awaited()


# ── the notebook pass never pays twice for the same lines ───────────────────

@pytest.mark.parametrize("reply", [
    "{}", "Sure, here are my notes!", "[]", '{"notes": 5}', '{"notes":[{"kind":"lo',
    '```json\n{"notes": []}\n```', 'Notes:\n{"notes": []}\nThat is all.',
])
async def test_any_reply_moves_the_notebook_past_those_lines(room, caplog, reply):
    rt = room
    await rt.chats.update_config(CHAT, banter_enabled=True)
    ids = await _talk(rt)
    rt.openai.cheap_chat.return_value = reply
    with caplog.at_level(logging.WARNING, logger="ipedro.social_memory"):
        await social_memory.reflect(rt, CHAT)
        await social_memory.reflect(rt, CHAT)
        await _talk(rt, n=1, first=40)            # one new line is not a window yet
        await social_memory.reflect(rt, CHAT)
    assert rt.openai.cheap_chat.await_count == 1
    assert await _cursor(rt) == ids[-1]
    warnings = [r.getMessage() for r in caplog.records if r.name == "ipedro.social_memory"]
    if social_memory.parse_notes(reply) is None:
        assert warnings == [f"Dale's notebook reply for {CHAT} was not a notes list "
                            f"({len(reply)} chars), skipping those lines"]
    else:
        assert warnings == []
    assert not any("Shelving" in w for w in warnings)


async def test_a_fenced_notebook_is_read_not_skipped(room):
    rt = room
    await rt.chats.update_config(CHAT, banter_enabled=True)
    await _talk(rt)
    rt.openai.cheap_chat.return_value = "Here you go:\n```json\n" + json.dumps({"notes": [
        dict(source=2, kind="lore", topic="shelves", detail="Jo builds shelves", confidence=90),
    ]}) + "\n```"
    await social_memory.reflect(rt, CHAT)
    assert await rt.db.fetchval("SELECT detail FROM dale_notes") == "Jo builds shelves"


async def test_a_provider_failure_keeps_the_lines_and_backs_off(room, monkeypatch, caplog):
    rt = room
    await rt.chats.update_config(CHAT, banter_enabled=True)
    ids = await _talk(rt)
    clock = [1000.0]
    monkeypatch.setattr(social_memory, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    ai = rt.openai.cheap_chat
    ai.side_effect = [RuntimeError("provider down"), None, "  ", '{"notes":[]}']

    with caplog.at_level(logging.WARNING, logger="ipedro.social_memory"):
        await social_memory.reflect(rt, CHAT)                 # raises: wait 5 minutes
        assert ai.await_count == 1 and await _cursor(rt) is None
        await banter.tick(rt)
        clock[0] += 299
        await social_memory.reflect(rt, CHAT)
        assert ai.await_count == 1
        clock[0] += 2
        await social_memory.reflect(rt, CHAT)                 # None: wait 10 minutes
        assert ai.await_count == 2 and await _cursor(rt) is None
        clock[0] += 599
        await banter.tick(rt)
        assert ai.await_count == 2
        clock[0] += 2
        await social_memory.reflect(rt, CHAT)                 # blank: wait 20 minutes
        assert ai.await_count == 3 and await _cursor(rt) is None
        clock[0] += 20 * 60 + 1
        await social_memory.reflect(rt, CHAT)                 # a reply: back to normal
    assert ai.await_count == 4
    assert await _cursor(rt) == ids[-1]
    assert CHAT not in social_memory._RETRY
    assert [r.getMessage() for r in caplog.records if r.name == "ipedro.social_memory"] == [
        f"Dale's notebook call for {CHAT} failed (RuntimeError), next try in 5 minutes",
        f"Dale's notebook call for {CHAT} failed (no reply), next try in 10 minutes",
        f"Dale's notebook call for {CHAT} failed (no reply), next try in 20 minutes",
    ]


def test_the_backoff_doubles_to_an_hour_and_is_per_chat(monkeypatch):
    monkeypatch.setattr(social_memory, "time", SimpleNamespace(monotonic=lambda: 0.0))
    assert [social_memory._failed(1) for _ in range(7)] == [5, 10, 20, 40, 60, 60, 60]
    assert social_memory._waiting(1) and not social_memory._waiting(2)


async def _passes(rt, clock, hours):
    """banter.run's pace: one notebook pass every five minutes."""
    for _ in range(hours * 12):
        clock[0] += 301
        await social_memory.reflect(rt, CHAT)


async def test_lines_that_never_get_a_reply_are_skipped_not_paid_for_every_hour(
    room, monkeypatch, caplog,
):
    """A reply the client withholds or that comes back empty is None, the
    same as a failed call. The same lines get it every time, so a retry that
    never gives up pinned the notebook there for good, re-billed hourly."""
    rt = room
    await rt.chats.update_config(CHAT, banter_enabled=True)
    clock = [1000.0]
    monkeypatch.setattr(social_memory, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    first = await _talk(rt)
    await social_memory.reflect(rt, CHAT)                       # a clean window
    assert await _cursor(rt) == first[-1]
    later = await _talk(rt, n=64, first=13)
    windows = []

    async def cheap_chat(messages, **kw):
        lines = json.loads(messages[1]["content"])["lines"]
        windows.append((lines[0][4], lines[-1][4]))
        if any(line[4] == "Shelving project number 20" for line in lines):
            return None                                        # never anything for these
        return '{"notes":[]}'

    rt.openai.cheap_chat.side_effect = cheap_chat
    with caplog.at_level(logging.WARNING, logger="ipedro.social_memory"):
        await _passes(rt, clock, 24)
    stuck = ("Shelving project number 13", "Shelving project number 44")
    assert windows == [stuck] * social_memory._WINDOW_TRIES + [
        ("Shelving project number 45", "Shelving project number 76")]
    assert await _cursor(rt) == later[-1]
    assert not social_memory._RETRY and not social_memory._STUCK
    said = [r.getMessage() for r in caplog.records if r.name == "ipedro.social_memory"]
    assert said[-1] == (f"Dale's notebook got nothing it could keep from the same lines in "
                        f"{CHAT} 4 times, skipping those lines")
    assert not any("Shelving" in line for line in said)


async def test_a_save_that_fails_backs_off_like_a_failed_call(room, monkeypatch, caplog):
    """The reply came back but the notes could not be written (a full disk,
    a read-only database). Nothing was saved, so the next pass paid for the
    same lines again, every five minutes."""
    rt = room
    await rt.chats.update_config(CHAT, banter_enabled=True)
    clock = [1000.0]
    monkeypatch.setattr(social_memory, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    ids = await _talk(rt)
    await rt.db.execute("""
        CREATE FUNCTION refuse_notes() RETURNS trigger LANGUAGE plpgsql
        AS $$ BEGIN RAISE EXCEPTION 'could not extend file'; END $$;
        CREATE TRIGGER refuse_notes BEFORE INSERT ON dale_notes
        FOR EACH ROW EXECUTE FUNCTION refuse_notes();
    """)
    rt.openai.cheap_chat.return_value = json.dumps({"notes": [
        dict(source=2, kind="lore", topic="shelves", detail="Jo builds shelves", confidence=90)]})
    with caplog.at_level(logging.WARNING, logger="ipedro.social_memory"):
        await social_memory.reflect(rt, CHAT)                   # raised out of reflect
        await _passes(rt, clock, 2)
    # 0, 5, 15 and 35 minutes in, then the lines are skipped without a call.
    assert rt.openai.cheap_chat.await_count == social_memory._WINDOW_TRIES
    assert await _cursor(rt) == ids[-1]
    assert not await rt.db.fetchval("SELECT count(*) FROM dale_notes")
    said = [r.getMessage() for r in caplog.records if r.name == "ipedro.social_memory"]
    assert said[:2] == [
        f"Dale's notebook for {CHAT} could not be saved (RaiseError), next try in 5 minutes",
        f"Dale's notebook for {CHAT} could not be saved (RaiseError), next try in 10 minutes",
    ]


async def test_a_note_postgres_cannot_store_is_dropped_not_the_whole_pass(room):
    rt = room
    await rt.chats.update_config(CHAT, banter_enabled=True)
    ids = await _talk(rt)
    rt.openai.cheap_chat.return_value = json.dumps({"notes": [
        dict(source=2, kind="episode", topic="party", detail="Bob brought the cake \ud83c",
             confidence=85),
        dict(source=3, kind="lore", topic="shelves", detail="Jo builds shelves", confidence=90),
    ]})
    await social_memory.reflect(rt, CHAT)
    assert await _cursor(rt) == ids[-1]
    assert [r["detail"] for r in await rt.db.fetch("SELECT detail FROM dale_notes")] == [
        "Jo builds shelves"]


# ── /unlearn and /memory_wipe ────────────────────────────────────────────────

async def test_unlearning_the_line_the_notebook_stopped_at_keeps_its_place_and_pacing(room):
    """The cursor is often his own last line, which is what /unlearn deletes.
    It used to take the whole dale_state row with it: the notebook re-read
    (and paid for) lines it had read, and the cooldown after a telling-off,
    the one-follow-up-a-day limit and the look limit all started over."""
    rt = room
    await rt.chats.update_config(CHAT, banter_enabled=True)
    await _talk(rt, n=11)
    line = await rt.memory.record_message(
        chat_id=CHAT, role="assistant", message_id=50, dale_mode="quip",
        content="yep, every photo here is Michael", do_embed=False)
    await social_memory.reflect(rt, CHAT)
    assert await _cursor(rt) == line
    await rt.db.execute("UPDATE dale_state SET last_check=now(), last_post=now(), "
                        "last_followup=now() WHERE chat_id=$1", CHAT)
    before = await rt.db.fetchrow("SELECT * FROM dale_state WHERE chat_id=$1", CHAT)

    async def judge(prompt, **kw):
        return "1" if "the bot's own past messages" in prompt else "NONE"

    rt.openai.cheap_completion = AsyncMock(side_effect=judge)
    assert (await rt.memory.unlearn(CHAT, "every photo here is Michael"))["messages"] == 1
    assert not await rt.db.fetchval("SELECT count(*) FROM messages WHERE id=$1", line)
    assert await rt.db.fetchrow("SELECT * FROM dale_state WHERE chat_id=$1", CHAT) == before
    await social_memory.reflect(rt, CHAT)                       # nothing new to read
    assert rt.openai.cheap_chat.await_count == 1
    await _talk(rt, n=10, first=60)
    await social_memory.reflect(rt, CHAT)
    lines = json.loads(rt.openai.cheap_chat.await_args.args[0][1]["content"])["lines"]
    assert [line[4] for line in lines] == [f"Shelving project number {i}" for i in range(60, 70)]


async def test_a_wipe_still_clears_the_notebook_s_place(room):
    rt = room
    await rt.chats.update_config(CHAT, banter_enabled=True)
    await _talk(rt)
    await social_memory.reflect(rt, CHAT)
    assert await _cursor(rt)
    await rt.memory.wipe_conversation(CHAT)
    assert not await rt.db.fetchval("SELECT count(*) FROM dale_state")


async def test_upgrading_drops_the_link_from_the_notebook_s_place_to_one_message(room):
    db = room.db
    await db.execute("ALTER TABLE dale_state ADD CONSTRAINT dale_state_through_id_fkey "
                     "FOREIGN KEY (through_id) REFERENCES messages(id) ON DELETE CASCADE")
    await apply_schema(db)
    await apply_schema(db)
    assert not await db.fetchval("""
        SELECT count(*) FROM pg_constraint
        WHERE conrelid = 'dale_state'::regclass AND contype = 'f'
          AND conkey = ARRAY[(SELECT attnum FROM pg_attribute
                              WHERE attrelid = 'dale_state'::regclass AND attname = 'through_id')]
    """)


# ── the notebook cap ─────────────────────────────────────────────────────────

async def test_the_cap_never_evicts_a_follow_up_still_to_be_asked(room):
    rt = room
    await rt.chats.update_config(CHAT, banter_enabled=True)
    ids = await _talk(rt)
    src = ids[0]
    await rt.db.execute("""
        INSERT INTO dale_notes(chat_id,source_id,kind,subject,topic,detail,confidence,learned_at,due_at,closed_at)
        VALUES ($1,$2,'followup',99,'porch','due in two days',90,now()-interval '10 days',now()+interval '2 days',NULL),
               ($1,$2,'followup',99,'deck','due in a week',90,now()-interval '9 days',now()+interval '7 days',NULL),
               ($1,$2,'followup',99,'fence','came due yesterday',90,now()-interval '10 days',now()-interval '1 day',NULL),
               ($1,$2,'followup',99,'shed','long past',90,now()-interval '10 days',now()-interval '5 days',NULL),
               ($1,$2,'followup',99,'gate','already asked',90,now()-interval '10 days',now()+interval '2 days',now())
    """, CHAT, src)
    await rt.db.execute("""
        INSERT INTO dale_notes(chat_id,source_id,kind,subject,topic,detail,confidence,learned_at)
        SELECT $1,$2,'episode',99,'topic '||i,'detail '||i,90,now()-i*interval '1 minute'
        FROM generate_series(1,148) i
    """, CHAT, src)
    rt.openai.cheap_chat.return_value = json.dumps({"notes": [
        dict(source=3, kind="episode", topic="new", detail="A new episode", confidence=90)]})
    await social_memory.reflect(rt, CHAT)
    left = {r["topic"] for r in await rt.db.fetch("SELECT topic FROM dale_notes")}
    assert len(left) == 150
    assert {"porch", "deck", "fence", "new"} <= left
    assert not {"shed", "gate", "topic 147", "topic 148"} & left


# ── feedback: a telling-off is not applause ──────────────────────────────────

@pytest.mark.parametrize("text, rejected", [
    ("shut up dale", True), ("bad bot lol", True), ("STFU", True), ("go away dale", True),
    ("so annoying", True), ("nobody asked, dale", True), ("Shutup", True),
    ("shut up dale lol", True), ("you're so annoying", True), ("ur annoying dale", True),
    ("dale is annoying", True), ("the bot is really annoying", True),
    ("lol good one", False), ("dale that's not a ramp", False),
    # Delight, said rudely, and agreeing with his gripe.
    ("shut up, that's hilarious \U0001F602", False), ("STFU \U0001F602\U0001F602 that's perfect", False),
    ("omg shut up this is gold", False), ("lmao he's right, that traffic is so annoying", False),
    ("nobody asked but honestly 10/10 dale", False), ("that traffic is so annoying", False),
    ("shut up i'm crying", False), ("stfu \U0001F480\U0001F480", False),
    ("honestly I was going to say the shelf thing is annoying but then I realised it's "
     "actually a pretty good point about the brackets", False),
])
def test_a_short_rebuke_is_a_rejection(text, rejected):
    assert banter.rebuke(text) is rejected


async def test_a_telling_off_marks_his_line_unwelcome_not_engaged(room):
    rt = room
    await rt.chats.update_config(CHAT, banter_enabled=True)
    lines = {}
    for mid, reply in ((13, "shut up dale"), (15, "bad bot lol"), (17, "lol good one"),
                       (19, "omg shut up this is gold")):
        await rt.memory.record_message(chat_id=CHAT, role="assistant", message_id=mid,
                                       content=f"Shelves are a front, line {mid}.",
                                       dale_mode="quip")
        lines[mid] = reply
        await banter.engagement(rt, SimpleNamespace(
            chat=SimpleNamespace(id=CHAT), text=reply,
            reply_to_message=SimpleNamespace(message_id=mid)))
    rows = {r["message_id"]: (r["dale_engaged"], r["dale_rejected"]) for r in await rt.db.fetch(
        "SELECT message_id,dale_engaged,dale_rejected FROM messages WHERE dale_mode IS NOT NULL")}
    assert rows == {13: (True, True), 15: (True, True), 17: (True, False), 19: (True, False)}
    told = (await social_memory.notebook(rt.db, CHAT))["recent reception (never repeat verbatim)"]
    assert sorted(kind for kind, _ in told) == ["avoid", "avoid", "engaged", "engaged"]
    assert banter.cooldown(await social_memory.feedback(rt.db, CHAT)) == 360


# ── no "old line" left in banter ─────────────────────────────────────────────

async def test_banter_is_never_offered_a_canned_line(room, monkeypatch):
    """The canned bits run before banter (ipedro/handlers/chat.py), so banter
    no longer offers the model one of them to reuse."""
    rt = room
    await rt.chats.update_config(CHAT, banter_enabled=True)
    cfg = await rt.chats.get_config(CHAT)
    monkeypatch.setattr(banter, "quiet", lambda _: True)
    await rt.memory.record_message(chat_id=CHAT, role="user", user_id=99, message_id=21,
                                   content="propane and propane accessories", do_embed=False)
    rt.openai.cheap_chat.return_value = '{"action":"bit","value":"x"}'
    msg = SimpleNamespace(message_id=21, text="propane and propane accessories",
                          caption=None, reply=AsyncMock())
    await banter.consider(rt, cfg, msg)
    payload = json.loads(rt.openai.cheap_chat.await_args.args[0][1]["content"])
    assert "optional old line" not in payload
    assert '"bit"' not in rt.openai.cheap_chat.await_args.args[0][0]["content"]
    msg.reply.assert_not_awaited()


# ── what the docs say ────────────────────────────────────────────────────────

def _doc(name):
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    return " ".join((root / name).read_text().split())


def test_the_docs_say_banter_is_off_until_turned_on():
    """docs/COMMANDS.md, README.md, docs/UNRAID.md and docs/MEMORY.md."""
    commands = _doc("docs/COMMANDS.md")
    assert "| `banter` | `on` / `off` — Dale only, in groups. Off by default." in commands
    assert "Off: none of it; notes already written stay stored, unused" in commands
    assert "| `confessions` | `on` / `off`" in commands and "The sender is not stored." in commands
    assert "Banter is off in every group until an admin turns it on" in _doc("README.md")
    assert "`/chat_config banter on`" in _doc("docs/UNRAID.md")
    assert "Banter off means no learning" in _doc("docs/MEMORY.md")
    for doc in ("README.md", "docs/COMMANDS.md", "docs/MEMORY.md", "docs/SECURITY.md",
                "docs/UNRAID.md"):
        text = _doc(doc).lower()
        assert "banter is on by default" not in text, doc
        assert "bits off in groups" not in text, doc


def test_the_documented_banter_numbers_match_the_code():
    """docs/SECURITY.md ("Spend") and docs/MEMORY.md quote these."""
    import inspect

    from scripts import seed_dale_history

    reflect = inspect.getsource(social_memory.reflect)
    for needle in ("recent_messages(chat_id, 32)", "range_for_summary(chat_id, cursor, 32)",
                   "t.content[:420]", "max_tokens=700", "len(turns) < 10", "< 900",
                   "OFFSET 150"):
        assert needle in reflect, needle
    assert social_memory._WINDOW_TRIES == 4
    assert "len(notes) >= 8" in inspect.getsource(social_memory.notebook)
    assert "items[:6]" in inspect.getsource(social_memory.validated)
    assert "[:240]" in inspect.getsource(social_memory.validated)
    consider = inspect.getsource(banter.consider)
    assert "max_tokens=150" in consider and "interval '2 minutes'" in consider
    assert ">= 180" in inspect.getsource(banter.quiet)
    assert "stop.wait(), 300" in inspect.getsource(banter.run)
    assert "now()-interval '24 hours'" in inspect.getsource(banter.tick)
    row = dict(dale_mode="quip", dale_rejected=False, dale_engaged=True, votes=1)
    assert banter.cooldown([row]) == 20
    assert banter.cooldown([row | dict(dale_rejected=True)]) == 360
    importer = inspect.getsource(seed_dale_history)
    for needle in ("LIMIT 100", "LIMIT 240", "t.content[:320]", "max_tokens=600",
                   "range(2)", "< 120"):
        assert needle in importer, needle
    security, memory = _doc("docs/SECURITY.md"), _doc("docs/MEMORY.md")
    for needle in ("at most one call per group per five minutes", "up to 32 messages of up to "
                   "420 characters and writes at most 700 tokens", "5, 10, 20, 40, then 60 minutes",
                   "one call (150 tokens out) per look, at most one look per group every two minutes",
                   "within three minutes of his last message",
                   "the same messages failing four times in a row are skipped",
                   "one embedding request per 100 retained messages",
                   "one low-cost call per 240 messages (up to 240 lines of 320 characters in, "
                   "600 tokens out, one retry"):
        assert needle in security, needle
    for needle in ("up to 32 messages and six new or changed notes per call",
                   "It keeps the newest 150 per group", "up to eight notes",
                   "it stops adding at 120 notes"):
        assert needle in memory, needle


def test_every_chat_config_switch_has_a_row_in_the_docs():
    """`banter` and `confessions` were settable for a release before the
    /chat_config table in docs/COMMANDS.md had a row for either."""
    import re

    from ipedro.handlers.ai import _SWITCHES

    rows = set(re.findall(r"^\| `(\w+)` \|", _doc_lines("docs/COMMANDS.md"), re.M))
    for column in set(_SWITCHES.values()):
        names = {name for name, col in _SWITCHES.items() if col == column}
        assert names & rows, column


def _doc_lines(name):
    from pathlib import Path
    return (Path(__file__).resolve().parent.parent / name).read_text()
