"""SQL-backed repositories. All DB writes go through these helpers."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Sequence

from ipedro.db.pool import Database

log = logging.getLogger(__name__)


# ---------------------------------------------------------------- chats/users
@dataclass
class ChatConfig:
    chat_id: int
    response_policy: str
    ambient_probability: float
    persona: str
    persona_custom: str | None
    duckhunt_enabled: bool
    voice_transcribe: bool
    memory_enabled: bool
    share_photo_enabled: bool = False
    comic_enabled: bool = False
    fortune_enabled: bool = False
    ether_enabled: bool = False
    duck_names_public: bool = True
    # Vestigial: the daily on-this-day auto-post was replaced by the monthly
    # recap. Column and field kept only to avoid a pointless migration;
    # /onthisday is manual-only and unconditional.
    on_this_day_enabled: bool = True
    monthly_recap_enabled: bool = True
    automod_enabled: bool = True
    vision_enabled: bool = True
    banter_enabled: bool = False
    confessions_enabled: bool = False


class ChatRepo:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def upsert_chat(self, chat_id: int, chat_type: str, title: str | None) -> None:
        await self.db.execute(
            """
            INSERT INTO chats (chat_id, type, title)
            VALUES ($1, $2, $3)
            ON CONFLICT (chat_id) DO UPDATE
                SET type = EXCLUDED.type,
                    title = EXCLUDED.title,
                    last_seen = NOW()
            """,
            chat_id, chat_type, title,
        )

    async def list_known(self) -> list[dict[str, Any]]:
        rows = await self.db.fetch(
            "SELECT chat_id, type, title, last_seen FROM chats ORDER BY last_seen DESC"
        )
        return [dict(r) for r in rows]

    async def get_config(self, chat_id: int) -> ChatConfig | None:
        row = await self.db.fetchrow(
            "SELECT * FROM chat_config WHERE chat_id = $1", chat_id
        )
        if not row:
            return None
        return ChatConfig(
            chat_id=row["chat_id"],
            response_policy=row["response_policy"],
            ambient_probability=float(row["ambient_probability"]),
            persona=row["persona"],
            persona_custom=row["persona_custom"],
            duckhunt_enabled=row["duckhunt_enabled"],
            voice_transcribe=row["voice_transcribe"],
            memory_enabled=row["memory_enabled"],
            share_photo_enabled=bool(row["share_photo_enabled"]),
            comic_enabled=bool(row["comic_enabled"]),
            fortune_enabled=bool(row["fortune_enabled"]),
            ether_enabled=bool(row["ether_enabled"]),
            duck_names_public=bool(row["duck_names_public"]),
            on_this_day_enabled=bool(row["on_this_day_enabled"]),
            monthly_recap_enabled=bool(row["monthly_recap_enabled"]),
            automod_enabled=bool(row["automod_enabled"]),
            vision_enabled=bool(row["vision_enabled"]),
            banter_enabled=bool(row.get("banter_enabled", False)),
            confessions_enabled=bool(row.get("confessions_enabled", False)),
        )

    async def upsert_default_config(
        self,
        chat_id: int,
        response_policy: str,
        ambient_probability: float,
        persona: str,
        duckhunt_enabled: bool,
        share_photo_enabled: bool = False,
    ) -> ChatConfig:
        row = await self.db.fetchrow(
            """
            INSERT INTO chat_config (chat_id, response_policy, ambient_probability,
                                     persona, duckhunt_enabled, share_photo_enabled)
            VALUES ($1, $2, $3, $4, $5, $6)
            ON CONFLICT (chat_id) DO UPDATE
                SET updated_at = chat_config.updated_at  -- no-op update to return row
            RETURNING *
            """,
            chat_id, response_policy, ambient_probability, persona,
            duckhunt_enabled, share_photo_enabled,
        )
        assert row is not None
        return ChatConfig(
            chat_id=row["chat_id"],
            response_policy=row["response_policy"],
            ambient_probability=float(row["ambient_probability"]),
            persona=row["persona"],
            persona_custom=row["persona_custom"],
            duckhunt_enabled=row["duckhunt_enabled"],
            voice_transcribe=row["voice_transcribe"],
            memory_enabled=row["memory_enabled"],
            share_photo_enabled=bool(row["share_photo_enabled"]),
            comic_enabled=bool(row["comic_enabled"]),
            fortune_enabled=bool(row["fortune_enabled"]),
            ether_enabled=bool(row["ether_enabled"]),
            duck_names_public=bool(row["duck_names_public"]),
            on_this_day_enabled=bool(row["on_this_day_enabled"]),
            monthly_recap_enabled=bool(row["monthly_recap_enabled"]),
            automod_enabled=bool(row["automod_enabled"]),
            vision_enabled=bool(row["vision_enabled"]),
            banter_enabled=bool(row.get("banter_enabled", False)),
            confessions_enabled=bool(row.get("confessions_enabled", False)),
        )

    async def update_config(self, chat_id: int, **fields: Any) -> None:
        allowed = {
            "banter_enabled", "confessions_enabled",
            "response_policy", "ambient_probability", "persona", "persona_custom",
            "duckhunt_enabled", "voice_transcribe", "memory_enabled",
            "share_photo_enabled", "comic_enabled", "fortune_enabled",
            "ether_enabled", "duck_names_public", "on_this_day_enabled",
            "monthly_recap_enabled", "automod_enabled", "vision_enabled",
        }
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return
        sets = ", ".join(f"{k} = ${i + 2}" for i, k in enumerate(updates))
        await self.db.execute(
            f"UPDATE chat_config SET {sets}, updated_at = NOW() WHERE chat_id = $1",
            chat_id, *updates.values(),
        )


class UserRepo:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def upsert_user(
        self,
        user_id: int,
        username: str | None,
        first_name: str | None,
        last_name: str | None,
        is_bot: bool = False,
    ) -> None:
        await self.db.execute(
            """
            INSERT INTO users (user_id, username, first_name, last_name, is_bot)
            VALUES ($1, $2, $3, $4, $5)
            ON CONFLICT (user_id) DO UPDATE
                SET username = EXCLUDED.username,
                    first_name = EXCLUDED.first_name,
                    last_name = EXCLUDED.last_name,
                    is_bot = EXCLUDED.is_bot,
                    last_seen = NOW()
            """,
            user_id, username, first_name, last_name, is_bot,
        )


# ---------------------------------------------------------------- messages
@dataclass
class StoredMessage:
    id: int
    chat_id: int
    message_id: int | None
    user_id: int | None
    role: str
    content: str
    tokens: int | None
    created_at: datetime
    # Display name of the speaker, joined from the users table when the
    # message is fetched via MessageRepo.recent / .range_for_summary.
    # None for the bot's own assistant turns and for rows fetched through
    # paths that don't perform the join. Callers that need to label a
    # message in the AI context / summary use this directly.
    author_name: str | None = None


# SQL fragment used by every SELECT that wants a speaker-labeled row.
# COALESCE picks the best name available: first_name+last_name → username
# → a stable 'user<id>' fallback. Kept here so the format never drifts.
_MESSAGE_WITH_NAME_SELECT = """
    SELECT m.id, m.chat_id, m.message_id, m.user_id, m.role, m.content,
           m.tokens, m.created_at,
           COALESCE(
               NULLIF(TRIM(CONCAT_WS(' ', u.first_name, u.last_name)), ''),
               u.username,
               CASE WHEN m.user_id IS NOT NULL
                    THEN 'user' || m.user_id::text END
           ) AS author_name
      FROM messages m
      LEFT JOIN users u ON u.user_id = m.user_id
