"""Configuration loading for the D&D AI DM Bot."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True)
class BotConfig:
    discord_token: str
    gemini_api_key: str
    gemini_model: str = "gemini-3.5-flash-lite"
    discord_guild_id: int | None = None
    database_path: Path = Path("data/dnd_bot.db")
    content_dir: Path = Path("content")
    max_recent_messages: int = 24
    vtt_bridge_port: int = 8765


def load_config(env_file: str | Path | None = None) -> BotConfig:
    """Load configuration from .env and environment variables."""
    load_dotenv(dotenv_path=env_file)

    discord_token = os.getenv("DISCORD_TOKEN", "").strip()
    gemini_api_key = os.getenv("GEMINI_API_KEY", "").strip()
    gemini_model = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"

    guild_raw = os.getenv("DISCORD_GUILD_ID", "").strip()
    discord_guild_id = int(guild_raw) if guild_raw.isdigit() else None

    database_path = Path(os.getenv("DATABASE_PATH", "data/dnd_bot.db").strip() or "data/dnd_bot.db")
    content_dir = Path(os.getenv("CONTENT_DIR", "content").strip() or "content")

    max_recent_raw = os.getenv("MAX_RECENT_MESSAGES", "24").strip()
    max_recent_messages = max(6, int(max_recent_raw)) if max_recent_raw.isdigit() else 24

    vtt_port_raw = os.getenv("VTT_BRIDGE_PORT", "8765").strip()
    vtt_bridge_port = int(vtt_port_raw) if vtt_port_raw.isdigit() else 8765

    return BotConfig(
        discord_token=discord_token,
        gemini_api_key=gemini_api_key,
        gemini_model=gemini_model,
        discord_guild_id=discord_guild_id,
        database_path=database_path,
        content_dir=content_dir,
        max_recent_messages=max_recent_messages,
        vtt_bridge_port=vtt_bridge_port,
    )
