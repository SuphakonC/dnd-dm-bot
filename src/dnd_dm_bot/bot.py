"""Discord bot interface (Slash Commands + optional Auto-DM channel listening)."""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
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
)
from .dice import roll_dice
from .dm_engine import DMTurnResult, GeminiDMEngine

logger = logging.getLogger(__name__)

DISCORD_MAX_LEN = 1900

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
    return discord.Embed(
        title="📜 บันทึกกลไกเกม (Dice & State)",
        description="\n".join(events),
        color=discord.Color.gold(),
    )


def build_character_embed(char: Character, content: GameContent) -> discord.Embed:
    pb = content.proficiency_bonus(char.level)
    skill_map = content.skill_abilities

    stats_str = " | ".join(
        f"**{k}** {v} (`{ability_modifier(v):+d}`)" for k, v in char.stats.items()
    )
    if char.skills:
        skill_parts = []
        for sk in char.skills:
            ab = skill_map.get(sk, "WIS")
            bonus = ability_modifier(char.stats.get(ab, 10)) + pb
            skill_parts.append(f"`{sk} {bonus:+d}`")
        skills_str = " ".join(skill_parts)
    else:
        skills_str = "*(ยังไม่มีทักษะเฉพาะ)*"

    features_str = "\n".join(f"• {f}" for f in char.features) or "• *(ยังไม่มีสกิลประจำอาชีพ)*"
    if len(features_str) > 1000:
        features_str = features_str[:995] + "..."

    inv_str = "\n".join(f"• {k} × {v}" for k, v in char.inventory.items()) or "• *(ว่างเปล่า)*"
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

    embed = discord.Embed(
        title=f"🛡️ {char.name}",
        description=f"{char.race} • **{char.char_class}** (เลเวล {char.level} | Proficiency `+{pb}` | Hit Die `d{char.hit_die}`)",
        color=discord.Color.blurple(),
    )
    embed.add_field(name="❤️ HP", value=hp_label, inline=True)
    embed.add_field(name="🛡️ AC", value=str(char.ac), inline=True)
    embed.add_field(name="🪙 ทอง", value=f"{char.gold} GP", inline=True)
    embed.add_field(name="⭐ ประสบการณ์ (XP)", value=xp_text, inline=False)
    embed.add_field(name="🌫️ มลทินเถ้าถ่าน (Ash-Taint)", value=taint_val, inline=False)
    embed.add_field(name="📊 ค่าพลัง & Modifier", value=stats_str, inline=False)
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
        embed.add_field(name="📝 ประวัติ / ปมตัวละคร", value=char.notes, inline=False)
    return embed


