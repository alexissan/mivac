"""Friendly level names must land on the right value for every model, since
each one words its levels differently.
"""
from __future__ import annotations

import pytest

from mivac import verbs
from mivac.verbs import resolve_level

# What the three real specs actually offer.
B108_SUCTION = {1: "Silent", 2: "Basic", 3: "Strong", 4: "Full Speed"}
B108_WATER = {0: "Off", 1: "Level1", 2: "Level2", 3: "Level3"}
THREE_LEVEL = {1: "Quiet", 2: "Standard", 3: "Super strong"}


@pytest.mark.parametrize(
    "word,expected",
    [
        ("quiet", 1), ("silent", 1), ("min", 1), ("eco", 1),
        ("standard", 2), ("basic", 2), ("normal", 2),
        ("strong", 3), ("high", 3), ("turbo", 3),
        ("max", 4), ("full", 4), ("highest", 4),
        # The model's own wording must also work, case-insensitively.
        ("Full Speed", 4), ("full speed", 4), ("Basic", 2),
    ],
)
def test_suction_words_on_a_four_level_model(word, expected):
    assert resolve_level(B108_SUCTION, word) == expected


def test_max_lands_on_the_top_of_a_shorter_ladder():
    """A three-level model has no 4th setting; 'max' must still mean its top."""
    assert resolve_level(THREE_LEVEL, "max") == 3
    assert resolve_level(THREE_LEVEL, "strong") == 3


def test_off_is_honoured_only_where_it_exists():
    assert resolve_level(B108_WATER, "off") == 0
    # Suction has no off; asking for it should give the quietest, not crash.
    assert resolve_level(B108_SUCTION, "off") == 1


def test_water_levels():
    assert resolve_level(B108_WATER, "low") == 1
    assert resolve_level(B108_WATER, "medium") == 2
    assert resolve_level(B108_WATER, "max") == 3


def test_unknown_word_returns_none_rather_than_guessing():
    assert resolve_level(B108_SUCTION, "banana") is None


def test_empty_options_is_safe():
    assert resolve_level({}, "max") is None


def test_every_alias_resolves_on_a_real_model():
    """No alias should be dead weight."""
    for word in verbs.LEVEL_ALIASES:
        assert resolve_level(B108_SUCTION, word) is not None, word


def test_aliases_are_monotonic():
    """quiet <= standard <= strong <= max, or the ladder is wrong."""
    order = [
        resolve_level(B108_SUCTION, w) for w in ("quiet", "standard", "strong", "max")
    ]
    assert order == sorted(order) and len(set(order)) == 4
