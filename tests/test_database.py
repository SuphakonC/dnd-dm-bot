"""Tests for SQLite GameDatabase campaign, character, custom Aethel-Varn mechanics, and history."""

from __future__ import annotations

from pathlib import Path

import pytest

from dnd_dm_bot.database import GameDatabase, ash_taint_info, eclipse_clock_info


def test_campaign_lifecycle_and_custom_mechanics(tmp_path: Path) -> None:
    db = GameDatabase(tmp_path / "test.db")
    camp = db.create_or_reset_campaign(
        channel_id=1001,
        title="สุริยันดับใต้หุบผาคริสตัล",
        location="[C] หมู่บ้านด่านโคมดับ",
        mood="มืดสลัว",
        active_quest="Act I: คืนที่ตะเกียงดับ",
    )
    assert camp.eclipse_clock == 0
    assert camp.lantern_hours == 6
    assert camp.factions["ภาคีผู้เฝ้าสุริยัน"] == 0

    # Eclipse Clock clamps 0..10
    old_c, new_c = db.update_eclipse_clock(1001, 4)
    assert (old_c, new_c) == (0, 4)
    stage, _ = eclipse_clock_info(new_c)
    assert "อัสดงคืบคลาน" in stage
    _, clamped_c = db.update_eclipse_clock(1001, 20)
    assert clamped_c == 10

    # Lantern hours clamps 0..48
    _, after_travel = db.update_lantern_hours(1001, -6)
    assert after_travel == 0
    _, after_refill = db.update_lantern_hours(1001, +6)
    assert after_refill == 6

    # Faction reputation fuzzy match + clamps -3..+3
    name, old_r, new_r = db.update_faction_reputation(1001, "Mirror-Bound", +2)
    assert name == "กลุ่มผู้กระซิบในกระจก"
    assert (old_r, new_r) == (0, 2)
    _, _, capped_r = db.update_faction_reputation(1001, "กลุ่มผู้กระซิบในกระจก", +5)
    assert capped_r == 3
    _, _, min_r = db.update_faction_reputation(1001, "ภาคี", -9)
    assert min_r == -3


def test_character_hp_gold_taint_and_inventory(tmp_path: Path) -> None:
    db = GameDatabase(tmp_path / "test.db")
    char = db.upsert_character(
        channel_id=2002,
        user_id=555,
        name="อาริยะ",
        race="Elf",
        char_class="Ranger",
        max_hp=14,
        ac=14,
        gold=20,
    )
    assert char.hp == 14
    assert char.ash_taint == 0
    assert "ตะเกียงอำพัน" in char.inventory

    # Ash-Taint clamps 0..5
    _, old_t, new_t = db.update_character_ash_taint(2002, "อาริยะ", +2)
    assert (old_t, new_t) == (0, 2)
    tier_name, _, _ = ash_taint_info(new_t)
    assert tier_name == "โลหิตสีเทา"
    _, _, capped_t = db.update_character_ash_taint(2002, "อาริยะ", +10)
    assert capped_t == 5
    _, _, cleansed_t = db.update_character_ash_taint(2002, "อาริยะ", -1)
    assert cleansed_t == 4

    # Ash-Taint >= 2 reduces effective Max HP by level (14 - 1 = 13)
    _, old_hp, new_hp = db.update_character_hp(2002, "อาริยะ", -5)
    assert (old_hp, new_hp) == (13, 8)
    _, _, new_gold = db.update_character_gold(2002, "อาริยะ", -30)
    assert new_gold == 0

    # Inventory add & remove
    _, qty = db.modify_inventory(2002, "อาริยะ", "ยาหยาดสุริยัน", 2)
    assert qty == 2
    updated_char, qty_after = db.modify_inventory(2002, "อาริยะ", "ยาหยาดสุริยัน", -2)
    assert qty_after == 0
    assert "ยาหยาดสุริยัน" not in updated_char.inventory

    with pytest.raises(KeyError):
        db.update_character_hp(2002, "ไม่มีชื่อนี้", -1)


def test_history_and_pruning(tmp_path: Path) -> None:
    db = GameDatabase(tmp_path / "test.db")
    db.ensure_campaign(3003)
    for i in range(10):
        db.append_message(3003, "user", "ผู้เล่น", f"ข้อความ {i}")

    assert db.count_messages(3003) == 10
    recent = db.get_recent_messages(3003, limit=3)
    assert [m["content"] for m in recent] == ["ข้อความ 7", "ข้อความ 8", "ข้อความ 9"]

    deleted = db.prune_old_messages(3003, keep_last=4)
    assert deleted == 6
    assert db.count_messages(3003) == 4
