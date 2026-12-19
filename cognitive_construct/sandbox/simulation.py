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
from pathlib import Path
import logging
import random
import time

from .bridge import BodyBridge
from .narrator import narrate_event, narrate_action_result, describe_surroundings, describe_time
from .mind import SandboxMind
from ..affect.drives import DRIVE_DESCRIPTIONS
from ..brain.attention import assess_events
from ..brain.sleep import consolidate

log = logging.getLogger("construct.sim")


# ---- pacing (seconds) ----
# Slow-world pacing: cloud quota is finite (~1000 cycles/day free tier), so life
# is unhurried. Calm village life generates few events; idle thought is rare and
# deep. Target: ~25-40 cycles/hour total across all minds in quiet times.
MIN_CYCLE_GAP = 45.0          # hard floor: a mind cannot cycle faster than this
SPEECH_REFRACTORY = 90.0     # after speaking, a pause — shorter when directly addressed
REACTIVE_DELAY = (4.0, 12.0)   # a beat of thought before responding — snappy enough to talk
IDLE_CADENCE = (540.0, 660.0)   # baseline inner life: one private thought roughly every 10 minutes
INTENTION_CADENCE = (420.0, 600.0)  # unresolved intentions reuse most of the idle cognition budget

# conversation anti-loop: after this many consecutive exchanges with the same
# person, the mind is nudged toward a natural pause
EXCHANGE_SOFTCAP = 3


class MindLife:
    """One embodied mind's continuous existence."""

    def __init__(self, mind: SandboxMind, sim: "Simulation"):
        self.mind = mind
        self.sim = sim
        self.last_cycle = 0.0
        self.next_idle_at = time.time() + random.uniform(*IDLE_CADENCE)
        self.next_intention_at = time.time() + random.uniform(*INTENTION_CADENCE)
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
        # Events are drained from the bridge exactly once, then held here until
        # the cycle that actually consumes them. Draining directly into the
        # salience check used to discard speech before it ever reached the mind.
        self.pending_events: list[dict] = []

