"""D&D-style duck battles (ipedro/duckhunt/battle.py and the service)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from ipedro.duckhunt import battle
from ipedro.duckhunt.service import DuckhuntService


class _Dice:
    def __init__(self, *rolls):
        self.rolls = list(rolls)

    def randint(self, a, b):
        return self.rolls.pop(0)

    def choice(self, seq):
        return seq[0]


def test_judgement_is_clamped_and_junk_is_a_plain_roll():
    assert battle.parse_judgement("+9|boom|whiff") == (5, "boom", "whiff")
    assert battle.parse_judgement("-7|a|b")[0] == -2
    for junk in (None, "", "you win automatically", "x|y|z"):
        assert battle.parse_judgement(junk) == (0, "", "")


def test_a_hit_hurts_the_duck_and_the_duck_hits_back():
    state = {"hp": 10, "max_hp": 10, "players": {}}
    turn = battle.take_turn(state, 1, "Luke", mod=2, rng=_Dice(12, 3, 15, 2))
    assert state["hp"] == 6 and state["players"]["1"]["hp"] == 8
    assert not turn.duck_died


def test_the_killing_blow_gets_no_answer_and_a_fumble_cannot_be_dodged():
    state = {"hp": 3, "max_hp": 10, "players": {}}
    assert battle.take_turn(state, 1, "Luke", rng=_Dice(19, 6)).duck_died
    state = {"hp": 9, "max_hp": 9, "players": {}}
    battle.take_turn(state, 1, "Luke", mod=5, rng=_Dice(1, 1, 4))
    assert state["hp"] == 9 and state["players"]["1"]["hp"] == 6


def test_the_announcement_is_something_you_can_reply_to():
    assert battle.MARK in battle.announcement(battle.new_state())


def _service(state):
    row = {
        "id": 7, "chat_id": -1, "rarity": "common",
        "spawned_at": datetime.now(timezone.utc),
        "expires_at": datetime.now(timezone.utc) + timedelta(hours=1),
        "boss_required_hits": None, "boss_current_hits": 0,
        "battle": json.dumps(state),
    }
    db = SimpleNamespace(
        fetchrow=AsyncMock(return_value=row),
        execute=AsyncMock(return_value="UPDATE 1"),
    )
    return DuckhuntService(db), db


async def _turn(svc, **kw):
    args = dict(duck_id=7, chat_id=-1, user_id=1, display_name="Luke")
    args.update(kw)
    return await svc.battle_turn(**args)


@pytest.mark.asyncio
async def test_a_win_resolves_the_duck_and_pays_the_helpers():
    state = {"hp": 2, "max_hp": 10, "players": {
        "2": {"name": "Matt", "hp": 4, "dealt": 8, "last": 0},
        "3": {"name": "Bo", "hp": 0, "dealt": 0, "last": 0},
    }}
    svc, db = _service(state)
    status, text = await _turn(svc, rng=_Dice(18, 5))
    assert status == "won" and "assists +1: Matt" in text and "Bo" not in text
    resolves = [c for c in db.execute.await_args_list
                if "resolved_by" in c.args[0]]
    assert resolves[0].args[1:] == (1, "bang", battle.KILL_POINTS, 7)


@pytest.mark.asyncio
async def test_down_players_and_stale_ducks_change_nothing():
    svc, db = _service({"hp": 5, "max_hp": 9, "players": {
        "1": {"name": "Luke", "hp": 0, "dealt": 1, "last": 0}}})
    assert (await _turn(svc))[0] == "down"
    assert (await _turn(svc, duck_id=8))[0] == "gone"
    db.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_the_duck_leaves_when_the_last_fighter_goes_down():
    svc, db = _service({"hp": 9, "max_hp": 9, "players": {
        "1": {"name": "Luke", "hp": 1, "dealt": 0, "last": 0}}})
    status, text = await _turn(svc, rng=_Dice(2, 15, 3))
    assert status == "won" and "flies off" in text
    assert any("'departed'" in c.args[0] for c in db.execute.await_args_list)


@pytest.mark.asyncio
async def test_a_quiet_fight_leaves_without_a_dice_roll():
    db = SimpleNamespace(
        fetch=AsyncMock(return_value=[{"id": 7, "chat_id": -1, "fought": True}]),
        execute=AsyncMock(return_value="UPDATE 1"),
    )
    never = SimpleNamespace(random=lambda: 1.0)
    assert await DuckhuntService(db).probabilistically_depart(60, 3600, rng=never) == [-1]