class DnDDMBot(discord.Client):
    """Main Discord client with Slash Commands and per-channel locking."""

    def __init__(self, config: BotConfig) -> None:
        intents = discord.Intents.default()
        intents.message_content = True
        super().__init__(intents=intents)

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
        self._register_commands()

    async def setup_hook(self) -> None:
        if self.config.discord_guild_id:
            guild = discord.Object(id=self.config.discord_guild_id)
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
            logger.info("Synced slash commands to guild %s", self.config.discord_guild_id)
        else:
            await self.tree.sync()
            logger.info("Synced slash commands globally")

    async def on_ready(self) -> None:
        logger.info("Logged in as %s (ID: %s)", self.user, self.user.id if self.user else "?")
        await self.change_presence(
            activity=discord.Game(name="Aethel-Varn • /char_preset")
        )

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
        @self.tree.command(name="dm_start", description="เริ่มแคมเปญ D&D ใหม่ในห้องนี้จากไฟล์เนื้อเรื่องใน content/")
        @app_commands.describe(keep_characters="เก็บตัวละครที่สร้างไว้ในห้องนี้ต่อหรือไม่ (ค่าเริ่มต้น: เก็บไว้)")
        async def dm_start(interaction: discord.Interaction, keep_characters: bool = True) -> None:
            if interaction.channel_id is None:
                return
            await interaction.response.defer(thinking=True)
            lock = self._channel_locks[interaction.channel_id]
            async with lock:
                try:
                    self.content = load_game_content(self.config.content_dir)
                    self.engine.reload_content(self.content)
                    result = await asyncio.to_thread(
                        self.engine.start_campaign,
                        interaction.channel_id,
                        keep_characters,
                    )
                except Exception as exc:
                    logger.exception("dm_start failed")
                    await interaction.followup.send(f"⚠️ เริ่มแคมเปญไม่สำเร็จ: `{exc}`")
                    return
                await self._send_turn_result_followup(interaction, result)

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

        @self.tree.command(name="dm_mode", description="เปิด/ปิดโหมดให้บอทตอบข้อความในห้องนี้อัตโนมัติ (พิมพ์ // นำหน้าเพื่อคุย OOC)")
        @app_commands.describe(auto_listen="เปิด (True) เพื่อให้บอทอ่านทุกข้อความในห้องนี้เป็น RP")
        async def dm_mode(interaction: discord.Interaction, auto_listen: bool) -> None:
            if interaction.channel_id is None:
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

        @self.tree.command(name="dm_reload", description="โหลดไฟล์เนื้อเรื่อง ตัวละคร ตารางเลเวล และแผนที่จาก content/ ใหม่ทันที")
        async def dm_reload(interaction: discord.Interaction) -> None:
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
                    description=summary,
                    color=discord.Color.teal(),
                )
                await interaction.followup.send(embed=embed)

        @self.tree.command(name="map", description="แสดงแผนที่ภาพ (พร้อมคำอธิบายภาษาไทย) ของโลก เมืองหลัก หรือ Battlemap ดันเจี้ยน")
        @app_commands.describe(name="เลือกแผนที่ที่ต้องการดู")
        @app_commands.choices(
            name=[
                app_commands.Choice(name="หุบเขาอาเอเธลวาร์น (Regional Map)", value="regional"),
                app_commands.Choice(name="นครากระจกเงา (Mirrorgate City)", value="mirrorgate"),
                app_commands.Choice(name="สุสานใต้โบสถ์แสงจาง (Act I Tactical Battlemap)", value="reliquary"),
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
                    description=map_data["legend"].strip() if map_data["legend"] else None,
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
                    embed.add_field(name="📍 คำอธิบายสัญลักษณ์", value=map_data["legend"].strip(), inline=False)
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
                    value=h["description"],
                    inline=False,
                )
            await interaction.response.send_message(embed=embed)

        @self.tree.command(name="char_preset", description="เลือกหยิบตัวละครเริ่มต้นสำเร็จรูป (7 ตัว 7 สาย) พร้อมสเตตัสและอุปกรณ์ครบชุด")
        @app_commands.describe(
            preset="เลือกตัวละครเริ่มต้นที่ต้องการเล่น",
            custom_name="(ไม่บังคับ) เปลี่ยนชื่อตัวละครเป็นชื่อที่คุณต้องการ",
        )
        @app_commands.choices(
            preset=[
                app_commands.Choice(name="1. เซราฟิน — Human Paladin (แทงก์สายแสง)", value="seraphine_paladin"),
                app_commands.Choice(name="2. คาเอล — Tiefling Rogue (ลอบเร้น/ปลดกับดัก)", value="kael_rogue"),
                app_commands.Choice(name="3. เอลาร่า — High Elf Wizard (จอมเวท/ไขปริศนา)", value="elara_wizard"),
                app_commands.Choice(name="4. บราเดอร์ โอเรน — Hill Dwarf Cleric (ฮีล/ปราบ Undead)", value="oren_cleric"),
                app_commands.Choice(name="5. ธอร์น — Wood Elf Ranger (ยิงไกล/นำทางหมอก)", value="thorn_ranger"),
                app_commands.Choice(name="6. วาร์กัส — Half-Orc Barbarian (สายบู๊/ต้าน Ash-Taint)", value="vargus_barbarian"),
                app_commands.Choice(name="7. ไลออนเนล — Half-Elf Bard (เจรจา 3 ฝ่าย/บัฟเพื่อน)", value="lyraen_bard"),
            ]
        )
        async def char_preset(
            interaction: discord.Interaction, preset: str, custom_name: str = ""
        ) -> None:
            if interaction.channel_id is None:
                return
            data = self.content.get_starter_character(preset)
            if not data:
                await interaction.response.send_message(
                    f"⚠️ ไม่พบตัวละครเริ่มต้น `{preset}` ใน `content/starter_characters.yaml`", ephemeral=True
                )
                return

            char = self.db.upsert_character(
                channel_id=interaction.channel_id,
                user_id=interaction.user.id,
                name=custom_name.strip() or str(data["name"]),
                race=str(data["race"]),
                char_class=str(data["char_class"]),
                max_hp=int(data["max_hp"]),
                ac=int(data["ac"]),
                gold=int(data.get("gold", 15)),
                hit_die=int(data.get("hit_die", 8)),
                stats={str(k): int(v) for k, v in (data.get("stats") or {}).items()},
                skills=[str(s) for s in (data.get("skills") or [])],
                features=[str(f) for f in (data.get("features") or [])],
                inventory={str(k): int(v) for k, v in (data.get("inventory") or {}).items()},
                notes=str(data.get("notes") or ""),
            )
            await interaction.response.send_message(
                content=f"✅ เลือกตัวละครเริ่มต้น **{char.name}** ({data.get('role_tag', char.char_class)}) เรียบร้อยแล้ว!",
                embed=build_character_embed(char, self.content),
            )

        @self.tree.command(name="char_create", description="สร้างตัวละครเอง (ระบบคำนวณสเตตัส HP, AC, สกิลตามอาชีพ D&D 5e ให้อัตโนมัติ)")
        @app_commands.describe(
            name="ชื่อตัวละคร",
            char_class="เลือกอาชีพหลัก (ระบบตั้งค่าพลังและสกิล Lv.1 ให้อัตโนมัติ)",
            race="เผ่าพันธุ์ เช่น Human, Elf, Dwarf, Tiefling",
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
            spec = self.content.get_class_spec(char_class) or {}
            hit_die = int(spec.get("hit_die", 8))
            stats = dict(spec.get("default_stats") or {"STR": 10, "DEX": 10, "CON": 10, "INT": 10, "WIS": 10, "CHA": 10})
            max_hp = max(1, hit_die + ability_modifier(stats.get("CON", 10)))
            ac = int(spec.get("default_ac", 12))
            skills = list(spec.get("default_skills") or [])
            features = self.content.features_for_class_level(char_class, 1)

            char = self.db.upsert_character(
                channel_id=interaction.channel_id,
                user_id=interaction.user.id,
                name=name,
                race=race,
                char_class=char_class,
                max_hp=max_hp,
                ac=ac,
                hit_die=hit_die,
                stats=stats,
                skills=skills,
                features=features,
                notes=notes,
            )
            await interaction.response.send_message(
                content=f"✅ สร้างตัวละคร **{char.name}** ({race} {char_class} Lv.1) เรียบร้อยแล้ว!",
                embed=build_character_embed(char, self.content),
            )

        @self.tree.command(name="char_levelup", description="เลเวลอัปตัวละคร (Level 1 -> 5) เพิ่ม HP, ปลดล็อกสกิลอาชีพ และรับแต้ม ASI/ทักษะ")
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
            dwarf_bonus = 1 if "dwarf" in char.race.lower() else 0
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

            updated = self.db.level_up_character(
                channel_id=interaction.channel_id,
                user_id=interaction.user.id,
                hp_gain=hp_gain,
                new_features=new_features,
                asi_gain=asi_gain,
                skill_gain=skill_gain,
                min_xp_floor=needed_xp if milestone else None,
            )

            summary_lines = [
                f"🎉 **{updated.name}** เลื่อนระดับเป็น **Level {updated.level}**!",
                f"• ❤️ Max HP เพิ่มขึ้น **+{hp_gain}** ({hp_detail}) → **{updated.effective_max_hp}**",
                f"• 🎯 Proficiency Bonus: **+{self.content.proficiency_bonus(updated.level)}**",
            ]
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

        @self.tree.command(name="char_upgrade", description="ใช้แต้ม ASI อัปค่าพลัง (STR-CHA) หรือใช้แต้มฝึกทักษะ (Skill Proficiency) ใหม่")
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
            if not stat and not skill:
                await interaction.response.send_message(
                    "กรุณาเลือก `stat` (เพื่ออัปค่าพลัง) หรือ `skill` (เพื่อฝึกทักษะใหม่) อย่างน้อย 1 อย่างครับ",
                    ephemeral=True,
                )
                return

            logs: list[str] = []
            updated: Character | None = None
            try:
                if stat:
                    updated, old_v, new_v, bonus_hp = self.db.spend_asi_points(
                        interaction.channel_id, interaction.user.id, stat, points
                    )
                    hp_note = f" (❤️ ได้ Max HP เพิ่มย้อนหลัง +{bonus_hp}!)" if bonus_hp > 0 else ""
                    logs.append(f"📈 อัป **{stat}**: `{old_v}` → **`{new_v}`** (`{ability_modifier(new_v):+d}`){hp_note}")
                if skill:
                    updated, learned = self.db.learn_skill_proficiency(
                        interaction.channel_id, interaction.user.id, skill, self.content.skill_abilities
                    )
                    logs.append(f"📚 ฝึกทักษะใหม่สำเร็จ: **{learned}**")
            except (KeyError, ValueError) as exc:
                await interaction.response.send_message(f"⚠️ {exc}", ephemeral=True)
                return

            assert updated is not None
            await interaction.response.send_message(
                content="\n".join(logs),
                embed=build_character_embed(updated, self.content),
            )

        @self.tree.command(name="char_sheet", description="ดูการ์ดตัวละคร ค่าพลัง Modifier ทักษะ สกิล Ash-Taint และกระเป๋าไอเทม")
        async def char_sheet(interaction: discord.Interaction) -> None:
            if interaction.channel_id is None:
                return
            char = self.db.get_character_by_user(interaction.channel_id, interaction.user.id)
            if not char:
                await interaction.response.send_message(
                    "ยังไม่มีตัวละครของคุณในห้องนี้ครับ ใช้ `/char_preset` (7 ตัวสำเร็จรูป) หรือ `/char_create` เพื่อสร้างได้เลย!",
                    ephemeral=True,
                )
                return
            await interaction.response.send_message(embed=build_character_embed(char, self.content))

        @self.tree.command(name="party", description="ดูสถานะปาร์ตี้ นาฬิกาจันทรคราส ตะเกียง และความสัมพันธ์ 3 ขั้วอำนาจ")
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
                bar = "🌑" * campaign.eclipse_clock + "🌕" * (10 - campaign.eclipse_clock)
                embed.add_field(
                    name="🗺️ สถานการณ์ปัจจุบัน",
                    value=(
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
                    value=f"**{campaign.lantern_hours} ชั่วโมง**",
                    inline=True,
                )
                factions_text = "\n".join(
                    f"• **{name}:** `{score:+d}`" for name, score in campaign.factions.items()
                )
                embed.add_field(name="⚖️ ความสัมพันธ์ 3 ขั้วอำนาจ", value=factions_text, inline=True)

            if chars:
                lines = [
                    f"• **{c.name}** ({c.race} {c.char_class} Lv.{c.level}) — "
                    f"❤️ {c.hp}/{c.effective_max_hp} | 🛡️ AC {c.ac} | 🌫️ Taint {c.ash_taint}/5 | ⭐ {c.xp} XP | 🪙 {c.gold} GP"
                    for c in chars
                ]
                embed.add_field(name="👥 สมาชิกปาร์ตี้", value="\n".join(lines), inline=False)
            else:
                embed.add_field(
                    name="👥 สมาชิกปาร์ตี้",
                    value="ยังไม่มีตัวละคร ใช้ `/char_preset` หรือ `/char_create` เพื่อเข้าร่วม",
                    inline=False,
                )
            await interaction.response.send_message(embed=embed)

        @self.tree.command(name="roll", description="ทอยลูกเต๋า D&D เช่น 1d20+5, 2d20kh1, 4d6dl1")
        @app_commands.describe(
            expression="สูตรลูกเต๋า เช่น 1d20+3, adv, dis, 2d6+2",
            reason="เหตุผลการทอย (ไม่บังคับ)",
        )
        async def roll_cmd(interaction: discord.Interaction, expression: str, reason: str = "") -> None:
            try:
                result = roll_dice(expression)
            except ValueError as exc:
                await interaction.response.send_message(f"⚠️ {exc}", ephemeral=True)
                return
            speaker = self._resolve_speaker_name(interaction.channel_id or 0, interaction.user)
            suffix = f" ({reason})" if reason else ""
            await interaction.response.send_message(f"🎲 **{speaker}** ทอยเต๋า{suffix}: {result.format_short()}")
