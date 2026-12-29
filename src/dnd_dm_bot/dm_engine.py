"""Gemini-powered AI Dungeon Master engine with deterministic D&D tools."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from google import genai
from google.genai import types

from .content_loader import GameContent
from .database import CampaignState, Character, GameDatabase
from .dice import roll_dice

logger = logging.getLogger(__name__)


@dataclass
class DMTurnResult:
    narrative: str
    tool_events: list[str] = field(default_factory=list)
    summarized: bool = False


class GeminiDMEngine:
    """Orchestrates Gemini responses, D&D tool execution, and campaign memory."""

    def __init__(
        self,
        api_key: str,
        model: str,
        db: GameDatabase,
        content: GameContent,
        max_recent_messages: int = 24,
        client: Any | None = None,
    ) -> None:
        self.model = model
        self.db = db
        self.content = content
        self.max_recent_messages = max_recent_messages
        self.client = client if client is not None else genai.Client(api_key=api_key)

    def reload_content(self, new_content: GameContent) -> None:
        self.content = new_content

    # ---------- Public Turn API ----------

    def start_campaign(self, channel_id: int, keep_characters: bool = True) -> DMTurnResult:
        """Initialize/reset a campaign in a channel and narrate the opening scene."""
        campaign = self.db.create_or_reset_campaign(
            channel_id=channel_id,
            title=self.content.campaign_title,
            location=self.content.starting_location,
            mood=self.content.starting_mood,
            active_quest=self.content.starting_quest,
            keep_characters=keep_characters,
        )
        opening_prompt = (
            f"เริ่มแคมเปญ '{campaign.title}' ณ สถานที่ '{campaign.location}'\n"
            f"จุดเริ่มต้นเนื้อเรื่อง (Opening Hook): {self.content.opening_hook}\n"
            "ช่วยบรรยายฉากเปิดอย่างมีชีวิตชีวา แนะนำบรรยากาศรอบตัว และถามปาร์ตี้ว่าแต่ละคนกำลังทำอะไรอยู่หรืออยากเริ่มจากตรงไหน"
        )
        return self._run_dm_turn(
            channel_id=channel_id,
            speaker="ระบบเริ่มแคมเปญ",
            user_message=opening_prompt,
            record_user_message=False,
        )

    def handle_player_action(
        self, channel_id: int, player_display_name: str, action_text: str
    ) -> DMTurnResult:
        """Process a player's action and return the AI DM's response + tool logs."""
        self.db.ensure_campaign(
            channel_id=channel_id,
            title=self.content.campaign_title,
            location=self.content.starting_location,
            mood=self.content.starting_mood,
            active_quest=self.content.starting_quest,
        )
        return self._run_dm_turn(
            channel_id=channel_id,
            speaker=player_display_name,
            user_message=action_text,
            record_user_message=True,
        )

    def summarize_campaign(self, channel_id: int, prune_history: bool = False) -> str:
        """Generate and store a concise Thai campaign memory summary."""
        campaign = self.db.get_campaign(channel_id)
        if not campaign:
            return "ยังไม่มีแคมเปญในห้องนี้"

        recent = self.db.get_recent_messages(channel_id, limit=max(self.max_recent_messages, 30))
        if not recent:
            return campaign.summary or "ยังไม่มีเหตุการณ์ที่เกิดขึ้นในแคมเปญนี้"

        transcript = "\n".join(f"[{m['speaker']}]: {m['content']}" for m in recent)
        prompt = (
            "ช่วยสรุปความคืบหน้าของแคมเปญ D&D นี้เป็นภาษาไทยแบบกระชับเป็นข้อๆ (ไม่เกิน 8 บรรทัด) "
            "โดยเน้น: สถานที่ปัจจุบัน, เหตุการณ์สำคัญที่เพิ่งเกิด, NPC ที่เจอ, เควสต์ที่กำลังทำ, และปมที่ค้างอยู่\n\n"
            f"ความจำเดิมก่อนหน้า:\n{campaign.summary or '(ยังไม่มี)'}\n\n"
            f"บทสนทนาล่าสุด:\n{transcript}"
        )

        response = self.client.models.generate_content(
            model=self.model,
            contents=prompt,
            config=types.GenerateContentConfig(temperature=0.2),
        )
        summary_text = (response.text or "").strip()
        if summary_text:
            self.db.update_summary(channel_id, summary_text)
            if prune_history:
                self.db.prune_old_messages(channel_id, keep_last=max(8, self.max_recent_messages // 2))
        return summary_text or campaign.summary

    # ---------- Internal Execution ----------

    def _run_dm_turn(
        self,
        channel_id: int,
        speaker: str,
        user_message: str,
        record_user_message: bool,
    ) -> DMTurnResult:
        if record_user_message:
            self.db.append_message(channel_id, role="user", speaker=speaker, content=user_message)

        campaign = self.db.get_campaign(channel_id)
        assert campaign is not None
        characters = self.db.list_characters(channel_id)
        recent_messages = self.db.get_recent_messages(channel_id, limit=self.max_recent_messages)

        tool_events: list[str] = []
        tools = self._build_channel_tools(channel_id, tool_events)

        system_instruction = self._compose_turn_system_prompt(campaign, characters)
        contents = self._build_contents(recent_messages, fallback_prompt=None if record_user_message else user_message)

        config = types.GenerateContentConfig(
            system_instruction=system_instruction,
            tools=tools,
            temperature=0.85,
        )

        response = self.client.models.generate_content(
            model=self.model,
            contents=contents,
            config=config,
        )

        narrative = (response.text or "").strip()
        if not narrative:
            narrative = "*(DM นิ่งคิดอยู่ครู่หนึ่ง... ลองพิมพ์การกระทำอีกครั้งได้เลยครับ)*"

        self.db.append_message(channel_id, role="model", speaker="DM", content=narrative)
        self.db.increment_turn(channel_id)

        summarized = False
        if self.db.count_messages(channel_id) > self.max_recent_messages + 12:
            try:
                self.summarize_campaign(channel_id, prune_history=True)
                summarized = True
            except Exception:
                logger.exception("Auto-summary failed for channel %s", channel_id)

        return DMTurnResult(narrative=narrative, tool_events=tool_events, summarized=summarized)

    def _compose_turn_system_prompt(
        self, campaign: CampaignState, characters: list[Character]
    ) -> str:
        base = self.content.build_system_instruction()

        party_lines: list[str] = []
        if characters:
            for c in characters:
                inv_text = ", ".join(f"{k} x{v}" for k, v in c.inventory.items()) or "ไม่มีไอเทม"
                stats_text = " ".join(f"{k}:{v}" for k, v in c.stats.items())
                party_lines.append(
                    f"- **{c.name}** ({c.race} {c.char_class} Lv.{c.level}) | "
                    f"HP: {c.hp}/{c.max_hp} | AC: {c.ac} | Gold: {c.gold} GP | "
                    f"Stats: [{stats_text}] | กระเป๋า: {inv_text}"
                )
        else:
            party_lines.append("- (ยังไม่มีใครสร้างตัวละครด้วย /char_create สามารถเล่นแบบฟรีสไตล์หรือชวนผู้เล่นสร้างตัวละครได้)")

        state_block = (
            "# สถานะปัจจุบันของแคมเปญ (ห้ามแต่งตัวเลขขัดจากนี้)\n"
            f"- ชื่อแคมเปญ: {campaign.title}\n"
            f"- สถานที่ปัจจุบัน: {campaign.location}\n"
            f"- บรรยากาศ: {campaign.mood}\n"
            f"- เควสต์หลักที่ทำอยู่: {campaign.active_quest}\n"
            f"- เทิร์นที่: {campaign.turn_count}\n"
            f"- สรุปความจำก่อนหน้า:\n{campaign.summary or '(เพิ่งเริ่มต้นแคมเปญ)'}\n\n"
            "## สมาชิกปาร์ตี้\n" + "\n".join(party_lines)
        )
        return f"{base}\n\n{state_block}"

    @staticmethod
    def _build_contents(
        recent_messages: list[dict[str, Any]], fallback_prompt: str | None = None
    ) -> list[types.Content]:
        contents: list[types.Content] = []
        for msg in recent_messages:
            role = "model" if msg["role"] == "model" else "user"
            text = msg["content"] if role == "model" else f"[{msg['speaker']}]: {msg['content']}"
            contents.append(types.Content(role=role, parts=[types.Part.from_text(text=text)]))
        if fallback_prompt:
            contents.append(
                types.Content(role="user", parts=[types.Part.from_text(text=fallback_prompt)])
            )
        return contents

    def _build_channel_tools(self, channel_id: int, tool_events: list[str]) -> list[Any]:
        """Create bound Python tool functions for Gemini Automatic Function Calling."""

        def tool_roll_dice(expression: str, reason: str = "") -> dict[str, Any]:
            """ทอยลูกเต๋า D&D จริงด้วยโค้ด ใช้ทุกครั้งที่มี Skill Check, Attack, Saving Throw หรือ Damage

            Args:
                expression: สูตรลูกเต๋า เช่น '1d20+3', '2d20kh1', '2d6+2', '1d8'
                reason: เหตุผลการทอย เช่น 'Perception Check ของกาย' หรือ 'ดาเมจดาบสั้น'
            """
            result = roll_dice(expression)
            label = f" ({reason})" if reason else ""
            tool_events.append(f"🎲 ทอยเต๋า{label}: {result.format_short()}")
            return result.to_dict()

        def tool_update_character_hp(player_name: str, delta: int, reason: str = "") -> dict[str, Any]:
            """เพิ่มหรือลด HP ของตัวละครในปาร์ตี้ (ใส่ค่าติดลบเมื่อโดนดาเมจ ค่าบวกเมื่อฮีล)

            Args:
                player_name: ชื่อตัวละครในปาร์ตี้
                delta: ค่า HP ที่เปลี่ยนแปลง เช่น -5 หรือ +4
                reason: เหตุผล เช่น 'โดนก็อบลินฟัน' หรือ 'ดื่มโพชั่น'
            """
            try:
                char, old_hp, new_hp = self.db.update_character_hp(channel_id, player_name, int(delta))
            except KeyError as exc:
                return {"ok": False, "error": str(exc)}
            sign_str = f"+{delta}" if delta > 0 else str(delta)
            note = f" ({reason})" if reason else ""
            tool_events.append(f"❤️ **{char.name}** HP {old_hp} → **{new_hp}/{char.max_hp}** ({sign_str}){note}")
            return {"ok": True, "name": char.name, "old_hp": old_hp, "hp": new_hp, "max_hp": char.max_hp}

        def tool_add_item(player_name: str, item_name: str, quantity: int = 1) -> dict[str, Any]:
            """เพิ่มไอเทมเข้ากระเป๋าของตัวละคร

            Args:
                player_name: ชื่อตัวละคร
                item_name: ชื่อไอเทม
                quantity: จำนวนที่เพิ่ม (ค่าบวก)
            """
            qty = max(1, int(quantity))
            try:
                char, new_qty = self.db.modify_inventory(channel_id, player_name, item_name, qty)
            except (KeyError, ValueError) as exc:
                return {"ok": False, "error": str(exc)}
            tool_events.append(f"🎒 **{char.name}** ได้รับ `{item_name}` x{qty} (รวม {new_qty})")
            return {"ok": True, "name": char.name, "item": item_name, "new_quantity": new_qty}

        def tool_remove_item(player_name: str, item_name: str, quantity: int = 1) -> dict[str, Any]:
            """ลบหรือใช้ไอเทมออกจากกระเป๋าของตัวละคร

            Args:
                player_name: ชื่อตัวละคร
                item_name: ชื่อไอเทม
                quantity: จำนวนที่ใช้ไป (ค่าบวก)
            """
            qty = max(1, int(quantity))
            try:
                char, new_qty = self.db.modify_inventory(channel_id, player_name, item_name, -qty)
            except (KeyError, ValueError) as exc:
                return {"ok": False, "error": str(exc)}
            tool_events.append(f"🎒 **{char.name}** ใช้/เสีย `{item_name}` x{qty} (เหลือ {new_qty})")
            return {"ok": True, "name": char.name, "item": item_name, "new_quantity": new_qty}

        def tool_update_gold(player_name: str, delta: int, reason: str = "") -> dict[str, Any]:
            """เพิ่มหรือลดเงิน (Gold / GP) ของตัวละคร

            Args:
                player_name: ชื่อตัวละคร
                delta: จำนวนทองที่เปลี่ยน (เช่น +25 หรือ -10)
                reason: เหตุผล เช่น 'ซื้อโพชั่น' หรือ 'รางวัลเควสต์'
            """
            try:
                char, old_gold, new_gold = self.db.update_character_gold(channel_id, player_name, int(delta))
            except KeyError as exc:
                return {"ok": False, "error": str(exc)}
            sign_str = f"+{delta}" if delta > 0 else str(delta)
            note = f" ({reason})" if reason else ""
            tool_events.append(f"🪙 **{char.name}** ทอง {old_gold} → **{new_gold} GP** ({sign_str}){note}")
            return {"ok": True, "name": char.name, "old_gold": old_gold, "gold": new_gold}

        def tool_set_scene(
            location: str = "", mood: str = "", active_quest: str = ""
        ) -> dict[str, Any]:
            """อัปเดตสถานที่ บรรยากาศ หรือเควสต์หลักปัจจุบันเมื่อปาร์ตี้ย้ายฉากหรือได้เควสต์ใหม่

            Args:
                location: ชื่อสถานที่ใหม่ (เว้นว่างถ้าไม่เปลี่ยน)
                mood: บรรยากาศฉากใหม่ (เว้นว่างถ้าไม่เปลี่ยน)
                active_quest: เควสต์หลักปัจจุบัน (เว้นว่างถ้าไม่เปลี่ยน)
            """
            updated = self.db.update_scene(
                channel_id,
                location=location.strip() or None,
                mood=mood.strip() or None,
                active_quest=active_quest.strip() or None,
            )
            tool_events.append(f"🗺️ อัปเดตฉาก: **{updated.location}** | เควสต์: {updated.active_quest}")
            return {
                "ok": True,
                "location": updated.location,
                "mood": updated.mood,
                "active_quest": updated.active_quest,
            }

        def tool_get_party_status() -> dict[str, Any]:
            """ดึงสถานะล่าสุดของปาร์ตี้และฉากปัจจุบันทั้งหมด"""
            camp = self.db.get_campaign(channel_id)
            chars = self.db.list_characters(channel_id)
            return {
                "campaign": {
                    "title": camp.title if camp else "",
                    "location": camp.location if camp else "",
                    "mood": camp.mood if camp else "",
                    "active_quest": camp.active_quest if camp else "",
                },
                "characters": [
                    {
                        "name": c.name,
                        "race": c.race,
                        "class": c.char_class,
                        "level": c.level,
                        "hp": c.hp,
                        "max_hp": c.max_hp,
                        "ac": c.ac,
                        "gold": c.gold,
                        "inventory": c.inventory,
                    }
                    for c in chars
                ],
            }

        # Give clean tool names expected by the prompt
        tool_roll_dice.__name__ = "roll_dice"
        tool_update_character_hp.__name__ = "update_character_hp"
        tool_add_item.__name__ = "add_item"
        tool_remove_item.__name__ = "remove_item"
        tool_update_gold.__name__ = "update_gold"
        tool_set_scene.__name__ = "set_scene"
        tool_get_party_status.__name__ = "get_party_status"

        return [
            tool_roll_dice,
            tool_update_character_hp,
            tool_add_item,
            tool_remove_item,
            tool_update_gold,
            tool_set_scene,
            tool_get_party_status,
        ]
