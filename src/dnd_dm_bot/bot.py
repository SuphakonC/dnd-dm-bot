"""Discord bot interface (Slash Commands, Confirm Views, DM Overrides, Rest/Item helpers, Auto-DM)."""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from collections.abc import Awaitable, Callable
from pathlib import Path

import discord
from discord import app_commands

from .config import BotConfig
from .content_loader import GameContent, load_game_content
from .database import (
    Character,
    GameDatabase,
    ability_modifier,
    ash_taint_info,
    eclipse_clock_info,
    race_base_speed,
    time_of_day_phase,
)
from .dice import DiceRollResult, roll_dice
from .dm_engine import DMTurnResult, GeminiDMEngine
from .vtt_bridge import DICE_THEME_LABELS, VTTBridgeServer, build_roll_event, resolve_dice_theme

logger = logging.getLogger(__name__)

DISCORD_MAX_LEN = 1900
EMBED_FIELD_MAX = 1000
EMBED_DESC_MAX = 3800

DM_ROLE_NAMES = {"dm", "dungeon master", "gm", "game master"}

ALL_DND_SKILLS = [
    "Athletics",
    "Acrobatics",
    "Sleight of Hand",
    "Stealth",
    "Arcana",
    "History",
    "Investigation",
    "Nature",
    "Religion",
    "Animal Handling",
    "Insight",
    "Medicine",
    "Perception",
    "Survival",
    "Deception",
    "Intimidation",
    "Performance",
    "Persuasion",
]


def truncate_text(text: str, limit: int = EMBED_FIELD_MAX) -> str:
    if len(text) <= limit:
        return text
    return text[: max(1, limit - 4)].rstrip() + "\n..."


def is_dm_or_admin(interaction: discord.Interaction) -> bool:
    """Allow server admins, channel/guild managers, or users holding a DM/GM role."""
    user = interaction.user
    if not isinstance(user, discord.Member):
        return True  # Direct messages
    perms = user.guild_permissions
    if perms.administrator or perms.manage_guild or perms.manage_channels:
        return True
    return any(role.name.strip().lower() in DM_ROLE_NAMES for role in user.roles)


class ConfirmActionView(discord.ui.View):
    """Reusable ephemeral Confirm/Cancel buttons to prevent accidental overwrites or resets."""

    def __init__(
        self,
        owner_id: int,
        on_confirm: Callable[[discord.Interaction], Awaitable[None]],
        confirm_label: str = "ยืนยันดำเนินการ",
        timeout: float = 45.0,
    ) -> None:
        super().__init__(timeout=timeout)
        self.owner_id = owner_id
        self.on_confirm = on_confirm
        self._handled = False
        self.confirm_btn.label = confirm_label

    @discord.ui.button(label="ยืนยันดำเนินการ", style=discord.ButtonStyle.danger)
    async def confirm_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("ปุ่มนี้สำหรับผู้กดคำสั่งเท่านั้นครับ", ephemeral=True)
            return
        if self._handled:
            return
        self._handled = True
        self.stop()
        await self.on_confirm(interaction)

    @discord.ui.button(label="ยกเลิก", style=discord.ButtonStyle.secondary)
    async def cancel_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("ปุ่มนี้สำหรับผู้กดคำสั่งเท่านั้นครับ", ephemeral=True)
            return
        if self._handled:
            return
        self._handled = True
        self.stop()
        await interaction.response.edit_message(content="❌ ยกเลิกการดำเนินการแล้ว ข้อมูลเดิมยังคงอยู่ครบถ้วนครับ", view=None)


def split_discord_message(text: str, max_len: int = DISCORD_MAX_LEN) -> list[str]:
    """Split long DM narration cleanly by paragraphs to respect Discord's 2000-char limit."""
    if len(text) <= max_len:
        return [text]

    chunks: list[str] = []
    current = ""
    for para in text.split("\n\n"):
        candidate = f"{current}\n\n{para}" if current else para
        if len(candidate) <= max_len:
            current = candidate
        else:
            if current:
                chunks.append(current)
            if len(para) <= max_len:
                current = para
            else:
                for i in range(0, len(para), max_len):
                    part = para[i : i + max_len]
                    if len(part) == max_len:
                        chunks.append(part)
                    else:
                        current = part
    if current:
        chunks.append(current)
    return chunks


def build_tool_events_embed(events: list[str]) -> discord.Embed:
    body = truncate_text("\n".join(events), limit=EMBED_DESC_MAX)
    return discord.Embed(
        title="📜 บันทึกกลไกเกม (Dice & State)",
        description=body,
        color=discord.Color.gold(),
    )


def build_rules_embed(compact: bool = False) -> discord.Embed:
    """Build either a compact welcome rules card (for /dm_start) or full rules reference (for /rules)."""
    if compact:
        embed = discord.Embed(
            title="📜 คู่มือเริ่มต้นแคมเปญ: สุริยันดับใต้หุบผาคริสตัล",
            description=(
                "ยินดีต้อนรับสู่ **หุบเขาอาเอเธลวาร์น**! อ่านกติกาหลัก 4 ข้อนี้ก่อนออกผจญภัย "
                "(เปิดดูละเอียดภายหลังได้ทุกเมื่อด้วย `/rules` และดูคำสั่งทั้งหมดด้วย `/help`)"
            ),
            color=discord.Color.dark_gold(),
        )
        embed.add_field(
            name="🎮 เริ่มต้นไวใน 3 ขั้น",
            value=(
                "1. เลือกตัวละครด้วย `/char_roster` (พรีวิว 7 สาย) หรือสร้างเองด้วย `/char_create`\n"
                "2. ดูการ์ด/เงิน/สกิลของตัวเองแบบส่วนตัวด้วย `/char_sheet` และดูแผนที่ด้วย `/map`\n"
                "3. ทอยเต๋าด้วย `/roll` • พักด้วย `/rest` • เติมน้ำมัน/ดื่มยาด้วย `/use_item`"
            ),
            inline=False,
        )
        embed.add_field(
            name="⚙️ กติกาเฉพาะแคมเปญ (4 ระบบหลัก)",
            value=(
                "• 🌑 **Eclipse Clock (0–10):** ยิ่งเดินหน้าโลกยิ่งมืดและอันตราย เต็ม 10 เกิดมหาสุริยคราส!\n"
                "• 🌫️ **Ash-Taint (0–5):** โดนหมอก/คำสาปทอย CON Save `DC = 10 + T` (มีทั้งพลังเงาและคำสาป, Lv.5 เสียสติ!)\n"
                "• 🏮 **ตะเกียงอำพัน:** น้ำมัน 1 ขวดอยู่ได้ **6 ชม.** หากดับในหมอกต้องทอยต้าน Ash-Taint ทุก 1 ชม.\n"
                "• ⚖️ **3 ขั้วอำนาจ (-3 ถึง +3):** ค่าถึง `+2` ได้โบนัสและกำลังเสริมศึกสุดท้าย, ต่ำกว่า `-2` โดนคว่ำบาตร/ตามล่า"
            ),
            inline=False,
        )
        return embed

    embed = discord.Embed(
        title="📖 กติกาเฉพาะแคมเปญ: สุริยันดับใต้หุบผาคริสตัล (Aethel-Varn)",
        description="กฎเสริมทั้งหมดทำงานร่วมกับ D&D 5e (Level 1 → Level 5)",
        color=discord.Color.dark_gold(),
    )
    embed.add_field(
        name="🌑 1. นาฬิกาจันทรคราส (Eclipse Clock: 0–10)",
        value=(
            "• **0–2 (รุ่งสางสลัว):** ปกติ น้ำมันตะเกียง 1 ขวดอยู่ได้ 6 ชม.\n"
            "• **3–5 (อัสดงคืบคลาน):** Darkvision ลดลงครึ่งหนึ่ง; Undead/Shadow ได้ `+1` Attack\n"
            "• **6–8 (รัตติกาลอำมหิต):** **ห้าม Long Rest นอก Sanctuary**; การฮีลในที่มืดลดลงครึ่งหนึ่ง\n"
            "• **9–10 (มหาสุริยคราส):** แสงเมืองหลวงดับ เริ่มศึก Final Siege ทันที!\n"
            "*เดินหน้า (+1):* พัก Long Rest ในหมอกครบ 2 ครั้ง, Downtime ครบ 7 วัน, แพ้ศึก/ล้มเหลว\n"
            "*ถอยหลัง (-1):* จุดไฟเสาสุริยันโบราณใหม่ หรือคืนเศษศิลาสุริยันเข้าแท่นบูชา"
        ),
        inline=False,
    )
    embed.add_field(
        name="🌫️ 2. มลทินเถ้าถ่าน (Ash-Taint: 0–5 | CON Save DC = 10 + T)",
        value=(
            "• **T=1 เสียงกระซิบ:** ✨ Adv. Arcana/Religion (เงา/คำสาป) | ☠️ Disadv. Perception ไกล >30 ฟุต\n"
            "• **T=2 โลหิตสีเทา:** ✨ เพิ่มดาเมจ `+1d4` Necrotic (1/เทิร์น) | ☠️ **Max HP ลดลงเท่ากับเลเวล**\n"
            "• **T=3 ตากระจก:** ✨ มองเห็นใน Magical Darkness 60 ฟุต | ☠️ ฮีลจากเวทแสงลด 50%\n"
            "• **T=4 เงาแยกส่วน:** ✨ HP 0 กลับมา 1 HP ได้ 1/วัน (แลก +1 Taint) | ☠️ Disadv. Persuasion\n"
            "• **T=5 กลวงเปล่า:** ☠️ สูญเสียสติสัมปชัญญะ ตกอยู่ใต้การควบคุมของ DM!\n"
            "*วิธีล้าง:* ดื่ม **ยาหยาดสุริยัน** (`/use_item`) หรือแช่ **บ่อน้ำศิลาขาว** ในนครากระจกเงา"
        ),
        inline=False,
    )
    embed.add_field(
        name="🏮 3. ตะเกียงอำพัน & การพักผ่อน (/rest, /use_item)",
        value=(
            "• น้ำมัน 1 ขวด = **6 ชม.** (เดินทาง/พักในหมอกจะหักชั่วโมงอัตโนมัติ)\n"
            "• **Sanctuary:** Short/Long Rest ได้ปกติ (ฟื้น HP เต็ม)\n"
            "• **ในเขตหมอก:** Long Rest ป้องกัน Exhaustion + ฟื้น Hit Dice ครึ่งเดียว *(ไม่ฟื้น HP เต็ม)* + ทอยเหตุการณ์ `1d8`"
        ),
        inline=False,
    )
    embed.add_field(
        name="⚖️ 4. ความสัมพันธ์ 3 ขั้วอำนาจ (-3 ถึง +3)",
        value=(
            "• **ภาคีผู้เฝ้าสุริยัน:** `>= +2` เข้าคลังแสง/บ่อชำระล้างฟรี | `<= -2` โดนส่งมือสังหารล่า\n"
            "• **สหภาพโคมไฟ:** `>= +2` ซื้อน้ำมัน/ของครึ่งราคา + รถม้าลับ | `<= -2` พ่อค้าคว่ำบาตร\n"
            "• **กลุ่มผู้กระซิบในกระจก:** `>= +2` คัมภีร์ต้องห้าม + ทางลับขึ้นหอคอย | `<= -2` โดนสาป/ขัดขวาง"
        ),
        inline=False,
    )
    return embed


def build_player_lore_welcome_embed(content: GameContent) -> discord.Embed:
    """Build a spoiler-free Player Lore & World Intro embed for #rules-and-lore."""
    embed = discord.Embed(
        title=f"🌅 ปฐมบทแคมเปญ: {content.campaign_title}",
        description=(
            "> *\"ในอาเอเธลวาร์น ความมืดไม่ใช่แค่ช่วงเวลาของวัน แต่มันคือสัตว์ร้ายที่คอยเคาะหน้าต่างยามค่ำคืน "
            "สิ่งเดียวที่กั้นระหว่างพวกเจ้ากับความตาย คือแสงสีอำพันจากตะเกียงหินกลางหมู่บ้าน... "
            "และเมื่อคืนที่ผ่านมา ตะเกียงดวงนั้นได้ดับลงเป็นครั้งแรกในรอบร้อยปี\"*"
        ),
        color=discord.Color.gold(),
    )
    embed.add_field(
        name="🏔️ โลกของหุบเขาอาเอเธลวาร์น (ข้อมูลสำหรับผู้เล่น — ไม่มีสปอยล์)",
        value=(
            "• **หุบเขาอาเอเธลวาร์น** ถูกล้อมด้วยเทือกเขาสูงชันจนแสงอาทิตย์ส่องถึงเพียงไม่กี่ชั่วโมงต่อวัน (10:00–14:00 น.)\n"
            "• อารยธรรมอยู่รอดได้ด้วย **ศิลาสุริยัน (The Hearth-Sun Shard)** ที่ลอยอยู่เหนือยอด **หอคอยศิลาขาว [A]**\n"
            "• เมื่อ 100 ปีก่อนเกิด **\"คืนกระจกแตก\"** ศิลาแตกร้าว เกิด **หมอกสีขี้เถ้า (Ash-Mist)** ปกคลุมรอบนอกและปลุกชีพคนตาย\n"
            "• ปัจจุบันแสงจากศิลาสุริยันเริ่มหรี่ลงทุกวัน และเมื่อคืนตะเกียงใหญ่ของ **หมู่บ้านด่านโคมดับ [C]** เพิ่งดับลงอย่างปริศนา!"
        ),
        inline=False,
    )
    embed.add_field(
        name="⚖️ 3 ขั้วอำนาจในหุบเขา (ข่าวลือสาธารณะ)",
        value=(
            "• **ภาคีผู้เฝ้าสุริยัน (The Sun-Wardens):** ผู้ปกครองและนักบวชผู้ดูแลแสงบนหอคอยและเมืองหลวงนครากระจกเงา\n"
            "• **สหภาพโคมไฟ (The Lantern Guild):** สมาคมพ่อค้า ช่างฝีมือ และผู้ค้าน้ำมันตะเกียงอำพันที่คอยช่วยเหลือชาวบ้านชายขอบ\n"
            "• **กลุ่มผู้กระซิบในกระจก (The Mirror-Bound):** กลุ่มลึกลับที่เชื่อว่าความจริงของคืนกระจกแตกถูกปกปิดไว้"
        ),
        inline=False,
    )
    embed.add_field(
        name="🎙️ กติกามารยาทบนโต๊ะเล่น (Voice & Text)",
        value=(
            "• **เริ่มแรก:** เข้าไปในห้อง `#aethel-varn-play` แล้วพิมพ์ `/char_roster` เพื่อพรีวิว 7 สายและกดเลือกตัวละคร\n"
            "• **คุยในห้องเสียง:** วางแผนและสวมบทบาทใน `🔊 โต๊ะผจญภัย` แล้วใช้คำสั่งทอยเต๋า/ใช้ของ/เปิดแผนที่ควบคู่ในแชท\n"
            "• **คุย OOC ในโหมดแชท:** หากเปิดโหมด Auto-DM ให้พิมพ์ `//` นำหน้าข้อความนอกเกม\n"
            "• **ความเป็นส่วนตัว:** `/char_sheet` แสดงผลเฉพาะคุณคนเดียว ไม่รกห้องแชท (ใส่ `public:True` เมื่ออยากโชว์เพื่อน)"
        ),
        inline=False,
    )
    return embed


