"""Semantic verbs and readings, mapped onto whatever a given model calls them.

Two things vary across Xiaomi vacuums and both will bite you:

1. Action and property *numbers* differ. ``stop-and-gocharge`` is 6/15 on a
   b108gl and 2/3 on an ov51gl.
2. Status *values* differ. ``4`` means "Sweeping" on a b108gl and "Charging"
   on a d106gl.

So: resolve everything by name, and decode every enum through the spec's own
value-list. Never hardcode a number, never compare a raw status int.
"""
from __future__ import annotations

from enum import Enum

from .spec import Action, Property, Spec

# Ordered candidates. First match in the model's spec wins, so put the precise
# name before the fuzzy fallback.
ACTIONS: dict[str, tuple[str, ...]] = {
    "start": ("start-sweep", "start-clean", "start-sweep-mop"),
    "stop": ("stop-sweeping", "stop-clean", "stop"),
    "pause": ("pause-sweeping", "pause-sweep", "pause"),
    "resume": ("continue-sweep", "continue-sweeping", "continue-clean", "continue"),
    # No stop-and-gocharge on some models; start-charge is the honest fallback.
    "dock": ("stop-and-gocharge", "start-charge", "go-charging"),
    "find": ("find-vacuum", "find-device", "identify"),
}

READINGS: dict[str, tuple[str, ...]] = {
    "status": ("status",),
    "fault": ("fault",),
    "battery": ("battery-level",),
    "charging": ("charging-state",),
    "suction": ("suction-level", "fan-level", "mode"),
    "water": ("mop-water-output-level", "water-level", "water-state"),
    "area": ("cleaning-area",),
    "elapsed": ("cleaning-time",),
    "mop": ("mop-status", "cloth-state"),
    "dnd": ("dnd-switch", "no-disturb", "dnd-enable"),
}

WRITABLE = ("suction", "water")

# Models name their levels differently and unguessably — a b108gl calls them
# Silent / Basic / Strong / Full Speed, others use Quiet / Standard / Turbo.
# So accept ordinary words and map them onto whatever this robot actually has.
# 0 means off; -1 means "whatever the highest level is".
LEVEL_ALIASES: dict[str, int] = {
    "off": 0, "none": 0, "zero": 0, "dry": 0,
    "quiet": 1, "silent": 1, "low": 1, "min": 1, "minimum": 1, "eco": 1,
    "standard": 2, "basic": 2, "normal": 2, "medium": 2, "mid": 2, "default": 2,
    "strong": 3, "high": 3, "turbo": 3, "powerful": 3,
    "max": -1, "maximum": -1, "full": -1, "highest": -1, "boost": -1,
}


def resolve_level(options: dict[int, str], text: str) -> int | None:
    """Turn 'strong' (or 'Full Speed', or '3') into a value this model accepts."""
    if not options:
        return None
    wanted = text.strip().lower()

    # The model's own wording always wins.
    for value, description in options.items():
        if str(description).lower() == wanted:
            return value

    rank = LEVEL_ALIASES.get(wanted)
    if rank is None:
        return None

    if rank == 0:
        return 0 if 0 in options else min(options)

    ladder = sorted(v for v in options if v != 0)
    if not ladder:
        return min(options)
    if rank == -1:
        return ladder[-1]
    return ladder[min(rank, len(ladder)) - 1]


class State(str, Enum):
    """Model-independent classification of whatever the robot reports."""

    IDLE = "idle"
    RUNNING = "running"
    PAUSED = "paused"
    RETURNING = "returning"
    DOCKED = "docked"
    ERROR = "error"
    OTHER = "other"


def classify(description: str | None) -> State:
    """Map a spec description like ``"Go Charging"`` onto a State.

    Order matters. ``"Go Charging"`` contains "charg" but is not docked, and
    ``"MappingPause"`` contains neither sweep nor mop but is paused.
    """
    if not description:
        return State.OTHER
    d = str(description).lower()
    flat = d.replace(" ", "")

    if "pause" in d:
        return State.PAUSED
    if flat.startswith("gocharge") or "go charging" in d:
        return State.RETURNING
    if d == "error":
        return State.ERROR
    if "sweep" in d or "mop" in d:
        return State.RUNNING
    if "charg" in d:
        return State.DOCKED
    if "idle" in d or "sleep" in d or "standby" in d:
        return State.IDLE
    return State.OTHER


def resolve_action(spec: Spec, verb: str) -> Action | None:
    return spec.action(*ACTIONS[verb])


def resolve_reading(spec: Spec, reading: str) -> Property | None:
    return spec.property(*READINGS[reading])


def capabilities(spec: Spec) -> dict[str, str | None]:
    """What this model can actually do, for `mivac capabilities`."""
    out: dict[str, str | None] = {}
    for verb in ACTIONS:
        action = resolve_action(spec, verb)
        out[verb] = str(action) if action else None
    for reading in READINGS:
        prop = resolve_reading(spec, reading)
        out[reading] = (
            f"{prop.name} ({prop.siid}/{prop.piid})" if prop else None
        )
    return out
