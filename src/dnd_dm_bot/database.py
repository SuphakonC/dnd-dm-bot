"""SQLite persistence layer for campaigns, characters, inventory, and turn history."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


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
                    location TEXT NOT NULL DEFAULT 'จุดเริ่มต้น',
                    mood TEXT NOT NULL DEFAULT 'ลึกลับและน่าตื่นเต้น',
                    active_quest TEXT NOT NULL DEFAULT 'ยังไม่มีเควสต์หลัก',
                    summary TEXT NOT NULL DEFAULT '',
                    auto_listen INTEGER NOT NULL DEFAULT 0,
                    turn_count INTEGER NOT NULL DEFAULT 0,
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
                    hp INTEGER NOT NULL DEFAULT 12,
                    max_hp INTEGER NOT NULL DEFAULT 12,
                    ac INTEGER NOT NULL DEFAULT 12,
                    gold INTEGER NOT NULL DEFAULT 15,
                    stats_json TEXT NOT NULL DEFAULT '{}',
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
    ) -> CampaignState:
        now = _utc_now()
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
                        summary = '', auto_listen = ?, turn_count = 0, updated_at = ?
                    WHERE channel_id = ?
                    """,
                    (title, location, mood, active_quest, int(auto_listen), now, channel_id),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO campaigns (
                        channel_id, title, location, mood, active_quest,
                        summary, auto_listen, turn_count, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, '', ?, 0, ?)
                    """,
                    (channel_id, title, location, mood, active_quest, int(auto_listen), now),
                )
        campaign = self.get_campaign(channel_id)
        assert campaign is not None
        return campaign

    def ensure_campaign(
        self,
        channel_id: int,
        title: str = "การผจญภัยครั้งใหม่",
        location: str = "โรงเตี๊ยมชายแดน",
        mood: str = "อบอุ่นแต่แฝงความลึกลับ",
        active_quest: str = "สำรวจข่าวลือในหมู่บ้าน",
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
        stats: dict[str, int] | None = None,
        inventory: dict[str, int] | None = None,
        notes: str = "",
    ) -> Character:
        self.ensure_campaign(channel_id)
        default_stats = stats or {"STR": 10, "DEX": 10, "CON": 10, "INT": 10, "WIS": 10, "CHA": 10}
        default_inv = inventory if inventory is not None else {"เสบียงเดินทาง": 3, "คบเพลิง": 2}
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO characters (
                    channel_id, user_id, name, race, char_class, level,
                    hp, max_hp, ac, gold, stats_json, inventory_json, notes
                )
                VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(channel_id, user_id) DO UPDATE SET
                    name = excluded.name,
                    race = excluded.race,
                    char_class = excluded.char_class,
                    hp = excluded.hp,
                    max_hp = excluded.max_hp,
                    ac = excluded.ac,
                    gold = excluded.gold,
                    stats_json = excluded.stats_json,
                    inventory_json = excluded.inventory_json,
                    notes = excluded.notes
                """,
                (
                    channel_id,
                    user_id,
                    name.strip(),
                    race.strip(),
                    char_class.strip(),
                    max_hp,
                    max_hp,
                    ac,
                    gold,
                    json.dumps(default_stats, ensure_ascii=False),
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
        # Exact match first
        for char in chars:
            if char.name.lower() == target:
                return char
        # Partial match fallback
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
        new_hp = max(0, min(char.max_hp, old_hp + delta))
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
        return CampaignState(
            channel_id=int(row["channel_id"]),
            title=str(row["title"]),
            location=str(row["location"]),
            mood=str(row["mood"]),
            active_quest=str(row["active_quest"]),
            summary=str(row["summary"]),
            auto_listen=bool(row["auto_listen"]),
            turn_count=int(row["turn_count"]),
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
            hp=int(row["hp"]),
            max_hp=int(row["max_hp"]),
            ac=int(row["ac"]),
            gold=int(row["gold"]),
            stats=json.loads(row["stats_json"] or "{}"),
            inventory=json.loads(row["inventory_json"] or "{}"),
            notes=str(row["notes"] or ""),
        )