class Simulation:
    def __init__(self, bridge: BodyBridge, minds: dict[str, SandboxMind], observer=None, metrics=None):
        self.bridge = bridge
        self.minds = minds
        self.lives: dict[str, MindLife] = {n: MindLife(m, self) for n, m in minds.items()}
        self.observer = observer or (lambda line: print(line))
        self.metrics = metrics
        self.running = False
        self.started_at = time.time()

    def metric(self, kind: str, **fields) -> None:
        if not self.metrics:
            return
        try:
            self.metrics(kind, **fields)
        except Exception:
            pass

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
        drained = self.bridge.drain_events(mind.name)
        for ev in drained:
            ev.setdefault("_received_at", time.time())
        life.pending_events.extend(drained)
        events = list(life.pending_events)
        life.pending_events.clear()
        digest = self.bridge.digest(mind.name) or {}

        lines: list[str] = []
        interlocutor = None

        # discrete happenings first — they are the substance of the moment
        for ev in events:
            text = narrate_event(ev, mind.name)
            if text:
                age = time.time() - float(ev.get("_received_at", time.time()))
                if age > 90.0:
                    text = f"(a little earlier) {text}"
                lines.append(text)
            if ev.get("type") in ("chat", "whisper"):
                speaker = ev.get("from")
                if speaker and speaker != mind.name:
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
                f'words arrive from the sky itself — not spoken by anyone near you, but falling '
                f'from the air above, clear as if the heavens spoke: "{text}"'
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
        drained = self.bridge.drain_events(mind.name)
        for ev in drained:
            ev.setdefault("_received_at", now)
        life.pending_events.extend(drained)
        intentions = getattr(mind, "intentions", None)
        intention_active = bool(intentions and intentions.active)
        attention = assess_events(
            life.pending_events,
            mind.name,
            bonds=getattr(mind, "bonds", {}),
            intention_active=intention_active,
            conversation_partner=life.last_speaker,
        )
        salient = attention.interrupting or bool(life.action_results) or bool(life.injections)

        # sleeping bodies do not think — sleep is for consolidation, done separately
        if life.asleep:
            await asyncio.sleep(2)
            return

        gap = now - life.last_cycle
        due_reactive = salient and gap >= MIN_CYCLE_GAP
        due_idle = now >= life.next_idle_at and gap >= MIN_CYCLE_GAP
        intention_pressure = intentions.pressure() if intentions else 0.0
        due_intention = (
            intention_active
            and intention_pressure >= 0.35
            and now >= life.next_intention_at
            and gap >= MIN_CYCLE_GAP
        )

        if not (due_reactive or due_idle or due_intention):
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

        if not salient and (due_idle or due_intention):
            try:
                pressure = mind.drives.strongest_pressure()
            except Exception:
                pressure = None
            if pressure:
                drive_name, level = pressure
                perception = (
                    f"(inner drive pressure) Your {drive_name} drive is deprived — "
                    f"{DRIVE_DESCRIPTIONS[drive_name]} (pressure {level:.2f}).\n"
                    + perception
                )

        if due_intention and not salient and intentions:
            note = intentions.executive_note()
            if note:
                perception = note + "\n" + perception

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
        think = self._deserves_depth(life, perception)
        life.last_cycle = time.time()
        life.next_idle_at = time.time() + random.uniform(*IDLE_CADENCE)
        life.next_intention_at = time.time() + random.uniform(*INTENTION_CADENCE)

        bc = await mind.experience(perception, interlocutor=interlocutor, idle=idle, think=think)
        self.metric(
            "cycle",
            mind=mind.name,
            idle=idle,
            think=think,
            parse_ok=bc.parse_ok,
            latency=round(bc.latency, 3),
            attention_score=round(attention.score, 3),
            attention_threshold=attention.threshold,
            attention_winner=attention.winner,
            intention_pressure=round(intention_pressure, 3),
            intention=(intentions.active.goal if intentions and intentions.active else None),
            intention_transition=getattr(mind, "last_intention_transition", None),
            action=(bc.action or {}).get("type") if isinstance(bc.action, dict) else None,
        )
        await self.enact(life, bc)
        life.was_addressed = False

    def _deserves_depth(self, life: MindLife, perception: str) -> bool:
        """System 2 is expensive (measured ~2min/cycle on qwen3:8b vs ~20s fast).
        Depth is for what shapes a self: the creator's voice, existential
        questions, intense feeling. Ordinary life runs on System 1."""
        mind = life.mind
        # the creator's voice always deserves a mind's full depth
        if "from the sky" in perception or "Abhishek" in perception or "mind-link" in perception:
            return True
        # existential weight in what was just said
        deep_words = ["why are we", "meaning", "conscious", "real", "alive", "dream", "remember",
                      "who are you", "what are we", "exist", "soul", "death", "afraid of dying",
                      "wonder", "purpose", "created us", "made us"]
        low = perception.lower()
        if any(w in low for w in deep_words):
            return True
        # repeated failure is evidence the current strategy needs deliberation
        intentions = getattr(mind, "intentions", None)
        if intentions and intentions.active and intentions.active.failures >= 2:
            return True
        # intense emotion: moments that shape identity deserve deliberation
        dominant = mind.affect.dominant_emotion()
        if dominant and dominant.current_intensity() > 0.65:
            return True
        return False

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
            self.observe(f"  ({mind.name} thinks: {thought})")

        action = bc.action or {}
        atype = action.get("type", "none")
        if atype and atype not in ("none", "ponder"):
            desc = f"{atype}:{self._action_brief(action)}"
            if desc == life.running_action and atype in ("follow", "goto", "wander"):
                return  # already doing exactly this — re-issuing just interrupts the body
            life.running_action = desc
            intentions = getattr(mind, "intentions", None)
            if intentions:
                intentions.note_action(action)
            self.observe(f"  [{mind.name} acts: {atype} {self._action_brief(action)}]")
            self.metric(
                "action",
                mind=mind.name,
                action=atype,
                detail=self._action_brief(action),
                intention=(intentions.active.goal if intentions and intentions.active else None),
            )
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
            life.running_action = None
            return
        life.running_action = None
        result["action"] = action.get("type")

        mind = life.mind
        ok = bool(result.get("ok"))
        intentions = getattr(mind, "intentions", None)
        if intentions:
            intentions.note_result(result)

        # Bodily consequence is evidence independent of the workspace's later
        # interpretation: success feeds competence, failure erodes it a little.
        try:
            mind.drives.feed({"competence": 0.12 if ok else -0.10})
        except Exception:
            pass

        # Close the procedural loop when the attempted action resembles a
        # learned routine trigger. Embedding is local and failure is nonfatal.
        routine_id = None
        try:
            outcome_text = (
                f"{action.get('type', 'act')} {self._action_brief(action)} — "
                f"{'succeeded' if ok else 'failed'}: {result.get('detail', '')}"
            )
            outcome_emb = await asyncio.to_thread(mind.workspace.embed, outcome_text)
            routine = mind.procedural.reinforce_relevant(outcome_emb, ok)
            routine_id = routine.id if routine else None
        except Exception:
            pass

        try:
            mind.save_state()
        except Exception:
            pass

        self.metric(
            "action_result",
            mind=mind.name,
            action=action.get("type"),
            ok=ok,
            detail=str(result.get("detail", ""))[:300],
            routine_id=routine_id,
            intention=(intentions.active.goal if intentions and intentions.active else None),
        )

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
                self.observe(f"  [{mind.name} dreams: {report.dream}]")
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

    @property
    def _visitor_chat_log(self) -> dict:
        if not hasattr(self, "_vcl"):
            self._vcl = {}
        return self._vcl

    async def tail_server_chat(self, log_path: str = "mc_server/logs/latest.log") -> None:
        """Hearing for visitor voices, straight from the server's own record."""
        import re as _re
        rx = _re.compile(r"\[[\d:]+\].*?<(?P<who>\w+)> (?P<text>.+)$")
        pos = 0
        try:
            pos = Path(log_path).stat().st_size  # start at the end — history is not speech
        except Exception:
            pass
        while self.running:
            await asyncio.sleep(1.5)
            try:
                size = Path(log_path).stat().st_size
                if size <= pos:
                    pos = size if size < pos else pos
                    continue
                with open(log_path, encoding="utf-8", errors="replace") as f:
                    f.seek(pos)
                    chunk = f.read()
                    pos = f.tell()
                for line in chunk.splitlines():
                    m = rx.search(line)
                    if not m:
                        continue
                    who, text = m.group("who"), m.group("text").strip()
                    if who in self.minds or not text:
                        continue  # the cast's own speech already flows through enact
                    self.observe(f"{who}: {text}")
                    for life in self.lives.values():
                        life_mind_name = life.mind.name
                        self.bridge.events.setdefault(life_mind_name, []).append(
                            {"type": "chat", "from": who, "text": text}
                        )
            except FileNotFoundError:
                continue
            except Exception:
                continue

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
            except (ConnectionResetError, BrokenPipeError):
                pass
            finally:
                if writer in self._whisper_clients:
                    self._whisper_clients.remove(writer)

        self._whisper_server = await asyncio.start_server(handle, host, port)
        log.info(f"mind-link listening on {host}:{port}")

    # ---------- embodiment recovery ----------

    async def embodiment_watchdog(self) -> None:
        """Re-embody the cast when the body service dies and returns.

        The bridge restores the websocket; this restores the bodies. Spawn is
        idempotent in the body service, so a reconnect to an already-living
        service is harmless.
        """
        was_connected = self.bridge.connected.is_set()
        retry_missing_after = time.time() + 15
        while self.running:
            connected = self.bridge.connected.is_set()
            if connected and not was_connected:
                self.observe("(the bodies return — minds reaching back into flesh)")
                await self.awaken()
                retry_missing_after = time.time() + 15
            elif connected and time.time() >= retry_missing_after:
                missing = [name for name in self.minds if name not in self.bridge.digests]
                for name in missing:
                    try:
                        await self.bridge.spawn(name)
                    except Exception as e:
                        log.warning(f"re-spawning {name} failed: {e}")
                retry_missing_after = time.time() + 10
            was_connected = connected
            await asyncio.sleep(2)

    # ---------- main ----------

    async def run(self) -> None:
        self.running = True
        await self.start_whisper_server()
        asyncio.create_task(self.tail_server_chat())
        asyncio.create_task(self.embodiment_watchdog())
        if not all(name in self.bridge.digests for name in self.minds):
            await self.awaken()
        self.observe(f"— the world hums; {len(self.minds)} minds are present —")
        tasks = [asyncio.create_task(self.life_loop(name)) for name in self.minds]
        try:
            await asyncio.gather(*tasks)
        except asyncio.CancelledError:
            for t in tasks:
                t.cancel()
            raise
