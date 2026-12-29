"""SQLite persistence layer for campaigns, characters, leveling/skills, custom mechanics, clues, flags, and time."""

from __future__ import annotations

import json
import re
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
    (0, 2, "รุ่งสางสลัว (Pale Dawn)", "ปกติ ตะเกียงอำพันใช้งานได้เต็มที่ (น้ำมัน 1 ขวด = 6 ชม.)"),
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


def race_base_speed(race: str, char_class: str = "", level: int = 1) -> int:
    """Compute D&D 5e movement speed in feet (accounting for Dwarf, Wood Elf, Barbarian Lv.5)."""
    r = race.strip().lower()
    if "dwarf" in r or "halfling" in r or "gnome" in r:
        base = 25
    elif "wood elf" in r:
        base = 35
    else:
        base = 30
    if char_class.strip().lower() == "barbarian" and level >= 5:
        base += 10
    return base


def time_of_day_phase(hour: int) -> tuple[str, str]:
    """Return (emoji_label, valley_flavor) for the Valley of Aethel-Varn's brief mountain sunlight."""
    h = int(hour) % 24
    if 6 <= h <= 9:
        return "🌅 รุ่งสางหมอกจาง", "แสงแรกเริ่มพ้นสันเขา หมอกเถ้ารอบนอกยังหนาทึบ"
    if 10 <= h <= 14:
        return "☀️ ช่วงแดดสั้นแห่งหุบเขา", "ช่วงไม่กี่ชั่วโมงต่อวันที่แสงอาทิตย์ส่องถึงหุบเขา"
    if 15 <= h <= 17:
        return "🌇 ยามสนธยา", "เงาภูเขาทอดยาวลงหุบเขา หมอกสีขี้เถ้าเริ่มเคลื่อนตัว"
    return "🌑 รัตติกาลแห่งอาเอเธลวาร์น", "ความมืดปกคลุมเต็มที่ ต้องพึ่งพาแสงตะเกียงอำพันหรือเขต Sanctuary"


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


