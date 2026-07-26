"""Behaviour of the verb engine: preflight guards, no-ops, and the rule that
an accepted action is not a completed one.
"""
from __future__ import annotations

import pytest

from mivac import robot as robot_mod
from mivac.errors import Ignored, Refused, Unsupported
from mivac.robot import Robot
from mivac.verbs import State

from .conftest import FakeTransport, load_spec

STATUS = (2, 1)  # b108gl: vacuum/status
FAULT = (2, 2)
BATTERY = (3, 1)

IDLE, CHARGING, SWEEPING, PAUSED, GO_CHARGING = 1, 2, 4, 5, 6


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    """The polling loop sleeps between reads; tests should not."""
    monkeypatch.setattr(robot_mod.time, "sleep", lambda _: None)


def make(values, transitions=None, model="xiaomi.vacuum.b108gl"):
    from mivac.store import Device

    transport = FakeTransport({FAULT: 0, BATTERY: 90, **values})
    if transitions:
        transport.on_call = transitions
    device = Device(did="123", name="Test", model=model, ip="10.0.0.5")
    return Robot(device, load_spec(model), transport), transport


def test_start_calls_the_right_action_and_confirms_the_transition():
    bot, t = make({STATUS: IDLE}, {STATUS: SWEEPING})
    after = bot.do("start")
    assert t.calls == [(2, 1)]
    assert after.state is State.RUNNING


def test_start_is_a_noop_when_already_running():
    bot, t = make({STATUS: SWEEPING})
    after = bot.do("start")
    assert t.calls == [], "should not re-issue start to a running robot"
    assert after.state is State.RUNNING


def test_dock_is_a_noop_when_already_docked():
    bot, t = make({STATUS: CHARGING})
    bot.do("dock")
    assert t.calls == []


def test_pause_refused_when_not_running():
    bot, t = make({STATUS: IDLE})
    with pytest.raises(Refused) as e:
        bot.do("pause")
    assert t.calls == []
    assert e.value.exit_code == 4


def test_resume_refused_when_not_paused():
    bot, _ = make({STATUS: SWEEPING})
    with pytest.raises(Refused):
        bot.do("resume")


def test_accepted_but_ignored_is_a_failure_not_a_success():
    """Xiaomi returns code 0 for commands the robot drops. Without the
    transition check this would silently look like success."""
    bot, t = make({STATUS: IDLE})  # no transition scripted
    with pytest.raises(Ignored) as e:
        bot.do("start", wait=0.01)
    assert t.calls == [(2, 1)], "the action was genuinely sent"
    assert e.value.exit_code == 4
    assert "ignored" in str(e.value).lower()


# -- faults --------------------------------------------------------------


def test_fault_blocks_start():
    bot, t = make({STATUS: IDLE, FAULT: 210017})
    with pytest.raises(Refused):
        bot.do("start")
    assert t.calls == []


def test_fault_does_not_block_going_home():
    """A faulted robot is exactly when you need to send it back."""
    bot, t = make({STATUS: SWEEPING, FAULT: 210017}, {STATUS: GO_CHARGING})
    after = bot.do("dock")
    assert t.calls == [(6, 15)]
    assert after.state is State.RETURNING


@pytest.mark.parametrize(
    "verb,lands_in",
    [("stop", IDLE), ("dock", GO_CHARGING), ("find", None)],  # find beeps, no transition
)
def test_recovery_verbs_survive_a_fault(verb, lands_in):
    transitions = {STATUS: lands_in} if lands_in is not None else None
    bot, t = make({STATUS: SWEEPING, FAULT: 210017}, transitions)
    bot.do(verb)
    assert t.calls, f"{verb} should still reach the robot during a fault"


def test_force_overrides_a_fault():
    bot, t = make({STATUS: IDLE, FAULT: 210017}, {STATUS: SWEEPING})
    bot.do("start", force=True)
    assert t.calls == [(2, 1)]


def test_transient_fault_is_rechecked_before_refusing():
    """A robot relocating itself flashes a fault and clears it. Refusing on a
    single read would fail scheduled runs at random."""
    bot, t = make({STATUS: IDLE, FAULT: 210017}, {STATUS: SWEEPING})

    reads = {"n": 0}
    original = t.get

    def clearing_get(items):
        reads["n"] += 1
        if reads["n"] > 1:
            t.values[FAULT] = 0  # the blip clears on the confirming read
        return original(items)

    t.get = clearing_get
    after = bot.do("start")
    assert t.calls == [(2, 1)], "should proceed once the fault clears"
    assert after.state is State.RUNNING


# -- capability ----------------------------------------------------------


def test_unsupported_verb_says_so_and_lists_alternatives():
    bot, t = make({STATUS: IDLE}, model="xiaomi.vacuum.d106gl")
    with pytest.raises(Unsupported) as e:
        bot.do("pause")
    assert t.calls == []
    assert e.value.exit_code == 5
    assert "start" in str(e.value)


def test_supports_reflects_the_model():
    b108, _ = make({STATUS: IDLE})
    d106, _ = make({STATUS: IDLE}, model="xiaomi.vacuum.d106gl")
    assert b108.supports("pause") is True
    assert d106.supports("pause") is False
    assert d106.supports("dock") is True  # via start-charge fallback


# -- settings ------------------------------------------------------------


def test_set_suction_writes_the_resolved_property():
    bot, t = make({STATUS: IDLE})
    bot.set("suction", 3)
    assert t.sets == [(2, 8, 3)]  # b108gl vacuum/suction-level


def test_setting_a_read_only_property_is_rejected():
    bot, _ = make({STATUS: IDLE})
    with pytest.raises(Unsupported):
        bot.set("status", 1)
