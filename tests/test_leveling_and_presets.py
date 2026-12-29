"""Tests for the 7 starter characters, Level 1->5 progression, ASI, Skill training, and XP tool."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dnd_dm_bot.content_loader import load_game_content
from dnd_dm_bot.database import GameDatabase, ability_modifier
from dnd_dm_bot.dm_engine import GeminiDMEngine


def test_seven_distinct_starter_characters_load_cleanly() -> None:
    content_dir = Path(__file__).resolve().parent.parent / "content"
    content = load_game_content(content_dir)

    starters = content.starter_characters
    assert len(starters) == 7

    ids = {c["id"] for c in starters}
    classes = {c["char_class"] for c in starters}
    assert len(ids) == 7
    assert len(classes) == 7  # 7 distinct classes/roles

    valid_skills = set(content.skill_abilities.keys())
    for c in starters:
        assert c["max_hp"] >= 6
        assert c["ac"] >= 12
        assert set(c["stats"].keys()) == {"STR", "DEX", "CON", "INT", "WIS", "CHA"}
        assert set(c["skills"]).issubset(valid_skills)
        assert len(c["features"]) >= 2
        assert "ตะเกียงอำพัน" in c["inventory"]
        # Every class must have Lv.1..5 feature unlocks
        for lvl in range(1, 6):
            assert len(content.features_for_class_level(c["char_class"], lvl)) >= 1


def test_full_level_1_to_5_progression_asi_and_skill_training(tmp_path: Path) -> None:
    content_dir = Path(__file__).resolve().parent.parent / "content"
    content = load_game_content(content_dir)
    db = GameDatabase(tmp_path / "leveling.db")

    preset = content.get_starter_character("seraphine_paladin")
    assert preset is not None

    char = db.upsert_character(
        channel_id=9001,
        user_id=101,
        name=preset["name"],
        race=preset["race"],
        char_class=preset["char_class"],
        max_hp=preset["max_hp"],
        ac=preset["ac"],
        gold=preset["gold"],
        hit_die=preset["hit_die"],
        stats=preset["stats"],
        skills=preset["skills"],
        features=preset["features"],
        inventory=preset["inventory"],
        notes=preset["notes"],
    )
    assert char.level == 1
    assert char.max_hp == 12
    assert ability_modifier(char.stats["STR"]) == 3

    # Level up 1 -> 2 -> 3 -> 4 -> 5
    for target_lvl in range(2, 6):
        con_mod = ability_modifier(char.stats["CON"])
        hp_gain = (char.hit_die // 2) + 1 + con_mod
        feats = content.features_for_class_level(char.char_class, target_lvl)
        asi_g, sk_g = content.level_rewards(target_lvl)
        char = db.level_up_character(
            channel_id=9001,
            user_id=101,
            hp_gain=hp_gain,
            new_features=feats,
            asi_gain=asi_g,
            skill_gain=sk_g,
            min_xp_floor=content.xp_threshold(target_lvl),
        )
        assert char.level == target_lvl

    assert char.level == 5
    assert char.xp == 6500
    assert content.proficiency_bonus(char.level) == 3
    assert char.asi_points == 2
    assert char.skill_points == 2
    assert any("Extra Attack" in f for f in char.features)

    # Spend +2 ASI on CON (14 -> 16: +1 mod * 5 levels = +5 retroactive Max HP!)
    hp_before_con = char.max_hp
    char, old_con, new_con, bonus_hp = db.spend_asi_points(9001, 101, "CON", 2)
    assert (old_con, new_con) == (14, 16)
    assert bonus_hp == 5
    assert char.max_hp == hp_before_con + 5
    assert char.asi_points == 0

    # Ash-Taint Tier 2 reduces effective Max HP by level (5)
    char, _, _ = db.update_character_ash_taint(9001, char.name, +2)
    assert char.effective_max_hp == char.max_hp - 5

    # Learn a new skill proficiency
    char, learned = db.learn_skill_proficiency(9001, 101, "Persuasion", content.skill_abilities)
    assert learned == "Persuasion"
    assert "Persuasion" in char.skills
    assert char.skill_points == 1

    # Duplicate skill rejected
    with pytest.raises(ValueError):
        db.learn_skill_proficiency(9001, 101, "Persuasion", content.skill_abilities)


def test_dm_engine_award_xp_tool_flags_ready_to_level_up(tmp_path: Path) -> None:
    content_dir = Path(__file__).resolve().parent.parent / "content"
    content = load_game_content(content_dir)
    db = GameDatabase(tmp_path / "xp_engine.db")

    class XpFakeModels:
        def generate_content(self, model: str, contents: Any, config: Any) -> Any:
            tools = {fn.__name__: fn for fn in (getattr(config, "tools", None) or [])}
            res = tools["award_xp"]("all", 300, "จบองก์ที่ 1 สำเร็จ")
            assert res["ok"] is True
            assert len(res["ready_to_level_up"]) == 2
            return SimpleNamespace(text="พวกคุณช่วยหมู่บ้านด่านโคมดับได้สำเร็จ! ทุกคนพร้อมเลเวลอัปเป็น Lv.2 แล้ว")

    class XpFakeClient:
        models = XpFakeModels()

    engine = GeminiDMEngine(api_key="test", model="gemini-2.5-flash", db=db, content=content, client=XpFakeClient())
    db.upsert_character(888, 1, "เซราฟิน", "Human", "Paladin")
    db.upsert_character(888, 2, "คาเอล", "Tiefling", "Rogue")

    result = engine.handle_player_action(888, "เซราฟิน", "พวกเราจุดตะเกียงกลางหมู่บ้านกลับคืนสำเร็จ")
    assert any("พร้อมเลเวลอัป" in ev for ev in result.tool_events)
    assert db.get_character_by_user(888, 1).xp == 300
    assert db.get_character_by_user(888, 2).xp == 300
