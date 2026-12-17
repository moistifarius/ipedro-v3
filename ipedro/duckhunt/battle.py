"""D&D-style duck battles.

Now and then a duck won't go down to a plain `bang` or `bef`: it wants a
fight. Players reply to it with whatever they do, a d20 decides how that
goes (a creative move earns a modifier), and the duck either loses HP until
it dies or claws back. Anyone in the chat can pile in; each has their own HP.

Pure rules only, so they can be tested without a database. The state is a
plain JSON-able dict stored on the duck's row.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

BATTLE_SPAWN_CHANCE = 0.15
MARK = "⚔️"              # every message you can reply to with a move has this

DUCK_AC = 12
DUCK_HP_RANGE = (8, 14)
DUCK_ATTACK_BONUS = 3
PLAYER_HP = 10
PLAYER_AC = 11
MOD_MIN, MOD_MAX = -2, 5
MOVE_COOLDOWN_SECONDS = 8
QUIET_SECONDS = 10 * 60      # a fight nobody has touched this long is over
KILL_POINTS = 3
ASSIST_POINTS = 1


def new_state(rng: random.Random | None = None) -> dict:
    r = rng if rng is not None else random
    hp = r.randint(*DUCK_HP_RANGE)
    return {"hp": hp, "max_hp": hp, "players": {}}


def player(state: dict, user_id: int, name: str) -> dict:
    p = state["players"].setdefault(
        str(user_id), {"name": name, "hp": PLAYER_HP, "dealt": 0, "last": 0.0},
    )
    p["name"] = name
    return p


def parse_judgement(text: str | None) -> tuple[int, str, str]:
    """`MOD|line if it lands|line if it misses`. Anything else is a plain
    +0 with no flavor: the dice still decide."""
    for line in (text or "").splitlines():
        parts = [x.strip() for x in line.split("|")]
        if len(parts) != 3:
            continue
        try:
            mod = int(parts[0].replace("+", ""))
        except ValueError:
            continue
        return max(MOD_MIN, min(MOD_MAX, mod)), parts[1][:200], parts[2][:200]
    return 0, "", ""


@dataclass
class Turn:
    lines: list[str] = field(default_factory=list)
    duck_died: bool = False
    knocked_out: bool = False


def take_turn(
    state: dict, user_id: int, name: str, *, mod: int = 0,
    hit_line: str = "", miss_line: str = "",
    rng: random.Random | None = None,
) -> Turn:
    """One player's move, and the duck's answer if it survives. Mutates
    ``state``. The caller has already checked the player is still up."""
    r = rng if rng is not None else random
    me = player(state, user_id, name)
    turn = Turn()
    roll = r.randint(1, 20)
    total = roll + mod
    lands = roll == 20 or (roll != 1 and total >= DUCK_AC)
    math = f"🎲 {roll}{mod:+d} = {total} vs AC {DUCK_AC}"
    if lands:
        dmg = r.randint(1, 6) + 1
        if roll == 20:
            dmg *= 2
        state["hp"] = max(0, state["hp"] - dmg)
        me["dealt"] += dmg
        head = "💥 CRITICAL!" if roll == 20 else "Hit!"
        turn.lines.append(f"{math}. {head} {dmg} damage.")
        if hit_line:
            turn.lines.append(hit_line)
    else:
        turn.lines.append(f"{math}. {'Fumble!' if roll == 1 else 'Miss.'}")
        if miss_line:
            turn.lines.append(miss_line)
    if state["hp"] <= 0:
        turn.duck_died = True
        return turn

    # The duck fights back. A fumble leaves you wide open: it can't miss.
    swing = r.randint(1, 20)
    if roll == 1 or swing + DUCK_ATTACK_BONUS >= PLAYER_AC:
        hurt = r.randint(1, 4)
        if swing == 20:
            hurt *= 2
        me["hp"] = max(0, me["hp"] - hurt)
        turn.lines.append(
            f"🦆 The duck {r.choice(_DUCK_ATTACKS)} {name} for {hurt}."
        )
        if me["hp"] <= 0:
            turn.knocked_out = True
            turn.lines.append(f"💀 {name} is down. Out of this fight.")
    else:
        turn.lines.append(f"🦆 The duck swings at {name} and misses.")
    turn.lines.append(
        f"Duck {state['hp']}/{state['max_hp']} HP · {name} {me['hp']}/{PLAYER_HP} HP"
    )
    return turn


_DUCK_ATTACKS = (
    "bites", "wing-slaps", "headbutts", "dive-bombs", "pecks the ankles of",
    "throws bread at",
)


def announcement(state: dict) -> str:
    return (
        f"\n\n{MARK} THIS ONE WANTS A FIGHT — {state['hp']} HP, AC {DUCK_AC}.\n"
        "Reply to this with your move (swing a chair, cast something, "
        "whatever). Better moves roll better."
    )
