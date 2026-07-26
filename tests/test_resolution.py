"""The resolver is the heart of this tool: it must never point a verb at the
wrong number, because the wrong number is a *different working command*.

These expectations were read off the published specs by hand and cross-checked
against a physical S20+.
"""
from __future__ import annotations

import pytest

from mivac import verbs
from mivac.verbs import State

# model -> verb -> (siid, aiid), or None where the model has no such action.
EXPECTED = {
    "xiaomi.vacuum.b108gl": {
        "start": (2, 1), "stop": (2, 2), "pause": (2, 6),
        "resume": (6, 1), "dock": (6, 15), "find": (6, 6),
    },
    "xiaomi.vacuum.ov51gl": {
        "start": (2, 1), "stop": (2, 2), "pause": (2, 7),
        "resume": (2, 8), "dock": (2, 3), "find": (6, 1),
    },
    "xiaomi.vacuum.d106gl": {
        # This model has no pause/resume action at all, and no
        # stop-and-gocharge — dock must fall back to battery start-charge.
        "start": (2, 1), "stop": (2, 2), "pause": None,
        "resume": None, "dock": (3, 1),
    },
}


@pytest.mark.parametrize("model", list(EXPECTED))
def test_verbs_resolve_to_the_right_numbers(model):
    from .conftest import load_spec

    spec = load_spec(model)
    for verb, expected in EXPECTED[model].items():
        action = verbs.resolve_action(spec, verb)
        if expected is None:
            assert action is None, f"{model}: expected no {verb}, got {action}"
        else:
            assert action is not None, f"{model}: {verb} did not resolve"
            assert (action.siid, action.aiid) == expected, (
                f"{model}: {verb} resolved to {action.siid}/{action.aiid}, "
                f"expected {expected[0]}/{expected[1]}"
            )


def test_numbers_genuinely_differ_across_models():
    """Guards the premise. If these ever converge the test is worth revisiting,
    but a shared map would still be wrong for the next model."""
    docks = {m: e["dock"] for m, e in EXPECTED.items()}
    assert len(set(docks.values())) == 3, f"expected three distinct docks, got {docks}"


def test_dock_falls_back_to_start_charge(d106gl):
    """d106gl cannot stop-and-gocharge; it must still be sendable home."""
    action = verbs.resolve_action(d106gl, "dock")
    assert action is not None
    assert action.name == "start-charge"
    assert action.service == "battery"


def test_every_model_can_at_least_start_and_stop(any_spec):
    assert verbs.resolve_action(any_spec, "start") is not None
    assert verbs.resolve_action(any_spec, "stop") is not None


def test_core_readings_resolve_everywhere(any_spec):
    for reading in ("status", "fault", "battery"):
        assert verbs.resolve_reading(any_spec, reading) is not None, (
            f"{any_spec.model} has no {reading}"
        )


def test_dnd_is_found_despite_three_different_names(any_spec):
    """dnd-switch / no-disturb / dnd-enable, in three different services."""
    assert verbs.resolve_reading(any_spec, "dnd") is not None


def test_capabilities_reports_gaps_honestly(d106gl):
    caps = verbs.capabilities(d106gl)
    assert caps["pause"] is None
    assert caps["resume"] is None
    assert caps["dock"] is not None
