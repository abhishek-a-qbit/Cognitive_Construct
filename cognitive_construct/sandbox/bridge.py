"""Websocket bridge to the body service.

One connection carries everything: digests and events flow up, commands
flow down. The bridge keeps the latest digest per body and a per-body
event queue; the simulation drains those queues into cognition.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
import time

import websockets

log = logging.getLogger("construct.bridge")


class BodyBridge:
    def __init__(self, url: str = "ws://127.0.0.1:8765"):
        self.url = url
        self.ws = None
        self.digests: dict[str, dict] = {}          # bot -> latest digest
        self.events: dict[str, list[dict]] = {}     # bot -> pending events
        self.results: dict[int, dict] = {}          # command id -> result
        self._id_counter = itertools.count(1)
        self._result_events: dict[int, asyncio.Event] = {}
        self._listener_task: asyncio.Task | None = None
        self.connected = asyncio.Event()

    async def connect(self) -> None:
        self.ws = await websockets.connect(self.url, max_size=4 * 1024 * 1024)
        self.connected.set()
        self._listener_task = asyncio.create_task(self._listen())
        log.info("bridge connected to body service")

    async def _listen(self) -> None:
        try:
            async for raw in self.ws:
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                mtype = msg.get("type")
                bot = msg.get("bot")
                if mtype == "digest" and bot:
                    self.digests[bot] = msg.get("data") or {}
                elif mtype == "event" and bot:
                    self.events.setdefault(bot, []).append(msg.get("event") or {})
                elif mtype == "action_result":
                    rid = msg.get("id")
                    if rid is not None:
                        self.results[rid] = msg
                        ev = self._result_events.get(rid)
                        if ev:
                            ev.set()
        except websockets.ConnectionClosed:
            log.warning("bridge connection closed")
        finally:
            self.connected.clear()

    def next_id(self) -> int:
        return next(self._id_counter)

    async def spawn(self, name: str) -> None:
        await self._send({"type": "spawn", "name": name})
        self.events.setdefault(name, [])

    async def command(self, bot: str, action: dict) -> int:
        rid = self.next_id()
        self._result_events[rid] = asyncio.Event()
        await self._send({"type": "command", "bot": bot, "id": rid, "action": action})
        return rid

    async def command_and_wait(self, bot: str, action: dict, timeout: float = 100.0) -> dict:
        """Fire a command and await its action_result. Long-running actions
        (goto, collect) resolve when they complete, fail, or time out."""
        rid = await self.command(bot, action)
        ev = self._result_events[rid]
        try:
            await asyncio.wait_for(ev.wait(), timeout)
        except asyncio.TimeoutError:
            return {"ok": False, "detail": "no answer from the body", "action": action.get("type")}
        finally:
            self._result_events.pop(rid, None)
        return self.results.pop(rid, {"ok": False, "detail": "lost result"})

    async def _send(self, msg: dict) -> None:
        if not self.ws:
            raise RuntimeError("bridge not connected")
        await self.ws.send(json.dumps(msg))

    # ---------- consumption by the simulation ----------

    def drain_events(self, bot: str) -> list[dict]:
        """Pop all pending events for a body."""
        events = self.events.get(bot, [])
        self.events[bot] = []
        return events

    def peek_events(self, bot: str) -> list[dict]:
        return list(self.events.get(bot, []))

    def digest(self, bot: str) -> dict | None:
        return self.digests.get(bot)

    async def close(self) -> None:
        if self._listener_task:
            self._listener_task.cancel()
        if self.ws:
            await self.ws.close()