def _name_tokens(name: str) -> list[str]:
    return [t for t in re.split(r"[\s()\[\],]+", name.strip().lower()) if t]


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
    day: int = 1
    hour: int = 20
    mist_long_rests: int = 0
    downtime_hours: int = 0
    clues: list[str] = field(default_factory=list)
    flags: dict[str, str] = field(default_factory=dict)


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
    hit_dice_remaining: int = 1
    saving_throws: list[str] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    features: list[str] = field(default_factory=list)
    conditions: list[str] = field(default_factory=list)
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
                    day INTEGER NOT NULL DEFAULT 1,
                    hour INTEGER NOT NULL DEFAULT 20,
                    mist_long_rests INTEGER NOT NULL DEFAULT 0,
                    downtime_hours INTEGER NOT NULL DEFAULT 0,
                    clues_json TEXT NOT NULL DEFAULT '[]',
                    flags_json TEXT NOT NULL DEFAULT '{}',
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
                    hit_dice_remaining INTEGER NOT NULL DEFAULT 1,
                    hp INTEGER NOT NULL DEFAULT 12,
                    max_hp INTEGER NOT NULL DEFAULT 12,
                    ac INTEGER NOT NULL DEFAULT 12,
                    gold INTEGER NOT NULL DEFAULT 15,
                    ash_taint INTEGER NOT NULL DEFAULT 0,
                    stats_json TEXT NOT NULL DEFAULT '{}',
                    saving_throws_json TEXT NOT NULL DEFAULT '[]',
                    skills_json TEXT NOT NULL DEFAULT '[]',
                    features_json TEXT NOT NULL DEFAULT '[]',
                    conditions_json TEXT NOT NULL DEFAULT '[]',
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
        camp_migrations = {
            "eclipse_clock": "INTEGER NOT NULL DEFAULT 0",
            "lantern_hours": "INTEGER NOT NULL DEFAULT 6",
            "factions_json": "TEXT NOT NULL DEFAULT '{}'",
            "day": "INTEGER NOT NULL DEFAULT 1",
            "hour": "INTEGER NOT NULL DEFAULT 20",
            "mist_long_rests": "INTEGER NOT NULL DEFAULT 0",
            "downtime_hours": "INTEGER NOT NULL DEFAULT 0",
            "clues_json": "TEXT NOT NULL DEFAULT '[]'",
            "flags_json": "TEXT NOT NULL DEFAULT '{}'",
        }
        for col, definition in camp_migrations.items():
            if col not in camp_cols:
                conn.execute(f"ALTER TABLE campaigns ADD COLUMN {col} {definition}")

        char_cols = {r["name"] for r in conn.execute("PRAGMA table_info(characters)").fetchall()}
        char_migrations = {
            "ash_taint": "INTEGER NOT NULL DEFAULT 0",
            "xp": "INTEGER NOT NULL DEFAULT 0",
            "hit_die": "INTEGER NOT NULL DEFAULT 8",
            "hit_dice_remaining": "INTEGER NOT NULL DEFAULT 1",
            "saving_throws_json": "TEXT NOT NULL DEFAULT '[]'",
            "skills_json": "TEXT NOT NULL DEFAULT '[]'",
            "features_json": "TEXT NOT NULL DEFAULT '[]'",
            "conditions_json": "TEXT NOT NULL DEFAULT '[]'",
            "asi_points": "INTEGER NOT NULL DEFAULT 0",
            "skill_points": "INTEGER NOT NULL DEFAULT 0",
        }
        for col, definition in char_migrations.items():
            if col not in char_cols:
                conn.execute(f"ALTER TABLE characters ADD COLUMN {col} {definition}")

    # ---------- Campaigns ----------

    def delete_campaign(self, channel_id: int) -> bool:
        """Delete a campaign (and cascade-delete its characters and messages)."""
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM campaigns WHERE channel_id = ?", (channel_id,))
            return cur.rowcount > 0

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
                        eclipse_clock = 0, lantern_hours = 6, factions_json = ?,
                        day = 1, hour = 20, mist_long_rests = 0, downtime_hours = 0,
                        clues_json = '[]', flags_json = '{}', updated_at = ?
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
                        eclipse_clock, lantern_hours, factions_json,
                        day, hour, mist_long_rests, downtime_hours, clues_json, flags_json, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, '', ?, 0, 0, 6, ?, 1, 20, 0, 0, '[]', '{}', ?)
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

    def advance_time(
        self,
        channel_id: int,
        hours: int,
        in_mist: bool = False,
        is_downtime: bool = False,
    ) -> dict[str, Any]:
        """Advance in-game day/hour clock, optionally burning Amber Lantern oil in Mist and tracking 7-day downtime."""
        campaign = self.ensure_campaign(channel_id)
        delta_h = max(0, int(hours))
        old_day, old_hour = campaign.day, campaign.hour
        total_hours = old_hour + delta_h
        new_day = old_day + (total_hours // 24)
        new_hour = total_hours % 24

        old_lantern = campaign.lantern_hours
        new_lantern = old_lantern
        dark_hours = 0
        if in_mist and delta_h > 0:
            new_lantern = max(0, old_lantern - delta_h)
            dark_hours = max(0, delta_h - old_lantern)

        old_clock = campaign.eclipse_clock
        new_clock = old_clock
        downtime_ticks = 0
        new_downtime_hours = campaign.downtime_hours
        if is_downtime and delta_h > 0:
            new_downtime_hours += delta_h
            downtime_ticks = new_downtime_hours // 168  # 7 in-game days = 168 hours -> Eclipse Clock +1
            if downtime_ticks > 0:
                new_downtime_hours %= 168
                new_clock = min(10, old_clock + downtime_ticks)

        with self._connect() as conn:
            conn.execute(
                """
                UPDATE campaigns
                SET day = ?, hour = ?, lantern_hours = ?, eclipse_clock = ?, downtime_hours = ?, updated_at = ?
                WHERE channel_id = ?
                """,
                (new_day, new_hour, new_lantern, new_clock, new_downtime_hours, _utc_now(), channel_id),
            )
        phase_label, _ = time_of_day_phase(new_hour)
        return {
            "old_day": old_day,
            "old_hour": old_hour,
            "day": new_day,
            "hour": new_hour,
            "phase": phase_label,
            "in_mist": in_mist,
            "old_lantern_hours": old_lantern,
            "lantern_hours": new_lantern,
            "dark_hours": dark_hours,
            "downtime_clock_ticks": downtime_ticks,
            "eclipse_clock": new_clock,
        }

    def add_clue(self, channel_id: int, clue: str) -> tuple[list[str], bool]:
        campaign = self.ensure_campaign(channel_id)
        clean = clue.strip()
        if not clean:
            raise ValueError("ข้อความเบาะแสต้องไม่ว่าง")
        clues = list(campaign.clues)
        if clean in clues:
            return clues, False
        clues.append(clean)
        with self._connect() as conn:
            conn.execute(
                "UPDATE campaigns SET clues_json = ?, updated_at = ? WHERE channel_id = ?",
                (json.dumps(clues, ensure_ascii=False), _utc_now(), channel_id),
            )
        return clues, True

    def set_world_flag(self, channel_id: int, key: str, value: str) -> dict[str, str]:
        campaign = self.ensure_campaign(channel_id)
        clean_key = key.strip()
        if not clean_key:
            raise ValueError("ชื่อ World Flag ต้องไม่ว่าง")
        flags = dict(campaign.flags)
        flags[clean_key] = str(value).strip()
        with self._connect() as conn:
            conn.execute(
                "UPDATE campaigns SET flags_json = ?, updated_at = ? WHERE channel_id = ?",
                (json.dumps(flags, ensure_ascii=False), _utc_now(), channel_id),
            )
        return flags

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

    def set_campaign_state_override(
        self,
        channel_id: int,
        eclipse_clock: int | None = None,
        lantern_hours: int | None = None,
        location: str | None = None,
        day: int | None = None,
        hour: int | None = None,
    ) -> CampaignState:
        """Direct DM override for campaign state values."""
        camp = self.ensure_campaign(channel_id)
        new_clock = max(0, min(10, eclipse_clock)) if eclipse_clock is not None else camp.eclipse_clock
        new_lantern = max(0, min(48, lantern_hours)) if lantern_hours is not None else camp.lantern_hours
        new_loc = location.strip() if location and location.strip() else camp.location
        new_day = max(1, day) if day is not None else camp.day
        new_hour = max(0, min(23, hour)) if hour is not None else camp.hour
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE campaigns
                SET eclipse_clock = ?, lantern_hours = ?, location = ?, day = ?, hour = ?, updated_at = ?
                WHERE channel_id = ?
                """,
                (new_clock, new_lantern, new_loc, new_day, new_hour, _utc_now(), channel_id),
            )
        updated = self.get_campaign(channel_id)
        assert updated is not None
        return updated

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

    def undo_last_turn(self, channel_id: int) -> int:
        """Remove the last model message and its preceding user message (if present). Returns removed count."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, role FROM messages WHERE channel_id = ? ORDER BY id DESC LIMIT 2",
                (channel_id,),
            ).fetchall()
            if not rows:
                return 0
            to_delete: list[int] = [int(rows[0]["id"])]
            if len(rows) == 2 and rows[0]["role"] == "model" and rows[1]["role"] == "user":
                to_delete.append(int(rows[1]["id"]))
            conn.executemany("DELETE FROM messages WHERE id = ?", [(mid,) for mid in to_delete])
            conn.execute(
                "UPDATE campaigns SET turn_count = MAX(0, turn_count - 1), updated_at = ? WHERE channel_id = ?",
                (_utc_now(), channel_id),
            )
            return len(to_delete)

    # ---------- Rest Mechanics ----------

    def perform_short_rest(self, channel_id: int, user_id: int, heal_amount: int) -> tuple[Character, int, int]:
        """Spend 1 Hit Die to heal during Short Rest. Returns (char, old_hp, new_hp)."""
        char = self.get_character_by_user(channel_id, user_id)
        if not char:
            raise KeyError("ยังไม่มีตัวละครของคุณในห้องนี้")
        if char.hit_dice_remaining < 1:
            raise ValueError("Hit Dice ของคุณหมดแล้ว ต้องทำ Long Rest เพื่อฟื้นฟู Hit Dice ก่อนครับ")

        old_hp = char.hp
        new_hp = min(char.effective_max_hp, old_hp + max(1, int(heal_amount)))
        new_hd = char.hit_dice_remaining - 1
        with self._connect() as conn:
            conn.execute(
                "UPDATE characters SET hp = ?, hit_dice_remaining = ? WHERE id = ?",
                (new_hp, new_hd, char.id),
            )
        updated = self.get_character_by_user(channel_id, user_id)
        assert updated is not None
        return updated, old_hp, new_hp

    def perform_long_rest(self, channel_id: int, in_sanctuary: bool) -> dict[str, Any]:
        """Execute party Long Rest enforcing Eclipse Clock 6-8 & Mist Long Rest rules."""
        camp = self.ensure_campaign(channel_id)
        if not in_sanctuary and camp.eclipse_clock >= 6:
            raise ValueError(
                f"ไม่สามารถทำ Long Rest นอกเขต Sanctuary ได้เมื่อ Eclipse Clock อยู่ที่ {camp.eclipse_clock}/10 (รัตติกาลอำมหิต+)"
            )

        chars = self.list_characters(channel_id)
        clock_advanced = False
        new_mist_rests = camp.mist_long_rests

        with self._connect() as conn:
            for c in chars:
                if in_sanctuary:
                    new_hp = c.effective_max_hp
                    new_hd = min(c.level, c.hit_dice_remaining + max(1, c.level // 2))
                else:
                    # In Mist: prevents Exhaustion & recovers half Hit Dice, does NOT full heal
                    new_hp = c.hp
                    new_hd = min(c.level, c.hit_dice_remaining + max(1, c.level // 2))
                conn.execute(
                    "UPDATE characters SET hp = ?, hit_dice_remaining = ? WHERE id = ?",
                    (new_hp, new_hd, c.id),
                )

            if not in_sanctuary:
                new_mist_rests += 1
                if new_mist_rests % 2 == 0:
                    clock_advanced = True
                    new_clock = min(10, camp.eclipse_clock + 1)
                    conn.execute(
                        "UPDATE campaigns SET eclipse_clock = ?, mist_long_rests = ?, updated_at = ? WHERE channel_id = ?",
                        (new_clock, new_mist_rests, _utc_now(), channel_id),
                    )
                else:
                    conn.execute(
                        "UPDATE campaigns SET mist_long_rests = ?, updated_at = ? WHERE channel_id = ?",
                        (new_mist_rests, _utc_now(), channel_id),
                    )

        time_res = self.advance_time(channel_id, 8, in_mist=not in_sanctuary)
        updated_camp = self.get_campaign(channel_id)
        assert updated_camp is not None
        return {
            "in_sanctuary": in_sanctuary,
            "party_count": len(chars),
            "mist_long_rests": new_mist_rests,
            "clock_advanced": clock_advanced,
            "eclipse_clock": updated_camp.eclipse_clock,
            "day": updated_camp.day,
            "hour": updated_camp.hour,
            "phase": time_res["phase"],
            "lantern_hours": updated_camp.lantern_hours,
            "dark_hours": time_res["dark_hours"],
        }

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
        saving_throws: list[str] | None = None,
        skills: list[str] | None = None,
        features: list[str] | None = None,
        inventory: dict[str, int] | None = None,
        notes: str = "",
    ) -> Character:
        self.ensure_campaign(channel_id)
        default_stats = stats or {"STR": 10, "DEX": 10, "CON": 10, "INT": 10, "WIS": 10, "CHA": 10}
        default_saves = list(saving_throws or [])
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
                    channel_id, user_id, name, race, char_class, level, xp, hit_die, hit_dice_remaining,
                    hp, max_hp, ac, gold, ash_taint, stats_json, saving_throws_json,
                    skills_json, features_json, conditions_json,
                    asi_points, skill_points, inventory_json, notes
                )
                VALUES (?, ?, ?, ?, ?, 1, 0, ?, 1, ?, ?, ?, ?, 0, ?, ?, ?, ?, '[]', 0, 0, ?, ?)
                ON CONFLICT(channel_id, user_id) DO UPDATE SET
                    name = excluded.name,
                    race = excluded.race,
                    char_class = excluded.char_class,
                    level = 1,
                    xp = 0,
                    hit_die = excluded.hit_die,
                    hit_dice_remaining = 1,
                    hp = excluded.hp,
                    max_hp = excluded.max_hp,
                    ac = excluded.ac,
                    gold = excluded.gold,
                    ash_taint = 0,
                    stats_json = excluded.stats_json,
                    saving_throws_json = excluded.saving_throws_json,
                    skills_json = excluded.skills_json,
                    features_json = excluded.features_json,
                    conditions_json = '[]',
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
                    json.dumps(default_saves, ensure_ascii=False),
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
        """Match character safely: exact full name -> exact token match (avoids Kael/Kaelen collision)."""
        target = name.strip().lower()
        if not target:
            return None
        chars = self.list_characters(channel_id)
        # 1. Exact full name match
        for char in chars:
            if char.name.lower() == target:
                return char
        # 2. Exact word/token match (e.g. "Vex" matches "เว็กซ์ (Vex)" but "Kaelen" will NOT match "Kael")
        target_tokens = set(_name_tokens(target))
        for char in chars:
            char_tokens = set(_name_tokens(char.name))
            if target in char_tokens or (target_tokens and target_tokens.issubset(char_tokens)):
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

    def edit_character_override(
        self,
        channel_id: int,
        char_name: str,
        hp: int | None = None,
        ac: int | None = None,
        xp: int | None = None,
        gold: int | None = None,
        ash_taint: int | None = None,
    ) -> Character:
        """Direct DM override for character stats."""
        char = self.find_character_by_name(channel_id, char_name)
        if not char:
            raise KeyError(f"ไม่พบตัวละครชื่อ '{char_name}' ในห้องนี้")
        new_taint = max(0, min(5, ash_taint)) if ash_taint is not None else char.ash_taint
        char.ash_taint = new_taint
        new_hp = max(0, min(char.effective_max_hp, hp)) if hp is not None else min(char.hp, char.effective_max_hp)
        new_ac = max(1, min(40, ac)) if ac is not None else char.ac
        new_xp = max(0, xp) if xp is not None else char.xp
        new_gold = max(0, gold) if gold is not None else char.gold
        with self._connect() as conn:
            conn.execute(
                "UPDATE characters SET hp = ?, ac = ?, xp = ?, gold = ?, ash_taint = ? WHERE id = ?",
                (new_hp, new_ac, new_xp, new_gold, new_taint, char.id),
            )
        updated = self.get_character_by_user(channel_id, char.user_id)
        assert updated is not None
        return updated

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
        ac_bonus: int = 0,
        min_xp_floor: int | None = None,
    ) -> Character:
        char = self.get_character_by_user(channel_id, user_id)
        if not char:
            raise KeyError("ยังไม่มีตัวละครของคุณในห้องนี้")

        new_level = char.level + 1
        safe_hp_gain = max(1, int(hp_gain))
        new_max_hp = char.max_hp + safe_hp_gain
        new_ac = char.ac + int(ac_bonus)
        new_hd = min(new_level, char.hit_dice_remaining + 1)
        new_xp = max(char.xp, int(min_xp_floor)) if min_xp_floor is not None else char.xp
        merged_features = list(char.features)
        for feat in new_features:
            if feat not in merged_features:
                merged_features.append(feat)

        new_asi = char.asi_points + max(0, int(asi_gain))
        new_skill_pts = char.skill_points + max(0, int(skill_gain))

        eff_cap = max(1, new_max_hp - (new_level if char.ash_taint >= 2 else 0))
        new_hp = min(eff_cap, char.hp + safe_hp_gain)

        with self._connect() as conn:
            conn.execute(
                """
                UPDATE characters
                SET level = ?, xp = ?, hit_dice_remaining = ?, max_hp = ?, hp = ?, ac = ?,
                    features_json = ?, asi_points = ?, skill_points = ?
                WHERE id = ?
                """,
                (
                    new_level,
                    new_xp,
                    new_hd,
                    new_max_hp,
                    new_hp,
                    new_ac,
                    json.dumps(merged_features, ensure_ascii=False),
                    new_asi,
                    new_skill_pts,
                    char.id,
                ),
            )
        updated = self.get_character_by_user(channel_id, user_id)
        assert updated is not None
        return updated

    def upgrade_character_atomic(
        self,
        channel_id: int,
        user_id: int,
        stat_name: str | None = None,
        points: int = 1,
        skill_name: str | None = None,
        valid_skills: dict[str, str] | None = None,
    ) -> tuple[Character, list[str]]:
        """Atomically validate & apply ASI stat increase and/or skill proficiency in one transaction."""
        char = self.get_character_by_user(channel_id, user_id)
        if not char:
            raise KeyError("ยังไม่มีตัวละครของคุณในห้องนี้")
        if not stat_name and not skill_name:
            raise ValueError("กรุณาเลือกค่าพลัง (stat) หรือทักษะ (skill) อย่างน้อย 1 อย่าง")

        stats = dict(char.stats)
        skills = list(char.skills)
        new_max_hp = char.max_hp
        new_hp = char.hp
        new_ac = char.ac
        new_asi = char.asi_points
        new_skill_pts = char.skill_points
        logs: list[str] = []

        # Validate & compute stat change first (no DB write yet)
        if stat_name:
            key = stat_name.strip().upper()
            if key not in VALID_STATS:
                raise ValueError(f"ค่าพลังไม่ถูกต้อง: '{stat_name}' (ต้องเป็น {', '.join(VALID_STATS)})")
            pts = int(points)
            if pts < 1 or pts > new_asi:
                raise ValueError(f"แต้ม ASI ไม่พอ (คุณมีเหลือ {new_asi} แต้ม)")
            old_val = int(stats.get(key, 10))
            if old_val + pts > 20:
                raise ValueError(f"ค่า {key} สูงสุดได้ไม่เกิน 20 (ปัจจุบัน {old_val})")
            new_val = old_val + pts
            stats[key] = new_val
            new_asi -= pts

            bonus_hp = 0
            if key == "CON":
                mod_diff = ability_modifier(new_val) - ability_modifier(old_val)
                if mod_diff > 0:
                    bonus_hp = mod_diff * char.level
                    new_max_hp += bonus_hp
                    eff_cap = max(1, new_max_hp - (char.level if char.ash_taint >= 2 else 0))
                    new_hp = min(eff_cap, new_hp + bonus_hp)

            # Barbarian Unarmored Defense AC updates when DEX or CON modifier rises
            ac_note = ""
            if char.char_class.lower() == "barbarian" and key in ("DEX", "CON"):
                unarmored_ac = 10 + ability_modifier(stats.get("DEX", 10)) + ability_modifier(stats.get("CON", 10))
                if unarmored_ac > new_ac:
                    new_ac = unarmored_ac
                    ac_note = f" (🛡️ Unarmored AC → {new_ac})"

            hp_note = f" (❤️ Max HP ย้อนหลัง +{bonus_hp}!)" if bonus_hp > 0 else ""
            logs.append(f"📈 อัป **{key}**: `{old_val}` → **`{new_val}`** (`{ability_modifier(new_val):+d}`){hp_note}{ac_note}")

        # Validate & compute skill change (no DB write yet)
        if skill_name:
            if new_skill_pts < 1:
                raise ValueError("คุณยังไม่มีแต้มฝึกทักษะ (จะได้รับที่เลเวล 3 และเลเวล 5)")
            allowed = valid_skills or {}
            target_lower = skill_name.strip().lower()
            canonical = next((s for s in allowed if s.lower() == target_lower), None)
            if not canonical:
                raise ValueError(f"ไม่พบทักษะ '{skill_name}' ในระบบ D&D 5e")
            if any(s.lower() == canonical.lower() for s in skills):
                raise ValueError(f"ตัวละครของคุณเชี่ยวชาญทักษะ **{canonical}** อยู่แล้วครับ")
            skills.append(canonical)
            new_skill_pts -= 1
            logs.append(f"📚 ฝึกทักษะใหม่สำเร็จ: **{canonical}**")

        # Commit atomically
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE characters
                SET stats_json = ?, skills_json = ?, max_hp = ?, hp = ?, ac = ?,
                    asi_points = ?, skill_points = ?
                WHERE id = ?
                """,
                (
                    json.dumps(stats, ensure_ascii=False),
                    json.dumps(skills, ensure_ascii=False),
                    new_max_hp,
                    new_hp,
                    new_ac,
                    new_asi,
                    new_skill_pts,
                    char.id,
                ),
            )
        updated = self.get_character_by_user(channel_id, user_id)
        assert updated is not None
        return updated, logs

    def spend_asi_points(
        self, channel_id: int, user_id: int, stat_name: str, amount: int = 1
    ) -> tuple[Character, int, int, int]:
        """Backwards-compatible helper delegating to atomic upgrade."""
        char_before = self.get_character_by_user(channel_id, user_id)
        if not char_before:
            raise KeyError("ยังไม่มีตัวละครของคุณในห้องนี้")
        key = stat_name.strip().upper()
        old_val = int(char_before.stats.get(key, 10))
        old_max_hp = char_before.max_hp
        updated, _ = self.upgrade_character_atomic(channel_id, user_id, stat_name=key, points=amount)
        return updated, old_val, int(updated.stats[key]), updated.max_hp - old_max_hp

    def learn_skill_proficiency(
        self, channel_id: int, user_id: int, skill_name: str, valid_skills: dict[str, str]
    ) -> tuple[Character, str]:
        """Backwards-compatible helper delegating to atomic upgrade."""
        updated, _ = self.upgrade_character_atomic(
            channel_id, user_id, skill_name=skill_name, valid_skills=valid_skills
        )
        return updated, updated.skills[-1]

    def update_character_condition(
        self, channel_id: int, char_name: str, condition: str, action: str = "add"
    ) -> tuple[Character, list[str]]:
        """Add or remove a D&D condition (Blinded, Frightened, Poisoned, Slowed, Exhaustion, etc.)."""
        char = self.find_character_by_name(channel_id, char_name)
        if not char:
            raise KeyError(f"ไม่พบตัวละครชื่อ '{char_name}' ในห้องนี้")
        clean = condition.strip()
        if not clean:
            raise ValueError("ชื่อสถานะผิดปกติต้องไม่ว่าง")
        conds = list(char.conditions)
        act = action.strip().lower()
        if act == "clear":
            conds = []
        elif act == "remove":
            conds = [c for c in conds if c.lower() != clean.lower()]
        else:
            if not any(c.lower() == clean.lower() for c in conds):
                conds.append(clean)
        with self._connect() as conn:
            conn.execute(
                "UPDATE characters SET conditions_json = ? WHERE id = ?",
                (json.dumps(conds, ensure_ascii=False), char.id),
            )
        char.conditions = conds
        return char, conds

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
        # Match existing inventory key case-insensitively / prefix if removing
        matched_key = next((k for k in inv if k.lower() == clean_item.lower()), None)
        if matched_key is None and delta < 0:
            matched_key = next((k for k in inv if clean_item.lower() in k.lower()), None)
        target_key = matched_key or clean_item

        current_qty = int(inv.get(target_key, 0))
        new_qty = max(0, current_qty + delta)
        if new_qty == 0:
            inv.pop(target_key, None)
        else:
            inv[target_key] = new_qty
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
            day=int(row["day"]),
            hour=int(row["hour"]),
            mist_long_rests=int(row["mist_long_rests"]),
            downtime_hours=int(row["downtime_hours"]),
            clues=json.loads(row["clues_json"] or "[]"),
            flags=json.loads(row["flags_json"] or "{}"),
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
            hit_dice_remaining=int(row["hit_dice_remaining"]),
            hp=int(row["hp"]),
            max_hp=int(row["max_hp"]),
            ac=int(row["ac"]),
            gold=int(row["gold"]),
            ash_taint=int(row["ash_taint"]),
            stats=json.loads(row["stats_json"] or "{}"),
            saving_throws=json.loads(row["saving_throws_json"] or "[]"),
            skills=json.loads(row["skills_json"] or "[]"),
            features=json.loads(row["features_json"] or "[]"),
            conditions=json.loads(row["conditions_json"] or "[]"),
            asi_points=int(row["asi_points"]),
            skill_points=int(row["skill_points"]),
            inventory=json.loads(row["inventory_json"] or "{}"),
            notes=str(row["notes"] or ""),
        )