def build_help_embed() -> discord.Embed:
    embed = discord.Embed(
        title="🧭 คู่มือคำสั่งทั้งหมดของบอท (รองรับทั้ง Human DM และ AI DM)",
        description="คำสั่งดูการ์ดและคู่มือจะแสดงแบบ **เห็นเฉพาะคุณคนเดียว** เพื่อไม่ให้ห้องแชทรกครับ",
        color=discord.Color.blurple(),
    )
    embed.add_field(
        name="🧑 คำสั่งสำหรับผู้เล่น (Player)",
        value=(
            "• `/char_roster` — พรีวิวเทียบตัวละครเริ่มต้น 7 สายแล้วกดเลือก\n"
            "• `/char_preset` / `/char_create` — เลือกตัวเริ่มต้นหรือสร้างตัวละครเอง\n"
            "• `/char_sheet [member] [public]` — ดู Player Card/เงิน/สกิล (ค่าเริ่มต้นเห็นคนเดียว)\n"
            "• `/char_levelup` / `/char_upgrade` — เลเวลอัป Lv.1→5 และอัปค่าพลัง/ฝึกทักษะ\n"
            "• `/roll` — ทอยเต๋า (`1d20+5`, `adv`, `dis`, `4d6dl1`)\n"
            "• `/use_item` / `/rest` — เติมน้ำมัน/ดื่มยา และพัก Short/Long Rest\n"
            "• `/map` / `/party` / `/clues` / `/time` / `/rules` — ดูแผนที่ สถานะตี้ เบาะแส เวลา และกติกา"
        ),
        inline=False,
    )
    embed.add_field(
        name="🎭 คำสั่งคุมเกมสำหรับ Human DM (Admin หรือ Role `DM`)",
        value=(
            "• `/dm_setup_server` — สร้าง Role `DM`/`Player`, ห้อง 5 ห้อง และปักหมุดกติกา/โพยลับอัตโนมัติ!\n"
            "• `/dm_cleanup_server` — ล้างห้องทั้งหมดใต้หมวด D&D (พร้อมล้างเซฟ) ในคำสั่งเดียว!\n"
            "• `/dm_campaign_room` — สร้างห้องแคมเปญใหม่ / Archive ห้องเก่า / ลบห้องพร้อมล้างเซฟ\n"
            "• `/dm_role` — แจกหรือถอด Role `Player` / `DM` ให้เพื่อนในเซิร์ฟเวอร์\n"
            "• `/dm_lore` — เปิดโพยความลับ DM-only, NPC, ห้อง R1-R6, Stat บอส, Fail-Forward (เห็นคนเดียว)\n"
            "• `/dm_start human_dm:True` — เริ่มแคมเปญแบบคุณเป็น DM เอง (ไม่เรียก AI)\n"
            "• `/dm_state` / `/dm_char_edit` / `/dm_xp` / `/dm_clue` / `/dm_mist` — คุมโลก ตัวละคร XP เบาะแส และหมอก\n"
            "• `/time advance_hours:...` — เลื่อนเวลาพร้อมหักตะเกียงและนับ Downtime 7 วัน\n"
            "• `/dm_assist` — แอบปรึกษา AI หลังฉากบัง DM แบบเห็นคนเดียว!"
        ),
        inline=False,
    )
    embed.add_field(
        name="🤖 คำสั่งเมื่อเล่นกับ AI DM (Gemini)",
        value=(
            "• `/dm_start human_dm:False` — ให้ AI เปิดฉากและเริ่มแคมเปญ\n"
            "• `/dm_action` — ส่งการกระทำของตัวละคร (หรือแท็กชื่อบอท)\n"
            "• `/dm_whisper` — ส่งการกระทำลับให้ AI DM ตอบแบบเห็นเฉพาะคุณคนเดียว\n"
            "• `/dm_mode` / `/dm_summary` / `/dm_undo` / `/dm_reload` — คุมโหมด Auto-DM และความจำ"
        ),
        inline=False,
    )
    return embed


