"""Websocket bridge to the body service.

One connection carries everything: digests and events flow up, commands
flow down. The bridge keeps the latest digest per body and a per-body
event queue; the simulation drains those queues into cognition.

The body service is allowed to fail. When it restarts, this bridge
reconnects automatically instead of leaving the minds permanently
disembodied.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging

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
        self._connection_task: asyncio.Task | None = None
        self._closing = False
        self.connected = asyncio.Event()

    async def connect(self) -> None:
        """Start the supervised connection and wait for the first connection."""
        self._closing = False
        self._connection_task = asyncio.create_task(self._connection_loop())
        try:
            await asyncio.wait_for(self.connected.wait(), timeout=10)
        except asyncio.TimeoutError as e:
            raise RuntimeError("could not connect to the body service") from e

    async def _connection_loop(self) -> None:
        while not self._closing:
            try:
                async with websockets.connect(self.url, max_size=4 * 1024 * 1024) as ws:
                    self.ws = ws
                    self.connected.set()
                    log.info("bridge connected to body service")
                    await self._listen(ws)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning(f"bridge connection failed: {e}")
            finally:
                self.ws = None
                self.connected.clear()
                self.digests.clear()  # stale bodies are not living perception
                for ev in self._result_events.values():
                    ev.set()
            if not self._closing:
                await asyncio.sleep(1.5)

    async def _listen(self, ws) -> None:
        async for raw in ws:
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

    def next_id(self) -> int:
        return next(self._id_counter)

    async def spawn(self, name: str) -> None:
        await self._send({"type": "spawn", "name": name})
        self.events.setdefault(name, [])

    async def command(self, bot: str, action: dict) -> int:
        rid = self.next_id()
        self._result_events[rid] = asyncio.Event()
        try:
            await self._send({"type": "command", "bot": bot, "id": rid, "action": action})
        except Exception:
            self._result_events.pop(rid, None)
            raise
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
        try:
            await asyncio.wait_for(self.connected.wait(), timeout=5)
        except asyncio.TimeoutError as e:
            raise RuntimeError("bridge not connected") from e
        ws = self.ws
        if not ws:
            raise RuntimeError("bridge not connected")
        await ws.send(json.dumps(msg))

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
        self._closing = True
        if self.ws:
            await self.ws.close()
        if self._connection_task:
            self._connection_task.cancel()
            try:
                await self._connection_task
            except asyncio.CancelledError:
                pass
