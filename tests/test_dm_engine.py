"""Tests for GeminiDMEngine tool execution (including Aethel-Varn mechanics) without network calls."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from dnd_dm_bot.bot import split_discord_message
from dnd_dm_bot.content_loader import load_game_content
from dnd_dm_bot.database import GameDatabase
from dnd_dm_bot.dm_engine import GeminiDMEngine


class FakeGeminiModels:
    """Simulates Gemini SDK executing automatic function calls against provided tools."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def generate_content(self, model: str, contents: Any, config: Any) -> Any:
        self.calls.append({"model": model, "contents": contents, "config": config})
        tools_by_name = {fn.__name__: fn for fn in (getattr(config, "tools", None) or [])}

        if "roll_dice" in tools_by_name:
            roll_res = tools_by_name["roll_dice"]("1d20+1", "CON Save ต้านหมอกเถ้าถ่าน")
            assert "total" in roll_res
        if "update_character_hp" in tools_by_name:
            assert tools_by_name["update_character_hp"]("กาย", -3, "โดน Ash-Husk ฟาด")["ok"] is True
        if "update_ash_taint" in tools_by_name:
            taint_res = tools_by_name["update_ash_taint"]("กาย", +1, "สูดหมอกในห้อง R5")
            assert taint_res["ok"] is True
            assert taint_res["next_con_save_dc"] == 11
        if "update_eclipse_clock" in tools_by_name:
            clock_res = tools_by_name["update_eclipse_clock"](+1, "พัก Long Rest ในเขตหมอก")
            assert clock_res["eclipse_clock"] == 1
        if "update_lantern_hours" in tools_by_name:
            lantern_res = tools_by_name["update_lantern_hours"](-2, "สำรวจสุสานใต้โบสถ์แสงจาง")
            assert lantern_res["lantern_hours"] == 4
        if "update_faction_reputation" in tools_by_name:
            fac_res = tools_by_name["update_faction_reputation"]("สหภาพโคมไฟ", +1, "ช่วยคุ้มกันขบวนน้ำมัน")
            assert fac_res["reputation"] == 1
        if "add_item" in tools_by_name:
            assert tools_by_name["add_item"]("กาย", "Sun-Touched Dagger", 1)["ok"] is True
        if "set_scene" in tools_by_name:
            assert tools_by_name["set_scene"](location="[R5] สระกระจก")["ok"] is True

        return SimpleNamespace(text="หมอกสีขี้เถ้าลอยคลุ้งรอบสระกระจก แต่คุณคว้า Sun-Touched Dagger มาได้ทันเวลา!")


class FakeGeminiClient:
    def __init__(self) -> None:
        self.models = FakeGeminiModels()


def test_dm_engine_executes_aethel_varn_tools_and_persists_state(tmp_path: Path) -> None:
    db = GameDatabase(tmp_path / "engine.db")
    content_dir = Path(__file__).resolve().parent.parent / "content"
    content = load_game_content(content_dir)
    fake_client = FakeGeminiClient()

    engine = GeminiDMEngine(
        api_key="test-key",
        model="gemini-2.5-flash",
        db=db,
        content=content,
        client=fake_client,
    )

    db.upsert_character(channel_id=777, user_id=1, name="กาย", race="Human", char_class="Rogue", max_hp=12)
    result = engine.handle_player_action(777, "กาย", "ผมเดินข้ามแผ่นหินแตกกลางสระกระจก")

    assert "Sun-Touched Dagger" in result.narrative
    assert len(result.tool_events) == 8

    char = db.find_character_by_name(777, "กาย")
    assert char is not None
    assert char.hp == 9
    assert char.ash_taint == 1
    assert char.inventory.get("Sun-Touched Dagger") == 1

    camp = db.get_campaign(777)
    assert camp is not None
    assert camp.location == "[R5] สระกระจก"
    assert camp.eclipse_clock == 1
    assert camp.lantern_hours == 4
    assert camp.factions["สหภาพโคมไฟ"] == 1
    assert camp.turn_count == 1


def test_split_discord_message_respects_limit() -> None:
    long_text = "\n\n".join(["ย่อหน้า " + ("ก" * 400) for _ in range(8)])
    chunks = split_discord_message(long_text, max_len=1000)
    assert len(chunks) >= 3
    assert all(len(c) <= 1000 for c in chunks)
