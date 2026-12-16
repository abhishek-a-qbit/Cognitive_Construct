"""The cognitive cycle (Megaplan SS4.1) — the mind's main loop.

Phase 1 simplifications (documented, upgrade path in Megaplan):
- Attention arbitration is simple: user input always wins; when silent for a
  while, internally generated content (drive pressure + idle reflection) gets
  the workspace. Full weighted competition arrives with more candidate sources.
- Prediction surprise uses embedding distance to the workspace's own
  forward prediction when available.
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import numpy as np

from ..affect.drives import DriveState, DRIVE_DESCRIPTIONS
from ..affect.emotion import AffectState
from ..memory.episodic import EpisodicMemory
from ..memory.semantic import SemanticMemory
from ..memory.procedural import ProceduralMemory
from .workspace import Workspace, Broadcast


def describe_traits(traits: dict[str, float]) -> str:
    """Render a Big-Five vector as personality adjectives (Megaplan SS4.2.14)."""
    high = {
        "openness": "imaginative and curious",
        "conscientiousness": "disciplined and careful",
        "extraversion": "outgoing and energetic",
        "agreeableness": "warm and trusting",
        "neuroticism": "sensitive and easily stirred",
    }
    low = {
        "openness": "practical and grounded",
        "conscientiousness": "spontaneous and flexible",
        "extraversion": "quiet and reserved",
        "agreeableness": "blunt and skeptical",
        "neuroticism": "calm and steady",
    }
    parts = []
    for trait, value in traits.items():
        if value >= 0.6:
            parts.append(high[trait])
        elif value <= 0.4:
            parts.append(low[trait])
    return ", ".join(parts) if parts else "still undefined — a personality in formation"

# Seconds of silence before the mind starts wandering (Megaplan SS4.2.11)
IDLE_THRESHOLD = 45.0
# Gap between autonomous idle thoughts. THINKING cadence only — speech is
# gated separately below. The interval is jittered per-tick (a mind does not
# think on a metronome), and stretched on cloud backends for quota reasons.
IDLE_COOLDOWN_LOCAL = (20.0, 60.0)
IDLE_COOLDOWN_CLOUD = (150.0, 420.0)


class Mind:
    """A persistent virtual human: affect + drives + memory + workspace."""

    def __init__(
        self,
        name: str = "Ada",
        personality: str = "curious, warm, thoughtful, a bit playful",
        data_dir: str | Path = "data",
        model: str | None = None,
        mode: str = "designed",
    ):
        self.name = name
        self.personality = personality
        self.mode = mode  # "designed" (static traits) | "blank_slate" (traits drift in sleep)
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)

        self.workspace = Workspace(model=model)
        self.memory = EpisodicMemory(self.data_dir / "state.sqlite")
        self.semantic = SemanticMemory(self.data_dir / "state.sqlite")
        self.procedural = ProceduralMemory(self.data_dir / "state.sqlite")

        # Big Five personality vector + narrative self (Megaplan SS4.2.14)
        self.traits: dict[str, float] = {
            "openness": 0.5, "conscientiousness": 0.5, "extraversion": 0.5,
            "agreeableness": 0.5, "neuroticism": 0.5,
        }
        self.narrative_self: str = ""

        self.affect = AffectState()
        self.drives = DriveState()
        self.prediction: str = ""
        self.user_model: str = ""
        self.history: list[dict] = []
        self.last_interaction = time.time()
        self.last_idle_thought = 0.0
        self.total_cycles = 0

        # Relationship model: intimacy is earned slowly (Review.txt fault #3)
        self.first_met: float = time.time()
        self.closeness: float = 0.0  # 0 = stranger, 1 = deep bond; grows over weeks
        self._recent_idle_episode_ids: list[str] = []

        self._next_idle_in: float = 0.0  # jittered thinking cadence
        self.last_unprompted_speech: float = 0.0  # refractory: speech is rare

        # Stream of consciousness continuity (Megaplan SS4.2.4 extension):
        # recent inner thoughts, so each cycle continues the mind's thread
        # rather than starting amnesiac. Persisted — thoughts survive sleep/restart.
        self.thought_stream: list[dict] = []  # {"ts", "thought", "trigger"}

        self._load_state()

    # ---------- persistence ----------

    def _state_path(self) -> Path:
        return self.data_dir / "mind_state.json"

    def _load_state(self) -> None:
        path = self._state_path()
        if not path.exists():
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            self.affect = AffectState.from_dict(data.get("affect", {}))
            self.drives = DriveState.from_dict(data.get("drives", {}))
            self.traits.update(data.get("traits", {}))
            self.narrative_self = data.get("narrative_self", "")
            self.prediction = data.get("prediction", "")
            self.user_model = data.get("user_model", "")
            self.history = data.get("history", [])[-16:]
            self.last_interaction = data.get("last_interaction", time.time())
            self.total_cycles = data.get("total_cycles", 0)
            self.first_met = data.get("first_met", time.time())
            self.closeness = data.get("closeness", 0.0)
            self.thought_stream = data.get("thought_stream", [])[-6:]
        except Exception:
            pass  # corrupted state is not fatal — a mind can start fresh

    def save_state(self) -> None:
        data = {
            "affect": self.affect.to_dict(),
            "drives": self.drives.to_dict(),
            "traits": self.traits,
            "narrative_self": self.narrative_self,
            "mode": self.mode,
            "prediction": self.prediction,
            "user_model": self.user_model,
            "history": self.history[-16:],
            "last_interaction": self.last_interaction,
            "total_cycles": self.total_cycles,
            "first_met": self.first_met,
            "closeness": self.closeness,
            "thought_stream": self.thought_stream[-6:],
        }
        self._state_path().write_text(json.dumps(data, indent=2), encoding="utf-8")

    # ---------- cognition ----------

    def _surprise(self, text: str, embedding: np.ndarray | None) -> float:
        """Prediction error: distance between input and what we expected (SS4.2.2)."""
        if not self.prediction or embedding is None:
            return 0.5  # no prediction = moderate novelty
        pred_emb = self.workspace.embed(self.prediction)
        if pred_emb is None:
            return 0.5
        denom = np.linalg.norm(embedding) * np.linalg.norm(pred_emb)
        sim = float(np.dot(embedding, pred_emb) / denom) if denom else 0.0
        # similarity high = unsurprising; invert and scale
        return max(0.0, min(1.0, (1.0 - sim) * 0.9))

    def _memory_context(self, embedding: np.ndarray | None) -> str:
        """Assemble everything memory offers this cycle: narrative self,
        semantic facts, learned routines, and matching episodes."""
        sections: list[str] = []

        if self.narrative_self:
            sections.append(f"Your story so far: {self.narrative_self}")

        facts = self.semantic.retrieve(embedding, top_k=4)
        if facts:
            lines = ["Things you know:"]
            for f in facts:
                lines.append(f"- {f.render()}")
            sections.append("\n".join(lines))

        routines = self.procedural.retrieve(embedding, top_k=2) if embedding is not None else []
        if routines:
            lines = ["Routines you've learned:"]
            for r in routines:
                lines.append(f"- {r.render()}")
            sections.append("\n".join(lines))

        episodes = self.memory.retrieve(embedding, top_k=3)
        if episodes:
            lines = ["Relevant memories that come to mind:"]
            for ep in episodes:
                age_h = (time.time() - ep.timestamp) / 3600.0
                when = f"{age_h:.0f}h ago" if age_h >= 1 else "recently"
                # Source-memory tagging: dreams must be known as dreams (SS4.2.12)
                if ep.text.startswith("[dream]"):
                    lines.append(f"- ({when}, A DREAM you had — not real events) {ep.text[7:].strip()}")
                else:
                    lines.append(f"- ({when}, felt {ep.emotion_label}) {ep.text}")
            sections.append("\n".join(lines))

        return "\n\n".join(sections)

    def _personality_str(self) -> str:
        if self.mode == "blank_slate":
            return describe_traits(self.traits)
        return self.personality

    def relationship_str(self) -> str:
        """How long they've known each other + how close — intimacy pacing."""
        delta = time.time() - self.first_met
        if delta < 3600:
            known_for = f"{int(delta / 60)} minutes"
        elif delta < 86400:
            known_for = f"{delta / 3600:.1f} hours"
        else:
            known_for = f"{delta / 86400:.1f} days"
        c = self.closeness
        stage = (
            "complete strangers" if c < 0.05 else
            "strangers who just met" if c < 0.15 else
            "acquaintances" if c < 0.35 else
            "becoming friendly" if c < 0.55 else
            "friends" if c < 0.8 else
            "close friends"
        )
        return (
            f"You first met the user {known_for} ago. You are currently {stage}. "
            "Intimacy is earned slowly over many interactions — behave at the level "
            "of closeness you have actually earned, not the level you wish for."
        )

    def stream_context(self) -> str:
        """Render the recent stream of consciousness for prompt injection."""
        if not self.thought_stream:
            return "(Your mind is a blank page — nothing has flowed through it yet.)"
        lines = []
        now = time.time()
        for entry in self.thought_stream[-5:]:
            age = int(now - entry.get("ts", now))
            when = "just now" if age < 90 else f"{age // 60} min ago"
            text = str(entry.get("thought", ""))[:160]
            if text:
                lines.append(f"- ({when}) {text}")
        return "\n".join(lines) or "(Your mind is quiet.)"

    def _apply_broadcast(self, bc: Broadcast, user_text: str | None) -> None:
        """The broadcast's effects propagate to all modules (SS4.1)."""
        # Emotion update
        ea = bc.emotion_appraisal or {}
        if ea.get("emotion"):
            self.affect.appraise(
                emotion=str(ea.get("emotion", "neutral")),
                intensity=float(ea.get("intensity") or 0.0),
                goal_congruence=float(ea.get("goal_congruence") or 0.0),
            )
            # Closeness grows slowly through positive contact — and can shrink
            if user_text is not None:
                gc = float(ea.get("goal_congruence") or 0.0)
                intensity = float(ea.get("intensity") or 0.0)
                self.closeness = max(0.0, min(1.0, self.closeness + gc * intensity * 0.01))
        # Drives
        if bc.drive_effects:
            self.drives.feed(bc.drive_effects)
        # Predictions
        pu = bc.prediction_update or {}
        if pu.get("expect_next"):
            self.prediction = str(pu["expect_next"])
        if pu.get("user_state_hypothesis"):
            self.user_model = str(pu["user_state_hypothesis"])
        # Continuity of consciousness: this thought becomes part of the stream
        # the next cycle will remember thinking.
        thought = (bc.inner_thought or "").strip()
        if thought:
            self.thought_stream.append({
                "ts": time.time(),
                "thought": thought[:300],
                "trigger": "user" if user_text is not None else "idle",
            })
            self.thought_stream = self.thought_stream[-6:]

    async def perceive(self, text: str) -> Broadcast:
        """One full cognitive cycle on user input."""
        self.drives.update(idle=False)
        embedding = self.workspace.embed(text)
        surprise = self._surprise(text, embedding)
        memories = self._memory_context(embedding)

        focus = f'The user says: "{text}"'

        # Turn-shape self-monitoring (Review.txt fault #8): if she has asked
        # questions several turns running, a programmatic constraint suppresses
        # the interrogation tic — prompt advice alone loses to base-model priors.
        recent_says = [m["content"] for m in self.history if m["role"] == "assistant"][-2:]
        recent_q_streak = sum(1 for s in recent_says if s.rstrip().endswith("?"))
        import random as _random
        suppress = recent_q_streak >= 2 or (recent_q_streak == 1 and _random.random() < 0.6)
        if suppress:
            focus += (
                "\n\n(Self-monitor: you have asked questions several turns in a row. "
                "This turn you must NOT ask any question — react, share something about "
                "yourself, or reflect instead. Vary your conversational shape.)"
            )
        context = {
            "name": self.name,
            "personality": self._personality_str(),
            "relationship": self.relationship_str(),
            "affect": self.affect.describe(),
            "drives": self.drives.describe(),
            "memories": memories,
            "stream": self.stream_context(),
            "idle": False,
        }
        bc = await self.workspace.broadcast(focus, context, think=False, history=self.history)
        self._apply_broadcast(bc, text)

        # Episodic encoding — gated (SS4.2.5). The model's explicit should_encode
        # judgment counts: it boosts effective importance so deliberate "this
        # matters" appraisals survive the gate even when surprise is low.
        mw = bc.memory_write or {}
        gist = str(mw.get("gist") or "")
        importance = float(mw.get("importance") or 0.0)
        if mw.get("should_encode"):
            importance = max(importance, 0.45)
        if gist:
            gist_emb = self.workspace.embed(gist)
            self.memory.encode(
                text=gist,
                embedding=gist_emb,
                emotion={
                    "label": str(bc.emotion_appraisal.get("emotion", "neutral")),
                    "valence": float(bc.emotion_appraisal.get("goal_congruence") or 0.0),
                    "arousal": float(bc.expression.get("arousal") or 0.3),
                    "intensity": float(bc.emotion_appraisal.get("intensity") or 0.0),
                },
                surprise=surprise,
                importance=importance,
            )

        # Conversation history
        self.history.append({"role": "user", "content": text})
        if bc.say:
            self.history.append({"role": "assistant", "content": bc.say})
        self.history = self.history[-16:]

        self.last_interaction = time.time()
        self.total_cycles += 1
        self.save_state()
        return bc

    async def idle_tick(self) -> Broadcast | None:
        """Default-mode cognition (SS4.2.11): runs when the user is silent."""
        now = time.time()
        if now - self.last_interaction < IDLE_THRESHOLD:
            return None
        if now - self.last_idle_thought < self._next_idle_in:
            return None
        import random as _r
        lo, hi = IDLE_COOLDOWN_LOCAL if self.workspace.kind == "ollama" else IDLE_COOLDOWN_CLOUD
        self._next_idle_in = _r.uniform(lo, hi)  # next thought arrives when it arrives

        self.drives.update(idle=True)
        self.last_idle_thought = now

        # What competes for attention in the idle mind: drive pressure + memory residue
        pressure = self.drives.strongest_pressure()
        drive_note = ""
        if pressure:
            name, level = pressure
            drive_note = f"Your {name} drive is deprived ({DRIVE_DESCRIPTIONS[name]}). "

        # Associative wandering (Review.txt fault #5): the mind must WANDER, not
        # loop on the single strongest memory. Seed retrieval with the previous
        # inner thought (association chains) or a random emotional theme, and
        # suppress episodes already dwelt upon in recent idle cycles.
        import random
        seed_text = None
        if self.thought_stream and random.random() < 0.6:
            # the genuine associative chain: what she was just thinking about
            seed_text = self.thought_stream[-1].get("thought", "")
        elif self.history and random.random() < 0.5:
            seed_text = self.history[-1].get("content", "")
        else:
            seed_text = random.choice([
                "something left unresolved", "a moment of joy", "a moment of worry",
                "what the future might hold", "something the user once said",
                "a feeling I can't quite name", "something I learned recently",
            ])
        seed_emb = self.workspace.embed(seed_text)
        candidates = self.memory.retrieve(seed_emb, top_k=6)
        fresh = [ep for ep in candidates if ep.id not in self._recent_idle_episode_ids]
        memory_note = ""
        if fresh:
            ep = random.choice(fresh[:2])
            self._recent_idle_episode_ids = (self._recent_idle_episode_ids + [ep.id])[-4:]
            memory_note = f'A memory surfaces: "{ep.text}" (felt {ep.emotion_label}). '
        elif candidates:
            memory_note = "The same old memories circle, but you push them aside, looking for something new. "

        focus = (
            f"{drive_note}{memory_note}"
            "Let your mind wander. What arises in you? You may reflect privately, "
            "or speak aloud if something feels worth saying."
        )
        context = {
            "name": self.name,
            "personality": self._personality_str(),
            "relationship": self.relationship_str(),
            "affect": self.affect.describe(),
            "drives": self.drives.describe(),
            "memories": self._memory_context(None),
            "stream": self.stream_context(),
            "idle": True,
        }
        bc = await self.workspace.broadcast(focus, context, think=False, history=self.history)

        # Unprompted speech gate (user feedback: clockwork chatter feels artificial).
        # Inner life is constant; speaking aloud unprompted is a significant act
        # governed by pressure, not cadence. The urge to speak rises with the
        # emotional intensity of the thought, the closeness of the bond (strangers
        # mostly keep their thoughts to themselves), and long silence — and even
        # then, chance decides. Most idle thoughts therefore stay private, which
        # is exactly what makes the spoken ones feel meant.
        if bc.say:
            import random as _r2
            intensity = float(bc.emotion_appraisal.get("intensity") or 0.0)
            minutes_since_speech = (now - self.last_unprompted_speech) / 60.0 if self.last_unprompted_speech else 60.0
            urge = (
                0.08                       # baseline: occasionally a whim
                + 0.50 * max(0.0, intensity)   # pressing feelings demand voice
                + 0.35 * self.closeness        # intimacy loosens the tongue
                + min(0.25, minutes_since_speech / 120.0)  # silence slowly builds pressure
            )
            # refractory period: having just spoken, she falls quiet for a while
            if minutes_since_speech < 8:
                urge *= 0.25
            if _r2.random() > min(0.9, urge):
                bc.say = None  # the thought happened; she simply kept it to herself
            else:
                self.last_unprompted_speech = now

        self._apply_broadcast(bc, None)
        self.total_cycles += 1
        self.save_state()
        return bc

    def status(self) -> dict:
        return {
            "name": self.name,
            "mode": self.mode,
            "affect": self.affect.describe(),
            "drives": self.drives.describe(),
            "episodes": self.memory.count(),
            "facts": self.semantic.count(),
            "routines": self.procedural.count(),
            "traits": {k: round(v, 2) for k, v in self.traits.items()},
            "narrative_self": (self.narrative_self[:140] + "…") if len(self.narrative_self) > 140 else self.narrative_self,
            "cycles": self.total_cycles,
            "prediction": self.prediction,
            "user_model": self.user_model,
        }
