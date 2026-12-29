"""Tests for loading Aethel-Varn campaign content, Session 0 hooks, and map image assets."""

from __future__ import annotations

from pathlib import Path

from dnd_dm_bot.content_loader import load_game_content


def test_load_aethel_varn_content_directory() -> None:
    project_root = Path(__file__).resolve().parent.parent
    content_dir = project_root / "content"
    content = load_game_content(content_dir)

    assert "สุริยันดับใต้หุบผาคริสตัล" in content.campaign_title
    assert "ด่านโคมดับ" in content.starting_location
    assert "Act I" in content.starting_quest
    assert len(content.npcs.get("npcs", [])) >= 5
    assert len(content.quests.get("main_quests", [])) == 4
    assert len(content.session_0_hooks) == 4
    assert len(content.items_and_monsters.get("monsters", [])) >= 5
    assert len(content.faction_names) == 3
    assert "act_1_wick_end" in (content.contingencies.get("act_contingencies") or {})
    assert "soft_tpk_acts_1_to_3" in (content.contingencies.get("emergency_playbook") or {})

    for key in ("regional", "mirrorgate", "reliquary", "reliquary_r4", "iron_mine", "astral_vault", "ivory_spire"):
        m = content.get_map(key)
        assert m is not None
        assert m["ascii"].strip()
        assert m["image"].strip()
        assert (project_root / m["image"]).exists()

    prompt = content.build_system_instruction()
    assert "update_eclipse_clock" in prompt
    assert "update_ash_taint" in prompt
    assert "ผู้เฒ่ามาลิน" in prompt
    assert "Lesser Shadow" in prompt
    assert "Echo of Vael'Kor" in prompt
    assert "Fail-Forward" in prompt
    assert "soft_tpk_acts_1_to_3" in prompt
