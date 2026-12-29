"""Tests for loading designer content files from content/."""

from __future__ import annotations

from pathlib import Path

from dnd_dm_bot.content_loader import load_game_content


def test_load_default_content_directory() -> None:
    content_dir = Path(__file__).resolve().parent.parent / "content"
    content = load_game_content(content_dir)

    assert "หอคอยจันทรา" in content.campaign_title
    assert content.starting_location
    assert content.starting_quest
    assert len(content.npcs.get("npcs", [])) >= 1
    assert len(content.items_and_monsters.get("monsters", [])) >= 1

    prompt = content.build_system_instruction()
    assert "Dungeon Master" in prompt
    assert "roll_dice" in prompt
    assert "ลุงบอร์น" in prompt
    assert "หมาป่าเงา" in prompt
