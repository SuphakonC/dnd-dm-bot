"""Tests for Time/Lantern/Downtime coupling, complete Player Card fields, and condition tracking."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from dnd_dm_bot.bot import build_character_embed
from dnd_dm_bot.content_loader import load_game_content
from dnd_dm_bot.database import GameDatabase, race_base_speed, time_of_day_phase
from dnd_dm_bot.dm_engine import GeminiDMEngine


def test_time_phases_mist_lantern_burn_and_downtime_clock(tmp_path: Path) -> None:
    db = GameDatabase(tmp_path / "time.db")
    db.ensure_campaign(100)  # Starts Day 1, 20:00, lantern_hours=6

    assert "รัตติกาล" in time_of_day_phase(20)[0]
    assert "รุ่งสาง" in time_of_day_phase(7)[0]
    assert "แดดสั้น" in time_of_day_phase(12)[0]
    assert "สนธยา" in time_of_day_phase(16)[0]

    # Advance 4 hours in Mist -> Day 2 00:00, lantern 6 -> 2, 0 dark hours
    r1 = db.advance_time(100, 4, in_mist=True)
    assert (r1["day"], r1["hour"]) == (2, 0)
    assert r1["lantern_hours"] == 2
    assert r1["dark_hours"] == 0

    # Advance 5 more hours in Mist -> lantern 2 -> 0, 3 dark hours!
    r2 = db.advance_time(100, 5, in_mist=True)
    assert (r2["day"], r2["hour"]) == (2, 5)
    assert r2["lantern_hours"] == 0
    assert r2["dark_hours"] == 3

    # Downtime 7 full days (168 hours) -> Eclipse Clock +1!
    r3 = db.advance_time(100, 168, is_downtime=True)
    assert r3["day"] == 9
    assert r3["downtime_clock_ticks"] == 1
    assert r3["eclipse_clock"] == 1

    # Long rest in Mist burns lantern and reports dark hours
    db.update_lantern_hours(100, +6)
    lr = db.perform_long_rest(100, in_sanctuary=False)
    assert lr["lantern_hours"] == 0
    assert lr["dark_hours"] == 2


def test_complete_player_card_fields_and_class_starting_gear(tmp_path: Path) -> None:
    content = load_game_content(Path(__file__).resolve().parent.parent / "content")
    db = GameDatabase(tmp_path / "card.db")

    # Every class has default weapons/armor + lantern for /char_create
    for cls in ("Paladin", "Rogue", "Wizard", "Cleric", "Ranger", "Barbarian", "Bard"):
        inv = content.default_inventory_for_class(cls)
        assert "ตะเกียงอำพัน" in inv
        assert len(inv) >= 4

    # Race & Barbarian Lv.5 speeds
    assert race_base_speed("Hill Dwarf", "Cleric", 1) == 25
    assert race_base_speed("Wood Elf", "Ranger", 1) == 35
    assert race_base_speed("Half-Orc", "Barbarian", 5) == 40

    # Build Wizard Player Card with an active condition
    preset = content.get_starter_character("elara_wizard")
    assert preset is not None
    char = db.upsert_character(
        channel_id=200,
        user_id=1,
        name=preset["name"],
        race=preset["race"],
        char_class=preset["char_class"],
        max_hp=preset["max_hp"],
        ac=preset["ac"],
        hit_die=preset["hit_die"],
        stats=preset["stats"],
        saving_throws=content.saving_throws_for_class("Wizard"),
        skills=preset["skills"],
        features=preset["features"],
        inventory=preset["inventory"],
        notes=preset["notes"],
    )
    char, _ = db.update_character_condition(200, char.name, "Frightened", "add")

    embed = build_character_embed(char, content)
    fields = {f.name: f.value for f in embed.fields}

    assert "⚡ Initiative" in fields and "+2" in fields["⚡ Initiative"]
    assert "🏃 Speed" in fields and "30 ft." in fields["🏃 Speed"]
    assert "👁️ Passive Perc." in fields and "11" in fields["👁️ Passive Perc."]
    assert "🔮 เวทมนตร์ (Spell)" in fields and "DC **13**" in fields["🔮 เวทมนตร์ (Spell)"] and "+5" in fields["🔮 เวทมนตร์ (Spell)"]
    assert "⚠️ สถานะผิดปกติ (Conditions)" in fields and "Frightened" in fields["⚠️ สถานะผิดปกติ (Conditions)"]


def test_dm_engine_time_and_condition_tools(tmp_path: Path) -> None:
    content = load_game_content(Path(__file__).resolve().parent.parent / "content")
    db = GameDatabase(tmp_path / "dm_time.db")
    db.upsert_character(300, 1, "ธอร์น (Thorn)", "Wood Elf", "Ranger")

    class TimeCondModels:
        def generate_content(self, model: str, contents: Any, config: Any) -> Any:
            tools = {fn.__name__: fn for fn in (getattr(config, "tools", None) or [])}
            t_res = tools["advance_time"](7, "ฝ่าป่าหุบผาเพลิง", True, False)
            assert t_res["dark_hours"] == 1
            c_res = tools["update_condition"]("Thorn", "Blinded", "add")
            assert "Blinded" in c_res["conditions"]
            return SimpleNamespace(text="ตะเกียงดับลงกลางป่าและแสงจ้าทำให้ธอร์นตาพร่าชั่วคราว!")

    class TimeCondClient:
        models = TimeCondModels()

    engine = GeminiDMEngine("key", "gemini-2.5-flash", db, content, client=TimeCondClient())
    result = engine.handle_player_action(300, "ธอร์น", "ผมเดินนำฝ่าหมอก")
    assert any("ตะเกียงดับในหมอก 1 ชม." in ev for ev in result.tool_events)
    assert any("Blinded" in ev for ev in result.tool_events)

    char = db.find_character_by_name(300, "Thorn")
    assert char is not None and "Blinded" in char.conditions
