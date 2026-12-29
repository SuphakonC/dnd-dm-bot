"""Loads editable game design, starter characters, leveling rules, and maps from content/."""

from __future__ import annotations

from dataclasses import dataclass, field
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
    maps: dict[str, Any] = field(default_factory=dict)
    contingencies: dict[str, Any] = field(default_factory=dict)
    starter_characters_data: dict[str, Any] = field(default_factory=dict)
    leveling: dict[str, Any] = field(default_factory=dict)

    @property
    def campaign_title(self) -> str:
        return str(self.world.get("campaign_title") or "การผจญภัยไร้ชื่อ")

    @property
    def starting_location(self) -> str:
        start = self.world.get("starting_scene") or {}
        return str(start.get("location") or "หมู่บ้านด่านโคมดับ")

    @property
    def starting_mood(self) -> str:
        start = self.world.get("starting_scene") or {}
        return str(start.get("mood") or "มืดสลัวและตึงเครียด")

    @property
    def starting_quest(self) -> str:
        main_quests = self.quests.get("main_quests") or []
        if main_quests and isinstance(main_quests[0], dict):
            return str(main_quests[0].get("title") or "สำรวจข่าวลือในหมู่บ้าน")
        return "สำรวจข่าวลือในหมู่บ้าน"

    @property
    def opening_hook(self) -> str:
        start = self.world.get("starting_scene") or {}
        return str(start.get("opening_hook") or "ปาร์ตี้ได้มารวมตัวกันเพื่อเริ่มต้นการผจญภัย")

    @property
    def faction_names(self) -> list[str]:
        factions = self.world.get("factions") or []
        names = [str(f["name"]) for f in factions if isinstance(f, dict) and f.get("name")]
        return names or ["ภาคีผู้เฝ้าสุริยัน", "สหภาพโคมไฟ", "กลุ่มผู้กระซิบในกระจก"]

    @property
    def session_0_hooks(self) -> list[dict[str, str]]:
        hooks = self.quests.get("session_0_hooks") or []
        return [
            {
                "id": str(h.get("id") or ""),
                "title": str(h.get("title") or ""),
                "faction_link": str(h.get("faction_link") or ""),
                "description": str(h.get("description") or ""),
            }
            for h in hooks
            if isinstance(h, dict)
        ]

    @property
    def starter_characters(self) -> list[dict[str, Any]]:
        chars = self.starter_characters_data.get("characters") or []
        return [c for c in chars if isinstance(c, dict)]

    def get_starter_character(self, preset_id: str) -> dict[str, Any] | None:
        key = preset_id.strip().lower()
        for c in self.starter_characters:
            if str(c.get("id", "")).lower() == key:
                return c
        return None

    @property
    def max_level(self) -> int:
        return int(self.leveling.get("max_level") or 5)

    def xp_threshold(self, level: int) -> int:
        thresholds = self.leveling.get("xp_thresholds") or {1: 0, 2: 300, 3: 900, 4: 2700, 5: 6500}
        return int(thresholds.get(level, thresholds.get(str(level), 0)))

    def proficiency_bonus(self, level: int) -> int:
        bonuses = self.leveling.get("proficiency_bonus") or {1: 2, 2: 2, 3: 2, 4: 2, 5: 3}
        return int(bonuses.get(level, bonuses.get(str(level), 2 + (max(1, level) - 1) // 4)))

    def level_rewards(self, level: int) -> tuple[int, int]:
        rewards = self.leveling.get("level_rewards") or {}
        entry = rewards.get(level, rewards.get(str(level), {})) or {}
        return int(entry.get("asi_points", 0)), int(entry.get("skill_points", 0))

    @property
    def skill_abilities(self) -> dict[str, str]:
        mapping = self.leveling.get("skill_abilities") or {}
        return {str(k): str(v) for k, v in mapping.items()}

    def get_class_spec(self, char_class: str) -> dict[str, Any] | None:
        classes = self.leveling.get("classes") or {}
        target = char_class.strip().lower()
        for name, spec in classes.items():
            if str(name).lower() == target and isinstance(spec, dict):
                return {"name": str(name), **spec}
        return None

    def saving_throws_for_class(self, char_class: str) -> list[str]:
        spec = self.get_class_spec(char_class)
        if not spec:
            return []
        return [str(s).upper() for s in (spec.get("saving_throws") or [])]

    def ac_bonus_for_class_level(self, char_class: str, level: int) -> int:
        spec = self.get_class_spec(char_class)
        if not spec:
            return 0
        bonuses = spec.get("ac_bonus_by_level") or {}
        return int(bonuses.get(level, bonuses.get(str(level), 0)))

    def spellcasting_info(self, char_class: str, level: int) -> tuple[str, int] | None:
        """Return (ability_key, min_level) if the class has spellcasting at or before `level`."""
        spec = self.get_class_spec(char_class)
        if not spec or not spec.get("spellcasting_ability"):
            return None
        min_lvl = int(spec.get("spellcasting_min_level", 1))
        if level < min_lvl:
            return None
        return str(spec["spellcasting_ability"]).upper(), min_lvl

    def default_inventory_for_class(self, char_class: str) -> dict[str, int]:
        spec = self.get_class_spec(char_class)
        if not spec or not isinstance(spec.get("default_inventory"), dict):
            return {"ตะเกียงอำพัน": 1, "น้ำมันตะเกียงอำพัน": 1, "เสบียงเดินทาง": 3}
        return {str(k): int(v) for k, v in spec["default_inventory"].items()}

    def features_for_class_level(self, char_class: str, level: int) -> list[str]:
        spec = self.get_class_spec(char_class)
        if not spec:
            return []
        by_lvl = spec.get("features_by_level") or {}
        items = by_lvl.get(level, by_lvl.get(str(level), [])) or []
        return [str(x) for x in items]

    def mist_encounter(self, roll_value: int) -> str:
        table = self.items_and_monsters.get("mist_encounters_1d8") or {}
        return str(table.get(roll_value, table.get(str(roll_value), "หมอกพัดผ่านอย่างเงียบสงัด")))

    def get_map(self, map_key: str) -> dict[str, str] | None:
        all_maps = self.maps.get("maps") or {}
        entry = all_maps.get(map_key)
        if not isinstance(entry, dict):
            return None
        return {
            "title": str(entry.get("title") or map_key),
            "image": str(entry.get("image") or ""),
            "legend": str(entry.get("legend") or ""),
            "grid_coordinates": str(entry.get("grid_coordinates") or ""),
            "ascii": str(entry.get("ascii") or ""),
        }

    def build_system_instruction(self) -> str:
        """Assemble the master system prompt from all designer files (including map coordinates)."""
        sections: list[str] = []

        sections.append(
            "# บทบาทและกฎเหล็กของ AI Dungeon Master\n"
            "คุณคือ Dungeon Master (DM) สำหรับเกม Tabletop RPG / D&D 5e บน Discord\n"
            "- ตอบเป็นภาษาไทยอย่างเป็นธรรมชาติ สนุก ชวนติดตาม และกระชับพอดีสำหรับอ่านใน Discord (ไม่เกิน 2-3 ย่อหน้าต่อเทิร์น)\n"
            "- ทุกครั้งที่ต้องทอยเต๋า (Skill Check, Attack Roll, Saving Throw, Damage, ตารางสุ่ม 1d8) **ต้องเรียกใช้ tool `roll_dice` เสมอ** ห้ามสุ่มตัวเลขในใจเอง\n"
            "- เมื่อผู้เล่นบาดเจ็บ ฟื้นฟู ได้/เสียไอเทม ได้/เสียเงิน ได้ XP เวลาผ่านไป ค้นพบเบาะแส เปลี่ยนฉาก หรือมีการเปลี่ยนแปลงของระบบเฉพาะแคมเปญ "
            "**ต้องเรียกใช้ tool ที่เกี่ยวข้องเสมอ** (`update_character_hp`, `add_item`, `remove_item`, `update_gold`, `award_xp`, `advance_time`, "
            "`add_clue`, `set_world_flag`, `set_scene`, `update_eclipse_clock`, `update_ash_taint`, `update_lantern_hours`, `update_faction_reputation`)\n"
            "- เมื่อปาร์ตี้ผ่านการต่อสู้หรือจบภารกิจ ให้เรียก `award_xp` มอบค่าประสบการณ์ (และบอกให้ผู้เล่นใช้ `/char_levelup` เมื่อ XP ถึงเกณฑ์หรือจบองก์)\n"
            "- ห้ามตัดสินใจแทนตัวละครของผู้เล่น จบแต่ละเทิร์นด้วยการเปิดโอกาสให้ผู้เล่นเลือกการกระทำต่อ (เสนอทางเลือก 2-3 ข้อ หรือถามว่าอยากทำอะไรต่อ)\n"
            "- นำปม/ประวัติตัวละคร (`ปม/ประวัติ`) ของแต่ละคนมาผูกเข้ากับบทสนทนา NPC และเหตุการณ์อย่างเป็นธรรมชาติ\n"
            "- อ้างอิงพิกัดแผนที่ (เช่น ช่อง `C6`, `H11`) จากข้อมูลแผนที่ด้านล่างอย่างแม่นยำ และเก็บความลับ DM-only ไว้จนกว่าผู้เล่นจะค้นพบเอง"
        )

        if self.dm_style.strip():
            sections.append(f"# สไตล์การเล่าเรื่องและกฎพิเศษของแคมเปญ\n{self.dm_style.strip()}")

        if self.world:
            world_yaml = yaml.safe_dump(self.world, allow_unicode=True, sort_keys=False)
            sections.append(f"# ข้อมูลโลกและฉาก (World Lore)\n```yaml\n{world_yaml.strip()}\n```")

        all_maps = self.maps.get("maps") or {}
        if all_maps:
            map_lines: list[str] = ["# ข้อมูลแผนที่และพิกัดกริด (Maps & Tactical Grid Coordinates)"]
            for key, entry in all_maps.items():
                if not isinstance(entry, dict):
                    continue
                map_lines.append(f"## แผนที่ `{key}`: {entry.get('title', key)}")
                if entry.get("legend"):
                    map_lines.append(str(entry["legend"]).strip())
                if entry.get("grid_coordinates"):
                    map_lines.append(str(entry["grid_coordinates"]).strip())
            sections.append("\n\n".join(map_lines))

        if self.quests:
            quests_yaml = yaml.safe_dump(self.quests, allow_unicode=True, sort_keys=False)
            sections.append(f"# เควสต์และเส้นเรื่อง (Quests)\n```yaml\n{quests_yaml.strip()}\n```")

        if self.npcs:
            npcs_yaml = yaml.safe_dump(self.npcs, allow_unicode=True, sort_keys=False)
            sections.append(f"# ตัวละคร NPC\n```yaml\n{npcs_yaml.strip()}\n```")

        if self.items_and_monsters:
            im_yaml = yaml.safe_dump(self.items_and_monsters, allow_unicode=True, sort_keys=False)
            sections.append(
                f"# ไอเทม ราคา และมอนสเตอร์ (Economy, Items & Monsters)\n```yaml\n{im_yaml.strip()}\n```"
            )

        if self.contingencies:
            cont_yaml = yaml.safe_dump(self.contingencies, allow_unicode=True, sort_keys=False)
            sections.append(
                f"# กฎ Fail-Forward ทางเลือกสำรอง และ DM Emergency Playbook\n```yaml\n{cont_yaml.strip()}\n```"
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
        maps=_read_yaml_safe(root / "maps.yaml"),
        contingencies=_read_yaml_safe(root / "dm_contingencies.yaml"),
        starter_characters_data=_read_yaml_safe(root / "starter_characters.yaml"),
        leveling=_read_yaml_safe(root / "leveling.yaml"),
    )
