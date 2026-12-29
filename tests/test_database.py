"""Tests for SQLite GameDatabase campaign, character, inventory, and history persistence."""

from __future__ import annotations

from pathlib import Path

import pytest

from dnd_dm_bot.database import GameDatabase


def test_campaign_lifecycle_and_scene_updates(tmp_path: Path) -> None:
    db = GameDatabase(tmp_path / "test.db")
    camp = db.create_or_reset_campaign(
        channel_id=1001,
        title="หอคอยจันทรา",
        location="โรงเตี๊ยม",
        mood="ลึกลับ",
        active_quest="คุยกับนายพราน",
    )
    assert camp.title == "หอคอยจันทรา"
    assert camp.auto_listen is False

    updated = db.update_scene(1001, location="ป่าหมอกเงิน")
    assert updated.location == "ป่าหมอกเงิน"
    assert updated.active_quest == "คุยกับนายพราน"

    auto = db.set_auto_listen(1001, True)
    assert auto.auto_listen is True


def test_character_hp_gold_and_inventory(tmp_path: Path) -> None:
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
    assert char.gold == 20

    # Damage clamps at 0, heal clamps at max_hp
    _, old_hp, new_hp = db.update_character_hp(2002, "อาริยะ", -5)
    assert (old_hp, new_hp) == (14, 9)
    _, _, clamped_hp = db.update_character_hp(2002, "อาริยะ", +100)
    assert clamped_hp == 14

    # Gold update clamps at 0
    _, _, new_gold = db.update_character_gold(2002, "อาริยะ", -30)
    assert new_gold == 0

    # Inventory add & remove
    _, qty = db.modify_inventory(2002, "อาริยะ", "โพชั่นฟื้นฟู", 2)
    assert qty == 2
    updated_char, qty_after = db.modify_inventory(2002, "อาริยะ", "โพชั่นฟื้นฟู", -2)
    assert qty_after == 0
    assert "โพชั่นฟื้นฟู" not in updated_char.inventory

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
