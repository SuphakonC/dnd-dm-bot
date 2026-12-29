"""Tests for deterministic D&D dice notation parser and roller."""

from __future__ import annotations

import random

import pytest

from dnd_dm_bot.dice import roll_dice


def test_simple_roll_with_modifier() -> None:
    rng = random.Random(42)
    res = roll_dice("1d20+5", rng=rng)
    assert res.total == res.terms[0].subtotal + 5
    assert 6 <= res.total <= 25
    assert "1d20+5" in res.format_short()


def test_advantage_and_disadvantage() -> None:
    res_adv = roll_dice("adv", rng=random.Random(7))
    assert res_adv.expression == "2d20kh1"
    assert len(res_adv.terms[0].rolls) == 2
    assert res_adv.terms[0].kept == (max(res_adv.terms[0].rolls),)
    assert len(res_adv.terms[0].dropped) == 1

    res_dis = roll_dice("dis", rng=random.Random(7))
    assert res_dis.expression == "2d20kl1"
    assert res_dis.terms[0].kept == (min(res_dis.terms[0].rolls),)


def test_drop_lowest_stat_roll() -> None:
    res = roll_dice("4d6dl1", rng=random.Random(99))
    rolls = list(res.terms[0].rolls)
    assert len(rolls) == 4
    assert len(res.terms[0].kept) == 3
    assert len(res.terms[0].dropped) == 1
    assert res.total == sum(rolls) - min(rolls)


def test_compound_expression() -> None:
    res = roll_dice("2d6 + 1d4 - 2", rng=random.Random(123))
    expected = sum(res.terms[0].kept) + sum(res.terms[1].kept) - 2
    assert res.total == expected


def test_invalid_expressions_raise() -> None:
    for bad in ["", "abc", "0d20", "1d1", "101d6", "2d6kh5", "1d20 5"]:
        with pytest.raises(ValueError):
            roll_dice(bad)
