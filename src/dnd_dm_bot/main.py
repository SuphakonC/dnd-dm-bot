"""Entry point for running the Discord AI Dungeon Master Bot."""

from __future__ import annotations

import logging
import sys

from .bot import DnDDMBot
from .config import load_config


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    )

    config = load_config()
    missing: list[str] = []
    if not config.discord_token or config.discord_token == "your_discord_bot_token_here":
        missing.append("DISCORD_TOKEN")
    if not config.gemini_api_key or config.gemini_api_key == "your_gemini_api_key_here":
        missing.append("GEMINI_API_KEY")

    if missing:
        print(
            f"[ERROR] กรุณาตั้งค่า {', '.join(missing)} ในไฟล์ .env ก่อนรันบอท\n"
            "ดูตัวอย่างได้จากไฟล์ .env.example และคู่มือใน README.md",
            file=sys.stderr,
        )
        sys.exit(1)

    bot = DnDDMBot(config)
    bot.run(config.discord_token)


if __name__ == "__main__":
    main()
