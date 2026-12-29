"""SQLite persistence layer for campaigns, characters, leveling/skills, custom mechanics, and turn history."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_FACTIONS: dict[str, int] = {
    "ภาคีผู้เฝ้าสุริยัน": 0,
    "สหภาพโคมไฟ": 0,
    "กลุ่มผู้กระซิบในกระจก": 0,
}

ECLIPSE_STAGES: list[tuple[int, int, str, str]] = [
    (0, 2, "รุ่งสางสลัว (Pale Dawn)", "ปกติ ตะเกียงอำพันใช้งานได้เต็มที่ 8 ชม."),
    (3, 5, "อัสดงคืบคลาน (Creeping Dusk)", "Darkvision ลดลงครึ่งหนึ่ง; Undead/Shadow ได้ +1 Attack"),
    (6, 8, "รัตติกาลอำมหิต (Bitter Night)", "ห้าม Long Rest นอก Sanctuary; การฮีลในที่มืดลดลงครึ่งหนึ่ง"),
    (9, 10, "มหาสุริยคราส (The Great Eclipse)", "แสงเมืองหลวงดับ เริ่มเหตุการณ์ Final Siege ทันที"),
]

ASH_TAINT_TIERS: dict[int, tuple[str, str, str]] = {
    0: ("บริสุทธิ์", "ไม่มี", "ไม่มี"),
    1: ("เสียงกระซิบ", "Advantage ทอย Arcana/Religion เกี่ยวกับเงาหรือคำสาป", "Disadvantage Perception ระยะเกิน 30 ฟุต"),
    2: ("โลหิตสีเทา", "เพิ่มดาเมจ Necrotic +1d4 ได้ 1 ครั้ง/เทิร์น", "Max HP ลดลงเท่ากับเลเวลของตัวละคร"),
    3: ("ตากระจก", "มองเห็นใน Magical Darkness ระยะ 60 ฟุต", "การฟื้นฟู HP จากเวทสายแสง/Radiant ลดลง 50%"),
    4: ("เงาแยกส่วน", "เมื่อ HP เหลือ 0 กลับมา 1 HP ได้ 1 ครั้ง/วัน (แลก +1 Taint)", "NPC หวาดกลัว (Disadvantage Persuasion)"),
    5: ("กลวงเปล่า (Hollow)", "—", "สูญเสียสติสัมปชัญญะและกลายเป็น NPC ใต้การควบคุมของ DM"),
}

VALID_STATS = ("STR", "DEX", "CON", "INT", "WIS", "CHA")


def ability_modifier(score: int) -> int:
    """Compute standard D&D 5e ability modifier."""
    return (int(score) - 10) // 2


def eclipse_clock_info(value: int) -> tuple[str, str]:
    clamped = max(0, min(10, value))
    for low, high, label, effect in ECLIPSE_STAGES:
        if low <= clamped <= high:
            return label, effect
    return ECLIPSE_STAGES[-1][2], ECLIPSE_STAGES[-1][3]


def ash_taint_info(level: int) -> tuple[str, str, str]:
    return ASH_TAINT_TIERS[max(0, min(5, level))]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class CampaignState:
    channel_id: int
    title: str
    location: str
    mood: str
    active_quest: str
    summary: str
    auto_listen: bool
    turn_count: int
    updated_at: str
    eclipse_clock: int = 0
    lantern_hours: int = 6
    factions: dict[str, int] = field(default_factory=lambda: dict(DEFAULT_FACTIONS))


@dataclass
class Character:
    id: int
    channel_id: int
    user_id: int
    name: str
    race: str
    char_class: str
    level: int
    hp: int
    max_hp: int
    ac: int
    gold: int
    stats: dict[str, int]
    inventory: dict[str, int]
    notes: str
    ash_taint: int = 0
    xp: int = 0
    hit_die: int = 8
    skills: list[str] = field(default_factory=list)
    features: list[str] = field(default_factory=list)
    asi_points: int = 0
    skill_points: int = 0

    @property
    def effective_max_hp(self) -> int:
        """Apply Ash-Taint >= 2 penalty (-level to Max HP)."""
        penalty = self.level if self.ash_taint >= 2 else 0
        return max(1, self.max_hp - penalty)


class GameDatabase:
    """Thread-safe-per-call SQLite storage for multi-channel D&D campaigns."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS campaigns (
                    channel_id INTEGER PRIMARY KEY,
                    title TEXT NOT NULL,
                    location TEXT NOT NULL DEFAULT '[C] หมู่บ้านด่านโคมดับ (Wick-End)',
                    mood TEXT NOT NULL DEFAULT 'มืดสลัวและตึงเครียด',
                    active_quest TEXT NOT NULL DEFAULT 'Act I: คืนที่ตะเกียงดับ',
                    summary TEXT NOT NULL DEFAULT '',
                    auto_listen INTEGER NOT NULL DEFAULT 0,
                    turn_count INTEGER NOT NULL DEFAULT 0,
                    eclipse_clock INTEGER NOT NULL DEFAULT 0,
                    lantern_hours INTEGER NOT NULL DEFAULT 6,
                    factions_json TEXT NOT NULL DEFAULT '{}',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS characters (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    channel_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    name TEXT NOT NULL,
                    race TEXT NOT NULL DEFAULT 'Human',
                    char_class TEXT NOT NULL DEFAULT 'Fighter',
                    level INTEGER NOT NULL DEFAULT 1,
                    xp INTEGER NOT NULL DEFAULT 0,
                    hit_die INTEGER NOT NULL DEFAULT 8,
                    hp INTEGER NOT NULL DEFAULT 12,
                    max_hp INTEGER NOT NULL DEFAULT 12,
                    ac INTEGER NOT NULL DEFAULT 12,
                    gold INTEGER NOT NULL DEFAULT 15,
                    ash_taint INTEGER NOT NULL DEFAULT 0,
                    stats_json TEXT NOT NULL DEFAULT '{}',
                    skills_json TEXT NOT NULL DEFAULT '[]',
                    features_json TEXT NOT NULL DEFAULT '[]',
                    asi_points INTEGER NOT NULL DEFAULT 0,
                    skill_points INTEGER NOT NULL DEFAULT 0,
                    inventory_json TEXT NOT NULL DEFAULT '{}',
                    notes TEXT NOT NULL DEFAULT '',
                    UNIQUE(channel_id, user_id),
                    FOREIGN KEY(channel_id) REFERENCES campaigns(channel_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    channel_id INTEGER NOT NULL,
                    role TEXT NOT NULL,
                    speaker TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(channel_id) REFERENCES campaigns(channel_id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_messages_channel_id ON messages(channel_id, id);
                """
            )
            self._migrate_columns(conn)

    @staticmethod
    def _migrate_columns(conn: sqlite3.Connection) -> None:
        camp_cols = {r["name"] for r in conn.execute("PRAGMA table_info(campaigns)").fetchall()}
        if "eclipse_clock" not in camp_cols:
            conn.execute("ALTER TABLE campaigns ADD COLUMN eclipse_clock INTEGER NOT NULL DEFAULT 0")
        if "lantern_hours" not in camp_cols:
            conn.execute("ALTER TABLE campaigns ADD COLUMN lantern_hours INTEGER NOT NULL DEFAULT 6")
        if "factions_json" not in camp_cols:
            conn.execute("ALTER TABLE campaigns ADD COLUMN factions_json TEXT NOT NULL DEFAULT '{}'")

        char_cols = {r["name"] for r in conn.execute("PRAGMA table_info(characters)").fetchall()}
        migrations = {
            "ash_taint": "INTEGER NOT NULL DEFAULT 0",
            "xp": "INTEGER NOT NULL DEFAULT 0",
            "hit_die": "INTEGER NOT NULL DEFAULT 8",
            "skills_json": "TEXT NOT NULL DEFAULT '[]'",
            "features_json": "TEXT NOT NULL DEFAULT '[]'",
            "asi_points": "INTEGER NOT NULL DEFAULT 0",
            "skill_points": "INTEGER NOT NULL DEFAULT 0",
        }
        for col, definition in migrations.items():
            if col not in char_cols:
                conn.execute(f"ALTER TABLE characters ADD COLUMN {col} {definition}")

    # ---------- Campaigns ----------

    def get_campaign(self, channel_id: int) -> CampaignState | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM campaigns WHERE channel_id = ?", (channel_id,)
            ).fetchone()
        if not row:
            return None
        return self._row_to_campaign(row)

    def create_or_reset_campaign(
        self,
        channel_id: int,
        title: str,
        location: str,
        mood: str,
        active_quest: str,
        auto_listen: bool = False,
        keep_characters: bool = True,
        faction_names: list[str] | None = None,
    ) -> CampaignState:
        now = _utc_now()
        factions = {name: 0 for name in (faction_names or list(DEFAULT_FACTIONS.keys()))}
        factions_json = json.dumps(factions, ensure_ascii=False)
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT channel_id FROM campaigns WHERE channel_id = ?", (channel_id,)
            ).fetchone()
            if existing:
                conn.execute("DELETE FROM messages WHERE channel_id = ?", (channel_id,))
                if not keep_characters:
                    conn.execute("DELETE FROM characters WHERE channel_id = ?", (channel_id,))
                conn.execute(
                    """
                    UPDATE campaigns
                    SET title = ?, location = ?, mood = ?, active_quest = ?,
                        summary = '', auto_listen = ?, turn_count = 0,
                        eclipse_clock = 0, lantern_hours = 6, factions_json = ?, updated_at = ?
                    WHERE channel_id = ?
                    """,
                    (title, location, mood, active_quest, int(auto_listen), factions_json, now, channel_id),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO campaigns (
                        channel_id, title, location, mood, active_quest,
                        summary, auto_listen, turn_count,
                        eclipse_clock, lantern_hours, factions_json, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, '', ?, 0, 0, 6, ?, ?)
                    """,
                    (channel_id, title, location, mood, active_quest, int(auto_listen), factions_json, now),
                )
        campaign = self.get_campaign(channel_id)
        assert campaign is not None
        return campaign

    def ensure_campaign(
        self,
        channel_id: int,
        title: str = "สุริยันดับใต้หุบผาคริสตัล (The Shattered Sun of Aethel-Varn)",
        location: str = "[C] หมู่บ้านด่านโคมดับ (Wick-End)",
        mood: str = "มืดสลัวและตึงเครียด",
        active_quest: str = "Act I: คืนที่ตะเกียงดับ",
        faction_names: list[str] | None = None,
    ) -> CampaignState:
        existing = self.get_campaign(channel_id)
        if existing:
            return existing
        return self.create_or_reset_campaign(
            channel_id=channel_id,
            title=title,
            location=location,
            mood=mood,
            active_quest=active_quest,
            faction_names=faction_names,
        )

    def update_scene(
        self,
        channel_id: int,
        location: str | None = None,
        mood: str | None = None,
        active_quest: str | None = None,
    ) -> CampaignState:
        campaign = self.ensure_campaign(channel_id)
        new_loc = location if location else campaign.location
        new_mood = mood if mood else campaign.mood
        new_quest = active_quest if active_quest else campaign.active_quest
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE campaigns
                SET location = ?, mood = ?, active_quest = ?, updated_at = ?
                WHERE channel_id = ?
                """,
                (new_loc, new_mood, new_quest, _utc_now(), channel_id),
            )
        updated = self.get_campaign(channel_id)
        assert updated is not None
        return updated

    def update_eclipse_clock(self, channel_id: int, delta: int) -> tuple[int, int]:
        campaign = self.ensure_campaign(channel_id)
        old_val = campaign.eclipse_clock
        new_val = max(0, min(10, old_val + int(delta)))
        with self._connect() as conn:
            conn.execute(
                "UPDATE campaigns SET eclipse_clock = ?, updated_at = ? WHERE channel_id = ?",
                (new_val, _utc_now(), channel_id),
            )
        return old_val, new_val

    def update_lantern_hours(self, channel_id: int, delta: int) -> tuple[int, int]:
        campaign = self.ensure_campaign(channel_id)
        old_val = campaign.lantern_hours
        new_val = max(0, min(48, old_val + int(delta)))
        with self._connect() as conn:
            conn.execute(
                "UPDATE campaigns SET lantern_hours = ?, updated_at = ? WHERE channel_id = ?",
                (new_val, _utc_now(), channel_id),
            )
        return old_val, new_val

    def update_faction_reputation(
        self, channel_id: int, faction_name: str, delta: int
    ) -> tuple[str, int, int]:
        campaign = self.ensure_campaign(channel_id)
        factions = dict(campaign.factions or DEFAULT_FACTIONS)
        query = faction_name.strip().lower()

        aliases = {
            "sun-wardens": "ภาคีผู้เฝ้าสุริยัน",
            "sun wardens": "ภาคีผู้เฝ้าสุริยัน",
            "ภาคี": "ภาคีผู้เฝ้าสุริยัน",
            "lantern guild": "สหภาพโคมไฟ",
            "lantern": "สหภาพโคมไฟ",
            "สหภาพ": "สหภาพโคมไฟ",
            "mirror-bound": "กลุ่มผู้กระซิบในกระจก",
            "mirror bound": "กลุ่มผู้กระซิบในกระจก",
            "กระซิบ": "กลุ่มผู้กระซิบในกระจก",
            "กระจก": "กลุ่มผู้กระซิบในกระจก",
        }
        resolved = None
        for existing_name in factions:
            if existing_name.lower() == query or query in existing_name.lower():
                resolved = existing_name
                break
        if resolved is None:
            for key, canonical in aliases.items():
                if key in query:
                    resolved = canonical
                    break
        if resolved is None:
            resolved = faction_name.strip()

        old_val = int(factions.get(resolved, 0))
        new_val = max(-3, min(3, old_val + int(delta)))
        factions[resolved] = new_val
        with self._connect() as conn:
            conn.execute(
                "UPDATE campaigns SET factions_json = ?, updated_at = ? WHERE channel_id = ?",
                (json.dumps(factions, ensure_ascii=False), _utc_now(), channel_id),
            )
        return resolved, old_val, new_val

    def set_auto_listen(self, channel_id: int, enabled: bool) -> CampaignState:
        self.ensure_campaign(channel_id)
        with self._connect() as conn:
            conn.execute(
                "UPDATE campaigns SET auto_listen = ?, updated_at = ? WHERE channel_id = ?",
                (int(enabled), _utc_now(), channel_id),
            )
        updated = self.get_campaign(channel_id)
        assert updated is not None
        return updated

    def update_summary(self, channel_id: int, summary: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE campaigns SET summary = ?, updated_at = ? WHERE channel_id = ?",
                (summary.strip(), _utc_now(), channel_id),
            )

    def increment_turn(self, channel_id: int) -> int:
        with self._connect() as conn:
            conn.execute(
                "UPDATE campaigns SET turn_count = turn_count + 1, updated_at = ? WHERE channel_id = ?",
                (_utc_now(), channel_id),
            )
            row = conn.execute(
                "SELECT turn_count FROM campaigns WHERE channel_id = ?", (channel_id,)
            ).fetchone()
        return int(row["turn_count"]) if row else 0

    # ---------- Characters ----------

    def upsert_character(
        self,
        channel_id: int,
        user_id: int,
        name: str,
        race: str,
        char_class: str,
        max_hp: int = 12,
        ac: int = 12,
        gold: int = 15,
        hit_die: int = 8,
        stats: dict[str, int] | None = None,
        skills: list[str] | None = None,
        features: list[str] | None = None,
        inventory: dict[str, int] | None = None,
        notes: str = "",
    ) -> Character:
        self.ensure_campaign(channel_id)
        default_stats = stats or {"STR": 10, "DEX": 10, "CON": 10, "INT": 10, "WIS": 10, "CHA": 10}
        default_skills = list(skills or [])
        default_features = list(features or [])
        default_inv = (
            inventory
            if inventory is not None
            else {"ตะเกียงอำพัน": 1, "น้ำมันตะเกียงอำพัน": 1, "เสบียงเดินทาง": 3}
        )
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO characters (
                    channel_id, user_id, name, race, char_class, level, xp, hit_die,
                    hp, max_hp, ac, gold, ash_taint, stats_json, skills_json, features_json,
                    asi_points, skill_points, inventory_json, notes
                )
                VALUES (?, ?, ?, ?, ?, 1, 0, ?, ?, ?, ?, ?, 0, ?, ?, ?, 0, 0, ?, ?)
                ON CONFLICT(channel_id, user_id) DO UPDATE SET
                    name = excluded.name,
                    race = excluded.race,
                    char_class = excluded.char_class,
                    level = 1,
                    xp = 0,
                    hit_die = excluded.hit_die,
                    hp = excluded.hp,
                    max_hp = excluded.max_hp,
                    ac = excluded.ac,
                    gold = excluded.gold,
                    ash_taint = 0,
                    stats_json = excluded.stats_json,
                    skills_json = excluded.skills_json,
                    features_json = excluded.features_json,
                    asi_points = 0,
                    skill_points = 0,
                    inventory_json = excluded.inventory_json,
                    notes = excluded.notes
                """,
                (
                    channel_id,
                    user_id,
                    name.strip(),
                    race.strip(),
                    char_class.strip(),
                    int(hit_die),
                    int(max_hp),
                    int(max_hp),
                    int(ac),
                    int(gold),
                    json.dumps(default_stats, ensure_ascii=False),
                    json.dumps(default_skills, ensure_ascii=False),
                    json.dumps(default_features, ensure_ascii=False),
                    json.dumps(default_inv, ensure_ascii=False),
                    notes.strip(),
                ),
            )
        char = self.get_character_by_user(channel_id, user_id)
        assert char is not None
        return char

    def get_character_by_user(self, channel_id: int, user_id: int) -> Character | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM characters WHERE channel_id = ? AND user_id = ?",
                (channel_id, user_id),
            ).fetchone()
        return self._row_to_character(row) if row else None

    def find_character_by_name(self, channel_id: int, name: str) -> Character | None:
        target = name.strip().lower()
        chars = self.list_characters(channel_id)
        for char in chars:
            if char.name.lower() == target:
                return char
        for char in chars:
            if target and (target in char.name.lower() or char.name.lower() in target):
                return char
        return None

    def list_characters(self, channel_id: int) -> list[Character]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM characters WHERE channel_id = ? ORDER BY id ASC",
                (channel_id,),
            ).fetchall()
        return [self._row_to_character(r) for r in rows]

    def update_character_hp(self, channel_id: int, char_name: str, delta: int) -> tuple[Character, int, int]:
        char = self.find_character_by_name(channel_id, char_name)
        if not char:
            raise KeyError(f"ไม่พบตัวละครชื่อ '{char_name}' ในห้องนี้")
        old_hp = char.hp
        new_hp = max(0, min(char.effective_max_hp, old_hp + delta))
        with self._connect() as conn:
            conn.execute("UPDATE characters SET hp = ? WHERE id = ?", (new_hp, char.id))
        char.hp = new_hp
        return char, old_hp, new_hp

    def update_character_gold(self, channel_id: int, char_name: str, delta: int) -> tuple[Character, int, int]:
        char = self.find_character_by_name(channel_id, char_name)
        if not char:
            raise KeyError(f"ไม่พบตัวละครชื่อ '{char_name}' ในห้องนี้")
        old_gold = char.gold
        new_gold = max(0, old_gold + delta)
        with self._connect() as conn:
            conn.execute("UPDATE characters SET gold = ? WHERE id = ?", (new_gold, char.id))
        char.gold = new_gold
        return char, old_gold, new_gold

    def update_character_ash_taint(
        self, channel_id: int, char_name: str, delta: int
    ) -> tuple[Character, int, int]:
        char = self.find_character_by_name(channel_id, char_name)
        if not char:
            raise KeyError(f"ไม่พบตัวละครชื่อ '{char_name}' ในห้องนี้")
        old_taint = char.ash_taint
        new_taint = max(0, min(5, old_taint + int(delta)))
        char.ash_taint = new_taint
        clamped_hp = min(char.hp, char.effective_max_hp)
        with self._connect() as conn:
            conn.execute(
                "UPDATE characters SET ash_taint = ?, hp = ? WHERE id = ?",
                (new_taint, clamped_hp, char.id),
            )
        char.hp = clamped_hp
        return char, old_taint, new_taint

    def award_xp(
        self, channel_id: int, target: str, xp_amount: int
    ) -> list[tuple[Character, int, int]]:
        """Award XP to 'all' party members or a specific character name."""
        gain = max(0, int(xp_amount))
        if target.strip().lower() in ("all", "party", "ทุกคน", "ทั้งตี้", "ปาร์ตี้"):
            targets = self.list_characters(channel_id)
        else:
            found = self.find_character_by_name(channel_id, target)
            if not found:
                raise KeyError(f"ไม่พบตัวละครชื่อ '{target}' ในห้องนี้")
            targets = [found]

        results: list[tuple[Character, int, int]] = []
        with self._connect() as conn:
            for c in targets:
                old_xp = c.xp
                new_xp = old_xp + gain
                conn.execute("UPDATE characters SET xp = ? WHERE id = ?", (new_xp, c.id))
                c.xp = new_xp
                results.append((c, old_xp, new_xp))
        return results

    def level_up_character(
        self,
        channel_id: int,
        user_id: int,
        hp_gain: int,
        new_features: list[str],
        asi_gain: int = 0,
        skill_gain: int = 0,
        min_xp_floor: int | None = None,
    ) -> Character:
        char = self.get_character_by_user(channel_id, user_id)
        if not char:
            raise KeyError("ยังไม่มีตัวละครของคุณในห้องนี้")

        new_level = char.level + 1
        safe_hp_gain = max(1, int(hp_gain))
        new_max_hp = char.max_hp + safe_hp_gain
        new_xp = max(char.xp, int(min_xp_floor)) if min_xp_floor is not None else char.xp
        merged_features = list(char.features)
        for feat in new_features:
            if feat not in merged_features:
                merged_features.append(feat)

        new_asi = char.asi_points + max(0, int(asi_gain))
        new_skill_pts = char.skill_points + max(0, int(skill_gain))

        # Compute new effective HP cap and heal by hp_gain
        temp = Character(
            id=char.id,
            channel_id=char.channel_id,
            user_id=char.user_id,
            name=char.name,
            race=char.race,
            char_class=char.char_class,
            level=new_level,
            hp=char.hp,
            max_hp=new_max_hp,
            ac=char.ac,
            gold=char.gold,
            stats=char.stats,
            inventory=char.inventory,
            notes=char.notes,
            ash_taint=char.ash_taint,
        )
        new_hp = min(temp.effective_max_hp, char.hp + safe_hp_gain)

        with self._connect() as conn:
            conn.execute(
                """
                UPDATE characters
                SET level = ?, xp = ?, max_hp = ?, hp = ?,
                    features_json = ?, asi_points = ?, skill_points = ?
                WHERE id = ?
                """,
                (
                    new_level,
                    new_xp,
                    new_max_hp,
                    new_hp,
                    json.dumps(merged_features, ensure_ascii=False),
                    new_asi,
                    new_skill_pts,
                    char.id,
                ),
            )
        updated = self.get_character_by_user(channel_id, user_id)
        assert updated is not None
        return updated

    def spend_asi_points(
        self, channel_id: int, user_id: int, stat_name: str, amount: int = 1
    ) -> tuple[Character, int, int, int]:
        """Spend ASI points to raise an ability score (capped at 20). Returns (char, old_val, new_val, bonus_hp)."""
        char = self.get_character_by_user(channel_id, user_id)
        if not char:
            raise KeyError("ยังไม่มีตัวละครของคุณในห้องนี้")
        key = stat_name.strip().upper()
        if key not in VALID_STATS:
            raise ValueError(f"ค่าพลังไม่ถูกต้อง: '{stat_name}' (ต้องเป็น {', '.join(VALID_STATS)})")
        pts = int(amount)
        if pts < 1 or pts > char.asi_points:
            raise ValueError(f"แต้ม ASI ไม่พอ (คุณมีเหลือ {char.asi_points} แต้ม)")

        stats = dict(char.stats)
        old_val = int(stats.get(key, 10))
        if old_val + pts > 20:
            raise ValueError(f"ค่า {key} สูงสุดได้ไม่เกิน 20 (ปัจจุบัน {old_val})")

        new_val = old_val + pts
        stats[key] = new_val

        # Retroactive CON HP boost per D&D 5e rules
        bonus_hp = 0
        if key == "CON":
            mod_diff = ability_modifier(new_val) - ability_modifier(old_val)
            if mod_diff > 0:
                bonus_hp = mod_diff * char.level

        new_max_hp = char.max_hp + bonus_hp
        new_hp = min(max(1, new_max_hp - (char.level if char.ash_taint >= 2 else 0)), char.hp + bonus_hp)
        remaining_asi = char.asi_points - pts

        with self._connect() as conn:
            conn.execute(
                """
                UPDATE characters
                SET stats_json = ?, max_hp = ?, hp = ?, asi_points = ?
                WHERE id = ?
                """,
                (json.dumps(stats, ensure_ascii=False), new_max_hp, new_hp, remaining_asi, char.id),
            )
        updated = self.get_character_by_user(channel_id, user_id)
        assert updated is not None
        return updated, old_val, new_val, bonus_hp

    def learn_skill_proficiency(
        self, channel_id: int, user_id: int, skill_name: str, valid_skills: dict[str, str]
    ) -> tuple[Character, str]:
        """Spend 1 skill point to gain proficiency in a D&D 5e skill."""
        char = self.get_character_by_user(channel_id, user_id)
        if not char:
            raise KeyError("ยังไม่มีตัวละครของคุณในห้องนี้")
        if char.skill_points < 1:
            raise ValueError("คุณยังไม่มีแต้มฝึกทักษะ (จะได้รับที่เลเวล 3 และเลเวล 5)")

        target_lower = skill_name.strip().lower()
        canonical = next((s for s in valid_skills if s.lower() == target_lower), None)
        if not canonical:
            raise ValueError(f"ไม่พบทักษะ '{skill_name}' ในระบบ D&D 5e")
        if any(s.lower() == canonical.lower() for s in char.skills):
            raise ValueError(f"ตัวละครของคุณเชี่ยวชาญทักษะ **{canonical}** อยู่แล้วครับ")

        skills = list(char.skills) + [canonical]
        remaining = char.skill_points - 1
        with self._connect() as conn:
            conn.execute(
                "UPDATE characters SET skills_json = ?, skill_points = ? WHERE id = ?",
                (json.dumps(skills, ensure_ascii=False), remaining, char.id),
            )
        updated = self.get_character_by_user(channel_id, user_id)
        assert updated is not None
        return updated, canonical

    def modify_inventory(
        self, channel_id: int, char_name: str, item_name: str, delta: int
    ) -> tuple[Character, int]:
        char = self.find_character_by_name(channel_id, char_name)
        if not char:
            raise KeyError(f"ไม่พบตัวละครชื่อ '{char_name}' ในห้องนี้")
        clean_item = item_name.strip()
        if not clean_item:
            raise ValueError("ชื่อไอเทมต้องไม่ว่าง")
        inv = dict(char.inventory)
        current_qty = int(inv.get(clean_item, 0))
        new_qty = max(0, current_qty + delta)
        if new_qty == 0:
            inv.pop(clean_item, None)
        else:
            inv[clean_item] = new_qty
        with self._connect() as conn:
            conn.execute(
                "UPDATE characters SET inventory_json = ? WHERE id = ?",
                (json.dumps(inv, ensure_ascii=False), char.id),
            )
        char.inventory = inv
        return char, new_qty

    # ---------- History ----------

    def append_message(self, channel_id: int, role: str, speaker: str, content: str) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO messages (channel_id, role, speaker, content, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (channel_id, role, speaker, content, _utc_now()),
            )
            return int(cur.lastrowid or 0)

    def get_recent_messages(self, channel_id: int, limit: int = 24) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, role, speaker, content, created_at
                FROM messages
                WHERE channel_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (channel_id, limit),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    def count_messages(self, channel_id: int) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM messages WHERE channel_id = ?",
                (channel_id,),
            ).fetchone()
        return int(row["cnt"]) if row else 0

    def prune_old_messages(self, channel_id: int, keep_last: int = 16) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                """
                DELETE FROM messages
                WHERE channel_id = ?
                  AND id NOT IN (
                      SELECT id FROM messages
                      WHERE channel_id = ?
                      ORDER BY id DESC
                      LIMIT ?
                  )
                """,
                (channel_id, channel_id, keep_last),
            )
            return cur.rowcount

    # ---------- Helpers ----------

    @staticmethod
    def _row_to_campaign(row: sqlite3.Row) -> CampaignState:
        raw_factions = json.loads(row["factions_json"] or "{}")
        factions = dict(DEFAULT_FACTIONS)
        factions.update({str(k): int(v) for k, v in raw_factions.items()})
        return CampaignState(
            channel_id=int(row["channel_id"]),
            title=str(row["title"]),
            location=str(row["location"]),
            mood=str(row["mood"]),
            active_quest=str(row["active_quest"]),
            summary=str(row["summary"]),
            auto_listen=bool(row["auto_listen"]),
            turn_count=int(row["turn_count"]),
            eclipse_clock=int(row["eclipse_clock"]),
            lantern_hours=int(row["lantern_hours"]),
            factions=factions,
            updated_at=str(row["updated_at"]),
        )

    @staticmethod
    def _row_to_character(row: sqlite3.Row) -> Character:
        return Character(
            id=int(row["id"]),
            channel_id=int(row["channel_id"]),
            user_id=int(row["user_id"]),
            name=str(row["name"]),
            race=str(row["race"]),
            char_class=str(row["char_class"]),
            level=int(row["level"]),
            xp=int(row["xp"]),
            hit_die=int(row["hit_die"]),
            hp=int(row["hp"]),
            max_hp=int(row["max_hp"]),
            ac=int(row["ac"]),
            gold=int(row["gold"]),
            ash_taint=int(row["ash_taint"]),
            stats=json.loads(row["stats_json"] or "{}"),
            skills=json.loads(row["skills_json"] or "[]"),
            features=json.loads(row["features_json"] or "[]"),
            asi_points=int(row["asi_points"]),
            skill_points=int(row["skill_points"]),
            inventory=json.loads(row["inventory_json"] or "{}"),
            notes=str(row["notes"] or ""),
        )
