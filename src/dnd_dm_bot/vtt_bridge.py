"""Lightweight live bridge (SSE + static server) connecting Discord /roll to Web VTT 3D Dice."""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Any

from aiohttp import web

from .dice import DiceRollResult

logger = logging.getLogger(__name__)

# Elemental / Genshin-inspired crystal dice color themes mapped by D&D class
CLASS_TO_DICE_THEME: dict[str, str] = {
    "paladin": "solar",      # ทองสุริยัน (Solar Gold)
    "rogue": "amethyst",     # ม่วงหมอกเถ้า (Electro / Ash Violet)
    "wizard": "cryo",        # ฟ้าคริสตัล (Cryo Azure)
    "cleric": "amber",       # เหลืองบุษราคัม (Geo Amber)
    "ranger": "anemo",       # เขียวมรกต (Anemo Emerald)
    "barbarian": "pyro",     # แดงเพลิงทับทิม (Pyro Crimson)
    "bard": "rose",          # ชมพูโรสควอตซ์ (Rose Quartz)
}

PLAYER_THEME_CYCLE: tuple[str, ...] = (
    "solar",
    "amethyst",
    "cryo",
    "amber",
    "anemo",
    "pyro",
    "rose",
)

DICE_THEME_LABELS: dict[str, str] = {
    "solar": "☀️ ทองสุริยัน",
    "amethyst": "🔮 ม่วงอเมทิสต์",
    "cryo": "❄️ ฟ้าคริสตัล",
    "amber": "✨ บุษราคัม",
    "anemo": "🍃 เขียวมรกต",
    "pyro": "🔥 แดงทับทิม",
    "rose": "🌸 โรสควอตซ์",
    "obsidian": "🐉 ทองรัตติกาล (DM)",
}


def resolve_dice_theme(
    char_class: str = "",
    user_id: int | None = None,
    *,
    is_dm: bool = False,
    explicit_theme: str = "",
) -> str:
    """Resolve a distinct crystal color theme per character class or Discord user."""
    cleaned = explicit_theme.strip().lower()
    if cleaned in DICE_THEME_LABELS:
        return cleaned
    cls_key = char_class.strip().lower()
    if cls_key in CLASS_TO_DICE_THEME:
        return CLASS_TO_DICE_THEME[cls_key]
    if is_dm:
        return "obsidian"
    if user_id is not None:
        return PLAYER_THEME_CYCLE[abs(int(user_id)) % len(PLAYER_THEME_CYCLE)]
    return "solar"


def build_roll_event(
    result: DiceRollResult,
    *,
    roller_name: str,
    discord_user: str = "",
    char_class: str = "",
    color_theme: str = "solar",
    reason: str = "",
    source: str = "discord",
    is_secret: bool = False,
) -> dict[str, Any]:
    """Convert a DiceRollResult into a structured 3D VTT roll event payload."""
    dice_list: list[dict[str, Any]] = []
    modifier = 0

    for term in result.terms:
        if term.sides is None:
            modifier += term.subtotal
            continue
        # Match kept vs dropped accurately even if duplicate faces exist
        kept_pool = list(term.kept)
        for val in term.rolls:
            if val in kept_pool:
                kept_pool.remove(val)
                is_kept = True
            else:
                is_kept = False
            dice_list.append(
                {
                    "sides": term.sides,
                    "value": val,
                    "kept": is_kept,
                    "sign": term.sign,
                }
            )

    # Cap physical 3D dice on screen at 8 so giant pools stay crisp and fast
    visual_dice = dice_list[:8]

    return {
        "id": uuid.uuid4().hex[:12],
        "ts": int(time.time() * 1000),
        "source": source,
        "roller_name": roller_name,
        "discord_user": discord_user,
        "char_class": char_class,
        "color_theme": color_theme if color_theme in DICE_THEME_LABELS else "solar",
        "color_label": DICE_THEME_LABELS.get(color_theme, DICE_THEME_LABELS["solar"]),
        "expression": result.expression,
        "reason": reason,
        "dice": visual_dice,
        "total_dice_count": len(dice_list),
        "modifier": modifier,
        "total": result.total,
        "is_crit": result.is_crit,
        "is_fumble": result.is_fumble,
        "is_secret": is_secret,
    }


