"""Gemini-powered AI Dungeon Master engine with deterministic D&D & Aethel-Varn tools."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any

from google import genai
from google.genai import types

from .content_loader import GameContent
from .database import (
    CampaignState,
    Character,
    GameDatabase,
    ability_modifier,
    ash_taint_info,
    eclipse_clock_info,
    race_base_speed,
    time_of_day_phase,
)
from .dice import roll_dice

logger = logging.getLogger(__name__)

_TRANSIENT_MARKERS = ("429", "503", "RESOURCE_EXHAUSTED", "UNAVAILABLE", "overloaded", "temporarily")


@dataclass
class DMTurnResult:
    narrative: str
    tool_events: list[str] = field(default_factory=list)
    summarized: bool = False


class GeminiDMEngine:
    """Orchestrates Gemini responses, D&D tool execution, retry logic, and campaign memory."""

    def __init__(
        self,
        api_key: str,
        model: str,
        db: GameDatabase,
        content: GameContent,
        max_recent_messages: int = 24,
        client: Any | None = None,
        retry_delays: tuple[float, ...] = (1.5, 3.0),
    ) -> None:
        self.model = model
        self.db = db
        self.content = content
        self.max_recent_messages = max_recent_messages
        self.api_key = api_key.strip()
        if client is not None:
            self.client = client
        elif self.api_key and self.api_key != "your_gemini_api_key_here":
            self.client = genai.Client(api_key=self.api_key)
        else:
            self.client = None
        self.retry_delays = retry_delays

    @property
    def ai_enabled(self) -> bool:
        return self.client is not None

    def reload_content(self, new_content: GameContent) -> None:
        self.content = new_content

    # ---------- Public Turn API ----------

    def start_campaign_human_dm(self, channel_id: int, keep_characters: bool = True) -> CampaignState:
        """Initialize/reset a campaign for Human DM mode without calling Gemini API."""
        return self.db.create_or_reset_campaign(
            channel_id=channel_id,
            title=self.content.campaign_title,
            location=self.content.starting_location,
            mood=self.content.starting_mood,
            active_quest=self.content.starting_quest,
            auto_listen=False,
            keep_characters=keep_characters,
            faction_names=self.content.faction_names,
        )

    def assist_dm(self, channel_id: int, question: str) -> str:
        """Private behind-the-screen Co-DM brainstorm for a Human DM (does not mutate DB or chat history)."""
        campaign = self.db.ensure_campaign(
            channel_id=channel_id,
            title=self.content.campaign_title,
            location=self.content.starting_location,
            mood=self.content.starting_mood,
            active_quest=self.content.starting_quest,
            faction_names=self.content.faction_names,
        )
        characters = self.db.list_characters(channel_id)
        system_instruction = self._compose_turn_system_prompt(campaign, characters)
        prompt = (
            "[คำถามส่วนตัวหลังฉากบัง DM จาก Human DM — ห้ามพูดกับผู้เล่นโดยตรง]\n"
            "ช่วยตอบในฐานะผู้ช่วย DM (Co-DM) เป็นภาษาไทยแบบกระชับ ใช้งานได้ทันที "
            "โดยอ้างอิงความลับ DM-only, กฎ Fail-Forward และสถานะปาร์ตี้ปัจจุบัน:\n\n"
            f"{question.strip()}"
        )
        response = self._generate_with_retry(
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=system_instruction,
                temperature=0.7,
            ),
        )
        return (response.text or "").strip() or "*(ผู้ช่วย DM ยังไม่มีข้อเสนอแนะ ลองถามใหม่อีกครั้งครับ)*"

    def handle_whisper_action(
        self, channel_id: int, player_display_name: str, secret_action: str
    ) -> DMTurnResult:
        """Process a private player whisper action with AI DM (marked as secret in prompt)."""
        self.db.ensure_campaign(
            channel_id=channel_id,
            title=self.content.campaign_title,
            location=self.content.starting_location,
            mood=self.content.starting_mood,
            active_quest=self.content.starting_quest,
            faction_names=self.content.faction_names,
        )
        return self._run_dm_turn(
            channel_id=channel_id,
            speaker=f"[กระซิบลับ] {player_display_name}",
            user_message=f"(การกระทำลับที่เพื่อนในปาร์ตี้ไม่เห็น) {secret_action}",
            record_user_message=True,
        )

    def start_campaign(self, channel_id: int, keep_characters: bool = True) -> DMTurnResult:
        """Initialize/reset a campaign in a channel and narrate the opening scene."""
        campaign = self.db.create_or_reset_campaign(
            channel_id=channel_id,
            title=self.content.campaign_title,
            location=self.content.starting_location,
            mood=self.content.starting_mood,
            active_quest=self.content.starting_quest,
            keep_characters=keep_characters,
            faction_names=self.content.faction_names,
        )
        opening_prompt = (
            f"เริ่มแคมเปญ '{campaign.title}' ณ สถานที่ '{campaign.location}'\n"
            f"จุดเริ่มต้นเนื้อเรื่อง (Opening Hook): {self.content.opening_hook}\n"
            "ช่วยบรรยายฉากเปิดอย่างมีชีวิตชีวา (ใช้คำโปรยเปิดฉากจากสไตล์ DM ด้วย) แนะนำบรรยากาศรอบตัว "
            "และถามปาร์ตี้ว่าแต่ละคนกำลังทำอะไรอยู่หรืออยากเริ่มจากตรงไหน"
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
            faction_names=self.content.faction_names,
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
            "โดยเน้น: สถานที่ปัจจุบัน, เหตุการณ์สำคัญที่เพิ่งเกิด, NPC ที่เจอ, เควสต์ที่กำลังทำ, "
            "ความลับที่ผู้เล่นค้นพบแล้ว, และปมที่ค้างอยู่\n\n"
            f"ความจำเดิมก่อนหน้า:\n{campaign.summary or '(ยังไม่มี)'}\n\n"
            f"บทสนทนาล่าสุด:\n{transcript}"
        )

        response = self._generate_with_retry(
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

    def _generate_with_retry(self, contents: Any, config: types.GenerateContentConfig) -> Any:
        if self.client is None:
            raise RuntimeError(
                "ยังไม่ได้ตั้งค่า GEMINI_API_KEY ในไฟล์ .env (หากต้องการเล่นแบบ Human DM เองโดยไม่ใช้ AI ให้ใช้ /dm_start human_dm:True ได้เลยครับ)"
            )
        attempts = len(self.retry_delays) + 1
        for attempt in range(attempts):
            try:
                return self.client.models.generate_content(
                    model=self.model,
                    contents=contents,
                    config=config,
                )
            except Exception as exc:
                msg = str(exc)
                is_transient = any(marker in msg for marker in _TRANSIENT_MARKERS)
                if not is_transient or attempt >= len(self.retry_delays):
                    raise
                delay = self.retry_delays[attempt]
                logger.warning("Transient Gemini error (%s); retrying in %.1fs...", msg, delay)
                time.sleep(delay)

    def _run_dm_turn(
        self,
        channel_id: int,
        speaker: str,
        user_message: str,
        record_user_message: bool,
    ) -> DMTurnResult:
        campaign = self.db.get_campaign(channel_id)
        assert campaign is not None
        characters = self.db.list_characters(channel_id)
        recent_messages = self.db.get_recent_messages(channel_id, limit=self.max_recent_messages)

        tool_events: list[str] = []
        tools = self._build_channel_tools(channel_id, tool_events)

        system_instruction = self._compose_turn_system_prompt(campaign, characters)
        # Keep the pending user turn in memory until Gemini succeeds (prevents duplicate DB messages on API error)
        pending_text = f"[{speaker}]: {user_message}" if record_user_message else user_message
        contents = self._build_contents(recent_messages, current_turn_text=pending_text)

        config = types.GenerateContentConfig(
            system_instruction=system_instruction,
            tools=tools,
            temperature=0.85,
        )

        response = self._generate_with_retry(contents=contents, config=config)

        narrative = (response.text or "").strip()
        if not narrative:
            narrative = "*(DM นิ่งคิดอยู่ครู่หนึ่ง... ลองพิมพ์การกระทำอีกครั้งได้เลยครับ)*"

        if record_user_message:
            self.db.append_message(channel_id, role="user", speaker=speaker, content=user_message)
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
        clock_label, clock_effect = eclipse_clock_info(campaign.eclipse_clock)
        phase_label, phase_flavor = time_of_day_phase(campaign.hour)
        factions_str = " | ".join(
            f"{name}: {score:+d}" for name, score in campaign.factions.items()
        )
        clues_str = "\n".join(f"  - {c}" for c in campaign.clues) if campaign.clues else "  - (ยังไม่มีเบาะแสสำคัญ)"
        flags_str = (
            ", ".join(f"{k}={v}" for k, v in campaign.flags.items())
            if campaign.flags
            else "(ปกติ ยังไม่มีธงเหตุการณ์พิเศษ)"
        )

        party_lines: list[str] = []
        if characters:
            skill_map = self.content.skill_abilities
            for c in characters:
                inv_text = ", ".join(f"{k} x{v}" for k, v in c.inventory.items()) or "ไม่มีไอเทม"
                pb = self.content.proficiency_bonus(c.level)
                stats_text = " ".join(f"{k}:{v}({ability_modifier(v):+d})" for k, v in c.stats.items())
                saves_text = ", ".join(
                    f"{st}({ability_modifier(c.stats.get(st, 10)) + pb:+d})" for st in c.saving_throws
                ) or "ไม่มี"
                skills_text = ", ".join(
                    f"{sk}({ability_modifier(c.stats.get(skill_map.get(sk, 'WIS'), 10)) + pb:+d})"
                    for sk in c.skills
                ) or "ไม่มี"
                feats_text = "; ".join(c.features) or "ไม่มี"
                passive_perc = 10 + ability_modifier(c.stats.get("WIS", 10)) + (pb if "Perception" in c.skills else 0)
                init_bonus = ability_modifier(c.stats.get("DEX", 10)) + (
                    ability_modifier(c.stats.get("WIS", 10))
                    if c.char_class.lower() == "ranger" and c.level >= 3
                    else 0
                )
                speed = race_base_speed(c.race, c.char_class, c.level)
                spell_part = ""
                spell_info = self.content.spellcasting_info(c.char_class, c.level)
                if spell_info:
                    sp_ab, _ = spell_info
                    sp_mod = ability_modifier(c.stats.get(sp_ab, 10))
                    spell_part = f" | Spell({sp_ab}): DC {8 + pb + sp_mod}, Atk {pb + sp_mod:+d}"
                cond_part = f" | Conditions: [{', '.join(c.conditions)}]" if c.conditions else ""
                taint_name, taint_gift, taint_curse = ash_taint_info(c.ash_taint)
                taint_desc = (
                    f"Ash-Taint: {c.ash_taint}/5 ({taint_name}, CON Save DC {10 + c.ash_taint})"
                    + (f" [Gift: {taint_gift} | Curse: {taint_curse}]" if c.ash_taint > 0 else "")
                )
                notes_part = f" | ปม/ประวัติ: {c.notes}" if c.notes else ""
                party_lines.append(
                    f"- **{c.name}** ({c.race} {c.char_class} Lv.{c.level}, XP:{c.xp}, PB:+{pb}, Init:{init_bonus:+d}, Speed:{speed}ft, PassivePerc:{passive_perc}, HitDice:{c.hit_dice_remaining}/{c.level}d{c.hit_die}) | "
                    f"HP: {c.hp}/{c.effective_max_hp} (BaseMax:{c.max_hp}) | AC: {c.ac} | Gold: {c.gold} GP{spell_part}{cond_part} | {taint_desc} | "
                    f"Stats: [{stats_text}] | Saves: [{saves_text}] | Skills: [{skills_text}] | Features: [{feats_text}] | "
                    f"กระเป๋า: {inv_text}{notes_part}"
                )
        else:
            party_lines.append(
                "- (ยังไม่มีใครสร้างตัวละครด้วย /char_roster, /char_preset หรือ /char_create สามารถเล่นแบบฟรีสไตล์หรือชวนผู้เล่นเลือกตัวละครได้)"
            )

        deadline_note = ""
        if "act i" in campaign.active_quest.lower() and campaign.day >= 3:
            deadline_note = " ⚠️ (ผ่านเส้นตาย 2 คืนของด่านโคมดับแล้ว! พิจารณาผลลัพธ์จาก dm_contingencies.yaml)"

        state_block = (
            "# สถานะปัจจุบันของแคมเปญ (ห้ามแต่งตัวเลขขัดจากนี้)\n"
            f"- ชื่อแคมเปญ: {campaign.title}\n"
            f"- วัน/เวลาในเกม: **วันที่ {campaign.day} เวลา {campaign.hour:02d}:00 น.** ({phase_label} — {phase_flavor}){deadline_note}\n"
            f"- สถานที่ปัจจุบัน: {campaign.location}\n"
            f"- บรรยากาศ: {campaign.mood}\n"
            f"- เควสต์หลักที่ทำอยู่: {campaign.active_quest}\n"
            f"- นาฬิกาจันทรคราส (Eclipse Clock): **{campaign.eclipse_clock}/10** — {clock_label} ({clock_effect})\n"
            f"- แสงตะเกียงอำพันคงเหลือ: **{campaign.lantern_hours} ชั่วโมง** (Long Rest ในหมอก: {campaign.mist_long_rests} ครั้ง | Downtime สะสม: {campaign.downtime_hours}/168 ชม.)\n"
            f"- ความสัมพันธ์ 3 ขั้วอำนาจ (-3 ถึง +3): {factions_str}\n"
            f"- สถานะโลก (World Flags): {flags_str}\n"
            f"- เบาะแสที่ค้นพบแล้ว (Clues):\n{clues_str}\n"
            f"- เทิร์นที่: {campaign.turn_count}\n"
            f"- สรุปความจำก่อนหน้า:\n{campaign.summary or '(เพิ่งเริ่มต้นแคมเปญ)'}\n\n"
            "## สมาชิกปาร์ตี้\n" + "\n".join(party_lines)
        )
        return f"{base}\n\n{state_block}"

    @staticmethod
    def _build_contents(
        recent_messages: list[dict[str, Any]], current_turn_text: str | None = None
    ) -> list[types.Content]:
        contents: list[types.Content] = []
        for msg in recent_messages:
            role = "model" if msg["role"] == "model" else "user"
            text = msg["content"] if role == "model" else f"[{msg['speaker']}]: {msg['content']}"
            contents.append(types.Content(role=role, parts=[types.Part.from_text(text=text)]))
        if current_turn_text:
            contents.append(
                types.Content(role="user", parts=[types.Part.from_text(text=current_turn_text)])
            )
        return contents

    def _build_channel_tools(self, channel_id: int, tool_events: list[str]) -> list[Any]:
        """Create bound Python tool functions for Gemini Automatic Function Calling."""

        def tool_roll_dice(expression: str, reason: str = "") -> dict[str, Any]:
            """ทอยลูกเต๋า D&D จริงด้วยโค้ด ใช้ทุกครั้งที่มี Skill Check, Attack, Saving Throw, Damage หรือสุ่มตาราง 1d8

            Args:
                expression: สูตรลูกเต๋า เช่น '1d20+3', '2d20kh1', '2d6+2', '1d8' (ห้ามใส่คำอธิบายปนในสูตร)
                reason: เหตุผลการทอย เช่น 'CON Save ต้าน Ash-Taint' หรือ 'ดาเมจหอกทองเหลือง'
            """
            try:
                result = roll_dice(expression)
            except ValueError as exc:
                return {
                    "ok": False,
                    "error": str(exc),
                    "hint": "ใช้เฉพาะสูตรลูกเต๋ามาตรฐาน เช่น '1d20+3', '2d20kh1', '2d6+2', '1d8'",
                }
            label = f" ({reason})" if reason else ""
            tool_events.append(f"🎲 ทอยเต๋า{label}: {result.format_short()}")
            return {"ok": True, **result.to_dict()}

        def tool_update_character_hp(player_name: str, delta: int, reason: str = "") -> dict[str, Any]:
            """เพิ่มหรือลด HP ของตัวละครในปาร์ตี้ (ใส่ค่าติดลบเมื่อโดนดาเมจ ค่าบวกเมื่อฮีล)

            Args:
                player_name: ชื่อตัวละครในปาร์ตี้
                delta: ค่า HP ที่เปลี่ยนแปลง เช่น -5 หรือ +4
                reason: เหตุผล เช่น 'โดน Shadow โจมตี' หรือ 'ดื่มโพชั่น'
            """
            try:
                char, old_hp, new_hp = self.db.update_character_hp(channel_id, player_name, int(delta))
            except KeyError as exc:
                return {"ok": False, "error": str(exc)}
            sign_str = f"+{delta}" if delta > 0 else str(delta)
            note = f" ({reason})" if reason else ""
            eff_max = char.effective_max_hp
            taint_tag = f" [ลดจาก {char.max_hp} เพราะ Ash-Taint]" if eff_max < char.max_hp else ""
            tool_events.append(
                f"❤️ **{char.name}** HP {old_hp} → **{new_hp}/{eff_max}**{taint_tag} ({sign_str}){note}"
            )
            return {
                "ok": True,
                "name": char.name,
                "old_hp": old_hp,
                "hp": new_hp,
                "effective_max_hp": eff_max,
                "base_max_hp": char.max_hp,
            }

        def tool_update_ash_taint(player_name: str, delta: int, reason: str = "") -> dict[str, Any]:
            """เพิ่มหรือลดค่ามลทินเถ้าถ่าน (Ash-Taint: 0-5) ของตัวละคร

            Args:
                player_name: ชื่อตัวละคร
                delta: ค่าที่เปลี่ยน เช่น +1 (ติดมลทิน) หรือ -1 (ชำระล้าง/ดื่มยาหยาดสุริยัน)
                reason: เหตุผล เช่น 'ทอย CON Save ในหมอกพลาด' หรือ 'ดื่มยาหยาดสุริยัน'
            """
            try:
                char, old_t, new_t = self.db.update_character_ash_taint(channel_id, player_name, int(delta))
            except KeyError as exc:
                return {"ok": False, "error": str(exc)}
            taint_name, gift, curse = ash_taint_info(new_t)
            sign_str = f"+{delta}" if delta > 0 else str(delta)
            note = f" ({reason})" if reason else ""
            tool_events.append(
                f"🌫️ **{char.name}** Ash-Taint {old_t} → **{new_t}/5** [{taint_name}] ({sign_str}){note}"
            )
            return {
                "ok": True,
                "name": char.name,
                "old_taint": old_t,
                "ash_taint": new_t,
                "tier_name": taint_name,
                "gift": gift,
                "curse": curse,
                "effective_max_hp": char.effective_max_hp,
                "next_con_save_dc": 10 + new_t,
            }

        def tool_update_eclipse_clock(delta: int, reason: str = "") -> dict[str, Any]:
            """เดินหน้า (+1) หรือถอยหลัง (-1) นาฬิกาจันทรคราส (Eclipse Clock: 0-10)

            Args:
                delta: ค่าที่เปลี่ยนแปลง เช่น +1 หรือ -1
                reason: เหตุผล เช่น 'พัก Long Rest ในหมอกเถ้า' หรือ 'จุดไฟเสาสุริยันโบราณสำเร็จ'
            """
            old_val, new_val = self.db.update_eclipse_clock(channel_id, int(delta))
            label, effect = eclipse_clock_info(new_val)
            sign_str = f"+{delta}" if delta > 0 else str(delta)
            note = f" ({reason})" if reason else ""
            tool_events.append(
                f"🌑 Eclipse Clock: {old_val} → **{new_val}/10** [{label}] ({sign_str}){note}"
            )
            return {
                "ok": True,
                "old_value": old_val,
                "eclipse_clock": new_val,
                "stage": label,
                "effect": effect,
            }

        def tool_update_lantern_hours(delta: int, reason: str = "") -> dict[str, Any]:
            """ลดหรือเติมเวลาแสงตะเกียงอำพัน (หน่วยเป็นชั่วโมง, น้ำมัน 1 ขวด = +6 ชม.)

            Args:
                delta: จำนวนชั่วโมงที่เปลี่ยน เช่น -2 (เดินทางในหมอก) หรือ +6 (เติมน้ำมัน)
                reason: เหตุผล เช่น 'เดินผ่านป่าหุบผาเพลิง 2 ชม.' หรือ 'เติมน้ำมันตะเกียงอำพัน'
            """
            old_val, new_val = self.db.update_lantern_hours(channel_id, int(delta))
            sign_str = f"+{delta}" if delta > 0 else str(delta)
            note = f" ({reason})" if reason else ""
            warn = " ⚠️ **ตะเกียงดับแล้ว!**" if new_val == 0 else ""
            tool_events.append(f"🏮 แสงตะเกียงอำพัน: {old_val} → **{new_val} ชม.** ({sign_str}){note}{warn}")
            return {"ok": True, "old_hours": old_val, "lantern_hours": new_val, "is_extinguished": new_val == 0}

        def tool_update_faction_reputation(
            faction_name: str, delta: int, reason: str = ""
        ) -> dict[str, Any]:
            """ปรับค่าความสัมพันธ์กับหนึ่งใน 3 ขั้วอำนาจ (-3 ถึง +3)

            Args:
                faction_name: ชื่อฝ่าย ('ภาคีผู้เฝ้าสุริยัน', 'สหภาพโคมไฟ', หรือ 'กลุ่มผู้กระซิบในกระจก')
                delta: ค่าที่เปลี่ยน เช่น +1 หรือ -1
                reason: เหตุผล เช่น 'ช่วยลูกชายช่างตีเหล็ก' หรือ 'เปิดโปงจดหมายลับของภาคี'
            """
            resolved, old_val, new_val = self.db.update_faction_reputation(
                channel_id, faction_name, int(delta)
            )
            sign_str = f"+{delta}" if delta > 0 else str(delta)
            note = f" ({reason})" if reason else ""
            tool_events.append(f"⚖️ ชื่อเสียง **{resolved}**: {old_val:+d} → **{new_val:+d}** ({sign_str}){note}")
            return {"ok": True, "faction": resolved, "old_reputation": old_val, "reputation": new_val}

        def tool_advance_time(
            hours: int, reason: str = "", in_mist: bool = False, is_downtime: bool = False
        ) -> dict[str, Any]:
            """เลื่อนเวลาในเกมไปข้างหน้า (หน่วยเป็นชั่วโมง) โดยระบบจะหักแสงตะเกียงอัตโนมัติหากอยู่ในหมอก และนับ Downtime 7 วัน

            Args:
                hours: จำนวนชั่วโมงที่ผ่านไป (ค่าบวก)
                reason: เหตุผล เช่น 'เดินทางจากด่านโคมดับไปสุสาน 2 ชม.'
                in_mist: True หากเดินทาง/สำรวจในเขตหมอกเถ้า (จะหัก lantern_hours ให้อัตโนมัติ)
                is_downtime: True หากเป็นการพักยาว/ทำธุรกิจนอกเนื้อเรื่อง (ทุก 7 วัน Eclipse Clock +1)
            """
            res = self.db.advance_time(
                channel_id, int(hours), in_mist=bool(in_mist), is_downtime=bool(is_downtime)
            )
            note = f" ({reason})" if reason else ""
            tool_events.append(
                f"🕰️ เวลาในเกม: วันที่ {res['old_day']} {res['old_hour']:02d}:00 → "
                f"**วันที่ {res['day']} {res['hour']:02d}:00** [{res['phase']}] (+{hours} ชม.){note}"
            )
            if in_mist:
                warn = (
                    f" ⚠️ **ตะเกียงดับในหมอก {res['dark_hours']} ชม. (ต้องทอย CON Save ต้าน Ash-Taint!)**"
                    if res["dark_hours"] > 0
                    else ""
                )
                tool_events.append(
                    f"🏮 แสงตะเกียงในหมอก: {res['old_lantern_hours']} → **{res['lantern_hours']} ชม.**{warn}"
                )
            if res["downtime_clock_ticks"] > 0:
                tool_events.append(
                    f"🌑 ครบ Downtime 7 วัน! Eclipse Clock เดินหน้า **+{res['downtime_clock_ticks']}** → **{res['eclipse_clock']}/10**"
                )
            return {"ok": True, **res}

        def tool_update_condition(
            player_name: str, condition: str, action: str = "add"
        ) -> dict[str, Any]:
            """เพิ่มหรือลบสถานะผิดปกติ (Condition) ของตัวละคร เช่น Blinded, Frightened, Slowed, Poisoned, Prone

            Args:
                player_name: ชื่อตัวละคร
                condition: ชื่อสถานะ เช่น 'Blinded', 'Frightened', 'Slowed', 'Poisoned'
                action: 'add' (ติดสถานะ), 'remove' (หายจากสถานะ), หรือ 'clear' (ล้างทั้งหมด)
            """
            try:
                char, conds = self.db.update_character_condition(channel_id, player_name, condition, action)
            except (KeyError, ValueError) as exc:
                return {"ok": False, "error": str(exc)}
            if action.lower() == "remove":
                tool_events.append(f"🩹 **{char.name}** หายจากสถานะ `{condition}`")
            elif action.lower() == "clear":
                tool_events.append(f"🩹 **{char.name}** ล้างสถานะผิดปกติทั้งหมดแล้ว")
            else:
                tool_events.append(f"⚠️ **{char.name}** ติดสถานะ **`{condition}`**")
            return {"ok": True, "name": char.name, "conditions": conds}

        def tool_add_clue(clue: str) -> dict[str, Any]:
            """บันทึกเบาะแสหรือหลักฐานสำคัญที่ปาร์ตี้ค้นพบไว้แบบถาวร (ไม่หายตอนสรุปแชท)

            Args:
                clue: ข้อความเบาะแส เช่น 'จดหมายตราประทับภาคีฯ ใน [R3] สั่งปิดปากหมู่บ้านชายขอบ'
            """
            try:
                clues, added = self.db.add_clue(channel_id, clue)
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
            if added:
                tool_events.append(f"🔎 บันทึกเบาะแสใหม่: **{clue.strip()}**")
            return {"ok": True, "added": added, "total_clues": len(clues)}

        def tool_set_world_flag(flag_key: str, flag_value: str) -> dict[str, Any]:
            """บันทึกสถานะสำคัญของโลกแคมเปญแบบถาวร (เช่น prism_core_status='cracked', wickend_sanctuary='lost')

            Args:
                flag_key: ชื่อคีย์สถานะ
                flag_value: ค่าสถานะ
            """
            try:
                flags = self.db.set_world_flag(channel_id, flag_key, flag_value)
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
            tool_events.append(f"🚩 อัปเดตสถานะโลก: `{flag_key}` = **{flag_value}**")
            return {"ok": True, "flags": flags}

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
                reason: เหตุผล เช่น 'ซื้อน้ำมันตะเกียง' หรือ 'รางวัลเควสต์'
            """
            try:
                char, old_gold, new_gold = self.db.update_character_gold(channel_id, player_name, int(delta))
            except KeyError as exc:
                return {"ok": False, "error": str(exc)}
            sign_str = f"+{delta}" if delta > 0 else str(delta)
            note = f" ({reason})" if reason else ""
            tool_events.append(f"🪙 **{char.name}** ทอง {old_gold} → **{new_gold} GP** ({sign_str}){note}")
            return {"ok": True, "name": char.name, "old_gold": old_gold, "gold": new_gold}

        def tool_award_xp(target: str, xp_amount: int, reason: str = "") -> dict[str, Any]:
            """มอบค่าประสบการณ์ (XP) ให้ตัวละครหรือทั้งปาร์ตี้ (ใส่ target='all' เพื่อแจกทั้งตี้)

            Args:
                target: 'all' สำหรับทั้งปาร์ตี้ หรือชื่อตัวละครเฉพาะคน
                xp_amount: จำนวน XP ที่ได้รับ เช่น 150 หรือ 300
                reason: เหตุผล เช่น 'ปราบ Kaelen และช่วยหมู่บ้านด่านโคมดับ'
            """
            try:
                updated_list = self.db.award_xp(channel_id, target, int(xp_amount))
            except KeyError as exc:
                return {"ok": False, "error": str(exc)}
            if not updated_list:
                return {"ok": False, "error": "ยังไม่มีตัวละครในห้องนี้"}

            note = f" ({reason})" if reason else ""
            ready_names: list[str] = []
            for char, old_xp, new_xp in updated_list:
                next_lvl = char.level + 1
                if next_lvl <= self.content.max_level and new_xp >= self.content.xp_threshold(next_lvl):
                    ready_names.append(char.name)
            if len(updated_list) > 1:
                tool_events.append(f"⭐ ทั้งปาร์ตี้ได้รับ **+{xp_amount} XP**{note}")
            else:
                c, o_xp, n_xp = updated_list[0]
                tool_events.append(f"⭐ **{c.name}** XP {o_xp} → **{n_xp}** (+{xp_amount}){note}")
            if ready_names:
                tool_events.append(f"🆙 พร้อมเลเวลอัปแล้ว: **{', '.join(ready_names)}** (ใช้คำสั่ง `/char_levelup`)")
            return {
                "ok": True,
                "xp_awarded": int(xp_amount),
                "ready_to_level_up": ready_names,
                "characters": [{"name": c.name, "level": c.level, "xp": c.xp} for c, _, _ in updated_list],
            }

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
            """ดึงสถานะล่าสุดของปาร์ตี้ เวลา Eclipse Clock ตะเกียง ชื่อเสียงฝ่าย เบาะแส และ World Flags ทั้งหมด"""
            camp = self.db.get_campaign(channel_id)
            chars = self.db.list_characters(channel_id)
            return {
                "campaign": {
                    "title": camp.title if camp else "",
                    "day": camp.day if camp else 1,
                    "hour": camp.hour if camp else 20,
                    "location": camp.location if camp else "",
                    "mood": camp.mood if camp else "",
                    "active_quest": camp.active_quest if camp else "",
                    "eclipse_clock": camp.eclipse_clock if camp else 0,
                    "lantern_hours": camp.lantern_hours if camp else 0,
                    "factions": camp.factions if camp else {},
                    "clues": camp.clues if camp else [],
                    "flags": camp.flags if camp else {},
                },
                "characters": [
                    {
                        "name": c.name,
                        "race": c.race,
                        "class": c.char_class,
                        "level": c.level,
                        "xp": c.xp,
                        "hp": c.hp,
                        "effective_max_hp": c.effective_max_hp,
                        "base_max_hp": c.max_hp,
                        "ac": c.ac,
                        "gold": c.gold,
                        "ash_taint": c.ash_taint,
                        "hit_dice_remaining": c.hit_dice_remaining,
                        "saving_throws": c.saving_throws,
                        "inventory": c.inventory,
                        "notes": c.notes,
                    }
                    for c in chars
                ],
            }

        tool_roll_dice.__name__ = "roll_dice"
        tool_update_character_hp.__name__ = "update_character_hp"
        tool_update_ash_taint.__name__ = "update_ash_taint"
        tool_update_eclipse_clock.__name__ = "update_eclipse_clock"
        tool_update_lantern_hours.__name__ = "update_lantern_hours"
        tool_update_faction_reputation.__name__ = "update_faction_reputation"
        tool_advance_time.__name__ = "advance_time"
        tool_update_condition.__name__ = "update_condition"
        tool_add_clue.__name__ = "add_clue"
        tool_set_world_flag.__name__ = "set_world_flag"
        tool_add_item.__name__ = "add_item"
        tool_remove_item.__name__ = "remove_item"
        tool_update_gold.__name__ = "update_gold"
        tool_award_xp.__name__ = "award_xp"
        tool_set_scene.__name__ = "set_scene"
        tool_get_party_status.__name__ = "get_party_status"

        return [
            tool_roll_dice,
            tool_update_character_hp,
            tool_update_ash_taint,
            tool_update_eclipse_clock,
            tool_update_lantern_hours,
            tool_update_faction_reputation,
            tool_advance_time,
            tool_update_condition,
            tool_add_clue,
            tool_set_world_flag,
            tool_add_item,
            tool_remove_item,
            tool_update_gold,
            tool_award_xp,
            tool_set_scene,
            tool_get_party_status,
        ]
