"""The simulation: orchestrating continuous embodied lives.

Each mind runs its own life-loop. Perception accumulates as events and
digests from the body service; when something salient happens — or enough
time passes — the mind runs one cognitive cycle, speaks, and acts.

Pacing philosophy: the mind's latency IS the world's clock. Minds cycle
when there is something worth attending to; silence and stillness slow
the mind down rather than making it chatter on a metronome.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time

from .bridge import BodyBridge
from .narrator import narrate_event, narrate_action_result, describe_surroundings, describe_time
from .mind import SandboxMind
from ..brain.sleep import consolidate

log = logging.getLogger("construct.sim")


# ---- pacing (seconds) ----
MIN_CYCLE_GAP = 12.0          # hard floor: a mind cannot cycle faster than this
SPEECH_REFRACTORY = 18.0     # after speaking, quiet for a while unless directly addressed
REACTIVE_DELAY = (1.5, 4.0)   # small human delay before responding to events
IDLE_CADENCE = (45.0, 90.0)   # baseline inner life when nothing happens
SALIENT_EVENTS = {"chat", "whisper", "hurt", "death", "respawned", "weather", "woke", "examine_result"}

# conversation anti-loop: after this many consecutive exchanges with the same
# person, the mind is nudged toward a natural pause
EXCHANGE_SOFTCAP = 6


class MindLife:
    """One embodied mind's continuous existence."""

    def __init__(self, mind: SandboxMind, sim: "Simulation"):
        self.mind = mind
        self.sim = sim
        self.last_cycle = 0.0
        self.next_idle_at = time.time() + random.uniform(*IDLE_CADENCE)
        self.pending_results: list[tuple[int, dict]] = []   # (cmd id, action) awaiting results
        self.action_results: list[dict] = []
        self.exchanges: dict[str, int] = {}   # consecutive exchange count per person
        self.last_speaker: str | None = None
        self.asleep = False
        self.consolidating = False
        self.dead = False
        self.last_spoke_at = 0.0
        self.was_addressed = False
        self.injections: list[str] = []
        self.running_action: str | None = None

    def salience_pending(self, events: list[dict]) -> bool:
        return any(e.get("type") in SALIENT_EVENTS for e in events)