class VTTBridgeServer:
    """In-process aiohttp server streaming Discord dice rolls to Web VTT via SSE."""

    def __init__(self, project_root: Path, host: str = "127.0.0.1", port: int = 8765) -> None:
        self.project_root = Path(project_root)
        self.host = host
        self.port = port
        self._clients: set[asyncio.Queue[dict[str, Any]]] = set()
        self._recent: deque[dict[str, Any]] = deque(maxlen=20)
        self._runner: web.AppRunner | None = None
        self._site: web.TCPSite | None = None

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}"

    @property
    def client_count(self) -> int:
        return len(self._clients)

    def broadcast_roll(self, event: dict[str, Any]) -> int:
        """Push a roll event to all connected Web VTT tabs without blocking."""
        self._recent.appendleft(event)
        delivered = 0
        for q in list(self._clients):
            try:
                q.put_nowait(event)
                delivered += 1
            except asyncio.QueueFull:
                pass
        return delivered

    def _cors_headers(self) -> dict[str, str]:
        return {
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type",
            "Access-Control-Allow-Private-Network": "true",
        }

    async def _handle_options(self, _request: web.Request) -> web.Response:
        return web.Response(status=204, headers=self._cors_headers())

    async def _handle_root(self, _request: web.Request) -> web.Response:
        raise web.HTTPFound("/web/index.html")

    async def _handle_health(self, _request: web.Request) -> web.Response:
        return web.json_response(
            {
                "ok": True,
                "service": "aethel-varn-vtt-bridge",
                "clients": len(self._clients),
                "recent_rolls": len(self._recent),
            },
            headers=self._cors_headers(),
        )

    async def _handle_recent(self, _request: web.Request) -> web.Response:
        return web.json_response(
            {"rolls": list(self._recent)},
            headers=self._cors_headers(),
        )

    async def _handle_events(self, request: web.Request) -> web.StreamResponse:
        headers = {
            **self._cors_headers(),
            "Content-Type": "text/event-stream; charset=utf-8",
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
        }
        resp = web.StreamResponse(status=200, reason="OK", headers=headers)
        await resp.prepare(request)

        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=32)
        self._clients.add(queue)
        try:
            hello = json.dumps({"type": "hello", "clients": len(self._clients)}, ensure_ascii=False)
            await resp.write(f"event: hello\ndata: {hello}\n\n".encode("utf-8"))
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=20.0)
                    payload = json.dumps(event, ensure_ascii=False)
                    await resp.write(f"event: roll\ndata: {payload}\n\n".encode("utf-8"))
                except asyncio.TimeoutError:
                    await resp.write(b": ping\n\n")
        except (asyncio.CancelledError, ConnectionResetError, BrokenPipeError):
            pass
        finally:
            self._clients.discard(queue)
        return resp

    def build_app(self) -> web.Application:
        app = web.Application()
        app.router.add_route("OPTIONS", "/{tail:.*}", self._handle_options)
        app.router.add_get("/", self._handle_root)
        app.router.add_get("/health", self._handle_health)
        app.router.add_get("/recent", self._handle_recent)
        app.router.add_get("/events", self._handle_events)

        for folder in ("web", "assets", "docs"):
            path = self.project_root / folder
            if path.is_dir():
                app.router.add_static(f"/{folder}", path, show_index=False)
        return app

    async def start(self) -> None:
        if self._runner is not None:
            return
        app = self.build_app()
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        self._site = web.TCPSite(self._runner, self.host, self.port)
        await self._site.start()
        logger.info("VTT Live Bridge running at %s (SSE: %s/events)", self.url, self.url)

    async def stop(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None
            self._site = None
