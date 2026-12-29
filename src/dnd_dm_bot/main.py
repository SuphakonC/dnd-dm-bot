"""Entry point for running the Discord AI / Hybrid Dungeon Master Bot."""

from __future__ import annotations

import logging
import sys

import discord

from .bot import DnDDMBot
from .config import load_config


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    )

    config = load_config()
    if not config.discord_token or config.discord_token == "your_discord_bot_token_here":
        print(
            "[ERROR] กรุณาตั้งค่า DISCORD_TOKEN ในไฟล์ .env ก่อนรันบอท\n"
            "ดูตัวอย่างได้จากไฟล์ .env.example และคู่มือใน README.md",
            file=sys.stderr,
        )
        sys.exit(1)

    if not config.gemini_api_key or config.gemini_api_key == "your_gemini_api_key_here":
        logging.warning(
            "ไม่ได้ตั้งค่า GEMINI_API_KEY — บอทจะทำงานในโหมด Human DM Companion "
            "(ทอยเต๋า, การ์ดตัวละคร, แผนที่, ระบบเวลา, /dm_start human_dm:True ใช้ได้ครบทั้งหมด!)"
        )

    try:
        bot = DnDDMBot(config, enable_message_content=True)
        bot.run(config.discord_token)
    except discord.errors.PrivilegedIntentsRequired:
        logging.warning(
            "ยังไม่ได้เปิด 'Message Content Intent' ใน Discord Developer Portal — "
            "กำลังเชื่อมต่อใหม่ด้วยโหมด Slash Commands (ทุกคำสั่ง /dm_*, /char_*, /roll, /map ใช้งานได้ครบ 100%! "
            "หากต้องการใช้โหมด Auto-DM อ่านแชทธรรมดา ให้เปิด Message Content Intent ใน Developer Portal -> Bot)"
        )
        bot = DnDDMBot(config, enable_message_content=False)
        bot.run(config.discord_token)


if __name__ == "__main__":
    main()