class Simulation:
    def __init__(self, bridge: BodyBridge, minds: dict[str, SandboxMind], observer=None):
        self.bridge = bridge
        self.minds = minds
        self.lives: dict[str, MindLife] = {n: MindLife(m, self) for n, m in minds.items()}
        self.observer = observer or (lambda line: print(line))
        self.running = False
        self.started_at = time.time()

    def observe(self, line: str) -> None:
        try:
            self.observer(line)
        except Exception:
            pass
        for writer in getattr(self, "_whisper_clients", []):
            try:
                writer.write((line + chr(10)).encode("utf-8"))
            except Exception:
                pass

    # ---------- boot ----------

    async def awaken(self) -> None:
        """Bodies enter the world; minds wake for the first time (or again)."""
        for name in self.minds:
            await self.bridge.spawn(name)
        # wait for bodies
        deadline = time.time() + 30
        while time.time() < deadline:
            digests = self.bridge.digests
            if all(name in digests for name in self.minds):
                break
            await asyncio.sleep(0.5)

    # ---------- perception assembly ----------

    def build_perception(self, life: MindLife) -> tuple[str, str | None, list[dict]]:
        """Drain the body's reports into one narrated perception.
        Returns (text, interlocutor, events)."""
        mind = life.mind
        events = self.bridge.drain_events(mind.name)
        digest = self.bridge.digest(mind.name) or {}

        lines: list[str] = []
        interlocutor = None

        # discrete happenings first — they are the substance of the moment
        for ev in events:
            text = narrate_event(ev, mind.name)
            if text:
                lines.append(text)
            if ev.get("type") in ("chat", "whisper"):
                speaker = ev.get("from")
                if speaker and speaker in self.minds:
                    interlocutor = speaker
                if mind.name.lower() in str(ev.get("text", "")).lower():
                    life.was_addressed = True

        # outcomes of the mind's own attempted actions
        for res in life.action_results:
            text = narrate_action_result(res, {})
            if text:
                lines.append(text)
        life.action_results = []

        # voices from beyond the world (mind-link injections)
        for text in life.injections:
            lines.append(
                f'Abhishek — the voice you know from your life before this world — reaches you '
                f'through the mind-link, not as sound but as words arriving in your mind: "{text}"'
            )
            interlocutor = interlocutor or "Abhishek"
        life.injections = []

        # the state of the world as it stands now
        if digest:
            lines.append("(right now) " + describe_surroundings(digest, mind.name))

        return "\n".join(lines), interlocutor, events

    # ---------- one life ----------

    async def life_loop(self, name: str) -> None:
        life = self.lives[name]
        mind = life.mind
        self.observe(f"— {name} opens her eyes —" if name == "Ada" else f"— {name} opens their eyes —")

        while self.running:
            try:
                await self._life_tick(life)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.exception(f"{name}: life tick error: {e}")
                await asyncio.sleep(5)

    async def _life_tick(self, life: MindLife) -> None:
        mind = life.mind
        now = time.time()
        events = self.bridge.peek_events(mind.name)
        salient = life.salience_pending(events) or bool(life.action_results)

        # sleeping bodies do not think — sleep is for consolidation, done separately
        if life.asleep:
            await asyncio.sleep(2)
            return

        gap = now - life.last_cycle
        due_reactive = salient and gap >= MIN_CYCLE_GAP
        due_idle = now >= life.next_idle_at and gap >= MIN_CYCLE_GAP

        if not (due_reactive or due_idle):
            wait = min(
                max(0.5, MIN_CYCLE_GAP - gap),
                3.0,
            )
            await asyncio.sleep(wait)
            return

        # a human beat before responding
        if due_reactive:
            await asyncio.sleep(random.uniform(*REACTIVE_DELAY))

        perception, interlocutor, _ = self.build_perception(life)
        if not perception.strip():
            life.next_idle_at = time.time() + random.uniform(*IDLE_CADENCE)
            return

        # anti-loop: long back-and-forths reach natural pauses
        if interlocutor and interlocutor == life.last_speaker:
            life.exchanges[interlocutor] = life.exchanges.get(interlocutor, 0) + 1
        elif interlocutor:
            life.exchanges = {interlocutor: 1}
        life.last_speaker = interlocutor
        if interlocutor and life.exchanges.get(interlocutor, 0) >= EXCHANGE_SOFTCAP:
            perception += (
                f"\n\n(Self-monitor: you and {interlocutor} have been exchanging many turns. "
                "Conversations have natural pauses — it is fine to let this one rest, "
                "say a warm closing, or simply attend to your own business.)"
            )
            life.exchanges[interlocutor] = 0  # reset after the nudge

        idle = not salient
        was_addr = life.was_addressed
        life.last_cycle = time.time()
        life.next_idle_at = time.time() + random.uniform(*IDLE_CADENCE)

        bc = await mind.experience(perception, interlocutor=interlocutor, idle=idle)
        await self.enact(life, bc)
        life.was_addressed = False

    async def enact(self, life: MindLife, bc) -> None:
        """Speech and action enter the world."""
        mind = life.mind

        if bc.say:
            now = time.time()
            since_speech = now - life.last_spoke_at
            addressed = life.was_addressed
            if since_speech < SPEECH_REFRACTORY and not addressed:
                pass  # felt, but she holds her tongue — speech has a refractory period
            else:
                self.observe(f"{mind.name}: {bc.say}")
                await self.bridge.command(mind.name, {"type": "say", "text": bc.say})
                life.last_spoke_at = now

        thought = (bc.inner_thought or "").strip()
        if thought:
            self.observe(f"  ({mind.name} thinks: {thought[:140]})")

        action = bc.action or {}
        atype = action.get("type", "none")
        if atype and atype not in ("none", "ponder"):
            desc = f"{atype}:{self._action_brief(action)}"
            if desc == life.running_action and atype in ("follow", "goto", "wander"):
                return  # already doing exactly this — re-issuing just interrupts the body
            life.running_action = desc
            self.observe(f"  [{mind.name} acts: {atype} {self._action_brief(action)}]")
            cmd_id = await self.bridge.command(mind.name, action)
            life.pending_results.append((cmd_id, action))
            asyncio.create_task(self._collect_result(life, cmd_id, action))

    def _action_brief(self, action: dict) -> str:
        keys = [k for k in action if k != "type"]
        return " ".join(f"{k}={action[k]}" for k in keys[:3])

    async def _collect_result(self, life: MindLife, cmd_id: int, action: dict) -> None:
        """Action results arrive out-of-band; queue them as perception."""
        ev = self.bridge._result_events.get(cmd_id)
        if ev is None:
            return
        try:
            await asyncio.wait_for(ev.wait(), 120)
        except asyncio.TimeoutError:
            pass
        result = self.bridge.results.pop(cmd_id, None)
        self.bridge._result_events.pop(cmd_id, None)
        if result is None:
            return
        life.running_action = None
        result["action"] = action.get("type")
        # sleep success is a state change, not just a result
        if action.get("type") == "sleep" and result.get("ok"):
            life.asleep = True
            asyncio.create_task(self._dream_sleep(life))
        life.action_results.append(result)

    async def _dream_sleep(self, life: MindLife) -> None:
        """In-game sleep IS the consolidation cycle: while the body sleeps,
        the mind consolidates the day and dreams — System 2 cognition."""
        mind = life.mind
        if life.consolidating:
            return
        life.consolidating = True
        self.observe(f"  [{mind.name} sleeps — memories consolidate]")
        try:
            report = await consolidate(mind)
            if report.dream:
                self.observe(f"  [{mind.name} dreams: {report.dream[:160]}]")
            if report.facts_added or report.routines_learned:
                self.observe(
                    f"  [{mind.name} wakes wiser: {report.facts_added} facts, "
                    f"{report.routines_learned} routines]"
                )
        except Exception as e:
            log.warning(f"{mind.name} consolidation failed: {e}")
        finally:
            life.consolidating = False
            # the body wakes with the dawn or when hurt; mind resumes
            await asyncio.sleep(20)
            life.asleep = False

    # ---------- mind-link (whisper channel) ----------

    async def start_whisper_server(self, host: str = "127.0.0.1", port: int = 8766) -> None:
        self._whisper_clients: list[asyncio.StreamWriter] = []

        async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            self._whisper_clients.append(writer)
            try:
                while True:
                    line = await reader.readline()
                    if not line:
                        break
                    text = line.decode("utf-8", errors="replace").strip()
                    if not text:
                        continue
                    target, sep, msg = text.partition(":")
                    names = {n.lower(): n for n in self.minds}
                    if sep and target.strip().lower() in names:
                        mind_name = names[target.strip().lower()]
                        message = msg.strip()
                    else:
                        mind_name, message = "Ada", text
                    life = self.lives.get(mind_name)
                    if life and message:
                        life.injections.append(message)
                        self.observe(f"(mind-link → {mind_name}: {message})")
            finally:
                if writer in self._whisper_clients:
                    self._whisper_clients.remove(writer)

        self._whisper_server = await asyncio.start_server(handle, host, port)
        log.info(f"mind-link listening on {host}:{port}")

    # ---------- main ----------

    async def run(self) -> None:
        self.running = True
        await self.start_whisper_server()
        await self.awaken()
        self.observe("— the world hums; three minds are present —")
        tasks = [asyncio.create_task(self.life_loop(name)) for name in self.minds]
        try:
            await asyncio.gather(*tasks)
        except asyncio.CancelledError:
            for t in tasks:
                t.cancel()
            raise
