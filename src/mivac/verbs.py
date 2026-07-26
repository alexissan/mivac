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
