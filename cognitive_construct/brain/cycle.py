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
from .workspace import Workspace, Broadcast

# Seconds of silence before the mind starts wandering (Megaplan SS4.2.11)
IDLE_THRESHOLD = 45.0
# Minimum gap between autonomous idle thoughts (don't ramble)
IDLE_COOLDOWN = 30.0


class Mind:
    """A persistent virtual human: affect + drives + memory + workspace."""

    def __init__(
        self,
        name: str = "Ada",
        personality: str = "curious, warm, thoughtful, a bit playful",
        data_dir: str | Path = "data",
        model: str = "qwen3:8b",
    ):
        self.name = name
        self.personality = personality
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)

        self.workspace = Workspace(model=model)
        self.memory = EpisodicMemory(self.data_dir / "state.sqlite")

        self.affect = AffectState()
        self.drives = DriveState()
        self.prediction: str = ""
        self.user_model: str = ""
        self.history: list[dict] = []
        self.last_interaction = time.time()
        self.last_idle_thought = 0.0
        self.total_cycles = 0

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
            self.prediction = data.get("prediction", "")
            self.user_model = data.get("user_model", "")
            self.history = data.get("history", [])[-16:]
            self.last_interaction = data.get("last_interaction", time.time())
            self.total_cycles = data.get("total_cycles", 0)
        except Exception:
            pass  # corrupted state is not fatal — a mind can start fresh

    def save_state(self) -> None:
        data = {
            "affect": self.affect.to_dict(),
            "drives": self.drives.to_dict(),
            "prediction": self.prediction,
            "user_model": self.user_model,
            "history": self.history[-16:],
            "last_interaction": self.last_interaction,
            "total_cycles": self.total_cycles,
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
        episodes = self.memory.retrieve(embedding, top_k=3)
        if not episodes:
            return ""
        lines = ["Relevant memories that come to mind:"]
        for ep in episodes:
            age_h = (time.time() - ep.timestamp) / 3600.0
            when = f"{age_h:.0f}h ago" if age_h >= 1 else "recently"
            lines.append(f"- ({when}, felt {ep.emotion_label}) {ep.text}")
        return "\n".join(lines)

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
        # Drives
        if bc.drive_effects:
            self.drives.feed(bc.drive_effects)
        # Predictions
        pu = bc.prediction_update or {}
        if pu.get("expect_next"):
            self.prediction = str(pu["expect_next"])
        if pu.get("user_state_hypothesis"):
            self.user_model = str(pu["user_state_hypothesis"])

    async def perceive(self, text: str) -> Broadcast:
        """One full cognitive cycle on user input."""
        self.drives.update(idle=False)
        embedding = self.workspace.embed(text)
        surprise = self._surprise(text, embedding)
        memories = self._memory_context(embedding)

        focus = f'The user says: "{text}"'
        context = {
            "name": self.name,
            "personality": self.personality,
            "affect": self.affect.describe(),
            "drives": self.drives.describe(),
            "memories": memories,
            "idle": False,
        }
        bc = await self.workspace.broadcast(focus, context, think=False, history=self.history)
        self._apply_broadcast(bc, text)

        # Episodic encoding — gated (SS4.2.5)
        mw = bc.memory_write or {}
        gist = str(mw.get("gist") or "")
        importance = float(mw.get("importance") or 0.0)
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
        if now - self.last_idle_thought < IDLE_COOLDOWN:
            return None

        self.drives.update(idle=True)
        self.last_idle_thought = now

        # What competes for attention in the idle mind: drive pressure + memory residue
        pressure = self.drives.strongest_pressure()
        drive_note = ""
        if pressure:
            name, level = pressure
            drive_note = f"Your {name} drive is deprived ({DRIVE_DESCRIPTIONS[name]}). "

        # Random episodic association: retrieve recent emotionally charged memory
        episodes = self.memory.retrieve(None, top_k=2)
        memory_note = ""
        if episodes:
            ep = episodes[0]
            memory_note = f'A memory surfaces: "{ep.text}" (felt {ep.emotion_label}). '

        focus = (
            f"{drive_note}{memory_note}"
            "Let your mind wander. What arises in you? You may reflect privately, "
            "or speak aloud if something feels worth saying."
        )
        context = {
            "name": self.name,
            "personality": self.personality,
            "affect": self.affect.describe(),
            "drives": self.drives.describe(),
            "memories": self._memory_context(None),
            "idle": True,
        }
        bc = await self.workspace.broadcast(focus, context, think=False, history=self.history)
        self._apply_broadcast(bc, None)
        self.total_cycles += 1
        self.save_state()
        return bc

    def status(self) -> dict:
        return {
            "name": self.name,
            "affect": self.affect.describe(),
            "drives": self.drives.describe(),
            "episodes": self.memory.count(),
            "cycles": self.total_cycles,
            "prediction": self.prediction,
            "user_model": self.user_model,
        }