"""


class MessageRepo:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def add(
        self,
        chat_id: int,
        role: str,
        content: str,
        *,
        message_id: int | None = None,
        user_id: int | None = None,
        tokens: int | None = None,
        dale_mode: str | None = None,
        queue_index: bool = False,
    ) -> int:
        # Silently dedupe Telegram messages with the same (chat_id, message_id).
        val = await self.db.fetchval(
            """
            INSERT INTO messages (chat_id, message_id, user_id, role, content, tokens, dale_mode, index_after)
            VALUES ($1, $2, $3, $4, $5, $6, $7, CASE WHEN $8 THEN now() END)
            ON CONFLICT (chat_id, message_id) DO UPDATE SET content = messages.content
            RETURNING id
            """,
            chat_id, message_id, user_id, role, content, tokens, dale_mode, queue_index,
        )
        return int(val)

    async def recent(self, chat_id: int, limit: int) -> list[StoredMessage]:
        rows = await self.db.fetch(
            _MESSAGE_WITH_NAME_SELECT
            + " WHERE m.chat_id = $1 ORDER BY m.id DESC LIMIT $2",
            chat_id, limit,
        )
        return [StoredMessage(**dict(r)) for r in reversed(rows)]

    async def count_since(self, chat_id: int, since_id: int) -> int:
        val = await self.db.fetchval(
            "SELECT COUNT(*) FROM messages WHERE chat_id = $1 AND id > $2",
            chat_id, since_id,
        )
        return int(val or 0)

    async def range_for_summary(
        self, chat_id: int, after_id: int, limit: int
    ) -> list[StoredMessage]:
        rows = await self.db.fetch(
            _MESSAGE_WITH_NAME_SELECT
            + " WHERE m.chat_id = $1 AND m.id > $2 ORDER BY m.id ASC LIMIT $3",
            chat_id, after_id, limit,
        )
        return [StoredMessage(**dict(r)) for r in rows]


# ---------------------------------------------------------------- summaries
@dataclass
class StoredSummary:
    id: int
    chat_id: int
    summary: str
    covers_until_id: int
    created_at: datetime


class SummaryRepo:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def latest(self, chat_id: int) -> StoredSummary | None:
        # Explicit columns: a future ADD COLUMN must not explode the splat.
        row = await self.db.fetchrow(
            "SELECT id, chat_id, summary, covers_until_id, created_at "
            "  FROM summaries WHERE chat_id = $1 ORDER BY id DESC LIMIT 1",
            chat_id,
        )
        return StoredSummary(**dict(row)) if row else None

    async def add(self, chat_id: int, summary: str, covers_until_id: int) -> int:
        val = await self.db.fetchval(
            "INSERT INTO summaries (chat_id, summary, covers_until_id) "
            "VALUES ($1, $2, $3) RETURNING id",
            chat_id, summary, covers_until_id,
        )
        return int(val)


# ---------------------------------------------------------------- facts
@dataclass
class StoredFact:
    id: int
    chat_id: int
    user_id: int | None
    fact: str
    source_msg: int | None
    created_at: datetime


class FactRepo:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def add(
        self, chat_id: int, fact: str, user_id: int | None = None,
        source_msg: int | None = None,
    ) -> int:
        val = await self.db.fetchval(
            "INSERT INTO facts (chat_id, user_id, fact, source_msg) "
            "VALUES ($1, $2, $3, $4) RETURNING id",
            chat_id, user_id, fact, source_msg,
        )
        return int(val)

    async def list_for_chat(self, chat_id: int, limit: int = 50) -> list[StoredFact]:
        # Explicit columns: a future ADD COLUMN must not explode the splat.
        rows = await self.db.fetch(
            "SELECT id, chat_id, user_id, fact, source_msg, created_at "
            "  FROM facts WHERE chat_id = $1 ORDER BY id DESC LIMIT $2",
            chat_id, limit,
        )
        return [StoredFact(**dict(r)) for r in rows]

    async def delete(self, fact_id: int) -> None:
        await self.db.execute(
            "WITH forgotten AS (DELETE FROM facts WHERE id = $1 RETURNING id, chat_id) "
            "DELETE FROM embeddings e USING forgotten f WHERE e.ref_kind = 'fact' "
            "AND e.ref_id = f.id AND e.chat_id = f.chat_id", fact_id,
        )


# ---------------------------------------------------------------- embeddings
class EmbeddingRepo:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def upsert(
        self,
        chat_id: int,
        ref_kind: str,
        ref_id: int,
        content: str,
        embedding: Sequence[float] | None,
    ) -> None:
        try:
            await self.db.execute(
                """
                INSERT INTO embeddings (chat_id, ref_kind, ref_id, content, embedding)
                VALUES ($1, $2, $3, $4, $5)
                ON CONFLICT (chat_id, ref_kind, ref_id) DO UPDATE
                    SET content = EXCLUDED.content,
                        embedding = EXCLUDED.embedding
                """,
                chat_id, ref_kind, ref_id, content, list(embedding) if embedding else None,
            )
        except Exception as exc:
            log.warning("Embedding upsert failed (ref=%s/%s): %s", ref_kind, ref_id, exc)

    async def search(
        self, chat_id: int, embedding: Sequence[float], k: int = 6,
        *, ref_kind: str | None = None,
    ) -> list[dict[str, Any]]:
        """Nearest ``k`` embeddings in this chat. ``ref_kind`` restricts the
        search to one kind (e.g. 'media') at the database level — filtering
        the ref_kind AFTER fetching a chat-wide top-k would let unrelated
        message/fact/summary hits starve out a real match that didn't make
        the unfiltered top-k cut."""
        try:
            rows = await self.db.fetch(
                f"""
                SELECT e.ref_kind, e.ref_id, e.content,
                       1 - (e.embedding <=> $2) AS similarity,
                       COALESCE(
                           NULLIF(TRIM(CONCAT_WS(' ', u.first_name, u.last_name)), ''),
                           u.username
                       ) AS author_name
                  FROM embeddings e
                  LEFT JOIN messages m
                         ON e.ref_kind = 'message' AND m.id = e.ref_id
                  LEFT JOIN users u ON u.user_id = m.user_id
                 WHERE e.chat_id = $1 AND e.embedding IS NOT NULL
                   AND (e.ref_kind <> 'fact' OR EXISTS (
                       SELECT 1 FROM facts f WHERE f.id = e.ref_id AND f.chat_id = e.chat_id
                   ))
                 {"AND e.ref_kind = $4" if ref_kind is not None else ""}
                 ORDER BY e.embedding <=> $2
                 LIMIT $3
                """,
                *((chat_id, list(embedding), k, ref_kind)
                  if ref_kind is not None else (chat_id, list(embedding), k)),
            )
            return [dict(r) for r in rows]
        except Exception as exc:
            log.warning("Vector search unavailable: %s", exc)
            return []


# ---------------------------------------------------------------- audit
class CommandLogRepo:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def add(
        self,
        chat_id: int | None,
        user_id: int | None,
        command: str,
        args: str | None,
        success: bool,
        error: str | None = None,
    ) -> None:
        await self.db.execute(
            """
            INSERT INTO command_log (chat_id, user_id, command, args, success, error)
            VALUES ($1, $2, $3, $4, $5, $6)
            """,
            chat_id, user_id, command, args, success, error,
        )

    async def tail(self, limit: int = 20) -> list[dict[str, Any]]:
        rows = await self.db.fetch(
            "SELECT chat_id, user_id, command, args, success, error, created_at "
            "  FROM command_log ORDER BY id DESC LIMIT $1",
            limit,
        )
        return [dict(r) for r in rows]


class ActivityLogRepo:
    """Durable 'why did/didn't the bot reply' history — see schema.sql for
    the rationale on why this is separate from command_log and from the
    in-memory ring buffer logging_setup.py keeps."""

    def __init__(self, db: Database) -> None:
        self.db = db

    async def log(
        self,
        chat_id: int | None,
        event_type: str,
        detail: str | None = None,
        *,
        message_id: int | None = None,
    ) -> None:
        await self.db.execute(
            """
            INSERT INTO activity_log (chat_id, message_id, event_type, detail)
            VALUES ($1, $2, $3, $4)
            """,
            chat_id, message_id, event_type, detail,
        )

    async def recent(
        self,
        chat_id: int | None = None,
        limit: int = 50,
        event_type: str | None = None,
    ) -> list[dict[str, Any]]:
        """Most recent rows, newest first. Optional chat/type filters —
        omitting both gives a cross-chat feed, for the admin view."""
        conditions: list[str] = []
        args: list[Any] = []
        if chat_id is not None:
            args.append(chat_id)
            conditions.append(f"chat_id = ${len(args)}")
        if event_type is not None:
            args.append(event_type)
            conditions.append(f"event_type = ${len(args)}")
        where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        args.append(limit)
        rows = await self.db.fetch(
            f"SELECT chat_id, message_id, event_type, detail, created_at "
            f"  FROM activity_log {where} "
            f"  ORDER BY id DESC LIMIT ${len(args)}",
            *args,
        )
        return [dict(r) for r in rows]
