"""Duckhunt persistence + lifecycle (DB-backed)."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import random
import time
import weakref
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from ipedro.db.pool import Database
from ipedro.duckhunt import battle
from ipedro.duckhunt.scoring import (
    ActionOutcome, bang_outcome, base_points, bef_dice_passes,
    bef_refusal_outcome, bef_success_outcome, boss_required_hits,
    current_holiday, ignore_outcome, roll_is_boss, roll_rarity,
)

log = logging.getLogger(__name__)


@dataclass
class ActiveDuck:
    id: int
    chat_id: int
    rarity: str
    spawned_at: datetime
    expires_at: datetime
    boss_required_hits: int | None = None
    boss_current_hits: int = 0
    battle: dict | None = None      # a D&D-style fight; see duckhunt/battle.py

    @property
    def is_boss(self) -> bool:
        return self.boss_required_hits is not None

    @property
    def is_battle(self) -> bool:
        return isinstance(self.battle, dict)

@dataclass
class PendingBefChallenge:
    chat_id: int
    user_id: int
    challenge: str
    kind: str
    prompt_message_id: int | None
    created_at: datetime
    duck_id: int | None = None      # the duck it was issued over; None: none


@dataclass
class StealResult:
    """How a try at taking someone else's duck came out.

    ``status`` is ``stolen`` (the duck is the thief's now), ``too_late`` (the
    challenge's owner, or someone faster, had already cleared it) or
    ``no_duck`` (there is no duck of that challenge left to take)."""
    status: str
    outcome: ActionOutcome | None = None
    duck: ActiveDuck | None = None


def _battle_of(row) -> dict | None:
    raw = row.get("battle")
    return json.loads(raw) if isinstance(raw, str) else raw


_battle_locks: "weakref.WeakValueDictionary[int, asyncio.Lock]" = (
    weakref.WeakValueDictionary()
)


def _battle_lock(duck_id: int) -> asyncio.Lock:
    lock = _battle_locks.get(duck_id)
    if lock is None:
        lock = _battle_locks[duck_id] = asyncio.Lock()
    return lock


def _row_to_active_duck(row) -> ActiveDuck:
    return ActiveDuck(
        id=row["id"], chat_id=row["chat_id"], rarity=row["rarity"],
        spawned_at=row["spawned_at"], expires_at=row["expires_at"],
        boss_required_hits=row.get("boss_required_hits") if isinstance(row, dict)
            else row["boss_required_hits"],
        boss_current_hits=(
            row.get("boss_current_hits", 0) if isinstance(row, dict)
            else (row["boss_current_hits"] or 0)
        ),
        battle=_battle_of(row),
    )


class DuckhuntService:
    def __init__(self, db: Database) -> None:
        self.db = db

    # ------------------------------------------------------------ spawn
    async def active_duck(self, chat_id: int) -> ActiveDuck | None:
        row = await self.db.fetchrow(
            "SELECT id, chat_id, rarity, spawned_at, expires_at, "
            "       boss_required_hits, boss_current_hits, battle "
            "  FROM duck_events "
            " WHERE chat_id = $1 AND resolved = FALSE "
            "   AND expires_at > NOW() "
            " ORDER BY id DESC LIMIT 1",
            chat_id,
        )
        return _row_to_active_duck(row) if row else None

    async def spawn_duck(
        self, chat_id: int, lifetime_seconds: int,
        rng: random.Random | None = None,
        force_battle: bool = False,
    ) -> ActiveDuck:
        # Clear out any already-expired duck first (idempotency).
        await self.expire_old_ducks(chat_id)
        on_holiday = current_holiday() is not None
        rarity = roll_rarity(rng, on_holiday=on_holiday)
        is_boss = roll_is_boss(rng)
        if force_battle:
            is_boss = False
        required_hits = boss_required_hits() if is_boss else None
        r = rng if rng is not None else random
        fight = None
        if not is_boss and (
            force_battle or r.random() < battle.BATTLE_SPAWN_CHANCE
        ):
            fight = battle.new_state(rng)
        expires = datetime.now(timezone.utc) + timedelta(seconds=lifetime_seconds)
        row = await self.db.fetchrow(
            "INSERT INTO duck_events (chat_id, rarity, expires_at, "
            "                         boss_required_hits, battle) "
            "VALUES ($1, $2, $3, $4, $5::jsonb) "
            "RETURNING id, chat_id, rarity, spawned_at, expires_at, "
            "          boss_required_hits, boss_current_hits, battle",
            chat_id, rarity, expires, required_hits,
            json.dumps(fight) if fight else None,
        )
        assert row is not None
        log.info(
            "Spawned %sduck in chat %s (event id=%s).",
            "BOSS " if is_boss else "", chat_id, row["id"],
        )
        return _row_to_active_duck(row)

    async def retire_unannounced(self, duck_id: int) -> None:
        """Take back a duck whose announcement never went out. The row is
        written before the message is sent, so a failed send used to leave
        an active duck nobody could see: it blocked every new spawn for the
        rest of its lifetime (up to a day) and could only be found by typing
        `bang` blind."""
        await self.db.execute(
            "UPDATE duck_events SET resolved = TRUE, resolved_action = 'expired', "
            " resolved_at = NOW() WHERE id = $1 AND resolved = FALSE",
            duck_id,
        )

    async def expire_old_ducks(self, chat_id: int | None = None) -> int:
        if chat_id is not None:
            res = await self.db.execute(
                "UPDATE duck_events SET resolved = TRUE, resolved_action = 'expired', "
                " resolved_at = NOW() "
                " WHERE chat_id = $1 AND resolved = FALSE AND expires_at <= NOW()",
                chat_id,
            )
        else:
            res = await self.db.execute(
                "UPDATE duck_events SET resolved = TRUE, resolved_action = 'expired', "
                " resolved_at = NOW() "
                " WHERE resolved = FALSE AND expires_at <= NOW()"
            )
        try:
            return int(res.split()[-1])
        except Exception:
            return 0

    async def probabilistically_depart(
        self,
        tick_seconds: float,
        half_life_seconds: float,
        rng: random.Random | None = None,
    ) -> list[int]:
        """For each active duck, roll the leave-die based on tick_seconds and
        the configured half-life. Returns the chat_ids that lost their duck so
        the spawner can announce departures if it likes.
        """
        r = rng if rng is not None else random
        # A duck nobody has swung at wanders off like any other. One being
        # fought stays put until the fight has gone quiet, then always leaves.
        rows = await self.db.fetch(
            "SELECT id, chat_id, "
            "  COALESCE(battle->'players' <> '{}'::jsonb, FALSE) AS fought "
            "  FROM duck_events "
            " WHERE resolved = FALSE AND expires_at > NOW() "
            "   AND (battle IS NULL OR battle->'players' = '{}'::jsonb "
            "        OR NOT EXISTS (SELECT 1 FROM jsonb_each(battle->'players') p "
            "             WHERE (p.value->>'last')::float8 "
            "                   > EXTRACT(EPOCH FROM NOW()) - $1))",
            float(battle.QUIET_SECONDS),
        )
        departed: list[int] = []
        # P(leave during tick) = 1 - 0.5^(tick / half_life)
        if half_life_seconds <= 0:
            return departed
        p_leave = 1.0 - math.pow(0.5, tick_seconds / half_life_seconds)
        for row in rows:
            if row.get("fought") or r.random() <= p_leave:
                await self.db.execute(
                    "UPDATE duck_events SET resolved = TRUE, "
                    " resolved_action = 'departed', resolved_at = NOW() "
                    " WHERE id = $1 AND resolved = FALSE",
                    row["id"],
                )
                departed.append(row["chat_id"])
        return departed

    # ------------------------------------------------------------ resolution helpers
    async def _resolve(
        self, event_id: int, user_id: int, action: str, points: int,
    ) -> bool:
        """Claim this duck for resolution. Returns True iff THIS call
        flipped it — the WHERE resolved = FALSE guard means a second,
        near-simultaneous caller affects zero rows. Callers must gate
        stat credit on this return value, not on outcome.resolves_duck
        alone, or two racing bang/bef replies on the same duck can both
        be scored."""
        status = await self.db.execute(
            "UPDATE duck_events SET resolved = TRUE, resolved_by = $1, "
            "resolved_action = $2, resolved_at = NOW(), points_awarded = $3 "
            "WHERE id = $4 AND resolved = FALSE",
            user_id, action, points, event_id,
        )
        try:
            return int(status.split()[-1]) > 0
        except (AttributeError, ValueError, IndexError):
            return False

    async def _bump_stats(
        self,
        chat_id: int,
        user_id: int,
        display_name: str,
        action: str,
        outcome: ActionOutcome,
    ) -> None:
        killed = befriended = ignored = misses = 0
        if action == "bang":
            if outcome.success:
                killed = 1
            else:
                misses = 1
        elif action == "bef" and outcome.success:
            befriended = 1
        elif action == "ignore":
            # 'ignore' is never tallied as a real action stat increment here -
            # see also the "no-op on bef refusal" rule. Original V1 counted
            # ignore separately; we mirror that for back-compat.
            ignored = 1

        await self.db.execute(
            """
            INSERT INTO duck_stats (chat_id, user_id, display_name, killed, befriended,
                                    ignored, misses, points, streak,
                                    best_streak, last_action_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8,
                    GREATEST($9, 0),
                    GREATEST($9, 0),
                    NOW())
            ON CONFLICT (chat_id, user_id) DO UPDATE SET
                display_name = EXCLUDED.display_name,
                killed       = duck_stats.killed     + EXCLUDED.killed,
                befriended   = duck_stats.befriended + EXCLUDED.befriended,
                ignored      = duck_stats.ignored    + EXCLUDED.ignored,
                misses       = duck_stats.misses     + EXCLUDED.misses,
                points       = duck_stats.points     + EXCLUDED.points,
                streak       = GREATEST(0, duck_stats.streak + $9),
                best_streak  = GREATEST(duck_stats.best_streak,
                                         GREATEST(0, duck_stats.streak + $9)),
                last_action_at = NOW()
            """,
            chat_id, user_id, display_name,
            killed, befriended, ignored, misses,
            outcome.points_delta, outcome.streak_delta,
        )

    # ------------------------------------------------------------ public actions
    async def cooldown_ok(self, chat_id: int, user_id: int, cooldown_seconds: int) -> bool:
        row = await self.db.fetchrow(
            "SELECT last_action_at FROM duck_stats WHERE chat_id = $1 AND user_id = $2",
            chat_id, user_id,
        )
        if not row or not row["last_action_at"]:
            return True
        delta = (datetime.now(timezone.utc) - row["last_action_at"]).total_seconds()
        return delta >= cooldown_seconds

    async def handle_bang(
        self, *, chat_id: int, user_id: int, display_name: str,
        rng: random.Random | None = None,
        forced_success: bool | None = None,
    ) -> tuple[ActionOutcome, ActiveDuck] | tuple[None, None]:
        """Resolve a `bang` action against the current active duck.

        ``forced_success`` is an admin debug-toggle escape hatch
        (``always_hit`` / ``always_miss`` in :mod:`ipedro.duckhunt.debug_toggles`).
        When True/False, the dice roll is skipped and a hit/miss outcome
        is fabricated. None means "roll normally". Boss ducks ignore the
        flag — they have their own attribution flow.
        """
        duck = await self.active_duck(chat_id)
        if not duck:
            return None, None
        if duck.is_boss:
            return await self._handle_bang_boss(duck, user_id, display_name, rng)
        stats = await self.db.fetchval(
            "SELECT COALESCE(streak, 0) FROM duck_stats "
            "WHERE chat_id = $1 AND user_id = $2",
            chat_id, user_id,
        ) or 0
        if forced_success is True:
            outcome = ActionOutcome(
                success=True, points_delta=1, streak_delta=1,
                message="You shot the duck! +1 [debug: always_hit]",
                resolves_duck=True,
            )
        elif forced_success is False:
            outcome = ActionOutcome(
                success=False, points_delta=0,
                streak_delta=-int(stats),
                message="You missed! [debug: always_miss]",
                resolves_duck=False,
            )
        else:
            outcome = bang_outcome(duck.rarity, int(stats), rng)
        # Only the caller who actually claims the duck (the row-level
        # WHERE resolved = FALSE guard in _resolve) gets credited. A miss
        # or partial outcome never contends for the duck, so it's credited
        # unconditionally same as before; a resolving hit is credited only
        # if it wins the race.
        if outcome.resolves_duck:
            claimed = await self._resolve(
                duck.id, user_id, "bang", outcome.points_delta,
            )
            if not claimed:
                # Someone else's shot landed first. Telling the loser "you
                # shot the duck! +1" while paying nothing was the old answer;
                # "there's no duck" is true, and isn't a miss either.
                return None, None
            await self._bump_stats(chat_id, user_id, display_name, "bang", outcome)
        else:
            await self._bump_stats(chat_id, user_id, display_name, "bang", outcome)
        return outcome, duck

    async def _handle_bang_boss(
        self, duck: ActiveDuck, user_id: int, display_name: str,
        rng: random.Random | None = None,
    ) -> tuple[ActionOutcome, ActiveDuck] | tuple[None, None]:
        """A bang on a boss duck. Bosses always take the hit; killing blow
        awards a bonus to the killer; everyone who contributed gets credit."""
        from ipedro.duckhunt.scoring import ActionOutcome  # local import
        required = duck.boss_required_hits or 1
        # Count the hit only while the boss is still standing: unresolved AND
        # short of its last hit. Hits that arrive together, or after the kill
        # or the boss wandering off, get NULL back and no credit (they used to
        # pay out on a dead duck and show "(4/3)").
        new_hits = await self.db.fetchval(
            "UPDATE duck_events SET boss_current_hits = boss_current_hits + 1 "
            " WHERE id = $1 AND resolved = FALSE AND boss_current_hits < $2 "
            " RETURNING boss_current_hits",
            duck.id, required,
        )
        if new_hits is None:
            # Not a miss (a miss can draw a challenge): the boss is simply no
            # longer there, which is what "no active duck" already says.
            return None, None
        # Per-user attribution row, for the participation credit at the kill.
        await self.db.execute(
            """
            INSERT INTO duck_boss_hits (duck_id, user_id, display_name, hits)
            VALUES ($1, $2, $3, 1)
            ON CONFLICT (duck_id, user_id) DO UPDATE SET
                hits = duck_boss_hits.hits + 1,
                display_name = EXCLUDED.display_name
            """,
            duck.id, user_id, display_name,
        )
        small_pts = max(1, base_points(duck.rarity) // 4)
        # == , not >=: boss_current_hits increments by exactly 1 per call
        # and RETURNING is atomic per row, so exactly one call ever sees
        # new_hits == required. >= let every LATER hit (after the boss was
        # already dead) re-enter this branch too, awarding a second
        # killing-blow bonus and a second kill credit.
        if new_hits == required:
            # Killing blow.
            big_pts = base_points(duck.rarity) * 2
            outcome = ActionOutcome(
                success=True,
                points_delta=big_pts,
                streak_delta=1,
                message=(
                    f"BOOM. {display_name} lands the killing blow on the "
                    f"BOSS duck! +{big_pts} bonus."
                ),
                resolves_duck=True,
            )
            # Award the killer.
            await self._bump_stats(
                duck.chat_id, user_id, display_name, "bang", outcome,
            )
            # Award everyone who hit at all (small participation points).
            contributors = await self.db.fetch(
                "SELECT user_id, display_name, hits FROM duck_boss_hits "
                "WHERE duck_id = $1",
                duck.id,
            )
            for c in contributors:
                if c["user_id"] == user_id:
                    continue
                share_outcome = ActionOutcome(
                    success=True,
                    points_delta=small_pts * int(c["hits"]),
                    streak_delta=0,
                    message="",
                    resolves_duck=False,
                )
                # "boss_hit", not "bang": participation credit must not
                # count as a kill — one boss is one duck killed, total.
                await self._bump_stats(
                    duck.chat_id, c["user_id"], c["display_name"],
                    "boss_hit", share_outcome,
                )
            await self._resolve(
                duck.id, user_id, "bang", outcome.points_delta,
            )
            return outcome, duck
        # Not yet down.
        progress = f"{new_hits}/{required}"
        outcome = ActionOutcome(
            success=True,
            points_delta=small_pts,
            streak_delta=0,
            message=(
                f"💥 Hit on the BOSS duck "
                f"({progress}). +{small_pts}"
            ),
            resolves_duck=False,
        )
        # "boss_hit": a non-killing hit earns points but is not a kill —
        # otherwise a 3-hit boss inflated `killed` by 3+ across the chat.
        await self._bump_stats(
            duck.chat_id, user_id, display_name, "boss_hit", outcome,
        )
        return outcome, duck

    async def handle_ignore(
        self, *, chat_id: int, user_id: int, display_name: str,
        rng: random.Random | None = None,
    ) -> tuple[ActionOutcome, ActiveDuck] | tuple[None, None]:
        duck = await self.active_duck(chat_id)
        if not duck:
            return None, None
        outcome = ignore_outcome(duck.rarity, rng)
        if outcome.resolves_duck:
            claimed = await self._resolve(
                duck.id, user_id, "ignore", outcome.points_delta,
            )
            if not claimed:
                return None, None               # it was already gone
            await self._bump_stats(chat_id, user_id, display_name, "ignore", outcome)
        else:
            await self._bump_stats(chat_id, user_id, display_name, "ignore", outcome)
        return outcome, duck

    async def handle_bef(
        self,
        *,
        chat_id: int,
        user_id: int,
        display_name: str,
        ai_verdict: bool | None,
        ai_line: str | None,
        rng: random.Random | None = None,
    ) -> tuple[ActionOutcome, ActiveDuck] | tuple[None, None]:
        """Apply the two-stage bef flow.

        Caller is expected to have:
          - confirmed the global cooldown is ok
          - confirmed there's no pending bef challenge for this user
          - already invoked the AI for `ai_verdict` (True=ACCEPT, False=REFUSE,
            None=AI unavailable). When None, we fall back to dice alone.
        """
        duck = await self.active_duck(chat_id)
        if not duck:
            return None, None
        if duck.is_boss:
            from ipedro.duckhunt.scoring import ActionOutcome
            return (
                ActionOutcome(
                    success=False, points_delta=0, streak_delta=0,
                    message=(
                        "This duck is too big to befriend. You'd be eaten. "
                        "Try bang."
                    ),
                    resolves_duck=False,
                ),
                duck,
            )

        dice_pass = bef_dice_passes(duck.rarity, rng)

        # Dice fail short-circuits the AI: refusal, duck stays, no stats.
        if not dice_pass:
            outcome = bef_refusal_outcome(ai_line if ai_verdict is False else None)
            # No stats bump on refusal per spec ("no op").
            return outcome, duck

        # Dice passed - consult AI verdict (which the caller obtained).
        if ai_verdict is None:
            # AI unavailable -> fall back to dice (which passed) = accept.
            outcome = bef_success_outcome(duck.rarity, None)
        elif ai_verdict is True:
            outcome = bef_success_outcome(duck.rarity, ai_line)
        else:
            outcome = bef_refusal_outcome(ai_line)

        if outcome.success:
            claimed = await self._resolve(
                duck.id, user_id, "bef", outcome.points_delta,
            )
            if not claimed:
                # Befriended by someone else a moment earlier. The loser used
                # to get the celebration and a prompt to name a duck that
                # isn't theirs.
                return None, None
            await self._bump_stats(chat_id, user_id, display_name, "bef", outcome)
        # Refusal => no stat bump, duck stays.

        return outcome, duck

    # ------------------------------------------------------------ battles
    async def battle_turn(
        self, *, duck_id: int, chat_id: int, user_id: int, display_name: str,
        mod: int = 0, hit_line: str = "", miss_line: str = "",
        rng: random.Random | None = None,
    ) -> tuple[str, str]:
        """One move against a battle duck. Returns (status, text): "turn",
        "won", "down" (this player is knocked out), "wait" or "gone"."""
        async with _battle_lock(duck_id):
            duck = await self.active_duck(chat_id)
            if duck is None or duck.id != duck_id or not duck.is_battle:
                return "gone", ""
            state = duck.battle
            me = battle.player(state, user_id, display_name)
            if me["hp"] <= 0:
                return "down", ""
            now = time.time()
            if now - me["last"] < battle.MOVE_COOLDOWN_SECONDS:
                return "wait", ""
            me["last"] = now
            turn = battle.take_turn(
                state, user_id, display_name, mod=mod, hit_line=hit_line,
                miss_line=miss_line, rng=rng,
            )
            await self.db.execute(
                "UPDATE duck_events SET battle = $1::jsonb "
                " WHERE id = $2 AND resolved = FALSE",
                json.dumps(state), duck_id,
            )
            if turn.knocked_out:
                await self._bump_stats(
                    chat_id, user_id, display_name, "boss_hit",
                    ActionOutcome(False, 0, -10_000, "", False),
                )
            if not turn.duck_died and all(
                p["hp"] <= 0 for p in state["players"].values()
            ):
                await self.db.execute(
                    "UPDATE duck_events SET resolved = TRUE, "
                    " resolved_action = 'departed', resolved_at = NOW() "
                    " WHERE id = $1 AND resolved = FALSE",
                    duck_id,
                )
                turn.lines.append(
                    "🦆 Nobody's left standing. The duck wins and flies off."
                )
                return "won", "\n".join(turn.lines)
            if not turn.duck_died:
                return "turn", "\n".join(turn.lines)
            if not await self._resolve(
                duck_id, user_id, "bang", battle.KILL_POINTS,
            ):
                return "gone", ""
            await self._bump_stats(
                chat_id, user_id, display_name, "bang",
                ActionOutcome(True, battle.KILL_POINTS, 1, "", True),
            )
            helpers = []
            for uid, p in state["players"].items():
                if int(uid) != user_id and p["dealt"] > 0:
                    await self._bump_stats(
                        chat_id, int(uid), p["name"], "boss_hit",
                        ActionOutcome(True, battle.ASSIST_POINTS, 0, "", False),
                    )
                    helpers.append(p["name"])
            turn.lines.append(
                f"🏆 The duck is dead. {display_name} +{battle.KILL_POINTS}"
                + (f"; assists +{battle.ASSIST_POINTS}: {', '.join(helpers)}"
                   if helpers else "")
            )
            return "won", "\n".join(turn.lines)

    # ------------------------------------------------------------ stats / roster
    async def leaderboard(self, chat_id: int, limit: int = 10) -> list[dict[str, Any]]:
        rows = await self.db.fetch(
            """
            SELECT user_id, display_name, points, killed, befriended, ignored,
                   misses, streak, best_streak
              FROM duck_stats
             WHERE chat_id = $1
             ORDER BY points DESC, killed DESC
             LIMIT $2
            """,
            chat_id, limit,
        )
        return [dict(r) for r in rows]

    async def list_named_ducks_global(
        self, *, limit: int = 100, offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        """All named, befriended ducks across every opted-in chat.

        Skips ducks whose home chat has ``duck_names_public = FALSE`` —
        chats can opt their roster out of this global view without
        affecting their own ``/duckfriends`` or ``/duckstats``. Ordered
        newest-named-first (descending duck_events.id is "good enough":
        ``name`` is set well after the row was inserted, but no chat
        renames frequently). Returns ``(rows, total_count)`` so the
        handler can show "showing N of M" + paginate.
        """
        total = int(await self.db.fetchval(
            """
            SELECT COUNT(*)
              FROM duck_events de
              JOIN chat_config cfg ON cfg.chat_id = de.chat_id
             WHERE de.resolved = TRUE
               AND de.resolved_action = 'bef'
               AND de.name IS NOT NULL
               AND cfg.duck_names_public = TRUE
            """
        ) or 0)
        rows = await self.db.fetch(
            """
            SELECT de.id, de.name, de.resolved_by,
                   COALESCE(u.first_name, u.username,
                            CAST(de.resolved_by AS TEXT)) AS owner
              FROM duck_events de
              JOIN chat_config cfg ON cfg.chat_id = de.chat_id
              LEFT JOIN users u ON u.user_id = de.resolved_by
             WHERE de.resolved = TRUE
               AND de.resolved_action = 'bef'
               AND de.name IS NOT NULL
               AND cfg.duck_names_public = TRUE
             ORDER BY de.id DESC
             LIMIT $1 OFFSET $2
            """,
            limit, offset,
        )
        return [dict(r) for r in rows], total

    async def global_leaderboard(self, limit: int = 15) -> list[dict[str, Any]]:
        rows = await self.db.fetch(
            """
            SELECT user_id,
                   MAX(display_name) AS display_name,
                   SUM(points)       AS points,
                   SUM(killed)       AS killed,
                   SUM(befriended)   AS befriended,
                   MAX(best_streak)  AS best_streak,
                   COUNT(DISTINCT chat_id) AS chats
              FROM duck_stats
             GROUP BY user_id
             ORDER BY points DESC NULLS LAST
             LIMIT $1
            """,
            limit,
        )
        return [dict(r) for r in rows]

    async def user_stats(self, chat_id: int, user_id: int) -> dict[str, Any] | None:
        row = await self.db.fetchrow(
            "SELECT * FROM duck_stats WHERE chat_id = $1 AND user_id = $2",
            chat_id, user_id,
        )
        return dict(row) if row else None

    async def friend_count(self, chat_id: int, user_id: int) -> int:
        val = await self.db.fetchval(
            "SELECT COUNT(*) FROM duck_events "
            " WHERE chat_id = $1 AND resolved_by = $2 AND resolved_action = 'bef'",
            chat_id, user_id,
        )
        return int(val or 0)

    async def friendship_roster(
        self, chat_id: int, user_id: int, limit: int = 20,
    ) -> list[dict[str, Any]]:
        rows = await self.db.fetch(
            """
            SELECT id, rarity, resolved_at, name
              FROM duck_events
             WHERE chat_id = $1 AND resolved_by = $2 AND resolved_action = 'bef'
             ORDER BY resolved_at DESC
             LIMIT $3
            """,
            chat_id, user_id, limit,
        )
        return [dict(r) for r in rows]

    async def name_duck(
        self, chat_id: int, user_id: int, duck_id: int, name: str,
    ) -> bool:
        """Set the name on a duck the caller has befriended. Returns False if not theirs."""
        res = await self.db.execute(
            """
            UPDATE duck_events SET name = $1
             WHERE id = $2 AND chat_id = $3
               AND resolved_by = $4 AND resolved_action = 'bef'
            """,
            name, duck_id, chat_id, user_id,
        )
        try:
            return int(res.split()[-1]) > 0
        except Exception:
            return False

    async def quack_flag(self, chat_id: int) -> bool:
        return await self.active_duck(chat_id) is not None

    # ------------------------------------------------------------ stealing
    async def stealable_duck(
        self, challenge: PendingBefChallenge,
    ) -> ActiveDuck | None:
        """The duck this challenge was issued over, if it is still there to be
        taken. A challenge records the duck it was issued over; a duck that
        spawned since is a different one, and a challenge with no duck on it
        (an admin's forced one, or one from before this existed) has nothing
        to steal. A boss can't be befriended, so it can't be stolen either."""
        if challenge.duck_id is None:
            return None
        duck = await self.active_duck(challenge.chat_id)
        if (duck is None or duck.is_boss or duck.is_battle
                or duck.id != challenge.duck_id):
            return None
        return duck

    async def handle_steal(
        self, *, challenge: PendingBefChallenge, thief_id: int,
        thief_name: str, ai_line: str | None = None,
    ) -> StealResult:
        """Someone other than the challenge's owner answered it correctly.
        If they are first, the duck the owner was working on is theirs.

        The duck is claimed FIRST, by the row-level guard every bang and bef
        uses, and the owner's challenge is cleared only once the duck is
        really the thief's. The other order destroyed a challenge for nothing
        whenever a bang or bef landed in between, leaving its owner un-gated.
        Who is first between the owner and a thief is decided before this,
        by arrival order (handlers.duckhunt.challenge_lock); the check here is
        that the challenge is still the one that was answered."""
        duck = await self.stealable_duck(challenge)
        if duck is None:
            return StealResult("no_duck")
        current = await self.get_bef_challenge(challenge.chat_id, challenge.user_id)
        if (
            current is None
            or current.prompt_message_id != challenge.prompt_message_id
        ):
            return StealResult("too_late")
        outcome = bef_success_outcome(duck.rarity, ai_line)
        if not await self._resolve(
            duck.id, thief_id, "bef", outcome.points_delta,
        ):
            return StealResult("no_duck")
        await self.claim_bef_challenge(
            challenge.chat_id, challenge.user_id, challenge.prompt_message_id,
        )
        await self._bump_stats(
            challenge.chat_id, thief_id, thief_name, "bef", outcome,
        )
        return StealResult("stolen", outcome, duck)

    # ------------------------------------------------------------ bef challenges
    async def get_bef_challenge(
        self, chat_id: int, user_id: int,
    ) -> PendingBefChallenge | None:
        row = await self.db.fetchrow(
            "SELECT chat_id, user_id, challenge, kind, prompt_message_id, "
            "       created_at, duck_id "
            "  FROM bef_challenges WHERE chat_id = $1 AND user_id = $2",
            chat_id, user_id,
        )
        return PendingBefChallenge(**dict(row)) if row else None

    async def set_bef_challenge(
        self, chat_id: int, user_id: int, challenge: str, kind: str,
        prompt_message_id: int | None, duck_id: int | None = None,
    ) -> None:
        await self.db.execute(
            """
            INSERT INTO bef_challenges (chat_id, user_id, challenge, kind,
                                        prompt_message_id, created_at, duck_id)
            VALUES ($1, $2, $3, $4, $5, NOW(), $6)
            ON CONFLICT (chat_id, user_id) DO UPDATE SET
                challenge = EXCLUDED.challenge,
                kind = EXCLUDED.kind,
                prompt_message_id = EXCLUDED.prompt_message_id,
                created_at = NOW(),
                duck_id = EXCLUDED.duck_id
            """,
            chat_id, user_id, challenge, kind, prompt_message_id, duck_id,
        )

    async def clear_bef_challenge(self, chat_id: int, user_id: int) -> None:
        await self.db.execute(
            "DELETE FROM bef_challenges WHERE chat_id = $1 AND user_id = $2",
            chat_id, user_id,
        )

    async def claim_bef_challenge(
        self, chat_id: int, user_id: int, prompt_message_id: int | None,
    ) -> bool:
        """Take THIS challenge (the one posted as `prompt_message_id`) out of
        play. True only for the one caller that actually removed it; a second
        caller, or one holding a challenge that has since been replaced by a
        newer one, gets False."""
        status = await self.db.execute(
            "DELETE FROM bef_challenges WHERE chat_id = $1 AND user_id = $2 "
            "   AND prompt_message_id IS NOT DISTINCT FROM $3",
            chat_id, user_id, prompt_message_id,
        )
        try:
            return int(status.split()[-1]) > 0
        except (AttributeError, ValueError, IndexError):
            return False

    async def clear_all_bef_challenges(self, chat_id: int) -> int:
        """Drop every pending bef challenge in a chat. Returns the count.

        Admin escape hatch (``/debug_clear_challenge``) for when a stuck
        challenge is gating a chat — most acutely a DM, where the
        interceptor otherwise judges every message as a failed answer."""
        res = await self.db.execute(
            "DELETE FROM bef_challenges WHERE chat_id = $1", chat_id,
        )
        try:
            return int(res.split()[-1])
        except (AttributeError, ValueError, IndexError):
            return 0

    async def find_bef_challenge_by_prompt(
        self, chat_id: int, prompt_message_id: int,
    ) -> PendingBefChallenge | None:
        row = await self.db.fetchrow(
            "SELECT chat_id, user_id, challenge, kind, prompt_message_id, "
            "       created_at, duck_id "
            "  FROM bef_challenges "
            " WHERE chat_id = $1 AND prompt_message_id = $2",
            chat_id, prompt_message_id,
        )
        return PendingBefChallenge(**dict(row)) if row else None
