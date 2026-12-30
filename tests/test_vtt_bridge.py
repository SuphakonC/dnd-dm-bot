"""Unit tests for the Discord -> Web VTT Live 3D Dice Bridge."""

from __future__ import annotations

import asyncio
import random
from pathlib import Path

import pytest

from dnd_dm_bot.dice import roll_dice
from dnd_dm_bot.vtt_bridge import (
    DICE_THEME_LABELS,
    VTTBridgeServer,
    build_roll_event,
    resolve_dice_theme,
)


def test_resolve_dice_theme_by_class_and_user():
    assert resolve_dice_theme("Paladin") == "solar"
    assert resolve_dice_theme("Rogue") == "amethyst"
    assert resolve_dice_theme("Wizard") == "cryo"
    assert resolve_dice_theme("Cleric") == "amber"
    assert resolve_dice_theme("Ranger") == "anemo"
    assert resolve_dice_theme("Barbarian") == "pyro"
    assert resolve_dice_theme("Bard") == "rose"
    assert resolve_dice_theme("", is_dm=True) == "obsidian"
    # Explicit choice overrides class color
    assert resolve_dice_theme("Paladin", explicit_theme="pyro") == "pyro"
    # Users without a character still get deterministic valid elemental colors
    c1 = resolve_dice_theme("", user_id=123456789)
    c2 = resolve_dice_theme("", user_id=123456789)
    assert c1 == c2
    assert c1 in DICE_THEME_LABELS


def test_build_roll_event_advantage_marks_kept_and_dropped():
    res = roll_dice("2d20kh1+5", rng=random.Random(42))
    evt = build_roll_event(
        res,
        roller_name="เซราฟิน (Seraphine)",
        char_class="Paladin",
        color_theme="solar",
        reason="โจมตี Skeleton",
    )
    assert evt["roller_name"] == "เซราฟิน (Seraphine)"
    assert evt["color_theme"] == "solar"
    assert evt["modifier"] == 5
    assert evt["total"] == res.total
    assert len(evt["dice"]) == 2
    assert sum(1 for d in evt["dice"] if d["kept"]) == 1
    assert sum(1 for d in evt["dice"] if not d["kept"]) == 1
    kept_val = next(d["value"] for d in evt["dice"] if d["kept"])
    drop_val = next(d["value"] for d in evt["dice"] if not d["kept"])
    assert kept_val >= drop_val


def test_vtt_bridge_broadcast_delivers_to_subscribers(tmp_path: Path):
    bridge = VTTBridgeServer(project_root=tmp_path, port=0)
    q1: asyncio.Queue = asyncio.Queue()
    q2: asyncio.Queue = asyncio.Queue()
    bridge._clients.add(q1)
    bridge._clients.add(q2)

    res = roll_dice("1d20+3", rng=random.Random(7))
    evt = build_roll_event(res, roller_name="เว็กซ์ (Vex)", color_theme="amethyst")
    delivered = bridge.broadcast_roll(evt)

    assert delivered == 2
    assert q1.get_nowait()["id"] == evt["id"]
    assert q2.get_nowait()["color_theme"] == "amethyst"
    assert len(bridge._recent) == 1


def test_bot_broadcast_vtt_roll_resolves_user_and_character(tmp_path: Path):
    from types import SimpleNamespace
    from dnd_dm_bot.bot import DnDDMBot
    from dnd_dm_bot.config import BotConfig

    cfg = BotConfig(
        discord_token="dummy",
        gemini_api_key="dummy",
        database_path=tmp_path / "test.db",
        content_dir=Path(r"C:\Users\LOQ\.gemini\antigravity\scratch\dnd-dm-bot\content"),
        vtt_bridge_port=0,
    )
    bot = DnDDMBot(cfg, enable_message_content=False)
    fake_user = SimpleNamespace(id=999111, display_name="PeteTest")
    fake_interaction = SimpleNamespace(channel_id=12345, user=fake_user)
    res = roll_dice("1d20+4", rng=random.Random(9))

    evt = bot._broadcast_vtt_roll(fake_interaction, res, reason="ทดสอบ")
    assert evt["roller_name"] == "PeteTest"
    assert evt["total"] == res.total
    assert evt["color_theme"] in DICE_THEME_LABELS
    assert len(bot.vtt_bridge._recent) == 1