def build_dm_lore_embed(section: str, content: GameContent) -> discord.Embed:
    """Build a DM-only behind-the-screen reference embed straight from content/ YAML files."""
    key = section.strip().lower()

    if key == "secrets":
        secrets = content.world.get("dm_only_secrets") or []
        acts = content.quests.get("main_quests") or []
        embed = discord.Embed(
            title="🔒 [DM-ONLY] ความลับเบื้องหลัง & โครงเรื่อง 4 องก์",
            description="⚠️ ห้ามเปิดเผยความจริงทั้ง 3 ข้อนี้ตั้งแต่ต้น ให้หยอดเบาะแสตามจังหวะ",
            color=discord.Color.dark_red(),
        )
        secret_lines = "\n".join(f"• {s}" for s in secrets) or "• (ไม่มีข้อมูล)"
        embed.add_field(name="🗝️ ความจริงเบื้องหลังทั้ง 3 ข้อ", value=truncate_text(secret_lines), inline=False)
        for act in acts:
            if not isinstance(act, dict):
                continue
            title = f"{act.get('title', '')} ({act.get('level_range', '')})"
            body = str(act.get("summary") or "")
            if act.get("twist"):
                body += f"\n**จุดหักมุม:** {act['twist']}"
            if act.get("endings"):
                end_names = ", ".join(str(e.get("name", e)) if isinstance(e, dict) else str(e) for e in act["endings"])
                body += f"\n**ฉากจบ:** {end_names}"
            embed.add_field(name=truncate_text(title, 250), value=truncate_text(body), inline=False)
        return embed

    if key == "npcs":
        npcs = content.npcs.get("npcs") or []
        embed = discord.Embed(
            title="🔒 [DM-ONLY] โพยตัวละคร NPC และความลับ",
            color=discord.Color.dark_red(),
        )
        for npc in npcs[:10]:
            if not isinstance(npc, dict):
                continue
            lines = [
                f"**บทบาท:** {npc.get('role', '-')} ({npc.get('faction', '-')})",
                f"**บุคลิก:** {npc.get('personality', '-')}",
            ]
            if npc.get("speech_style"):
                lines.append(f"**วิธีพูด:** {npc['speech_style']}")
            if npc.get("catchphrase"):
                lines.append(f"**ประโยคติดปาก:** *\"{npc['catchphrase']}\"*")
            if npc.get("secret"):
                lines.append(f"**🔒 ความลับ:** {npc['secret']}")
            elif npc.get("goal"):
                lines.append(f"**🎯 เป้าหมาย:** {npc['goal']}")
            embed.add_field(
                name=truncate_text(str(npc.get("name", "NPC")), 250),
                value=truncate_text("\n".join(lines)),
                inline=False,
            )
        return embed

    if key == "reliquary":
        rooms = content.world.get("sunken_reliquary_dm_key") or {}
        rel_map = content.get_map("reliquary") or {}
        embed = discord.Embed(
            title="🔒 [DM-ONLY] โพยดันเจี้ยน Act I: สุสานใต้โบสถ์แสงจาง [R1–R6]",
            description=truncate_text(rel_map.get("grid_coordinates", ""), 1800) or None,
            color=discord.Color.dark_red(),
        )
        for room_key, desc in rooms.items():
            embed.add_field(name=f"🚪 {room_key}", value=truncate_text(str(desc)), inline=False)
        return embed

    if key == "monsters":
        monsters = content.items_and_monsters.get("monsters") or []
        prices = (content.items_and_monsters.get("economy_base_prices_gp") or {}).get("items") or {}
        embed = discord.Embed(
            title="🔒 [DM-ONLY] ตาราง Stat มอนสเตอร์ บอส และราคากลาง (GP)",
            color=discord.Color.dark_red(),
        )
        monster_lines: list[str] = []
        for m in monsters:
            if not isinstance(m, dict):
                continue
            atk = m.get("attacks")
            atk_str = "; ".join(atk) if isinstance(atk, list) else str(atk or "")
            monster_lines.append(
                f"• **{m.get('name')}** (CR {m.get('cr', '?')} | AC {m.get('ac', '?')} | HP {m.get('hp', '?')}) — {atk_str}"
            )
        half = max(1, (len(monster_lines) + 1) // 2)
        embed.add_field(name="👹 มอนสเตอร์ช่วงต้น (Act I–II)", value=truncate_text("\n".join(monster_lines[:half])), inline=False)
        if monster_lines[half:]:
            embed.add_field(name="🐉 มินิบอส & บอสใหญ่ (Act III–IV)", value=truncate_text("\n".join(monster_lines[half:])), inline=False)
        if prices:
            price_lines = [f"• {k}: **{v} GP**" for k, v in prices.items()]
            embed.add_field(name="🪙 ตารางราคากลาง (GP)", value=truncate_text("\n".join(price_lines)), inline=False)
        return embed

    cont = content.contingencies or {}
    act_c = cont.get("act_contingencies") or {}
    play = cont.get("emergency_playbook") or {}
    act4_scale = (act_c.get("act_4_ivory_spire_finale") or {}).get("eclipse_boss_scaling") or {}
    embed = discord.Embed(
        title="🔒 [DM-ONLY] โพย Fail-Forward, สเกลบอส Act IV & รับมือผู้เล่นฉีกบท",
        description=truncate_text(str(cont.get("core_principle") or ""), 1000),
        color=discord.Color.dark_red(),
    )
    if act4_scale:
        scale_lines = [f"• **{k}:** {v}" for k, v in act4_scale.items()]
        embed.add_field(name="🌑 สเกลบอส Act IV ตาม Eclipse Clock", value=truncate_text("\n".join(scale_lines)), inline=False)
    if play:
        play_lines = [f"• **{k}:** {v}" for k, v in play.items()]
        embed.add_field(name="🚨 DM Emergency Playbook (ผู้เล่นฉีกบท / Soft-TPK)", value=truncate_text("\n".join(play_lines)), inline=False)
    return embed


def build_character_embed(char: Character, content: GameContent, is_preview: bool = False) -> discord.Embed:
    pb = content.proficiency_bonus(char.level)
    skill_map = content.skill_abilities

    dex_mod = ability_modifier(char.stats.get("DEX", 10))
    wis_mod = ability_modifier(char.stats.get("WIS", 10))
    init_bonus = dex_mod + (wis_mod if char.char_class.lower() == "ranger" and char.level >= 3 else 0)
    speed = race_base_speed(char.race, char.char_class, char.level)
    passive_perc = 10 + wis_mod + (pb if any(s.lower() == "perception" for s in char.skills) else 0)

    stats_str = " | ".join(
        f"**{k}** {v} (`{ability_modifier(v):+d}`)" for k, v in char.stats.items()
    )
    if char.saving_throws:
        saves_str = " ".join(
            f"`{st} {ability_modifier(char.stats.get(st, 10)) + pb:+d}`" for st in char.saving_throws
        )
    else:
        saves_str = "*(ไม่ระบุ)*"

    if char.skills:
        skill_parts = []
        for sk in char.skills:
            ab = skill_map.get(sk, "WIS")
            bonus = ability_modifier(char.stats.get(ab, 10)) + pb
            skill_parts.append(f"`{sk} {bonus:+d}`")
        skills_str = truncate_text(" ".join(skill_parts))
    else:
        skills_str = "*(ยังไม่มีทักษะเฉพาะ)*"

    features_str = truncate_text("\n".join(f"• {f}" for f in char.features) or "• *(ยังไม่มีสกิลประจำอาชีพ)*")
    inv_str = truncate_text("\n".join(f"• {k} × {v}" for k, v in char.inventory.items()) or "• *(ว่างเปล่า)*")

    taint_name, gift, curse = ash_taint_info(char.ash_taint)
    taint_val = f"**{char.ash_taint}/5** ({taint_name}) • CON Save DC {10 + char.ash_taint}"
    if char.ash_taint > 0:
        taint_val += f"\n✨ *ผลดี:* {gift}\n☠️ *ผลเสีย:* {curse}"

    hp_label = f"{char.hp} / {char.effective_max_hp}"
    if char.ash_taint >= 2:
        hp_label += f" *(ลด -{char.level} จาก Ash-Taint)*"

    next_lvl = char.level + 1
    if next_lvl <= content.max_level:
        next_xp = content.xp_threshold(next_lvl)
        ready_tag = " 🆙 **พร้อม `/char_levelup`!**" if char.xp >= next_xp else ""
        xp_text = f"{char.xp} / {next_xp} XP{ready_tag}"
    else:
        xp_text = f"{char.xp} XP (MAX Lv.{content.max_level})"

    spell_info = content.spellcasting_info(char.char_class, char.level)
    if spell_info:
        sp_ab, _ = spell_info
        sp_mod = ability_modifier(char.stats.get(sp_ab, 10))
        spell_text = f"DC **{8 + pb + sp_mod}** | Atk **`{pb + sp_mod:+d}`** ({sp_ab})"
    else:
        spec = content.get_class_spec(char.char_class)
        if spec and spec.get("spellcasting_ability"):
            spell_text = f"*(ปลดล็อกที่ Lv.{spec.get('spellcasting_min_level', 2)})*"
        else:
            spell_text = "—"

    title_prefix = "📋 พรีวิวตัวละคร: " if is_preview else "🛡️ "
    embed = discord.Embed(
        title=f"{title_prefix}{char.name}",
        description=(
            f"{char.race} • **{char.char_class}** (เลเวล {char.level} | Proficiency `+{pb}` | "
            f"Hit Dice `{char.hit_dice_remaining}/{char.level} d{char.hit_die}`)"
        ),
        color=discord.Color.gold() if is_preview else discord.Color.blurple(),
    )
    embed.add_field(name="❤️ HP", value=hp_label, inline=True)
    embed.add_field(name="🛡️ AC", value=str(char.ac), inline=True)
    embed.add_field(name="🪙 ทอง", value=f"{char.gold} GP", inline=True)
    embed.add_field(name="⚡ Initiative", value=f"`{init_bonus:+d}`", inline=True)
    embed.add_field(name="🏃 Speed", value=f"{speed} ft.", inline=True)
    embed.add_field(name="👁️ Passive Perc.", value=f"**{passive_perc}**", inline=True)
    embed.add_field(name="⭐ ประสบการณ์ (XP)", value=xp_text, inline=True)
    embed.add_field(name="🛡️ Saving Throws", value=saves_str, inline=True)
    embed.add_field(name="🔮 เวทมนตร์ (Spell)", value=spell_text, inline=True)

    if char.conditions:
        embed.add_field(
            name="⚠️ สถานะผิดปกติ (Conditions)",
            value=" ".join(f"`{c}`" for c in char.conditions),
            inline=False,
        )

    embed.add_field(name="🌫️ มลทินเถ้าถ่าน (Ash-Taint)", value=truncate_text(taint_val), inline=False)
    embed.add_field(name="📊 ค่าพลัง & Modifier", value=truncate_text(stats_str), inline=False)
    embed.add_field(name="🎯 ทักษะที่เชี่ยวชาญ (Proficiencies)", value=skills_str, inline=False)
    embed.add_field(name="⚡ สกิลและความสามารถ (Features & Spells)", value=features_str, inline=False)
    embed.add_field(name="🎒 กระเป๋าไอเทม", value=inv_str, inline=False)

    if char.asi_points > 0 or char.skill_points > 0:
        embed.add_field(
            name="✨ แต้มอัปเกรดคงเหลือ (ใช้ `/char_upgrade`)",
            value=f"• แต้มอัปค่าพลัง (ASI): **{char.asi_points}** แต้ม\n• แต้มฝึกทักษะใหม่: **{char.skill_points}** แต้ม",
            inline=False,
        )
    if char.notes:
        embed.add_field(name="📝 ประวัติ / ปมตัวละคร", value=truncate_text(char.notes), inline=False)
    return embed


def _preset_to_preview_character(data: dict, content: GameContent) -> Character:
    char_class = str(data.get("char_class", "Adventurer"))
    return Character(
        id=0,
        channel_id=0,
        user_id=0,
        name=str(data.get("name", "ตัวละครเริ่มต้น")),
        race=str(data.get("race", "Human")),
        char_class=char_class,
        level=1,
        hp=int(data.get("max_hp", 12)),
        max_hp=int(data.get("max_hp", 12)),
        ac=int(data.get("ac", 12)),
        gold=int(data.get("gold", 15)),
        stats={str(k): int(v) for k, v in (data.get("stats") or {}).items()},
        saving_throws=content.saving_throws_for_class(char_class),
        skills=[str(s) for s in (data.get("skills") or [])],
        features=[str(f) for f in (data.get("features") or [])],
        inventory={str(k): int(v) for k, v in (data.get("inventory") or {}).items()},
        notes=str(data.get("notes") or ""),
        hit_die=int(data.get("hit_die", 8)),
        hit_dice_remaining=1,
    )


class CharacterRosterView(discord.ui.View):
    """Interactive Select Menu + Claim Button for browsing and picking starter characters live from YAML."""

    def __init__(
        self,
        bot: DnDDMBot,
        channel_id: int,
        owner_id: int,
        initial_preset_id: str,
        timeout: float = 180.0,
    ) -> None:
        super().__init__(timeout=timeout)
        self.bot = bot
        self.channel_id = channel_id
        self.owner_id = owner_id
        self.selected_id = initial_preset_id

        taken_by_name = {
            c.name.strip().lower(): c.user_id for c in self.bot.db.list_characters(channel_id)
        }
        options: list[discord.SelectOption] = []
        for idx, data in enumerate(self.bot.content.starter_characters[:25], start=1):
            pid = str(data["id"])
            cname = str(data["name"])
            role_tag = str(data.get("role_tag") or data.get("char_class") or "")
            is_taken = cname.strip().lower() in taken_by_name and taken_by_name[cname.strip().lower()] != owner_id
            desc = f"{'🔒 มีเพื่อนเลือกแล้ว • ' if is_taken else ''}{data.get('race', '')} {data.get('char_class', '')} — {role_tag}"
            options.append(
                discord.SelectOption(
                    label=f"{idx}. {cname}"[:100],
                    value=pid,
                    description=desc[:100],
                    default=(pid == initial_preset_id),
                )
            )

        self.select = discord.ui.Select(
            placeholder="เลือกตัวละครเพื่อดู Player Card แบบเต็ม...",
            options=options,
        )
        self.select.callback = self._on_select
        self.add_item(self.select)

    async def _on_select(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("กรุณาพิมพ์ `/char_roster` เพื่อเปิดหน้าต่างเลือกตัวละครของตัวเองครับ", ephemeral=True)
            return
        self.selected_id = self.select.values[0]
        for opt in self.select.options:
            opt.default = opt.value == self.selected_id
        data = self.bot.content.get_starter_character(self.selected_id)
        if not data:
            await interaction.response.send_message("⚠️ ไม่พบข้อมูลตัวละครนี้", ephemeral=True)
            return
        preview = _preset_to_preview_character(data, self.bot.content)
        await interaction.response.edit_message(
            embed=build_character_embed(preview, self.bot.content, is_preview=True),
            view=self,
        )

    @discord.ui.button(label="✅ เลือกตัวละครนี้", style=discord.ButtonStyle.success, row=1)
    async def claim_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("กรุณาพิมพ์ `/char_roster` เพื่อเปิดหน้าต่างเลือกตัวละครของตัวเองครับ", ephemeral=True)
            return
        data = self.bot.content.get_starter_character(self.selected_id)
        if not data:
            await interaction.response.send_message("⚠️ ไม่พบข้อมูลตัวละครนี้", ephemeral=True)
            return

        # Prevent duplicate character picks in the same channel
        taken = self.bot.db.find_character_by_name(self.channel_id, str(data["name"]))
        if taken and taken.user_id != self.owner_id:
            await interaction.response.send_message(
                f"🔒 ตัวละคร **{taken.name}** ถูกเพื่อนในห้องเลือกไปแล้วครับ! กรุณาเลือกสายอื่น หรือใช้ `/char_preset` พร้อมใส่ `custom_name` เพื่อตั้งชื่อใหม่",
                ephemeral=True,
            )
            return

        async def _commit_claim(target_inter: discord.Interaction, from_confirm: bool = False) -> None:
            saves = self.bot.content.saving_throws_for_class(str(data["char_class"]))
            char = self.bot.db.upsert_character(
                channel_id=self.channel_id,
                user_id=self.owner_id,
                name=str(data["name"]),
                race=str(data["race"]),
                char_class=str(data["char_class"]),
                max_hp=int(data["max_hp"]),
                ac=int(data["ac"]),
                gold=int(data.get("gold", 15)),
                hit_die=int(data.get("hit_die", 8)),
                stats={str(k): int(v) for k, v in (data.get("stats") or {}).items()},
                saving_throws=saves,
                skills=[str(s) for s in (data.get("skills") or [])],
                features=[str(f) for f in (data.get("features") or [])],
                inventory={str(k): int(v) for k, v in (data.get("inventory") or {}).items()},
                notes=str(data.get("notes") or ""),
            )
            embed = build_character_embed(char, self.bot.content)
            msg = f"✅ <@{self.owner_id}> เลือกตัวละคร **{char.name}** ({data.get('role_tag', char.char_class)}) เข้าร่วมปาร์ตี้แล้ว!"
            if from_confirm:
                await target_inter.response.edit_message(content="✅ บันทึกตัวละครใหม่เรียบร้อยแล้ว!", view=None)
            else:
                await target_inter.response.edit_message(content="✅ เลือกตัวละครเรียบร้อยแล้ว!", embed=None, view=None)
            if target_inter.channel is not None:
                await target_inter.channel.send(content=msg, embed=embed)

        existing = self.bot.db.get_character_by_user(self.channel_id, self.owner_id)
        if existing:
            confirm_view = ConfirmActionView(
                owner_id=self.owner_id,
                on_confirm=lambda btn_inter: _commit_claim(btn_inter, from_confirm=True),
                confirm_label="ยืนยันเขียนทับตัวละครเดิม",
            )
            await interaction.response.send_message(
                f"⚠️ คุณมีตัวละคร **{existing.name}** (Lv.{existing.level}, {existing.xp} XP) อยู่แล้ว!\n"
                "หากยืนยัน ตัวละครเดิมจะถูกรีเซ็ตเป็นตัวละครที่เลือกใหม่ที่ Lv.1 ทันที",
                view=confirm_view,
                ephemeral=True,
            )
            return

        self.stop()
        await _commit_claim(interaction, from_confirm=False)


class DnDDMBot(discord.Client):
    """Main Discord client with Slash Commands and per-channel locking."""

    def __init__(self, config: BotConfig, enable_message_content: bool = True) -> None:
        intents = discord.Intents.default()
        intents.message_content = enable_message_content
        super().__init__(intents=intents)
        self.message_content_enabled = enable_message_content

        self.config = config
        self.tree = app_commands.CommandTree(self)
        self.db = GameDatabase(config.database_path)
        self.content = load_game_content(config.content_dir)
        self.engine = GeminiDMEngine(
            api_key=config.gemini_api_key,
            model=config.gemini_model,
            db=self.db,
            content=self.content,
            max_recent_messages=config.max_recent_messages,
        )
        self._channel_locks: dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
        project_root = config.content_dir.resolve().parent
        self.vtt_bridge = VTTBridgeServer(project_root=project_root, port=config.vtt_bridge_port)
        self._register_commands()

    def _broadcast_vtt_roll(
        self,
        interaction: discord.Interaction,
        result: DiceRollResult,
        *,
        reason: str = "",
        explicit_color: str = "",
        is_secret: bool = False,
    ) -> dict:
        channel_id = interaction.channel_id or 0
        char = self.db.get_character_by_user(channel_id, interaction.user.id)
        speaker = char.name if char else interaction.user.display_name
        char_class = char.char_class if char else ""
        is_dm_user = is_dm_or_admin(interaction)
        theme = resolve_dice_theme(
            char_class=char_class,
            user_id=interaction.user.id,
            is_dm=(is_dm_user and not char),
            explicit_theme=explicit_color,
        )
        event = build_roll_event(
            result,
            roller_name=speaker,
            discord_user=interaction.user.display_name,
            char_class=char_class,
            color_theme=theme,
            reason=reason,
            source="discord",
            is_secret=is_secret,
        )
        self.vtt_bridge.broadcast_roll(event)
        return event

    async def setup_hook(self) -> None:
        if self.config.vtt_bridge_port > 0:
            try:
                await self.vtt_bridge.start()
                logger.info("🌐 VTT Live 3D Dice Bridge พร้อมใช้งานที่ %s", self.vtt_bridge.url)
            except OSError as exc:
                logger.warning("ไม่สามารถเปิด VTT Bridge บนพอร์ต %s ได้: %s", self.config.vtt_bridge_port, exc)

        if self.config.discord_guild_id:
            guild = discord.Object(id=self.config.discord_guild_id)
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
            logger.info("Synced slash commands to guild %s", self.config.discord_guild_id)
        else:
            await self.tree.sync()
            logger.info("Synced slash commands globally")

    async def close(self) -> None:
        await self.vtt_bridge.stop()
        await super().close()

    async def on_ready(self) -> None:
        logger.info("Logged in as %s (ID: %s)", self.user, self.user.id if self.user else "?")
        await self.change_presence(activity=discord.Game(name="Aethel-Varn • /char_preset"))

    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or not message.content.strip():
            return
        stripped = message.content.strip()
        if stripped.startswith("//") or stripped.startswith("(("):
            return

        campaign = self.db.get_campaign(message.channel.id)
        mentioned = self.user is not None and self.user in message.mentions
        if not ((campaign and campaign.auto_listen) or mentioned):
            return

        clean_text = stripped
        if self.user:
            clean_text = clean_text.replace(f"<@{self.user.id}>", "").replace(f"<@!{self.user.id}>", "").strip()
        if not clean_text:
            return

        speaker = self._resolve_speaker_name(message.channel.id, message.author)
        lock = self._channel_locks[message.channel.id]
        async with lock:
            async with message.channel.typing():
                try:
                    result = await asyncio.to_thread(
                        self.engine.handle_player_action,
                        message.channel.id,
                        speaker,
                        clean_text,
                    )
                except Exception as exc:
                    logger.exception("DM turn error in channel %s", message.channel.id)
                    await message.reply(f"⚠️ เกิดข้อผิดพลาดในการเชื่อมต่อ AI DM: `{exc}`")
                    return
            await self._send_turn_result_to_channel(message.channel, result)

    def _resolve_speaker_name(self, channel_id: int, user: discord.abc.User) -> str:
        char = self.db.get_character_by_user(channel_id, user.id)
        if char:
            return f"{char.name} ({user.display_name})"
        return user.display_name

    async def _send_turn_result_to_channel(
        self, channel: discord.abc.Messageable, result: DMTurnResult
    ) -> None:
        chunks = split_discord_message(result.narrative)
        for idx, chunk in enumerate(chunks):
            embed = build_tool_events_embed(result.tool_events) if (idx == len(chunks) - 1 and result.tool_events) else None
            await channel.send(content=chunk, embed=embed)

    async def _send_turn_result_followup(
        self, interaction: discord.Interaction, result: DMTurnResult
    ) -> None:
        chunks = split_discord_message(result.narrative)
        for idx, chunk in enumerate(chunks):
            embed = build_tool_events_embed(result.tool_events) if (idx == len(chunks) - 1 and result.tool_events) else None
            if embed:
                await interaction.followup.send(content=chunk, embed=embed)
            else:
                await interaction.followup.send(content=chunk)

    def _register_commands(self) -> None:
        @self.tree.command(name="dm_setup_server", description="[Admin] สร้าง Role DM/Player, ห้อง D&D ทั้ง 5 ห้อง และปักหมุดกติกาอัตโนมัติ")
        @app_commands.describe(
            category_name="ชื่อหมวดหมู่ห้อง (ค่าเริ่มต้น: Dungeon and Dragon — หากมีอยู่แล้วจะใช้หมวดเดิม)",
            repost_pins="True = โพสต์และปักหมุดการ์ดกติกา/โพย DM ซ้ำแม้ห้องมีอยู่แล้ว",
        )
        async def dm_setup_server(
            interaction: discord.Interaction,
            category_name: str = "Dungeon and Dragon",
            repost_pins: bool = False,
        ) -> None:
            guild = interaction.guild
            if guild is None or not isinstance(interaction.user, discord.Member):
                await interaction.response.send_message("คำสั่งนี้ใช้ได้เฉพาะในเซิร์ฟเวอร์ Discord เท่านั้นครับ", ephemeral=True)
                return
            if not (interaction.user.guild_permissions.administrator or interaction.user.guild_permissions.manage_guild):
                await interaction.response.send_message(
                    "🔒 คำสั่ง `/dm_setup_server` จำกัดเฉพาะ **Server Admin** หรือผู้ที่มีสิทธิ์ **Manage Server** เท่านั้นครับ",
                    ephemeral=True,
                )
                return

            me = guild.me
            missing_perms: list[str] = []
            if not me.guild_permissions.manage_roles:
                missing_perms.append("Manage Roles")
            if not me.guild_permissions.manage_channels:
                missing_perms.append("Manage Channels")
            if missing_perms:
                await interaction.response.send_message(
                    f"⚠️ บอทยังขาดสิทธิ์ **{', '.join(missing_perms)}** ในเซิร์ฟเวอร์นี้ครับ!\n"
                    "กรุณาไปที่ **Server Settings → Roles → Role ของบอท** แล้วเปิดสิทธิ์ "
                    "`Manage Roles`, `Manage Channels`, `Manage Messages` (และลาก Role ของบอทให้อยู่เหนือ Role `DM`/`Player`) แล้วรันคำสั่งนี้อีกครั้งครับ",
                    ephemeral=True,
                )
                return

            await interaction.response.defer(thinking=True, ephemeral=True)
            report: list[str] = []

            async def _get_or_create_role(role_name: str, color: discord.Color) -> discord.Role:
                existing_role = next((r for r in guild.roles if r.name.strip().lower() == role_name.lower()), None)
                if existing_role:
                    report.append(f"• Role `{existing_role.name}` (มีอยู่แล้ว)")
                    return existing_role
                created = await guild.create_role(
                    name=role_name,
                    color=color,
                    mentionable=True,
                    reason="D&D Bot Server Setup",
                )
                report.append(f"• ✨ สร้าง Role `{created.name}` สำเร็จ")
                return created

            try:
                dm_role = await _get_or_create_role("DM", discord.Color.gold())
                player_role = await _get_or_create_role("Player", discord.Color.teal())

                if dm_role not in interaction.user.roles:
                    try:
                        await interaction.user.add_roles(dm_role, reason="D&D Bot Setup: assign DM role")
                        report.append(f"• 🎭 มอบ Role `DM` ให้ {interaction.user.mention} เรียบร้อยแล้ว")
                    except discord.Forbidden:
                        report.append("• ℹ️ ไม่สามารถติด Role `DM` ให้อัตโนมัติได้ (กรุณาติดเองหรือเลื่อน Role บอทให้สูงกว่า `DM`)")

                category = next(
                    (c for c in guild.categories if c.name.strip().lower() == category_name.strip().lower()),
                    None,
                )
                if category:
                    report.append(f"• 📁 ใช้หมวดหมู่เดิม `{category.name}`")
                else:
                    category = await guild.create_category(name=category_name.strip(), reason="D&D Bot Server Setup")
                    report.append(f"• ✨ สร้างหมวดหมู่ `{category.name}` สำเร็จ")

                everyone = guild.default_role
                bot_allow = discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    embed_links=True,
                    attach_files=True,
                    read_message_history=True,
                    manage_messages=True,
                    connect=True,
                    speak=True,
                )
                dm_allow = discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    embed_links=True,
                    attach_files=True,
                    read_message_history=True,
                    manage_messages=True,
                    connect=True,
                    speak=True,
                )

                async def _ensure_text_channel(
                    ch_name: str,
                    topic: str,
                    overwrites: dict[discord.Role | discord.Member, discord.PermissionOverwrite],
                ) -> tuple[discord.TextChannel, bool]:
                    existing_ch = next(
                        (ch for ch in category.text_channels if ch.name.lower() == ch_name.lower()),
                        None,
                    )
                    if existing_ch:
                        await existing_ch.edit(overwrites=overwrites, topic=topic, reason="D&D Bot Sync Permissions")
                        report.append(f"• อัปเดตสิทธิ์ห้อง {existing_ch.mention}")
                        return existing_ch, False
                    created_ch = await guild.create_text_channel(
                        name=ch_name,
                        category=category,
                        topic=topic,
                        overwrites=overwrites,
                        reason="D&D Bot Server Setup",
                    )
                    report.append(f"• ✨ สร้างห้อง {created_ch.mention} สำเร็จ")
                    return created_ch, True

                rules_ch, rules_created = await _ensure_text_channel(
                    "rules-and-lore",
                    "กติกาเฉพาะแคมเปญ สุริยันดับใต้หุบผาคริสตัล และคู่มือคำสั่งบอท (อ่านอย่างเดียว)",
                    {
                        everyone: discord.PermissionOverwrite(view_channel=True, send_messages=False, read_message_history=True),
                        player_role: discord.PermissionOverwrite(view_channel=True, send_messages=False, read_message_history=True),
                        dm_role: dm_allow,
                        me: bot_allow,
                    },
                )
                if rules_created or repost_pins:
                    welcome_embed = build_player_lore_welcome_embed(self.content)
                    reg_map = self.content.get_map("regional") or {}
                    reg_img_rel = reg_map.get("image", "").strip()
                    reg_img_path = (
                        self.config.content_dir.resolve().parent / reg_img_rel
                        if reg_img_rel
                        else None
                    )
                    if reg_img_path and reg_img_path.exists():
                        map_file = discord.File(reg_img_path, filename=reg_img_path.name)
                        welcome_embed.set_image(url=f"attachment://{reg_img_path.name}")
                        m0 = await rules_ch.send(embed=welcome_embed, file=map_file)
                    else:
                        m0 = await rules_ch.send(embed=welcome_embed)
                    m1 = await rules_ch.send(embed=build_rules_embed(compact=False))
                    m2 = await rules_ch.send(embed=build_help_embed())
                    try:
                        await m0.pin()
                        await m1.pin()
                        await m2.pin()
                    except discord.Forbidden:
                        pass

                await _ensure_text_channel(
                    "aethel-varn-play",
                    "ห้องเล่นหลักแคมเปญ สุริยันดับใต้หุบผาคริสตัล — ใช้ /char_roster, /dm_start, /roll, /map, /rest ทั้งหมดในห้องนี้",
                    {
                        everyone: discord.PermissionOverwrite(view_channel=False),
                        player_role: discord.PermissionOverwrite(
                            view_channel=True,
                            send_messages=True,
                            read_message_history=True,
                            use_application_commands=True,
                        ),
                        dm_role: dm_allow,
                        me: bot_allow,
                    },
                )

                await _ensure_text_channel(
                    "bot-testing",
                    "ห้องทดลองคำสั่งบอทแยกเซฟต่างหาก ไม่กระทบห้องเล่นจริง",
                    {
                        everyone: discord.PermissionOverwrite(view_channel=False),
                        player_role: discord.PermissionOverwrite(view_channel=False),
                        dm_role: dm_allow,
                        me: bot_allow,
                    },
                )

                dm_ch, dm_created = await _ensure_text_channel(
                    "dm-screen",
                    "🔒 ห้องลับหลังฉากบัง DM — เก็บความลับ DM-only โพยห้อง R1-R6 และแอบทอยเต๋า",
                    {
                        everyone: discord.PermissionOverwrite(view_channel=False),
                        player_role: discord.PermissionOverwrite(view_channel=False),
                        dm_role: dm_allow,
                        me: bot_allow,
                    },
                )
                if dm_created or repost_pins:
                    s1 = await dm_ch.send(embed=build_dm_lore_embed("secrets", self.content))
                    s2 = await dm_ch.send(embed=build_dm_lore_embed("reliquary", self.content))
                    s3 = await dm_ch.send(embed=build_dm_lore_embed("contingencies", self.content))
                    try:
                        await s1.pin()
                        await s2.pin()
                        await s3.pin()
                    except discord.Forbidden:
                        pass

                voice_name = "โต๊ะผจญภัย"
                voice_overwrites = {
                    everyone: discord.PermissionOverwrite(view_channel=False),
                    player_role: discord.PermissionOverwrite(view_channel=True, connect=True, speak=True),
                    dm_role: dm_allow,
                    me: bot_allow,
                }
                existing_vc = next(
                    (vc for vc in category.voice_channels if vc.name == voice_name),
                    None,
                )
                if existing_vc:
                    await existing_vc.edit(overwrites=voice_overwrites, reason="D&D Bot Sync Permissions")
                    report.append(f"• อัปเดตสิทธิ์ห้องเสียง 🔊 `{existing_vc.name}`")
                else:
                    created_vc = await guild.create_voice_channel(
                        name=voice_name,
                        category=category,
                        overwrites=voice_overwrites,
                        reason="D&D Bot Server Setup",
                    )
                    report.append(f"• ✨ สร้างห้องเสียง 🔊 `{created_vc.name}` สำเร็จ")

            except discord.Forbidden as exc:
                await interaction.followup.send(
                    f"⚠️ บอทติดสิทธิ์ไม่เพียงพอระหว่างจัดห้อง: `{exc}`\n"
                    "กรุณาตรวจสอบว่า Role ของบอทอยู่เหนือ `DM`/`Player` และเปิดสิทธิ์ `Manage Channels` + `Manage Roles` แล้วครับ",
                    ephemeral=True,
                )
                return

            embed = discord.Embed(
                title="✅ จัดโครงสร้างเซิร์ฟเวอร์ D&D เรียบร้อยแล้ว!",
                description=truncate_text("\n".join(report), EMBED_DESC_MAX),
                color=discord.Color.green(),
            )
            embed.add_field(
                name="📌 ขั้นตอนต่อไป",
                value=(
                    "1. ใช้ `/dm_role member:@เพื่อน role:Player` เพื่อแจกสิทธิ์เข้าห้องเล่นและห้องเสียงให้เพื่อน\n"
                    "2. ลองเทสใน `#bot-testing` ด้วย `/dm_start` และ `/char_roster` ได้เลยครับ!"
                ),
                inline=False,
            )
            await interaction.followup.send(embed=embed, ephemeral=True)

        @self.tree.command(name="dm_cleanup_server", description="[Admin] ลบห้องทั้งหมดใต้หมวด Dungeon and Dragon พร้อมล้างเซฟ SQLite ในคำสั่งเดียว")
        @app_commands.describe(
            category_name="ชื่อหมวดหมู่ที่ต้องการเคลียร์ห้อง (ค่าเริ่มต้น: Dungeon and Dragon)",
            delete_category="True = ลบตัวหมวดหมู่ทิ้งด้วย | False = เก็บหมวดหมู่ว่างๆ ไว้ (ค่าเริ่มต้น)",
            delete_roles="True = ลบ Role DM และ Player ออกด้วย | False = เก็บ Role ไว้ (ค่าเริ่มต้น)",
        )
        async def dm_cleanup_server(
            interaction: discord.Interaction,
            category_name: str = "Dungeon and Dragon",
            delete_category: bool = False,
            delete_roles: bool = False,
        ) -> None:
            guild = interaction.guild
            if guild is None or not isinstance(interaction.user, discord.Member):
                await interaction.response.send_message("คำสั่งนี้ใช้ได้เฉพาะในเซิร์ฟเวอร์ Discord เท่านั้นครับ", ephemeral=True)
                return
            if not (interaction.user.guild_permissions.administrator or interaction.user.guild_permissions.manage_guild):
                await interaction.response.send_message(
                    "🔒 คำสั่ง `/dm_cleanup_server` จำกัดเฉพาะ **Server Admin** หรือผู้ที่มีสิทธิ์ **Manage Server** เท่านั้นครับ",
                    ephemeral=True,
                )
                return

            me = guild.me
            if not me.guild_permissions.manage_channels:
                await interaction.response.send_message("⚠️ บอทยังขาดสิทธิ์ `Manage Channels` ครับ", ephemeral=True)
                return
            if delete_roles and not me.guild_permissions.manage_roles:
                await interaction.response.send_message("⚠️ บอทยังขาดสิทธิ์ `Manage Roles` ครับ", ephemeral=True)
                return

            category = next(
                (c for c in guild.categories if c.name.strip().lower() == category_name.strip().lower()),
                None,
            )
            if category is None and not delete_roles:
                await interaction.response.send_message(
                    f"ℹ️ ไม่พบหมวดหมู่ `{category_name}` ในเซิร์ฟเวอร์นี้ครับ", ephemeral=True
                )
                return

            channels_to_delete = list(category.channels) if category else []
            ch_preview = ", ".join(f"`{ch.name}`" for ch in channels_to_delete) or "*(ไม่มีห้องย่อย)*"
            extra_flags: list[str] = []
            if delete_category and category:
                extra_flags.append(f"ลบหมวดหมู่ `{category.name}`")
            if delete_roles:
                extra_flags.append("ลบ Role `DM` และ `Player`")
            extra_text = f"\n• เพิ่มเติม: {', '.join(extra_flags)}" if extra_flags else ""

            async def _execute_cleanup(btn_inter: discord.Interaction) -> None:
                invoked_ch_id = btn_inter.channel_id
                await btn_inter.response.edit_message(
                    content=f"🧹 กำลังเคลียร์ห้องทั้งหมดใต้หมวด `{category_name}`...", view=None
                )

                deleted_names: list[str] = []
                errors: list[str] = []

                # Delete other channels first, and delete the channel where the command was invoked last
                ordered = sorted(channels_to_delete, key=lambda ch: ch.id == invoked_ch_id)
                for ch in ordered:
                    try:
                        self.db.delete_campaign(ch.id)
                        await ch.delete(reason=f"D&D Server Cleanup by {interaction.user}")
                        deleted_names.append(ch.name)
                    except discord.NotFound:
                        pass
                    except discord.Forbidden:
                        errors.append(f"ไม่มีสิทธิ์ลบ `{ch.name}`")

                if delete_category and category:
                    try:
                        await category.delete(reason=f"D&D Server Cleanup by {interaction.user}")
                        deleted_names.append(f"[หมวด {category.name}]")
                    except (discord.NotFound, discord.Forbidden):
                        errors.append(f"ลบหมวด `{category.name}` ไม่สำเร็จ")

                if delete_roles:
                    for rname in ("dm", "player"):
                        r = next((x for x in guild.roles if x.name.strip().lower() == rname), None)
                        if r:
                            try:
                                await r.delete(reason=f"D&D Server Cleanup by {interaction.user}")
                                deleted_names.append(f"[Role {r.name}]")
                            except (discord.NotFound, discord.Forbidden):
                                errors.append(f"ลบ Role `{r.name}` ไม่สำเร็จ (ตรวจสอบลำดับ Role ของบอท)")

                # Only send follow-up if the invoking channel still exists
                if not any(ch.id == invoked_ch_id for ch in channels_to_delete):
                    summary = f"✅ เคลียร์เรียบร้อยแล้ว ({len(deleted_names)} รายการ): {', '.join(f'`{n}`' for n in deleted_names) or 'ไม่มี'}"
                    if errors:
                        summary += "\n⚠️ พบข้อขัดข้อง: " + "; ".join(errors)
                    try:
                        await btn_inter.followup.send(summary, ephemeral=True)
                    except discord.HTTPException:
                        pass

            view = ConfirmActionView(
                owner_id=interaction.user.id,
                on_confirm=_execute_cleanup,
                confirm_label=f"ยืนยันเคลียร์ {len(channels_to_delete)} ห้อง",
            )
            await interaction.response.send_message(
                f"⚠️ **ยืนยันการเคลียร์ห้องทั้งหมดใต้หมวด `{category_name}`?**\n"
                f"• ห้องที่จะถูกลบ ({len(channels_to_delete)} ห้อง): {truncate_text(ch_preview, 700)}\n"
                f"• เซฟแคมเปญ ตัวละคร และประวัติ SQLite ของห้องเหล่านี้จะถูกล้างออกด้วย{extra_text}",
                view=view,
                ephemeral=True,
            )

        @self.tree.command(name="dm_campaign_room", description="[DM/Admin] สร้างห้องแคมเปญใหม่, Archive ห้องที่เล่นจบเป็นอ่านอย่างเดียว, หรือลบห้องพร้อมล้างเซฟ")
        @app_commands.describe(
            action="create = สร้างห้องแคมเปญใหม่ | archive = ล็อกเป็นอ่านอย่างเดียว | delete = ลบห้อง + ล้างเซฟ",
            room_name="ชื่อห้องใหม่ (ใช้เมื่อเลือก action: create เช่น campaign-2-dragon-heist)",
            channel="ห้องเป้าหมายสำหรับ archive/delete (เว้นว่าง = ห้องที่กดคำสั่งอยู่)",
            category_name="ชื่อหมวดหมู่สำหรับสร้างห้องใหม่ (ค่าเริ่มต้น: Dungeon and Dragon)",
        )
        @app_commands.choices(
            action=[
                app_commands.Choice(name="✨ สร้างห้องแคมเปญใหม่ (Create)", value="create"),
                app_commands.Choice(name="📦 เก็บเข้ากรุอ่านอย่างเดียว (Archive)", value="archive"),
                app_commands.Choice(name="🗑️ ลบห้องและล้างเซฟในฐานข้อมูล (Delete)", value="delete"),
            ]
        )
        async def dm_campaign_room(
            interaction: discord.Interaction,
            action: str,
            room_name: str = "",
            channel: discord.TextChannel | None = None,
            category_name: str = "Dungeon and Dragon",
        ) -> None:
            guild = interaction.guild
            if guild is None:
                await interaction.response.send_message("คำสั่งนี้ใช้ได้เฉพาะในเซิร์ฟเวอร์ Discord เท่านั้นครับ", ephemeral=True)
                return
            if not is_dm_or_admin(interaction):
                await interaction.response.send_message(
                    "🔒 คำสั่งนี้จำกัดเฉพาะ **Admin** หรือผู้ที่มี Role **`DM`** เท่านั้นครับ", ephemeral=True
                )
                return
            if not guild.me.guild_permissions.manage_channels:
                await interaction.response.send_message(
                    "⚠️ บอทยังไม่มีสิทธิ์ `Manage Channels` ในเซิร์ฟเวอร์นี้ครับ", ephemeral=True
                )
                return

            dm_role = next((r for r in guild.roles if r.name.strip().lower() == "dm"), None)
            player_role = next((r for r in guild.roles if r.name.strip().lower() == "player"), None)

            if action == "create":
                clean_name = room_name.strip().lower().replace(" ", "-")
                if not clean_name:
                    await interaction.response.send_message(
                        "กรุณาระบุ `room_name` สำหรับห้องแคมเปญใหม่ เช่น `campaign-2` ครับ", ephemeral=True
                    )
                    return
                category = next(
                    (c for c in guild.categories if c.name.strip().lower() == category_name.strip().lower()),
                    None,
                )
                overwrites: dict[discord.Role | discord.Member, discord.PermissionOverwrite] = {
                    guild.default_role: discord.PermissionOverwrite(view_channel=False),
                    guild.me: discord.PermissionOverwrite(
                        view_channel=True,
                        send_messages=True,
                        embed_links=True,
                        attach_files=True,
                        read_message_history=True,
                        manage_messages=True,
                    ),
                }
                if player_role:
                    overwrites[player_role] = discord.PermissionOverwrite(
                        view_channel=True,
                        send_messages=True,
                        read_message_history=True,
                        use_application_commands=True,
                    )
                if dm_role:
                    overwrites[dm_role] = discord.PermissionOverwrite(
                        view_channel=True,
                        send_messages=True,
                        embed_links=True,
                        attach_files=True,
                        read_message_history=True,
                        manage_messages=True,
                    )
                try:
                    created = await guild.create_text_channel(
                        name=clean_name,
                        category=category,
                        topic="ห้องแคมเปญ D&D — เซฟและตัวละครแยกอิสระสำหรับห้องนี้",
                        overwrites=overwrites,
                        reason=f"New D&D campaign room by {interaction.user}",
                    )
                except discord.Forbidden:
                    await interaction.response.send_message("⚠️ บอทไม่มีสิทธิ์สร้างห้องในหมวดหมู่นี้ครับ", ephemeral=True)
                    return
                await interaction.response.send_message(
                    f"✨ สร้างห้องแคมเปญใหม่ {created.mention} เรียบร้อยแล้ว! เข้าไปพิมพ์ `/dm_start` และ `/char_roster` ในห้องใหม่ได้เลยครับ"
                )
                return

            target_ch = channel or (interaction.channel if isinstance(interaction.channel, discord.TextChannel) else None)
            if target_ch is None:
                await interaction.response.send_message("กรุณาระบุ `channel` ที่ต้องการดำเนินการครับ", ephemeral=True)
                return

            if action == "archive":
                archived_name = target_ch.name if target_ch.name.startswith("archived-") else f"archived-{target_ch.name}"
                overwrites = dict(target_ch.overwrites)
                if player_role:
                    overwrites[player_role] = discord.PermissionOverwrite(
                        view_channel=True, send_messages=False, read_message_history=True
                    )
                overwrites[guild.default_role] = discord.PermissionOverwrite(view_channel=False)
                try:
                    await target_ch.edit(
                        name=archived_name[:100],
                        overwrites=overwrites,
                        topic=f"📦 [ARCHIVED] {target_ch.topic or 'แคมเปญที่จบแล้ว — อ่านได้อย่างเดียว'}",
                        reason=f"Archived campaign room by {interaction.user}",
                    )
                    self.db.set_auto_listen(target_ch.id, False)
                except discord.Forbidden:
                    await interaction.response.send_message("⚠️ บอทไม่มีสิทธิ์แก้ไขห้องนี้ครับ", ephemeral=True)
                    return
                await interaction.response.send_message(
                    f"📦 เก็บห้อง {target_ch.mention} เข้ากรุเป็นแบบ **อ่านอย่างเดียว** และปิด Auto-DM เรียบร้อยแล้วครับ!"
                )
                return

            # action == "delete" -> require confirmation button!
            async def _confirm_delete(btn_inter: discord.Interaction) -> None:
                ch_name = target_ch.name
                ch_id = target_ch.id
                await btn_inter.response.edit_message(content=f"🗑️ กำลังลบห้อง `#{ch_name}` และล้างเซฟในฐานข้อมูล...", view=None)
                try:
                    self.db.delete_campaign(ch_id)
                    await target_ch.delete(reason=f"Deleted campaign room by {interaction.user}")
                except discord.Forbidden:
                    await btn_inter.followup.send("⚠️ บอทไม่มีสิทธิ์ลบห้องนี้ครับ", ephemeral=True)

            view = ConfirmActionView(
                owner_id=interaction.user.id,
                on_confirm=_confirm_delete,
                confirm_label=f"ยืนยันลบ #{target_ch.name}",
            )
            await interaction.response.send_message(
                f"⚠️ **คำเตือน!** คุณกำลังจะลบห้อง {target_ch.mention} **อย่างถาวร** พร้อมล้างเซฟแคมเปญ ตัวละคร และประวัติทั้งหมดของห้องนี้ใน SQLite!\n"
                "*(หากแค่อยากเก็บประวัติไว้อ่าน แนะนำใช้ `action: Archive` แทนครับ)*",
                view=view,
                ephemeral=True,
            )

        @self.tree.command(name="dm_role", description="[DM/Admin] แจกหรือถอด Role 'Player' หรือ 'DM' ให้เพื่อนในเซิร์ฟเวอร์")
        @app_commands.describe(
            member="เลือกสมาชิกในเซิร์ฟเวอร์",
            role="เลือก Role (Player สำหรับผู้เล่น หรือ DM สำหรับผู้คุมเกม)",
            action="add = มอบ Role | remove = ถอด Role",
        )
        @app_commands.choices(
            role=[
                app_commands.Choice(name="Player (ผู้เล่น • เข้าห้องเล่นและห้องเสียงได้)", value="Player"),
                app_commands.Choice(name="DM (ผู้คุมเกม • เข้า #dm-screen และใช้คำสั่ง DM ได้)", value="DM"),
            ],
            action=[
                app_commands.Choice(name="มอบ Role (Add)", value="add"),
                app_commands.Choice(name="ถอด Role (Remove)", value="remove"),
            ],
        )
        async def dm_role_cmd(
            interaction: discord.Interaction,
            member: discord.Member,
            role: str = "Player",
            action: str = "add",
        ) -> None:
            guild = interaction.guild
            if guild is None:
                await interaction.response.send_message("คำสั่งนี้ใช้ได้เฉพาะในเซิร์ฟเวอร์ Discord เท่านั้นครับ", ephemeral=True)
                return
            if not is_dm_or_admin(interaction):
                await interaction.response.send_message(
                    "🔒 คำสั่งนี้จำกัดเฉพาะ **Admin** หรือผู้ที่มี Role **`DM`** เท่านั้นครับ", ephemeral=True
                )
                return
            target_role = next((r for r in guild.roles if r.name.strip().lower() == role.lower()), None)
            if not target_role:
                await interaction.response.send_message(
                    f"⚠️ ยังไม่พบ Role `{role}` ในเซิร์ฟเวอร์ครับ รัน `/dm_setup_server` ก่อนได้เลย!", ephemeral=True
                )
                return
            try:
                if action == "remove":
                    await member.remove_roles(target_role, reason=f"Removed by {interaction.user}")
                    await interaction.response.send_message(f"✅ ถอด Role **`{target_role.name}`** จาก {member.mention} แล้ว", ephemeral=True)
                else:
                    await member.add_roles(target_role, reason=f"Assigned by {interaction.user}")
                    await interaction.response.send_message(f"✅ มอบ Role **`{target_role.name}`** ให้ {member.mention} เรียบร้อยแล้ว!", ephemeral=True)
            except discord.Forbidden:
                await interaction.response.send_message(
                    "⚠️ บอทไม่มีสิทธิ์แก้ Role นี้ครับ (กรุณาเลื่อน Role ของบอทให้อยู่เหนือ `DM`/`Player` ใน Server Settings)",
                    ephemeral=True,
                )

        @self.tree.command(name="dm_lore", description="[DM/Admin] เปิดโพยลับหลังฉากบัง DM (ดึงสดจาก content/ เห็นเฉพาะ DM คนเดียว)")
        @app_commands.describe(section="เลือกหมวดโพย DM ที่ต้องการดู")
        @app_commands.choices(
            section=[
                app_commands.Choice(name="🗝️ ความลับเบื้องหลังทั้ง 3 ข้อ & โครงเรื่อง 4 องก์", value="secrets"),
                app_commands.Choice(name="🧑 โพย NPC บุคลิก วิธีพูด และความลับ", value="npcs"),
                app_commands.Choice(name="⚱️ โพยดันเจี้ยน Act I: สุสานใต้โบสถ์แสงจาง [R1-R6]", value="reliquary"),
                app_commands.Choice(name="👹 Stat มอนสเตอร์ บอส & ตารางราคากลาง (GP)", value="monsters"),
                app_commands.Choice(name="🚨 โพย Fail-Forward, สเกลบอส Act IV & Soft-TPK", value="contingencies"),
            ]
        )
        async def dm_lore_cmd(interaction: discord.Interaction, section: str = "secrets") -> None:
            if not is_dm_or_admin(interaction):
                await interaction.response.send_message(
                    "🔒 โพยนี้จำกัดเฉพาะ **Admin** หรือผู้ที่มี Role **`DM`** เท่านั้นครับ (กันสปอยล์ผู้เล่น!)",
                    ephemeral=True,
                )
                return
            embed = build_dm_lore_embed(section, self.content)
            await interaction.response.send_message(embed=embed, ephemeral=True)

        @self.tree.command(name="dm_start", description="[DM/Admin] เริ่มหรือรีเซ็ตแคมเปญใหม่ (รองรับทั้งโหมด AI DM และ Human DM เอง)")
        @app_commands.describe(
            human_dm="True = คุณเป็น DM เล่าเรื่องเอง (ไม่เรียก AI) | False = ให้ AI DM เล่าฉากเปิดเรื่อง",
            keep_characters="เก็บตัวละครที่สร้างไว้ในห้องนี้ต่อหรือไม่ (ค่าเริ่มต้น: เก็บไว้)",
        )
        async def dm_start(
            interaction: discord.Interaction,
            human_dm: bool = False,
            keep_characters: bool = True,
        ) -> None:
            if interaction.channel_id is None:
                return
            if not is_dm_or_admin(interaction):
                await interaction.response.send_message(
                    "🔒 คำสั่งนี้จำกัดเฉพาะ **Admin** หรือผู้ที่มี Role **`DM`** เท่านั้นครับ", ephemeral=True
                )
                return

            channel_id = interaction.channel_id

            async def _execute_start(target_interaction: discord.Interaction, from_button: bool = False) -> None:
                rules_embed = build_rules_embed(compact=True)

                if human_dm:
                    self.content = load_game_content(self.config.content_dir)
                    self.engine.reload_content(self.content)
                    camp = self.engine.start_campaign_human_dm(channel_id, keep_characters=keep_characters)
                    intro_msg = (
                        f"🎭 **เริ่มแคมเปญ `{camp.title}` (โหมด Human DM — ผู้คุมเกม: {interaction.user.mention})**\n"
                        f"• 📍 จุดเริ่มต้น: **{camp.location}** | 🕰️ วันที่ {camp.day} เวลา {camp.hour:02d}:00 น.\n"
                        f"• 🏮 แสงตะเกียงเริ่มต้น: **{camp.lantern_hours} ชม.** | 🌑 Eclipse Clock: **0/10**\n"
                        "*(ใช้ `/char_roster` เลือกตัวละคร, `/map` ดูแผนที่, และ DM ใช้ `/dm_state`, `/dm_xp`, `/dm_mist`, `/dm_assist` คุมเกมได้เลย!)*"
                    )
                    if from_button:
                        await target_interaction.response.edit_message(content="✅ รีเซ็ตและเริ่มแคมเปญโหมด Human DM แล้ว!", view=None)
                        if target_interaction.channel is not None:
                            await target_interaction.channel.send(content=intro_msg, embed=rules_embed)
                    else:
                        await target_interaction.response.send_message(content=intro_msg, embed=rules_embed)
                    return

                if from_button:
                    await target_interaction.response.edit_message(content="⏳ กำลังเริ่มแคมเปญใหม่และสร้างฉากเปิด...", view=None)
                else:
                    await target_interaction.response.defer(thinking=True)
                lock = self._channel_locks[channel_id]
                async with lock:
                    try:
                        self.content = load_game_content(self.config.content_dir)
                        self.engine.reload_content(self.content)
                        result = await asyncio.to_thread(
                            self.engine.start_campaign,
                            channel_id,
                            keep_characters,
                        )
                    except Exception as exc:
                        logger.exception("dm_start failed")
                        await target_interaction.followup.send(f"⚠️ เริ่มแคมเปญไม่สำเร็จ: `{exc}`")
                        return
                    if from_button and target_interaction.channel is not None:
                        await target_interaction.channel.send(embed=rules_embed)
                        await self._send_turn_result_to_channel(target_interaction.channel, result)
                    else:
                        await target_interaction.followup.send(embed=rules_embed)
                        await self._send_turn_result_followup(target_interaction, result)

            existing = self.db.get_campaign(channel_id)
            if existing and (existing.turn_count > 0 or existing.clues or existing.eclipse_clock > 0):
                char_note = "เก็บตัวละครไว้" if keep_characters else "**ลบตัวละครทั้งหมดด้วย**"
                mode_note = "โหมด Human DM" if human_dm else "โหมด AI DM"
                view = ConfirmActionView(
                    owner_id=interaction.user.id,
                    on_confirm=lambda btn_inter: _execute_start(btn_inter, from_button=True),
                    confirm_label="ยืนยันรีเซ็ตแคมเปญ",
                )
                await interaction.response.send_message(
                    f"⚠️ ห้องนี้มีแคมเปญ **{existing.title}** กำลังเล่นอยู่แล้ว!\n"
                    f"การกดยืนยันจะรีเซ็ตประวัติ Eclipse Clock, ตะเกียง, ชื่อเสียง และเบาะแสทั้งหมดแล้วเริ่มใหม่ใน **{mode_note}** ({char_note})",
                    view=view,
                    ephemeral=True,
                )
                return

            await _execute_start(interaction, from_button=False)

        @self.tree.command(name="rules", description="ดูกติกาเฉพาะแคมเปญ สุริยันดับใต้หุบผาคริสตัล (Eclipse Clock, Ash-Taint, ตะเกียง, 3 ฝ่าย)")
        @app_commands.describe(public="True = โพสต์ลงห้องรวมให้ทุกคนดู | False = เห็นเฉพาะคุณคนเดียว (ค่าเริ่มต้น)")
        async def rules_cmd(interaction: discord.Interaction, public: bool = False) -> None:
            await interaction.response.send_message(embed=build_rules_embed(compact=False), ephemeral=not public)

        @self.tree.command(name="help", description="ดูคู่มือคำสั่งทั้งหมดของบอท (Player / Human DM / AI DM)")
        @app_commands.describe(public="True = โพสต์ลงห้องรวมให้ทุกคนดู | False = เห็นเฉพาะคุณคนเดียว (ค่าเริ่มต้น)")
        async def help_cmd(interaction: discord.Interaction, public: bool = False) -> None:
            await interaction.response.send_message(embed=build_help_embed(), ephemeral=not public)

        @self.tree.command(name="dm_xp", description="[DM/Admin] แจก XP ให้ทั้งปาร์ตี้หรือตัวละครเฉพาะคน พร้อมแจ้งเตือนคนที่พร้อมเลเวลอัป")
        @app_commands.describe(
            amount="จำนวน XP ที่ต้องการแจก เช่น 150 หรือ 300",
            target="ใส่ 'all' เพื่อแจกทั้งปาร์ตี้ หรือใส่ชื่อตัวละครเฉพาะคน",
            reason="เหตุผล เช่น 'เคลียร์สุสานใต้โบสถ์แสงจางสำเร็จ'",
        )
        async def dm_xp(
            interaction: discord.Interaction,
            amount: app_commands.Range[int, 1, 50000],
            target: str = "all",
            reason: str = "",
        ) -> None:
            if interaction.channel_id is None:
                return
            if not is_dm_or_admin(interaction):
                await interaction.response.send_message(
                    "🔒 คำสั่งนี้จำกัดเฉพาะ **Admin** หรือผู้ที่มี Role **`DM`** เท่านั้นครับ", ephemeral=True
                )
                return
            try:
                updated_list = self.db.award_xp(interaction.channel_id, target, amount)
            except KeyError as exc:
                await interaction.response.send_message(f"⚠️ {exc}", ephemeral=True)
                return
            if not updated_list:
                await interaction.response.send_message("ยังไม่มีตัวละครในห้องนี้ครับ", ephemeral=True)
                return
            ready = [
                c.name
                for c, _, new_xp in updated_list
                if c.level + 1 <= self.content.max_level and new_xp >= self.content.xp_threshold(c.level + 1)
            ]
            suffix = f" ({reason})" if reason else ""
            lines = [
                f"⭐ แจก **+{amount} XP**{suffix} เรียบร้อยแล้ว!"
                if len(updated_list) > 1
                else f"⭐ **{updated_list[0][0].name}** ได้รับ **+{amount} XP** (รวม `{updated_list[0][2]} XP`){suffix}"
            ]
            if ready:
                lines.append(f"🆙 พร้อมเลเวลอัปแล้ว: **{', '.join(ready)}** — กด `/char_levelup` ได้เลย!")
            await interaction.response.send_message("\n".join(lines))

        @self.tree.command(name="dm_clue", description="[DM/Admin] บันทึกเบาะแสสำคัญลงบอร์ด /clues หรือตั้งค่า World Flag ของแคมเปญ")
        @app_commands.describe(
            clue="ข้อความเบาะแสที่ปาร์ตี้ค้นพบ (ไม่บังคับหากตั้งเฉพาะ flag)",
            flag_key="ชื่อคีย์ World Flag เช่น prism_core_status, wickend_sanctuary",
            flag_value="ค่า World Flag เช่น cracked, lost, intact",
        )
        async def dm_clue(
            interaction: discord.Interaction,
            clue: str | None = None,
            flag_key: str | None = None,
            flag_value: str | None = None,
        ) -> None:
            if interaction.channel_id is None:
                return
            if not is_dm_or_admin(interaction):
                await interaction.response.send_message(
                    "🔒 คำสั่งนี้จำกัดเฉพาะ **Admin** หรือผู้ที่มี Role **`DM`** เท่านั้นครับ", ephemeral=True
                )
                return
            if not clue and not flag_key:
                await interaction.response.send_message("กรุณาระบุ `clue` หรือ `flag_key` อย่างน้อย 1 อย่างครับ", ephemeral=True)
                return
            lines: list[str] = []
            try:
                if clue and clue.strip():
                    _, added = self.db.add_clue(interaction.channel_id, clue)
                    lines.append(f"🔎 บันทึกเบาะแสลง `/clues` แล้ว: **{clue.strip()}**" if added else f"🔎 เบาะแสนี้มีอยู่แล้วใน `/clues`")
                if flag_key and flag_key.strip():
                    val = (flag_value or "true").strip()
                    self.db.set_world_flag(interaction.channel_id, flag_key, val)
                    lines.append(f"🚩 ตั้งค่า World Flag: `{flag_key.strip()}` = **{val}**")
            except ValueError as exc:
                await interaction.response.send_message(f"⚠️ {exc}", ephemeral=True)
                return
            await interaction.response.send_message("\n".join(lines))

        @self.tree.command(name="dm_mist", description="[DM/Admin] สุ่มตารางเหตุการณ์กลางคืน/ในหมอกเถ้า 1d8 ทันที")
        @app_commands.describe(secret="True = เห็นเฉพาะ DM หลังฉากบัง (ค่าเริ่มต้น) | False = ประกาศให้ทุกคนในห้องเห็น")
        async def dm_mist(interaction: discord.Interaction, secret: bool = True) -> None:
            if not is_dm_or_admin(interaction):
                await interaction.response.send_message(
                    "🔒 คำสั่งนี้จำกัดเฉพาะ **Admin** หรือผู้ที่มี Role **`DM`** เท่านั้นครับ", ephemeral=True
                )
                return
            res = roll_dice("1d8")
            event_text = self.content.mist_encounter(res.total)
            embed = discord.Embed(
                title=f"🌫️ สุ่มเหตุการณ์ในหมอกเถ้า (`1d8` = {res.total})",
                description=event_text,
                color=discord.Color.dark_purple(),
            )
            await interaction.response.send_message(embed=embed, ephemeral=secret)

        @self.tree.command(name="dm_assist", description="[DM/Admin] แอบปรึกษา AI Co-DM หลังฉากบัง (เห็นเฉพาะ DM คนเดียว ไม่บันทึกเข้าแชทผู้เล่น)")
        @app_commands.describe(question="คำถามหรือสถานการณ์ที่อยากให้ AI ช่วยคิด เช่น บทพูด NPC หรือวิธีรับมือผู้เล่นฉีกบท")
        async def dm_assist(interaction: discord.Interaction, question: str) -> None:
            if interaction.channel_id is None:
                return
            if not is_dm_or_admin(interaction):
                await interaction.response.send_message(
                    "🔒 คำสั่งนี้จำกัดเฉพาะ **Admin** หรือผู้ที่มี Role **`DM`** เท่านั้นครับ", ephemeral=True
                )
                return
            await interaction.response.defer(thinking=True, ephemeral=True)
            try:
                advice = await asyncio.to_thread(self.engine.assist_dm, interaction.channel_id, question)
            except Exception as exc:
                await interaction.followup.send(f"⚠️ ผู้ช่วย AI ตอบไม่ได้: `{exc}`", ephemeral=True)
                return
            embed = discord.Embed(
                title="🧠 ข้อเสนอแนะหลังฉากบัง DM (Co-DM)",
                description=truncate_text(advice, limit=EMBED_DESC_MAX),
                color=discord.Color.dark_teal(),
            )
            await interaction.followup.send(embed=embed, ephemeral=True)

        @self.tree.command(name="dm_whisper", description="กระซิบส่งการกระทำลับให้ AI DM (คำตอบจะเห็นเฉพาะคุณคนเดียวในห้องรวม)")
        @app_commands.describe(secret_action="สิ่งที่ตัวละครของคุณแอบทำหรือแอบตรวจสอบโดยไม่ให้เพื่อนเห็น")
        async def dm_whisper(interaction: discord.Interaction, secret_action: str) -> None:
            if interaction.channel_id is None:
                return
            await interaction.response.defer(thinking=True, ephemeral=True)
            speaker = self._resolve_speaker_name(interaction.channel_id, interaction.user)
            lock = self._channel_locks[interaction.channel_id]
            async with lock:
                try:
                    result = await asyncio.to_thread(
                        self.engine.handle_whisper_action,
                        interaction.channel_id,
                        speaker,
                        secret_action,
                    )
                except Exception as exc:
                    await interaction.followup.send(f"⚠️ ส่งกระซิบลับไม่สำเร็จ: `{exc}`", ephemeral=True)
                    return
                chunks = split_discord_message(result.narrative)
                for idx, chunk in enumerate(chunks):
                    embed = build_tool_events_embed(result.tool_events) if (idx == len(chunks) - 1 and result.tool_events) else None
                    if embed:
                        await interaction.followup.send(content=f"🤫 *(เฉพาะคุณเห็น)*\n{chunk}", embed=embed, ephemeral=True)
                    else:
                        await interaction.followup.send(content=f"🤫 *(เฉพาะคุณเห็น)*\n{chunk}", ephemeral=True)

        @self.tree.command(name="dm_action", description="ส่งการกระทำหรือคำพูดของตัวละครให้ AI Dungeon Master")
        @app_commands.describe(action="สิ่งที่ตัวละครของคุณต้องการทำหรือพูด")
        async def dm_action(interaction: discord.Interaction, action: str) -> None:
            if interaction.channel_id is None:
                return
            await interaction.response.defer(thinking=True)
            speaker = self._resolve_speaker_name(interaction.channel_id, interaction.user)
            lock = self._channel_locks[interaction.channel_id]
            async with lock:
                try:
                    result = await asyncio.to_thread(
                        self.engine.handle_player_action,
                        interaction.channel_id,
                        speaker,
                        action,
                    )
                except Exception as exc:
                    logger.exception("dm_action failed")
                    await interaction.followup.send(f"⚠️ AI DM ตอบกลับไม่ได้: `{exc}`")
                    return
                await self._send_turn_result_followup(interaction, result)

        @self.tree.command(name="dm_mode", description="[DM/Admin] เปิด/ปิดโหมดให้บอทตอบข้อความในห้องนี้อัตโนมัติ (พิมพ์ // เพื่อคุย OOC)")
        @app_commands.describe(auto_listen="เปิด (True) เพื่อให้บอทอ่านทุกข้อความในห้องนี้เป็น RP")
        async def dm_mode(interaction: discord.Interaction, auto_listen: bool) -> None:
            if interaction.channel_id is None:
                return
            if not is_dm_or_admin(interaction):
                await interaction.response.send_message(
                    "🔒 คำสั่งนี้จำกัดเฉพาะ **Admin** หรือผู้ที่มี Role **`DM`** เท่านั้นครับ", ephemeral=True
                )
                return
            self.db.set_auto_listen(interaction.channel_id, auto_listen)
            if auto_listen:
                await interaction.response.send_message(
                    "🟢 เปิดโหมด **Auto-DM** สำหรับห้องนี้แล้ว! พิมพ์เล่น RP ได้เลย (ถ้าจะคุยกันนอกเกมให้พิมพ์ `//` นำหน้า)"
                )
            else:
                await interaction.response.send_message(
                    "⚪ ปิดโหมด **Auto-DM** แล้ว (ใช้ `/dm_action` หรือแท็กชื่อบอทเมื่อต้องการให้ DM ตอบ)"
                )

        @self.tree.command(name="dm_reload", description="[DM/Admin] โหลดไฟล์เนื้อเรื่อง ตัวละคร ตารางเลเวล และแผนที่จาก content/ ใหม่ทันที")
        async def dm_reload(interaction: discord.Interaction) -> None:
            if not is_dm_or_admin(interaction):
                await interaction.response.send_message(
                    "🔒 คำสั่งนี้จำกัดเฉพาะ **Admin** หรือผู้ที่มี Role **`DM`** เท่านั้นครับ", ephemeral=True
                )
                return
            try:
                self.content = load_game_content(self.config.content_dir)
                self.engine.reload_content(self.content)
            except Exception as exc:
                await interaction.response.send_message(f"⚠️ โหลดไฟล์ใน `content/` ไม่สำเร็จ: `{exc}`")
                return
            await interaction.response.send_message(
                f"🔄 โหลดไฟล์เกมดีไซน์ใหม่เรียบร้อยแล้ว!\n"
                f"• แคมเปญ: **{self.content.campaign_title}**\n"
                f"• ตัวละครเริ่มต้น (Presets): {len(self.content.starter_characters)} ตัว\n"
                f"• NPC ที่โหลด: {len(self.content.npcs.get('npcs', []))} ตัว\n"
                f"• แผนที่พร้อมใช้: {len(self.content.maps.get('maps', {}))} แผนที่"
            )

        @self.tree.command(name="dm_undo", description="[DM/Admin] ย้อนกลับลบเทิร์นล่าสุดของ AI DM (กรณี AI ตอบพลาดหรือสปอยล์)")
        async def dm_undo(interaction: discord.Interaction) -> None:
            if interaction.channel_id is None:
                return
            if not is_dm_or_admin(interaction):
                await interaction.response.send_message(
                    "🔒 คำสั่งนี้จำกัดเฉพาะ **Admin** หรือผู้ที่มี Role **`DM`** เท่านั้นครับ", ephemeral=True
                )
                return
            removed = self.db.undo_last_turn(interaction.channel_id)
            if removed == 0:
                await interaction.response.send_message("ยังไม่มีประวัติเทิร์นให้ย้อนกลับครับ", ephemeral=True)
                return
            await interaction.response.send_message(
                f"⏪ ย้อนกลับเทิร์นล่าสุดเรียบร้อยแล้ว (ลบข้อความออกจากความจำ DM จำนวน {removed} รายการ)"
            )

        @self.tree.command(name="dm_state", description="[DM/Admin] ปรับแก้สถานะโลกโดยตรง (Eclipse Clock, ตะเกียง, ชื่อเสียงฝ่าย, วัน/เวลา, ฉาก)")
        @app_commands.describe(
            eclipse_clock="ตั้งค่า Eclipse Clock (0-10)",
            lantern_hours="ตั้งชั่วโมงแสงตะเกียงอำพัน (0-48)",
            faction="เลือกฝ่ายที่ต้องการปรับชื่อเสียง",
            faction_delta="ค่าชื่อเสียงที่เพิ่ม/ลด (-3 ถึง +3)",
            location="ชื่อสถานที่ใหม่",
            day="วันที่ในเกม",
            hour="ชั่วโมงในเกม (0-23)",
        )
        @app_commands.choices(
            faction=[
                app_commands.Choice(name="ภาคีผู้เฝ้าสุริยัน (Sun-Wardens)", value="ภาคีผู้เฝ้าสุริยัน"),
                app_commands.Choice(name="สหภาพโคมไฟ (Lantern Guild)", value="สหภาพโคมไฟ"),
                app_commands.Choice(name="กลุ่มผู้กระซิบในกระจก (Mirror-Bound)", value="กลุ่มผู้กระซิบในกระจก"),
            ]
        )
        async def dm_state(
            interaction: discord.Interaction,
            eclipse_clock: app_commands.Range[int, 0, 10] | None = None,
            lantern_hours: app_commands.Range[int, 0, 48] | None = None,
            faction: str | None = None,
            faction_delta: app_commands.Range[int, -6, 6] | None = None,
            location: str | None = None,
            day: app_commands.Range[int, 1, 999] | None = None,
            hour: app_commands.Range[int, 0, 23] | None = None,
        ) -> None:
            if interaction.channel_id is None:
                return
            if not is_dm_or_admin(interaction):
                await interaction.response.send_message(
                    "🔒 คำสั่งนี้จำกัดเฉพาะ **Admin** หรือผู้ที่มี Role **`DM`** เท่านั้นครับ", ephemeral=True
                )
                return

            camp = self.db.set_campaign_state_override(
                interaction.channel_id,
                eclipse_clock=eclipse_clock,
                lantern_hours=lantern_hours,
                location=location,
                day=day,
                hour=hour,
            )
            notes = [
                f"🗺️ สถานที่: **{camp.location}** | 🕰️ วันที่ {camp.day} เวลา {camp.hour:02d}:00 น.",
                f"🌑 Eclipse Clock: **{camp.eclipse_clock}/10** | 🏮 ตะเกียง: **{camp.lantern_hours} ชม.**",
            ]
            if faction and faction_delta is not None:
                fname, old_r, new_r = self.db.update_faction_reputation(interaction.channel_id, faction, faction_delta)
                notes.append(f"⚖️ ชื่อเสียง **{fname}**: `{old_r:+d}` → **`{new_r:+d}`**")
            await interaction.response.send_message("🛠️ **อัปเดตสถานะแคมเปญแล้ว:**\n" + "\n".join(notes))

        @self.tree.command(name="dm_char_edit", description="[DM/Admin] แก้ไขค่า HP, AC, XP, ทอง, Ash-Taint, สถานะผิดปกติ หรือไอเทมของตัวละครโดยตรง")
        @app_commands.describe(
            character_name="ชื่อตัวละครที่ต้องการแก้",
            hp="ตั้งค่า HP ใหม่",
            ac="ตั้งค่า AC ใหม่",
            xp="ตั้งค่า XP ใหม่",
            gold="ตั้งจำนวนทอง (GP) ใหม่",
            ash_taint="ตั้งค่าระดับ Ash-Taint (0-5)",
            add_condition="เพิ่มสถานะผิดปกติ เช่น Blinded, Frightened, Poisoned",
            remove_condition="ลบสถานะผิดปกติ (หรือพิมพ์ all เพื่อล้างทั้งหมด)",
            add_item="เพิ่มไอเทม (1 ชิ้น)",
            remove_item="ลบไอเทม (1 ชิ้น)",
        )
        async def dm_char_edit(
            interaction: discord.Interaction,
            character_name: str,
            hp: app_commands.Range[int, 0, 500] | None = None,
            ac: app_commands.Range[int, 1, 40] | None = None,
            xp: app_commands.Range[int, 0, 100000] | None = None,
            gold: app_commands.Range[int, 0, 100000] | None = None,
            ash_taint: app_commands.Range[int, 0, 5] | None = None,
            add_condition: str | None = None,
            remove_condition: str | None = None,
            add_item: str | None = None,
            remove_item: str | None = None,
        ) -> None:
            if interaction.channel_id is None:
                return
            if not is_dm_or_admin(interaction):
                await interaction.response.send_message(
                    "🔒 คำสั่งนี้จำกัดเฉพาะ **Admin** หรือผู้ที่มี Role **`DM`** เท่านั้นครับ", ephemeral=True
                )
                return
            try:
                char = self.db.edit_character_override(
                    interaction.channel_id,
                    character_name,
                    hp=hp,
                    ac=ac,
                    xp=xp,
                    gold=gold,
                    ash_taint=ash_taint,
                )
                if add_condition and add_condition.strip():
                    char, _ = self.db.update_character_condition(interaction.channel_id, char.name, add_condition.strip(), "add")
                if remove_condition and remove_condition.strip():
                    act = "clear" if remove_condition.strip().lower() == "all" else "remove"
                    char, _ = self.db.update_character_condition(interaction.channel_id, char.name, remove_condition.strip(), act)
                if add_item and add_item.strip():
                    char, _ = self.db.modify_inventory(interaction.channel_id, char.name, add_item.strip(), +1)
                if remove_item and remove_item.strip():
                    char, _ = self.db.modify_inventory(interaction.channel_id, char.name, remove_item.strip(), -1)
            except (KeyError, ValueError) as exc:
                await interaction.response.send_message(f"⚠️ {exc}", ephemeral=True)
                return
            await interaction.response.send_message(
                content=f"🛠️ แก้ไขข้อมูลตัวละคร **{char.name}** เรียบร้อยแล้ว!",
                embed=build_character_embed(char, self.content),
            )

        @self.tree.command(name="time", description="ดูวัน/เวลาและช่วงแสงในหุบเขาอาเอเธลวาร์น (DM/Admin เลื่อนเวลาได้พร้อมหักตะเกียงอัตโนมัติ)")
        @app_commands.describe(
            advance_hours="[DM/Admin] เลื่อนเวลาไปข้างหน้ากี่ชั่วโมง (เว้นว่างเพื่อดูเวลาปัจจุบัน)",
            in_mist="อยู่ในเขตหมอกเถ้าหรือไม่ (True = หักชั่วโมงแสงตะเกียงอัตโนมัติ)",
            is_downtime="เป็นการพักยาว/ทำธุรกิจนอกเนื้อเรื่องหรือไม่ (ทุก 7 วัน Eclipse Clock +1)",
        )
        async def time_cmd(
            interaction: discord.Interaction,
            advance_hours: app_commands.Range[int, 1, 240] | None = None,
            in_mist: bool = False,
            is_downtime: bool = False,
        ) -> None:
            if interaction.channel_id is None:
                return
            camp = self.db.ensure_campaign(interaction.channel_id)
            if advance_hours is None:
                phase, flavor = time_of_day_phase(camp.hour)
                embed = discord.Embed(
                    title=f"🕰️ วันที่ {camp.day} • เวลา {camp.hour:02d}:00 น. ({phase})",
                    description=flavor,
                    color=discord.Color.dark_blue(),
                )
                embed.add_field(name="🏮 แสงตะเกียงอำพัน", value=f"**{camp.lantern_hours} ชั่วโมง**", inline=True)
                embed.add_field(name="🌑 Eclipse Clock", value=f"**{camp.eclipse_clock}/10**", inline=True)
                embed.add_field(name="⏳ Downtime สะสม", value=f"{camp.downtime_hours}/168 ชม.", inline=True)
                await interaction.response.send_message(embed=embed)
                return

            if not is_dm_or_admin(interaction):
                await interaction.response.send_message(
                    "🔒 การเลื่อนเวลาด้วยคำสั่ง `/time` จำกัดเฉพาะ **Admin** หรือผู้ที่มี Role **`DM`** เท่านั้นครับ",
                    ephemeral=True,
                )
                return

            res = self.db.advance_time(
                interaction.channel_id, advance_hours, in_mist=in_mist, is_downtime=is_downtime
            )
            lines = [
                f"🕰️ เลื่อนเวลา **+{advance_hours} ชม.**: วันที่ {res['old_day']} ({res['old_hour']:02d}:00) → "
                f"**วันที่ {res['day']} เวลา {res['hour']:02d}:00 น.** ({res['phase']})"
            ]
            if in_mist:
                lines.append(f"🏮 แสงตะเกียงอำพันในหมอก: `{res['old_lantern_hours']}` → **`{res['lantern_hours']} ชม.`**")
                if res["dark_hours"] > 0:
                    lines.append(
                        f"⚠️ **ตะเกียงดับในหมอกนาน {res['dark_hours']} ชม.!** สมาชิกทุกคนต้องทอย CON Save (DC 10+T) ต้าน Ash-Taint!"
                    )
            if res["downtime_clock_ticks"] > 0:
                lines.append(
                    f"🌑 **ครบ Downtime 7 วัน!** นาฬิกาจันทรคราสเดินหน้า **+{res['downtime_clock_ticks']}** → **{res['eclipse_clock']}/10**"
                )
            await interaction.response.send_message("\n".join(lines))

        @self.tree.command(name="dm_summary", description="สรุปเนื้อเรื่องที่ผ่านมาในห้องนี้และอัปเดตความจำของ DM")
        async def dm_summary(interaction: discord.Interaction) -> None:
            if interaction.channel_id is None:
                return
            await interaction.response.defer(thinking=True)
            lock = self._channel_locks[interaction.channel_id]
            async with lock:
                try:
                    summary = await asyncio.to_thread(self.engine.summarize_campaign, interaction.channel_id, False)
                except Exception as exc:
                    await interaction.followup.send(f"⚠️ สรุปเนื้อเรื่องไม่สำเร็จ: `{exc}`")
                    return
                embed = discord.Embed(
                    title="📖 สรุปการผจญภัยล่าสุด",
                    description=truncate_text(summary, limit=EMBED_DESC_MAX),
                    color=discord.Color.teal(),
                )
                await interaction.followup.send(embed=embed)

        @self.tree.command(name="clues", description="ดูบอร์ดเบาะแส หลักฐานที่ค้นพบ สถานะโลก และวัน/เวลาในเกม")
        async def clues_cmd(interaction: discord.Interaction) -> None:
            if interaction.channel_id is None:
                return
            camp = self.db.get_campaign(interaction.channel_id)
            if not camp:
                await interaction.response.send_message("ยังไม่มีแคมเปญในห้องนี้ครับ ใช้ `/dm_start` เพื่อเริ่มต้น", ephemeral=True)
                return
            clue_lines = "\n".join(f"• {c}" for c in camp.clues) if camp.clues else "• *(ยังไม่ได้บันทึกเบาะแสสำคัญ)*"
            flag_lines = (
                "\n".join(f"• `{k}`: **{v}**" for k, v in camp.flags.items())
                if camp.flags
                else "• *(ยังไม่มีธงเหตุการณ์พิเศษ)*"
            )
            embed = discord.Embed(
                title=f"🔎 บอร์ดเบาะแสและบันทึกโลก — วันที่ {camp.day} ({camp.hour:02d}:00 น.)",
                color=discord.Color.dark_teal(),
            )
            embed.add_field(name="📜 หลักฐานและเบาะแสที่ค้นพบ", value=truncate_text(clue_lines), inline=False)
            embed.add_field(name="🚩 สถานะโลก (World Flags)", value=truncate_text(flag_lines), inline=False)
            await interaction.response.send_message(embed=embed)

        @self.tree.command(name="rest", description="พักผ่อน Short Rest (ใช้ Hit Die ฮีล) หรือ Long Rest (บังคับใช้กฎ Sanctuary/หมอกเถ้า)")
        @app_commands.describe(
            rest_type="ประเภทการพัก: Short Rest (1 ชม.) หรือ Long Rest (8 ชม.)",
            in_sanctuary="อยู่ในเขตปลอดภัย Sanctuary หรือไม่ (ค่าเริ่มต้น: True)",
        )
        @app_commands.choices(
            rest_type=[
                app_commands.Choice(name="Short Rest (พักสั้น 1 ชม. • ใช้ 1 Hit Die ฮีล)", value="short"),
                app_commands.Choice(name="Long Rest (พักยาว 8 ชม. • ฟื้นฟูทั้งปาร์ตี้)", value="long"),
            ]
        )
        async def rest_cmd(
            interaction: discord.Interaction,
            rest_type: str = "short",
            in_sanctuary: bool = True,
        ) -> None:
            if interaction.channel_id is None:
                return
            if rest_type == "short":
                char = self.db.get_character_by_user(interaction.channel_id, interaction.user.id)
                if not char:
                    await interaction.response.send_message("ยังไม่มีตัวละครของคุณในห้องนี้ครับ", ephemeral=True)
                    return
                con_mod = ability_modifier(char.stats.get("CON", 10))
                roll_res = roll_dice(f"1d{char.hit_die}")
                heal_amt = max(1, roll_res.total + con_mod)
                try:
                    updated, old_hp, new_hp = self.db.perform_short_rest(
                        interaction.channel_id, interaction.user.id, heal_amt
                    )
                except (KeyError, ValueError) as exc:
                    await interaction.response.send_message(f"⚠️ {exc}", ephemeral=True)
                    return
                time_res = self.db.advance_time(interaction.channel_id, 1, in_mist=not in_sanctuary)
                extra = ""
                if not in_sanctuary:
                    extra = f"\n• 🏮 แสงตะเกียงในหมอกเหลือ: **{time_res['lantern_hours']} ชม.**"
                    if time_res["dark_hours"] > 0:
                        extra += " ⚠️ **ตะเกียงดับ! ต้องทอย CON Save ต้าน Ash-Taint**"
                await interaction.response.send_message(
                    f"⛺ **{updated.name}** พักสั้น (Short Rest 1 ชม.): ทอย Hit Die `1d{updated.hit_die}` ได้ `{roll_res.total}` + CON `{con_mod:+d}` = ฟื้นฟู **+{heal_amt} HP**\n"
                    f"• ❤️ HP: `{old_hp}` → **`{new_hp}/{updated.effective_max_hp}`** | Hit Dice คงเหลือ: `{updated.hit_dice_remaining}/{updated.level}`\n"
                    f"• 🕰️ เวลาปัจจุบัน: **วันที่ {time_res['day']} เวลา {time_res['hour']:02d}:00 น.** ({time_res['phase']}){extra}"
                )
                return

            # Long Rest
            try:
                res = self.db.perform_long_rest(interaction.channel_id, in_sanctuary=in_sanctuary)
            except ValueError as exc:
                await interaction.response.send_message(f"⛔ {exc}", ephemeral=True)
                return

            if in_sanctuary:
                await interaction.response.send_message(
                    f"🌙 ปาร์ตี้พักยาว (**Long Rest 8 ชม.** ในเขต Sanctuary) สำเร็จ! สมาชิก {res['party_count']} คนฟื้นฟู HP เต็มเพดานและฟื้น Hit Dice แล้ว\n"
                    f"• 🕰️ เวลาปัจจุบัน: **วันที่ {res['day']} เวลา {res['hour']:02d}:00 น.** ({res['phase']})"
                )
            else:
                enc_roll = roll_dice("1d8")
                enc_text = self.content.mist_encounter(enc_roll.total)
                lines = [
                    f"🌫️ ปาร์ตี้พักยาวใน **เขตหมอกเถ้า (8 ชม.)**: ป้องกัน Exhaustion และฟื้น Hit Dice ครึ่งหนึ่ง *(ไม่ฟื้น HP เต็ม)*",
                    f"• 🕰️ เวลาปัจจุบัน: **วันที่ {res['day']} เวลา {res['hour']:02d}:00 น.** ({res['phase']}) | Long Rest ในหมอก: {res['mist_long_rests']} ครั้ง",
                    f"• 🏮 แสงตะเกียงคงเหลือ: **{res['lantern_hours']} ชม.**",
                    f"• 🎲 **เหตุการณ์กลางคืน (`1d8` = {enc_roll.total}):** {enc_text}",
                ]
                if res["dark_hours"] > 0:
                    lines.append(
                        f"• ⚠️ **ตะเกียงดับระหว่างคืนนาน {res['dark_hours']} ชม.!** ทุกคนต้องทอย CON Save (DC 10+T) ต้าน Ash-Taint!"
                    )
                if res["clock_advanced"]:
                    lines.append(f"• 🌑 **ครบ 2 ครั้งในหมอก! นาฬิกาจันทรคราสเดินหน้า → {res['eclipse_clock']}/10!**")
                await interaction.response.send_message("\n".join(lines))

        @self.tree.command(name="use_item", description="ใช้ไอเทมสิ้นเปลืองทันที (เติมน้ำมันตะเกียง, ดื่มยาหยาดสุริยัน หรือโพชั่นฮีล)")
        @app_commands.describe(item="เลือกไอเทมที่ต้องการใช้จากกระเป๋าของคุณ")
        @app_commands.choices(
            item=[
                app_commands.Choice(name="น้ำมันตะเกียงอำพัน (+6 ชม. แสงตะเกียง)", value="น้ำมันตะเกียงอำพัน"),
                app_commands.Choice(name="ยาหยาดสุริยัน (ลด Ash-Taint -1 ระดับ)", value="ยาหยาดสุริยัน"),
                app_commands.Choice(name="โพชั่นฟื้นฟูพลังชีวิต (ฮีล 2d4+2 HP)", value="โพชั่นฟื้นฟูพลังชีวิต"),
            ]
        )
        async def use_item(interaction: discord.Interaction, item: str) -> None:
            if interaction.channel_id is None:
                return
            char = self.db.get_character_by_user(interaction.channel_id, interaction.user.id)
            if not char:
                await interaction.response.send_message("ยังไม่มีตัวละครของคุณในห้องนี้ครับ", ephemeral=True)
                return

            has_item = any(item.lower() in k.lower() and v > 0 for k, v in char.inventory.items())
            if not has_item:
                await interaction.response.send_message(
                    f"⚠️ ไม่มี `{item}` อยู่ในกระเป๋าของ **{char.name}** ครับ", ephemeral=True
                )
                return

            self.db.modify_inventory(interaction.channel_id, char.name, item, -1)
            if item == "น้ำมันตะเกียงอำพัน":
                old_h, new_h = self.db.update_lantern_hours(interaction.channel_id, +6)
                await interaction.response.send_message(
                    f"🏮 **{char.name}** เติม `{item}` 1 ขวด! แสงตะเกียงอำพัน: `{old_h}` → **`{new_h} ชั่วโมง`** (+6 ชม.)"
                )
            elif item == "ยาหยาดสุริยัน":
                updated, old_t, new_t = self.db.update_character_ash_taint(interaction.channel_id, char.name, -1)
                t_name, _, _ = ash_taint_info(new_t)
                await interaction.response.send_message(
                    f"✨ **{updated.name}** ดื่ม `{item}`! มลทินเถ้าถ่าน Ash-Taint: `{old_t}` → **`{new_t}/5`** ({t_name})"
                )
            else:
                roll_res = roll_dice("2d4+2")
                updated, old_hp, new_hp = self.db.update_character_hp(interaction.channel_id, char.name, roll_res.total)
                self._broadcast_vtt_roll(interaction, roll_res, reason=f"ดื่ม {item}")
                await interaction.response.send_message(
                    f"🧪 **{updated.name}** ดื่ม `{item}`! ทอย {roll_res.format_short()}\n"
                    f"• ❤️ HP: `{old_hp}` → **`{new_hp}/{updated.effective_max_hp}`**"
                )

        @self.tree.command(name="map", description="แสดงแผนที่ภาพครบทั้ง 15 ใบ (ภูมิภาค, เมืองหลวง และดันเจี้ยน Act I-IV)")
        @app_commands.describe(name="เลือกแผนที่ที่ต้องการดู")
        @app_commands.choices(
            name=[
                app_commands.Choice(name="🗺️ หุบเขาอาเอเธลวาร์น (Regional Map)", value="regional"),
                app_commands.Choice(name="🏰 นครากระจกเงา (Mirrorgate City)", value="mirrorgate"),
                app_commands.Choice(name="🏘️ Act I: หมู่บ้านด่านโคมดับ [C] (เปิดฉาก)", value="wick_end"),
                app_commands.Choice(name="⚱️ Act I (ชั้นบน 24x18): สุสานใต้โบสถ์ R1-R6", value="reliquary_upper"),
                app_commands.Choice(name="🪞 Act I (ชั้นล่าง 24x18): ชั้นใต้ดินกระจกเงา R7-R11", value="reliquary_lower"),
                app_commands.Choice(name="⚱️ Act I (แบบย่อ): สุสานใต้โบสถ์ (ซ่อนห้องลับ)", value="reliquary"),
                app_commands.Choice(name="🗝️ Act I (แบบย่อ): สุสานใต้โบสถ์ (เปิด R4!)", value="reliquary_r4"),
                app_commands.Choice(name="🔥 Act II (สาย 2A): โรงหลอม & สกัดน้ำมัน [6]", value="forge_oil"),
                app_commands.Choice(name="⛏️ Act II (สาย 2B ชั้นบน): เหมืองเหล็กเก่า M1-M4", value="iron_mine"),
                app_commands.Choice(name="⛏️ Act II (สาย 2B ชั้นลึก): อุโมงค์เหมือง M5-M9", value="iron_mine_deep"),
                app_commands.Choice(name="📚 Act II (สาย 2C): หอสมุดกระจกชั้นใต้ดิน [4]", value="glass_archive"),
                app_commands.Choice(name="🌉 Act III: ป่าหุบผาเพลิง & สะพานขาด [F]", value="ash_cleft_bridge"),
                app_commands.Choice(name="🔭 Act III (ชั้นล่าง): หอสังเกตการณ์ดาวตก (กระจก)", value="astral_vault"),
                app_commands.Choice(name="🌌 Act III (ชั้นบน): หอโดมดารา & สะพานกระจก A1-A5", value="astral_vault_upper"),
                app_commands.Choice(name="👑 Act IV: ยอดหอคอยศิลาขาว [A] (ลานบอสใหญ่)", value="ivory_spire"),
            ]
        )
        async def map_cmd(interaction: discord.Interaction, name: str = "regional") -> None:
            map_data = self.content.get_map(name)
            if not map_data:
                await interaction.response.send_message(f"⚠️ ไม่พบแผนที่ `{name}` ใน `content/maps.yaml`", ephemeral=True)
                return

            image_rel = map_data.get("image", "").strip()
            image_path = Path(image_rel) if image_rel else None
            if image_path and not image_path.is_absolute():
                candidate = self.config.content_dir.resolve().parent / image_path
                if candidate.exists():
                    image_path = candidate

            if image_path and image_path.exists():
                embed = discord.Embed(
                    title=map_data["title"],
                    description=truncate_text(map_data["legend"].strip(), EMBED_DESC_MAX) if map_data["legend"] else None,
                    color=discord.Color.dark_gold(),
                )
                file = discord.File(image_path, filename=image_path.name)
                embed.set_image(url=f"attachment://{image_path.name}")
                await interaction.response.send_message(embed=embed, file=file)
            else:
                embed = discord.Embed(
                    title=map_data["title"],
                    description=f"```text\n{map_data['ascii'].strip()}\n```",
                    color=discord.Color.dark_gold(),
                )
                if map_data["legend"]:
                    embed.add_field(name="📍 คำอธิบายสัญลักษณ์", value=truncate_text(map_data["legend"].strip()), inline=False)
                await interaction.response.send_message(embed=embed)

        @self.tree.command(name="char_hooks", description="ดูปมพื้นหลังตัวละคร Session 0 สำหรับผูกเรื่องกับ 3 ขั้วอำนาจ")
        async def char_hooks(interaction: discord.Interaction) -> None:
            hooks = self.content.session_0_hooks
            if not hooks:
                await interaction.response.send_message("ยังไม่มีปมตัวละครกำหนดไว้ใน `content/quests.yaml`", ephemeral=True)
                return
            embed = discord.Embed(
                title="🎭 ปมพื้นหลังตัวละคร (Session 0 Hooks)",
                description="เลือก 1 ปมแล้วใส่ลงช่อง `notes` ตอนใช้ `/char_create` หรือเลือกตัวละครสำเร็จรูปด้วย `/char_preset` ได้เลยครับ",
                color=discord.Color.purple(),
            )
            for idx, h in enumerate(hooks, start=1):
                embed.add_field(
                    name=f"{idx}. {h['title']} ({h['faction_link']})",
                    value=truncate_text(h["description"]),
                    inline=False,
                )
            await interaction.response.send_message(embed=embed)

        @self.tree.command(name="char_roster", description="เปิดหน้าต่างพรีวิวเทียบตัวละครเริ่มต้นทั้งหมด (ดู Player Card เต็ม + กดปุ่มเลือกได้ทันที)")
        async def char_roster(interaction: discord.Interaction) -> None:
            if interaction.channel_id is None:
                return
            starters = self.content.starter_characters
            if not starters:
                await interaction.response.send_message(
                    "⚠️ ยังไม่มีตัวละครเริ่มต้นใน `content/starter_characters.yaml`", ephemeral=True
                )
                return
            first = starters[0]
            preview = _preset_to_preview_character(first, self.content)
            view = CharacterRosterView(
                bot=self,
                channel_id=interaction.channel_id,
                owner_id=interaction.user.id,
                initial_preset_id=str(first["id"]),
            )
            await interaction.response.send_message(
                content="🎭 เลือกดู Player Card ของแต่ละสายจากเมนูด้านล่าง แล้วกดปุ่ม **✅ เลือกตัวละครนี้** เพื่อเข้าร่วมปาร์ตี้ได้เลยครับ:",
                embed=build_character_embed(preview, self.content, is_preview=True),
                view=view,
                ephemeral=True,
            )

        @self.tree.command(name="char_preset", description="เลือกหยิบตัวละครเริ่มต้นสำเร็จรูป (ดึงสดจาก starter_characters.yaml พร้อมกันเลือกซ้ำ)")
        @app_commands.describe(
            preset="เลือกตัวละครเริ่มต้นที่ต้องการเล่น (แนะนำดูพรีวิวเต็มก่อนด้วย /char_roster)",
            custom_name="(ไม่บังคับ) เปลี่ยนชื่อตัวละครเป็นชื่อที่คุณต้องการ",
        )
        async def char_preset(
            interaction: discord.Interaction, preset: str, custom_name: str = ""
        ) -> None:
            if interaction.channel_id is None:
                return
            data = self.content.get_starter_character(preset)
            if not data:
                await interaction.response.send_message(
                    f"⚠️ ไม่พบตัวละครเริ่มต้น `{preset}` ใน `content/starter_characters.yaml` (ลองเปิดดูด้วย `/char_roster`)",
                    ephemeral=True,
                )
                return

            channel_id = interaction.channel_id
            user_id = interaction.user.id
            chosen_name = custom_name.strip() or str(data["name"])

            taken = self.db.find_character_by_name(channel_id, chosen_name)
            if taken and taken.user_id != user_id:
                await interaction.response.send_message(
                    f"🔒 ตัวละคร **{taken.name}** ถูกเพื่อนในห้องเลือกไปแล้วครับ! กรุณาเลือกสายอื่น หรือใส่ `custom_name` เพื่อตั้งชื่อใหม่",
                    ephemeral=True,
                )
                return

            async def _apply_preset(target_inter: discord.Interaction, from_button: bool = False) -> None:
                saves = self.content.saving_throws_for_class(str(data["char_class"]))
                char = self.db.upsert_character(
                    channel_id=channel_id,
                    user_id=user_id,
                    name=chosen_name,
                    race=str(data["race"]),
                    char_class=str(data["char_class"]),
                    max_hp=int(data["max_hp"]),
                    ac=int(data["ac"]),
                    gold=int(data.get("gold", 15)),
                    hit_die=int(data.get("hit_die", 8)),
                    stats={str(k): int(v) for k, v in (data.get("stats") or {}).items()},
                    saving_throws=saves,
                    skills=[str(s) for s in (data.get("skills") or [])],
                    features=[str(f) for f in (data.get("features") or [])],
                    inventory={str(k): int(v) for k, v in (data.get("inventory") or {}).items()},
                    notes=str(data.get("notes") or ""),
                )
                embed = build_character_embed(char, self.content)
                msg = f"✅ เลือกตัวละครเริ่มต้น **{char.name}** ({data.get('role_tag', char.char_class)}) เรียบร้อยแล้ว!"
                if from_button:
                    await target_inter.response.edit_message(content="✅ สร้างตัวละครใหม่แทนที่เรียบร้อยแล้ว!", view=None)
                    if target_inter.channel is not None:
                        await target_inter.channel.send(content=msg, embed=embed)
                else:
                    await target_inter.response.send_message(content=msg, embed=embed)

            existing = self.db.get_character_by_user(channel_id, user_id)
            if existing:
                view = ConfirmActionView(
                    owner_id=user_id,
                    on_confirm=lambda btn_inter: _apply_preset(btn_inter, from_button=True),
                    confirm_label="ยืนยันเขียนทับตัวละครเดิม",
                )
                await interaction.response.send_message(
                    f"⚠️ คุณมีตัวละคร **{existing.name}** (Lv.{existing.level}, {existing.xp} XP, {existing.gold} GP) อยู่แล้ว!\n"
                    "หากยืนยัน ตัวละครเดิมและของในกระเป๋าจะถูกรีเซ็ตเป็นตัวละครใหม่ที่ Lv.1 ทันที",
                    view=view,
                    ephemeral=True,
                )
                return

            await _apply_preset(interaction, from_button=False)

        @char_preset.autocomplete("preset")
        async def char_preset_autocomplete(
            interaction: discord.Interaction, current: str
        ) -> list[app_commands.Choice[str]]:
            query = current.strip().lower()
            taken_names = (
                {c.name.strip().lower() for c in self.db.list_characters(interaction.channel_id)}
                if interaction.channel_id
                else set()
            )
            results: list[app_commands.Choice[str]] = []
            for idx, data in enumerate(self.content.starter_characters, start=1):
                pid = str(data["id"])
                cname = str(data["name"])
                role = str(data.get("role_tag") or data.get("char_class") or "")
                lock = "🔒 " if cname.strip().lower() in taken_names else ""
                label = f"{idx}. {lock}{cname} — {data.get('race', '')} {data.get('char_class', '')} ({role})"[:100]
                if not query or query in label.lower() or query in pid.lower():
                    results.append(app_commands.Choice(name=label, value=pid))
            return results[:25]

        @self.tree.command(name="char_create", description="สร้างตัวละครเอง (ระบบคำนวณสเตตัส HP, AC, Saving Throws และสกิลตามอาชีพอัตโนมัติ)")
        @app_commands.describe(
            name="ชื่อตัวละคร",
            char_class="เลือกอาชีพหลัก (ระบบตั้งค่าพลังและสกิล Lv.1 ให้อัตโนมัติ)",
            race="เผ่าพันธุ์ เช่น Human, High Elf, Hill Dwarf, Tiefling",
            notes="ประวัติย่อ / ปมตัวละคร Session 0 (ดูได้จาก /char_hooks)",
        )
        @app_commands.choices(
            char_class=[
                app_commands.Choice(name="Paladin (แทงก์สายแสง • d10)", value="Paladin"),
                app_commands.Choice(name="Rogue (ลอบเร้น/กับดัก • d8)", value="Rogue"),
                app_commands.Choice(name="Wizard (จอมเวท • d6)", value="Wizard"),
                app_commands.Choice(name="Cleric (ฮีล/ปราบ Undead • d8)", value="Cleric"),
                app_commands.Choice(name="Ranger (ยิงไกล/เอาชีวิตรอด • d10)", value="Ranger"),
                app_commands.Choice(name="Barbarian (สายบู๊/อึด • d12)", value="Barbarian"),
                app_commands.Choice(name="Bard (เจรจา/ซัพพอร์ต • d8)", value="Bard"),
            ]
        )
        async def char_create(
            interaction: discord.Interaction,
            name: str,
            char_class: str = "Paladin",
            race: str = "Human",
            notes: str = "",
        ) -> None:
            if interaction.channel_id is None:
                return
            channel_id = interaction.channel_id
            user_id = interaction.user.id

            async def _apply_create(target_inter: discord.Interaction, from_button: bool = False) -> None:
                spec = self.content.get_class_spec(char_class) or {}
                hit_die = int(spec.get("hit_die", 8))
                stats = dict(spec.get("default_stats") or {"STR": 10, "DEX": 10, "CON": 10, "INT": 10, "WIS": 10, "CHA": 10})
                hill_dwarf_bonus = 1 if "hill dwarf" in race.strip().lower() else 0
                max_hp = max(1, hit_die + ability_modifier(stats.get("CON", 10)) + hill_dwarf_bonus)
                ac = int(spec.get("default_ac", 12))
                saves = self.content.saving_throws_for_class(char_class)
                skills = list(spec.get("default_skills") or [])
                features = self.content.features_for_class_level(char_class, 1)
                default_inv = self.content.default_inventory_for_class(char_class)

                char = self.db.upsert_character(
                    channel_id=channel_id,
                    user_id=user_id,
                    name=name,
                    race=race,
                    char_class=char_class,
                    max_hp=max_hp,
                    ac=ac,
                    hit_die=hit_die,
                    stats=stats,
                    saving_throws=saves,
                    skills=skills,
                    features=features,
                    inventory=default_inv,
                    notes=notes,
                )
                embed = build_character_embed(char, self.content)
                msg = f"✅ สร้างตัวละคร **{char.name}** ({race} {char_class} Lv.1) เรียบร้อยแล้ว!"
                if from_button:
                    await target_inter.response.edit_message(content="✅ สร้างตัวละครใหม่แทนที่เรียบร้อยแล้ว!", view=None)
                    if target_inter.channel is not None:
                        await target_inter.channel.send(content=msg, embed=embed)
                else:
                    await target_inter.response.send_message(content=msg, embed=embed)

            existing = self.db.get_character_by_user(channel_id, user_id)
            if existing:
                view = ConfirmActionView(
                    owner_id=user_id,
                    on_confirm=lambda btn_inter: _apply_create(btn_inter, from_button=True),
                    confirm_label="ยืนยันเขียนทับตัวละครเดิม",
                )
                await interaction.response.send_message(
                    f"⚠️ คุณมีตัวละคร **{existing.name}** (Lv.{existing.level}, {existing.xp} XP) อยู่แล้ว!\n"
                    "หากยืนยัน ตัวละครเดิมจะถูกรีเซ็ตเป็นตัวละครใหม่ที่ Lv.1 ทันที",
                    view=view,
                    ephemeral=True,
                )
                return

            await _apply_create(interaction, from_button=False)

        @self.tree.command(name="char_levelup", description="เลเวลอัปตัวละคร (Level 1 -> 5) เพิ่ม HP, AC, ปลดล็อกสกิลอาชีพ และรับแต้ม ASI/ทักษะ")
        @app_commands.describe(
            hp_mode="วิธีเพิ่ม Max HP: ค่าเฉลี่ยมาตรฐาน (ปลอดภัย) หรือทอยเต๋า Hit Die จริง",
            milestone="เปิด True หากเลเวลอัปแบบ Milestone ตามองก์ (ไม่ต้องรอ XP ครบ)",
        )
        @app_commands.choices(
            hp_mode=[
                app_commands.Choice(name="ค่าเฉลี่ยมาตรฐาน D&D 5e (แนะนำ)", value="average"),
                app_commands.Choice(name="ทอยลูกเต๋า Hit Die จริง", value="roll"),
            ]
        )
        async def char_levelup(
            interaction: discord.Interaction,
            hp_mode: str = "average",
            milestone: bool = False,
        ) -> None:
            if interaction.channel_id is None:
                return
            char = self.db.get_character_by_user(interaction.channel_id, interaction.user.id)
            if not char:
                await interaction.response.send_message(
                    "ยังไม่มีตัวละครของคุณในห้องนี้ครับ ใช้ `/char_preset` หรือ `/char_create` ก่อนนะ!",
                    ephemeral=True,
                )
                return

            if char.level >= self.content.max_level:
                await interaction.response.send_message(
                    f"🏆 **{char.name}** อยู่ที่เลเวลสูงสุดของแคมเปญนี้แล้ว (Lv.{self.content.max_level})!",
                    ephemeral=True,
                )
                return

            next_level = char.level + 1
            needed_xp = self.content.xp_threshold(next_level)
            if not milestone and char.xp < needed_xp:
                await interaction.response.send_message(
                    f"⏳ XP ยังไม่ถึงเกณฑ์เลเวล {next_level} ครับ (ปัจจุบัน `{char.xp} / {needed_xp} XP`)\n"
                    f"*(หากจบองก์แล้วต้องการอัปแบบ Milestone ให้เลือก `milestone: True` ได้เลย)*",
                    ephemeral=True,
                )
                return

            con_mod = ability_modifier(char.stats.get("CON", 10))
            dwarf_bonus = 1 if "hill dwarf" in char.race.lower() else 0
            if hp_mode == "roll":
                roll_res = roll_dice(f"1d{char.hit_die}")
                base_gain = roll_res.total
                hp_detail = f"ทอย `1d{char.hit_die}` ได้ `{base_gain}` + CON `{con_mod:+d}`"
            else:
                base_gain = (char.hit_die // 2) + 1
                hp_detail = f"ค่าเฉลี่ย `{base_gain}` + CON `{con_mod:+d}`"
            if dwarf_bonus:
                hp_detail += " + Dwarven Toughness `+1`"

            hp_gain = max(1, base_gain + con_mod + dwarf_bonus)
            new_features = self.content.features_for_class_level(char.char_class, next_level)
            asi_gain, skill_gain = self.content.level_rewards(next_level)
            ac_bonus = self.content.ac_bonus_for_class_level(char.char_class, next_level)

            updated = self.db.level_up_character(
                channel_id=interaction.channel_id,
                user_id=interaction.user.id,
                hp_gain=hp_gain,
                new_features=new_features,
                asi_gain=asi_gain,
                skill_gain=skill_gain,
                ac_bonus=ac_bonus,
                min_xp_floor=needed_xp if milestone else None,
            )

            summary_lines = [
                f"🎉 **{updated.name}** เลื่อนระดับเป็น **Level {updated.level}**!",
                f"• ❤️ Max HP เพิ่มขึ้น **+{hp_gain}** ({hp_detail}) → **{updated.effective_max_hp}**",
                f"• 🎯 Proficiency Bonus: **+{self.content.proficiency_bonus(updated.level)}**",
            ]
            if ac_bonus:
                summary_lines.append(f"• 🛡️ AC เพิ่มขึ้น **+{ac_bonus}** → **{updated.ac}**")
            if new_features:
                summary_lines.append("• ⚡ **ปลดล็อกสกิล/ความสามารถใหม่:**\n  - " + "\n  - ".join(new_features))
            if asi_gain > 0:
                summary_lines.append(f"• 📈 ได้รับแต้มอัปค่าพลัง (ASI) **+{asi_gain}** แต้ม! ใช้ `/char_upgrade` เพื่ออัปสเตตัส")
            if skill_gain > 0:
                summary_lines.append(f"• 📚 ได้รับแต้มฝึกทักษะใหม่ **+{skill_gain}** แต้ม! ใช้ `/char_upgrade` เพื่อเลือกทักษะ")

            await interaction.response.send_message(
                content="\n".join(summary_lines),
                embed=build_character_embed(updated, self.content),
            )

        @self.tree.command(name="char_upgrade", description="ใช้แต้ม ASI อัปค่าพลัง (STR-CHA) หรือใช้แต้มฝึกทักษะ (Skill Proficiency) ใหม่แบบ Atomic")
        @app_commands.describe(
            stat="เลือกค่าพลังที่ต้องการเพิ่ม (ใช้แต้ม ASI จากเลเวล 4)",
            points="จำนวนแต้ม ASI ที่ต้องการใส่ในค่าพลังนี้ (1 หรือ 2)",
            skill="เลือกทักษะที่ต้องการฝึกเชี่ยวชาญเพิ่ม (ใช้แต้มฝึกทักษะจากเลเวล 3 และ 5)",
        )
        @app_commands.choices(
            stat=[
                app_commands.Choice(name="STR (พละกำลัง)", value="STR"),
                app_commands.Choice(name="DEX (ความคล่องแคล่ว)", value="DEX"),
                app_commands.Choice(name="CON (ความอึด • เพิ่ม HP & ต้าน Ash-Taint)", value="CON"),
                app_commands.Choice(name="INT (สติปัญญา)", value="INT"),
                app_commands.Choice(name="WIS (ปัญญา/การสังเกต)", value="WIS"),
                app_commands.Choice(name="CHA (เสน่ห์/การเจรจา)", value="CHA"),
            ],
            skill=[app_commands.Choice(name=s, value=s) for s in ALL_DND_SKILLS],
        )
        async def char_upgrade(
            interaction: discord.Interaction,
            stat: str | None = None,
            points: app_commands.Range[int, 1, 2] = 1,
            skill: str | None = None,
        ) -> None:
            if interaction.channel_id is None:
                return
            try:
                updated, logs = self.db.upgrade_character_atomic(
                    channel_id=interaction.channel_id,
                    user_id=interaction.user.id,
                    stat_name=stat,
                    points=points,
                    skill_name=skill,
                    valid_skills=self.content.skill_abilities,
                )
            except (KeyError, ValueError) as exc:
                await interaction.response.send_message(f"⚠️ {exc}", ephemeral=True)
                return

            await interaction.response.send_message(
                content="\n".join(logs),
                embed=build_character_embed(updated, self.content),
            )

        @self.tree.command(name="char_sheet", description="ดูการ์ดตัวละคร เงิน และสกิลแบบส่วนตัว (เลือก public:True หากอยากโชว์ให้เพื่อนดู)")
        @app_commands.describe(
            member="(ไม่บังคับ) เลือกเพื่อนร่วมปาร์ตี้เพื่อดูการ์ดตัวละคร",
            public="True = โพสต์โชว์ในห้องรวม | False = เห็นเฉพาะคุณคนเดียว (ค่าเริ่มต้น)",
        )
        async def char_sheet(
            interaction: discord.Interaction,
            member: discord.Member | None = None,
            public: bool = False,
        ) -> None:
            if interaction.channel_id is None:
                return
            target_user = member or interaction.user
            char = self.db.get_character_by_user(interaction.channel_id, target_user.id)
            if not char:
                msg = (
                    "ยังไม่มีตัวละครของคุณในห้องนี้ครับ ใช้ `/char_roster` (พรีวิว 7 สาย) หรือ `/char_create` เพื่อสร้างได้เลย!"
                    if target_user.id == interaction.user.id
                    else f"ยังไม่พบตัวละครของ {target_user.display_name} ในห้องนี้ครับ"
                )
                await interaction.response.send_message(msg, ephemeral=True)
                return
            await interaction.response.send_message(
                embed=build_character_embed(char, self.content),
                ephemeral=not public,
            )

        @self.tree.command(name="party", description="ดูสถานะปาร์ตี้ วัน/เวลา นาฬิกาจันทรคราส ตะเกียง และความสัมพันธ์ 3 ขั้วอำนาจ")
        async def party(interaction: discord.Interaction) -> None:
            if interaction.channel_id is None:
                return
            campaign = self.db.get_campaign(interaction.channel_id)
            chars = self.db.list_characters(interaction.channel_id)
            embed = discord.Embed(
                title=f"⚔️ ปาร์ตี้: {campaign.title if campaign else 'ยังไม่เริ่มแคมเปญ'}",
                color=discord.Color.green(),
            )
            if campaign:
                clock_label, clock_effect = eclipse_clock_info(campaign.eclipse_clock)
                phase_label, _ = time_of_day_phase(campaign.hour)
                bar = "🌑" * campaign.eclipse_clock + "🌕" * (10 - campaign.eclipse_clock)
                embed.add_field(
                    name="🗺️ สถานการณ์ปัจจุบัน",
                    value=truncate_text(
                        f"**วัน/เวลา:** วันที่ {campaign.day} เวลา {campaign.hour:02d}:00 น. ({phase_label})\n"
                        f"**สถานที่:** {campaign.location}\n"
                        f"**บรรยากาศ:** {campaign.mood}\n"
                        f"**เควสต์หลัก:** {campaign.active_quest}"
                    ),
                    inline=False,
                )
                embed.add_field(
                    name=f"🌑 นาฬิกาจันทรคราส ({campaign.eclipse_clock}/10 — {clock_label})",
                    value=f"{bar}\n*{clock_effect}*",
                    inline=False,
                )
                embed.add_field(
                    name="🏮 แสงตะเกียงอำพัน",
                    value=f"**{campaign.lantern_hours} ชั่วโมง**\n*(Long Rest ในหมอก: {campaign.mist_long_rests} ครั้ง)*",
                    inline=True,
                )
                factions_text = "\n".join(
                    f"• **{name}:** `{score:+d}`" for name, score in campaign.factions.items()
                )
                embed.add_field(name="⚖️ ความสัมพันธ์ 3 ขั้วอำนาจ", value=truncate_text(factions_text), inline=True)

            if chars:
                lines = [
                    f"• **{c.name}** ({c.race} {c.char_class} Lv.{c.level}) — "
                    f"❤️ {c.hp}/{c.effective_max_hp} | 🛡️ AC {c.ac} | 🌫️ Taint {c.ash_taint}/5 | ⭐ {c.xp} XP | 🪙 {c.gold} GP"
                    + (f" | ⚠️ {', '.join(c.conditions)}" if c.conditions else "")
                    for c in chars
                ]
                embed.add_field(name="👥 สมาชิกปาร์ตี้", value=truncate_text("\n".join(lines)), inline=False)
            else:
                embed.add_field(
                    name="👥 สมาชิกปาร์ตี้",
                    value="ยังไม่มีตัวละคร ใช้ `/char_preset` หรือ `/char_create` เพื่อเข้าร่วม",
                    inline=False,
                )
            await interaction.response.send_message(embed=embed)

        @self.tree.command(name="roll", description="ทอยลูกเต๋า D&D 3 มิติ (ซิงก์ขึ้นเว็บ VTT อัตโนมัติ) เช่น 1d20+5, 2d20kh1")
        @app_commands.describe(
            expression="สูตรลูกเต๋า เช่น 1d20+3, adv, dis, 2d6+2",
            reason="เหตุผลการทอย (ไม่บังคับ)",
            color="สีลูกเต๋าคริสตัล 3 มิติบนเว็บ (ปล่อยว่าง = แยกสีตามอาชีพ/ผู้เล่นอัตโนมัติ)",
        )
        @app_commands.choices(
            color=[
                app_commands.Choice(name=label, value=key)
                for key, label in DICE_THEME_LABELS.items()
            ]
        )
        async def roll_cmd(
            interaction: discord.Interaction,
            expression: str,
            reason: str = "",
            color: str = "",
        ) -> None:
            try:
                result = roll_dice(expression)
            except ValueError as exc:
                await interaction.response.send_message(f"⚠️ {exc}", ephemeral=True)
                return
            event = self._broadcast_vtt_roll(interaction, result, reason=reason, explicit_color=color)
            speaker = event["roller_name"]
            suffix = f" ({reason})" if reason else ""
            vtt_badge = f" • {event['color_label']}"
            await interaction.response.send_message(
                f"🎲 **{speaker}** ทอยเต๋า{suffix}: {result.format_short()}{vtt_badge}"
            )
