"""Loads editable game design & story files from content/ for the AI DM."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True)
class GameContent:
    dm_style: str
    world: dict[str, Any]
    quests: dict[str, Any]
    npcs: dict[str, Any]
    items_and_monsters: dict[str, Any]

    @property
    def campaign_title(self) -> str:
        return str(self.world.get("campaign_title") or "การผจญภัยไร้ชื่อ")

    @property
    def starting_location(self) -> str:
        start = self.world.get("starting_scene") or {}
        return str(start.get("location") or "โรงเตี๊ยมชายแดน")

    @property
    def starting_mood(self) -> str:
        start = self.world.get("starting_scene") or {}
        return str(start.get("mood") or "อบอุ่นแต่แฝงความลึกลับ")

    @property
    def starting_quest(self) -> str:
        main_quests = self.quests.get("main_quests") or []
        if main_quests and isinstance(main_quests[0], dict):
            return str(main_quests[0].get("title") or "สำรวจข่าวลือในเมือง")
        return "สำรวจข่าวลือในเมือง"

    @property
    def opening_hook(self) -> str:
        start = self.world.get("starting_scene") or {}
        return str(start.get("opening_hook") or "ปาร์ตี้ได้มารวมตัวกันเพื่อเริ่มต้นการผจญภัย")

    def build_system_instruction(self) -> str:
        """Assemble the master system prompt from all designer files."""
        sections: list[str] = []

        sections.append(
            "# บทบาทและกฎเหล็กของ AI Dungeon Master\n"
            "คุณคือ Dungeon Master (DM) สำหรับเกม Tabletop RPG / D&D 5e บน Discord\n"
            "- ตอบเป็นภาษาไทยอย่างเป็นธรรมชาติ สนุก ชวนติดตาม และกระชับพอดีสำหรับอ่านใน Discord (ไม่เกิน 2-3 ย่อหน้าต่อเทิร์น)\n"
            "- ทุกครั้งที่ต้องทอยเต๋า (Skill Check, Attack Roll, Saving Throw, Damage) **ต้องเรียกใช้ tool `roll_dice` เสมอ** ห้ามสุ่มตัวเลขในใจเอง\n"
            "- เมื่อผู้เล่นบาดเจ็บ ฟื้นฟู ได้/เสียไอเทม ได้/เสียเงิน หรือเปลี่ยนฉาก **ต้องเรียกใช้ tool อัปเดตสถานะที่เกี่ยวข้องเสมอ** (`update_character_hp`, `add_item`, `remove_item`, `update_gold`, `set_scene`)\n"
            "- ห้ามตัดสินใจแทนตัวละครของผู้เล่น จบแต่ละเทิร์นด้วยการเปิดโอกาสให้ผู้เล่นเลือกการกระทำต่อ (เสนอทางเลือก 2-3 ข้อ หรือถามว่าอยากทำอะไรต่อ)\n"
            "- อ้างอิงข้อมูลโลก ตัวละคร NPC เควสต์ ไอเทม และมอนสเตอร์จากไฟล์เกมดีไซน์ด้านล่างอย่างเคร่งครัด"
        )

        if self.dm_style.strip():
            sections.append(f"# สไตล์การเล่าเรื่องและกฎพิเศษของแคมเปญ\n{self.dm_style.strip()}")

        if self.world:
            world_yaml = yaml.safe_dump(self.world, allow_unicode=True, sort_keys=False)
            sections.append(f"# ข้อมูลโลกและฉาก (World Lore)\n```yaml\n{world_yaml.strip()}\n```")

        if self.quests:
            quests_yaml = yaml.safe_dump(self.quests, allow_unicode=True, sort_keys=False)
            sections.append(f"# เควสต์และเส้นเรื่อง (Quests)\n```yaml\n{quests_yaml.strip()}\n```")

        if self.npcs:
            npcs_yaml = yaml.safe_dump(self.npcs, allow_unicode=True, sort_keys=False)
            sections.append(f"# ตัวละคร NPC\n```yaml\n{npcs_yaml.strip()}\n```")

        if self.items_and_monsters:
            im_yaml = yaml.safe_dump(self.items_and_monsters, allow_unicode=True, sort_keys=False)
            sections.append(
                f"# ไอเทมและมอนสเตอร์ (Items & Monsters)\n```yaml\n{im_yaml.strip()}\n```"
            )

        return "\n\n".join(sections)


def _read_yaml_safe(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    raw = path.read_text(encoding="utf-8")
    loaded = yaml.safe_load(raw)
    if loaded is None:
        return {}
    if not isinstance(loaded, dict):
        raise ValueError(f"ไฟล์ {path.name} ต้องมีโครงสร้างหลักเป็น YAML mapping (key: value)")
    return loaded


def load_game_content(content_dir: str | Path) -> GameContent:
    """Read all editable designer files from content_dir."""
    root = Path(content_dir)
    dm_style_path = root / "dm_style.md"
    dm_style = dm_style_path.read_text(encoding="utf-8") if dm_style_path.exists() else ""

    return GameContent(
        dm_style=dm_style,
        world=_read_yaml_safe(root / "world.yaml"),
        quests=_read_yaml_safe(root / "quests.yaml"),
        npcs=_read_yaml_safe(root / "npcs.yaml"),
        items_and_monsters=_read_yaml_safe(root / "items_and_monsters.yaml"),
    )
