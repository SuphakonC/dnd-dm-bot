"""Discord bot interface (Slash Commands + optional Auto-DM channel listening)."""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from pathlib import Path

import discord
from discord import app_commands

from .config import BotConfig
from .content_loader import load_game_content
from .database import Character, GameDatabase, ash_taint_info, eclipse_clock_info
from .dice import roll_dice
from .dm_engine import DMTurnResult, GeminiDMEngine

logger = logging.getLogger(__name__)

DISCORD_MAX_LEN = 1900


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


def build_character_embed(char: Character) -> discord.Embed:
    stats_str = " | ".join(f"**{k}** {v}" for k, v in char.stats.items())
    inv_str = "\n".join(f"• {k} × {v}" for k, v in char.inventory.items()) or "• *(ว่างเปล่า)*"
    taint_name, gift, curse = ash_taint_info(char.ash_taint)
    taint_val = f"**{char.ash_taint}/5** ({taint_name}) • CON Save DC {10 + char.ash_taint}"
    if char.ash_taint > 0:
        taint_val += f"\n✨ *ผลดี:* {gift}\n☠️ *ผลเสีย:* {curse}"

    embed = discord.Embed(
        title=f"🛡️ {char.name}",
        description=f"{char.race} • {char.char_class} (เลเวล {char.level})",
        color=discord.Color.blurple(),
    )
    embed.add_field(name="❤️ HP", value=f"{char.hp} / {char.max_hp}", inline=True)
    embed.add_field(name="🛡️ AC", value=str(char.ac), inline=True)
    embed.add_field(name="🪙 ทอง", value=f"{char.gold} GP", inline=True)
    embed.add_field(name="🌫️ มลทินเถ้าถ่าน (Ash-Taint)", value=taint_val, inline=False)
    embed.add_field(name="📊 ค่าพลัง", value=stats_str, inline=False)
    embed.add_field(name="🎒 กระเป๋าไอเทม", value=inv_str, inline=False)
    if char.notes:
        embed.add_field(name="📝 บันทึกตัวละคร", value=char.notes, inline=False)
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
            activity=discord.Game(name="Aethel-Varn • /dm_start")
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

        @self.tree.command(name="dm_reload", description="โหลดไฟล์เนื้อเรื่อง/เกมดีไซน์และแผนที่จากโฟลเดอร์ content/ ใหม่ทันที")
        async def dm_reload(interaction: discord.Interaction) -> None:
            try:
                self.content = load_game_content(self.config.content_dir)
                self.engine.reload_content(self.content)
            except Exception as exc:
                await interaction.response.send_message(f"⚠️ โหลดไฟล์ใน `content/` ไม่สำเร็จ: `{exc}`")
                return
            await interaction.response.send_message(
                f"🔄 โหลดไฟล์เกมดีไซน์และเนื้อเรื่องใหม่เรียบร้อยแล้ว!\n"
                f"• แคมเปญ: **{self.content.campaign_title}**\n"
                f"• NPC ที่โหลด: {len(self.content.npcs.get('npcs', []))} ตัว\n"
                f"• เควสต์หลัก: {len(self.content.quests.get('main_quests', []))} องก์\n"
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
                # Resolve relative to project root (parent of content_dir)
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
                description="เลือก 1 ปมแล้วใส่ลงช่อง `notes` ตอนใช้คำสั่ง `/char_create` เพื่อเชื่อมโยงกับเนื้อเรื่องแคมเปญได้เลยครับ",
                color=discord.Color.purple(),
            )
            for idx, h in enumerate(hooks, start=1):
                embed.add_field(
                    name=f"{idx}. {h['title']} ({h['faction_link']})",
                    value=h["description"],
                    inline=False,
                )
            await interaction.response.send_message(embed=embed)

        @self.tree.command(name="char_create", description="สร้างหรือแก้ไขตัวละครของคุณในห้องนี้")
        @app_commands.describe(
            name="ชื่อตัวละคร",
            race="เผ่าพันธุ์ เช่น Human, Elf, Dwarf",
            char_class="อาชีพ เช่น Fighter, Wizard, Rogue, Cleric",
            max_hp="เลือดสูงสุด (ค่าเริ่มต้น 12)",
            ac="เกราะ Armor Class (ค่าเริ่มต้น 12)",
            notes="ประวัติย่อ/นิสัยตัวละคร (ไม่บังคับ)",
        )
        async def char_create(
            interaction: discord.Interaction,
            name: str,
            race: str = "Human",
            char_class: str = "Adventurer",
            max_hp: app_commands.Range[int, 1, 500] = 12,
            ac: app_commands.Range[int, 1, 40] = 12,
            notes: str = "",
        ) -> None:
            if interaction.channel_id is None:
                return
            char = self.db.upsert_character(
                channel_id=interaction.channel_id,
                user_id=interaction.user.id,
                name=name,
                race=race,
                char_class=char_class,
                max_hp=max_hp,
                ac=ac,
                notes=notes,
            )
            await interaction.response.send_message(
                content=f"✅ บันทึกตัวละคร **{char.name}** เรียบร้อยแล้ว!",
                embed=build_character_embed(char),
            )

        @self.tree.command(name="char_sheet", description="ดูข้อมูลตัวละคร ค่า Ash-Taint กระเป๋าไอเทม และเงินของคุณ")
        async def char_sheet(interaction: discord.Interaction) -> None:
            if interaction.channel_id is None:
                return
            char = self.db.get_character_by_user(interaction.channel_id, interaction.user.id)
            if not char:
                await interaction.response.send_message(
                    "ยังไม่มีตัวละครของคุณในห้องนี้ครับ ใช้คำสั่ง `/char_create` เพื่อสร้างได้เลย!",
                    ephemeral=True,
                )
                return
            await interaction.response.send_message(embed=build_character_embed(char))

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
                    f"❤️ {c.hp}/{c.max_hp} | 🛡️ AC {c.ac} | 🌫️ Taint {c.ash_taint}/5 | 🪙 {c.gold} GP"
                    for c in chars
                ]
                embed.add_field(name="👥 สมาชิกปาร์ตี้", value="\n".join(lines), inline=False)
            else:
                embed.add_field(name="👥 สมาชิกปาร์ตี้", value="ยังไม่มีตัวละคร ใช้ `/char_create` เพื่อเข้าร่วม", inline=False)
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
