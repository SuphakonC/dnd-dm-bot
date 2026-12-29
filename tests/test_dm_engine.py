"""Tests for GeminiDMEngine tool execution and message splitting without network calls."""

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

        # Simulate the model rolling dice, updating HP, adding an item, and changing scene
        if "roll_dice" in tools_by_name:
            roll_res = tools_by_name["roll_dice"]("1d20+3", "ตรวจจับกับดัก")
            assert "total" in roll_res
        if "update_character_hp" in tools_by_name:
            hp_res = tools_by_name["update_character_hp"]("กาย", -3, "โดนลูกดอกกับดัก")
            assert hp_res["ok"] is True
        if "add_item" in tools_by_name:
            item_res = tools_by_name["add_item"]("กาย", "กุญแจทองเหลือง", 1)
            assert item_res["ok"] is True
        if "set_scene" in tools_by_name:
            scene_res = tools_by_name["set_scene"](location="ห้องโถงหอคอยจันทรา")
            assert scene_res["ok"] is True

        return SimpleNamespace(text="ลูกดอกพุ่งเฉียดไหล่กายไป แต่คุณคว้ากุญแจทองเหลืองมาได้สำเร็จ! จะเดินหน้าต่อทางไหนดี?")


class FakeGeminiClient:
    def __init__(self) -> None:
        self.models = FakeGeminiModels()


def test_dm_engine_executes_tools_and_persists_state(tmp_path: Path) -> None:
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
    result = engine.handle_player_action(777, "กาย", "ผมค่อยๆ แง้มหีบสมบัติที่มุมห้อง")

    assert "กุญแจทองเหลือง" in result.narrative
    assert len(result.tool_events) == 4

    char = db.find_character_by_name(777, "กาย")
    assert char is not None
    assert char.hp == 9
    assert char.inventory.get("กุญแจทองเหลือง") == 1

    camp = db.get_campaign(777)
    assert camp is not None
    assert camp.location == "ห้องโถงหอคอยจันทรา"
    assert camp.turn_count == 1


def test_split_discord_message_respects_limit() -> None:
    long_text = "\n\n".join(["ย่อหน้า " + ("ก" * 400) for _ in range(8)])
    chunks = split_discord_message(long_text, max_len=1000)
    assert len(chunks) >= 3
    assert all(len(c) <= 1000 for c in chunks)
