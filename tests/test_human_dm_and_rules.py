"""Tests for Human DM mode (zero API key), Co-DM assist, Whisper, and Rules/Help embeds."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dnd_dm_bot.bot import (
    build_dm_lore_embed,
    build_help_embed,
    build_player_lore_welcome_embed,
    build_rules_embed,
)
from dnd_dm_bot.content_loader import load_game_content
from dnd_dm_bot.database import GameDatabase
from dnd_dm_bot.dm_engine import GeminiDMEngine


def test_human_dm_mode_works_without_gemini_api_key(tmp_path: Path) -> None:
    content = load_game_content(Path(__file__).resolve().parent.parent / "content")
    db = GameDatabase(tmp_path / "human_dm.db")

    # Empty API key must NOT crash initialization
    engine = GeminiDMEngine(api_key="", model="gemini-2.5-flash", db=db, content=content)
    assert engine.ai_enabled is False

    camp = engine.start_campaign_human_dm(channel_id=501, keep_characters=True)
    assert "สุริยันดับใต้หุบผาคริสตัล" in camp.title
    assert camp.auto_listen is False
    assert camp.lantern_hours == 6

    # Calling AI-only method without key raises clear Thai guidance
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        engine.handle_player_action(501, "เว็กซ์", "ทดสอบ")


def test_co_dm_assist_does_not_pollute_player_history_and_whisper_works(tmp_path: Path) -> None:
    content = load_game_content(Path(__file__).resolve().parent.parent / "content")
    db = GameDatabase(tmp_path / "codm.db")

    class FakeModels:
        def generate_content(self, model: str, contents: Any, config: Any) -> Any:
            return SimpleNamespace(text="แนะนำให้โครินเสนอทางหนีผ่านตรอกเสียงกระซิบ [8] ครับ")

    class FakeClient:
        models = FakeModels()

    engine = GeminiDMEngine("test", "gemini-2.5-flash", db, content, client=FakeClient())
    engine.start_campaign_human_dm(502)

    advice = engine.assist_dm(502, "ผู้เล่นเผลอจุดไฟเผาโรงหลอม ควรรับมือยังไงดี")
    assert "โคริน" in advice
    assert db.count_messages(502) == 0  # History must remain untouched!

    whisper_res = engine.handle_whisper_action(502, "เว็กซ์", "แอบหยิบกุญแจใต้โต๊ะ")
    assert whisper_res.narrative
    assert db.count_messages(502) == 2


def test_rules_and_help_embeds_build_within_discord_limits() -> None:
    content = load_game_content(Path(__file__).resolve().parent.parent / "content")
    embeds = [
        build_player_lore_welcome_embed(content),
        build_rules_embed(compact=True),
        build_rules_embed(compact=False),
        build_help_embed(),
        *(build_dm_lore_embed(sec, content) for sec in ("secrets", "npcs", "reliquary", "monsters", "contingencies")),
    ]
    for embed in embeds:
        assert embed.title
        assert len(embed.fields) >= 2
        for f in embed.fields:
            assert len(f.value or "") <= 1024


def test_delete_campaign_cascades_cleanly(tmp_path: Path) -> None:
    db = GameDatabase(tmp_path / "delete.db")
    db.ensure_campaign(999)
    db.upsert_character(999, 1, "เซราฟิน", "Human", "Paladin")
    db.append_message(999, "user", "เซราฟิน", "ทดสอบ")
    assert db.delete_campaign(999) is True
    assert db.get_campaign(999) is None
    assert db.list_characters(999) == []
    assert db.count_messages(999) == 0


def test_all_slash_commands_respect_discord_100_char_limit(tmp_path: Path) -> None:
    from dnd_dm_bot.bot import DnDDMBot
    from dnd_dm_bot.config import BotConfig

    project_root = Path(__file__).resolve().parent.parent
    cfg = BotConfig(
        discord_token="dummy",
        gemini_api_key="",
        database_path=tmp_path / "cmd_check.db",
        content_dir=project_root / "content",
    )
    bot = DnDDMBot(cfg)
    cmds = bot.tree.get_commands()
    assert len(cmds) >= 25
    for cmd in cmds:
        assert len(cmd.description) <= 100, f"{cmd.name} description too long ({len(cmd.description)})"
        for p in cmd.parameters:
            assert len(p.description) <= 100, f"{cmd.name}.{p.name} description too long"
            for ch in p.choices:
                assert len(ch.name) <= 100, f"{cmd.name}.{p.name} choice too long"
