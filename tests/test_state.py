"""Status values are not portable between models, so they must always be
decoded through the model's own value-list and then classified by meaning.
"""
from __future__ import annotations

import pytest

from mivac.verbs import State, classify


def test_the_same_number_means_different_things_per_model(b108gl, d106gl):
    """This is why raw status ints must never be compared directly."""
    on_b108 = b108gl.property("status").label(4)
    on_d106 = d106gl.property("status").label(4)
    assert on_b108 == "Sweeping"
    assert on_d106 == "Charging"
    assert classify(on_b108) is State.RUNNING
    assert classify(on_d106) is State.DOCKED


@pytest.mark.parametrize(
    "description,expected",
    [
        ("Idle", State.IDLE),
        ("Sleep", State.IDLE),
        ("Sweeping", State.RUNNING),
        ("Mopping", State.RUNNING),
        ("Sweeping and Mopping", State.RUNNING),
        ("Paused", State.PAUSED),
        # Contains neither "sweep" nor "mop", but is unambiguously paused.
        ("MappingPause", State.PAUSED),
        # Contains "charg" but is on its way home, not docked.
        ("Go Charging", State.RETURNING),
        ("GoChargeBreak", State.RETURNING),
        ("GoChargeBuildingMap", State.RETURNING),
        ("Charging", State.DOCKED),
        ("Charged", State.DOCKED),
        ("BreakCharging", State.DOCKED),
        ("Error", State.ERROR),
        ("Remote", State.OTHER),
        ("BuildingMap", State.OTHER),
        (None, State.OTHER),
    ],
)
def test_classify(description, expected):
    assert classify(description) is expected


def test_every_status_value_of_every_model_classifies(any_spec):
    """No model should produce an unclassifiable running/docked state."""
    values = any_spec.property("status").values
    assert values, f"{any_spec.model} has no status value-list"
    for description in values.values():
        assert isinstance(classify(description), State)


def test_running_states_are_detected_on_every_model(any_spec):
    """Each model must have at least one state we recognise as running,
    otherwise `start` could never confirm it worked."""
    values = any_spec.property("status").values
    assert any(classify(d) is State.RUNNING for d in values.values())
