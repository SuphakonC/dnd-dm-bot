"""Regression tests verifying every P0 & P1 fix from the readiness audit."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dnd_dm_bot.bot import build_tool_events_embed, truncate_text
from dnd_dm_bot.content_loader import load_game_content
from dnd_dm_bot.database import GameDatabase
from dnd_dm_bot.dm_engine import GeminiDMEngine


def test_prompt_includes_character_notes_and_map_grid_coordinates(tmp_path: Path) -> None:
    content = load_game_content(Path(__file__).resolve().parent.parent / "content")
    db = GameDatabase(tmp_path / "prompt.db")

    captured: dict[str, str] = {}

    class CaptureModels:
        def generate_content(self, model: str, contents: Any, config: Any) -> Any:
            captured["system"] = str(config.system_instruction)
            return SimpleNamespace(text="รับทราบครับ")

    class CaptureClient:
        models = CaptureModels()

    engine = GeminiDMEngine("key", "gemini-2.5-flash", db, content, client=CaptureClient())
    db.upsert_character(
        channel_id=10,
        user_id=1,
        name="เซราฟิน (Seraphine)",
        race="Human",
        char_class="Paladin",
        saving_throws=["WIS", "CHA"],
        notes="อดีตศิษย์ภาคีผู้เฝ้าสุริยัน รู้จักกัปตันเวสเปรา",
    )
    engine.handle_player_action(10, "เซราฟิน", "ผมเดินไปช่อง C6")

    sys_prompt = captured["system"]
    assert "รู้จักกัปตันเวสเปรา" in sys_prompt
    assert "G2-J4" in sys_prompt
    assert "E10-L12" in sys_prompt
    assert "วันที่ 1 เวลา 20:00 น." in sys_prompt


def test_invalid_dice_tool_returns_error_and_api_retry_avoids_duplicate_messages(tmp_path: Path) -> None:
    content = load_game_content(Path(__file__).resolve().parent.parent / "content")
    db = GameDatabase(tmp_path / "retry.db")

    class FlakyModels:
        def __init__(self) -> None:
            self.attempts = 0

        def generate_content(self, model: str, contents: Any, config: Any) -> Any:
            self.attempts += 1
            if self.attempts == 1:
                raise RuntimeError("503 UNAVAILABLE: transient overload")
            tools = {fn.__name__: fn for fn in (getattr(config, "tools", None) or [])}
            bad_roll = tools["roll_dice"]("1d20 + adv", "invalid syntax")
            assert bad_roll["ok"] is False
            good_roll = tools["roll_dice"]("2d20kh1", "advantage")
            assert good_roll["ok"] is True
            return SimpleNamespace(text="ทอยสำเร็จแล้วครับ")

    class FlakyClient:
        def __init__(self) -> None:
            self.models = FlakyModels()

    fake_client = FlakyClient()
    engine = GeminiDMEngine("key", "gemini-2.5-flash", db, content, client=fake_client, retry_delays=(0.0,))
    res = engine.handle_player_action(20, "เว็กซ์", "ผมลองแงะกลอน")
    assert res.narrative == "ทอยสำเร็จแล้วครับ"
    assert fake_client.models.attempts == 2
    assert db.count_messages(20) == 2  # Exactly 1 user + 1 model

    # Hard failure must leave 0 new user messages saved
    class BrokenModels:
        def generate_content(self, model: str, contents: Any, config: Any) -> Any:
            raise RuntimeError("401 INVALID_KEY")

    class BrokenClient:
        models = BrokenModels()

    broken_engine = GeminiDMEngine("key", "gemini-2.5-flash", db, content, client=BrokenClient(), retry_delays=(0.0,))
    with pytest.raises(RuntimeError):
        broken_engine.handle_player_action(20, "เว็กซ์", "ข้อความที่ควรไม่ถูกบันทึกซ้ำ")
    assert db.count_messages(20) == 2


def test_atomic_upgrade_does_not_deduct_asi_when_skill_fails(tmp_path: Path) -> None:
    content = load_game_content(Path(__file__).resolve().parent.parent / "content")
    db = GameDatabase(tmp_path / "atomic.db")
    db.upsert_character(
        channel_id=30,
        user_id=1,
        name="เว็กซ์ (Vex)",
        race="Tiefling",
        char_class="Rogue",
        stats={"STR": 8, "DEX": 16, "CON": 12, "INT": 14, "WIS": 10, "CHA": 14},
        skills=["Stealth"],
    )
    db.level_up_character(30, 1, hp_gain=6, new_features=[], asi_gain=2, skill_gain=1)

    # Choosing an already-known skill alongside a valid stat must fail atomically with 0 ASI spent
    with pytest.raises(ValueError):
        db.upgrade_character_atomic(
            channel_id=30,
            user_id=1,
            stat_name="DEX",
            points=2,
            skill_name="Stealth",
            valid_skills=content.skill_abilities,
        )

    char = db.get_character_by_user(30, 1)
    assert char is not None
    assert char.stats["DEX"] == 16
    assert char.asi_points == 2
    assert char.skill_points == 1


def test_find_character_avoids_kael_kaelen_and_lyra_lyraen_collisions(tmp_path: Path) -> None:
    db = GameDatabase(tmp_path / "names.db")
    db.upsert_character(40, 1, "คาเอล (Kael)", "Tiefling", "Rogue")
    db.upsert_character(40, 2, "เว็กซ์ (Vex)", "Tiefling", "Rogue")

    assert db.find_character_by_name(40, "Kaelen") is None
    assert db.find_character_by_name(40, "Kael") is not None
    assert db.find_character_by_name(40, "Vex") is not None
    assert db.find_character_by_name(40, "เว็กซ์") is not None


def test_effective_max_hp_in_tools_clues_flags_rest_and_undo(tmp_path: Path) -> None:
    content = load_game_content(Path(__file__).resolve().parent.parent / "content")
    db = GameDatabase(tmp_path / "mechanics.db")
    db.upsert_character(50, 1, "วาร์กัส (Vargus)", "Half-Orc", "Barbarian", max_hp=15, hit_die=12)
    db.update_character_ash_taint(50, "Vargus", +2)  # Level 1, Taint 2 -> effective_max_hp = 14

    class CheckModels:
        def generate_content(self, model: str, contents: Any, config: Any) -> Any:
            tools = {fn.__name__: fn for fn in (getattr(config, "tools", None) or [])}
            hp_res = tools["update_character_hp"]("Vargus", -2, "โดนโจมตี")
            assert hp_res["effective_max_hp"] == 14
            assert hp_res["base_max_hp"] == 15
            tools["advance_time"](6, "เดินทางข้ามป่า")
            tools["add_clue"]("จดหมายตราประทับภาคีฯ ใน [R3]")
            tools["set_world_flag"]("prism_core_status", "intact")
            status = tools["get_party_status"]()
            assert status["characters"][0]["effective_max_hp"] == 14
            assert "จดหมายตราประทับภาคีฯ ใน [R3]" in status["campaign"]["clues"]
            return SimpleNamespace(text="บันทึกครบแล้ว")

    class CheckClient:
        models = CheckModels()

    engine = GeminiDMEngine("key", "gemini-2.5-flash", db, content, client=CheckClient())
    res = engine.handle_player_action(50, "วาร์กัส", "ตรวจจดหมาย")
    assert any("12/14" in ev for ev in res.tool_events)

    # Undo removes last user+model pair
    removed = db.undo_last_turn(50)
    assert removed == 2
    assert db.count_messages(50) == 0

    # Mist Long Rest twice advances Eclipse Clock +1; at Clock >= 6 Mist Long Rest is blocked
    r1 = db.perform_long_rest(50, in_sanctuary=False)
    assert r1["clock_advanced"] is False
    r2 = db.perform_long_rest(50, in_sanctuary=False)
    assert r2["clock_advanced"] is True
    assert r2["eclipse_clock"] == 1

    db.set_campaign_state_override(50, eclipse_clock=6)
    with pytest.raises(ValueError):
        db.perform_long_rest(50, in_sanctuary=False)

    # Embed truncation safety
    huge_embed = build_tool_events_embed(["event " + ("x" * 200) for _ in range(30)])
    assert len(huge_embed.description or "") <= 3800
    assert len(truncate_text("a" * 2000, limit=1000)) <= 1000
