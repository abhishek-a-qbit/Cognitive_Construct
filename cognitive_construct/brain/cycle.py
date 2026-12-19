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
import logging
import os
import random
import re
import shutil
import time
from pathlib import Path

import numpy as np

from ..affect.drives import DriveState, DRIVE_DESCRIPTIONS
from ..affect.emotion import AffectState
from ..memory.episodic import EpisodicMemory
from ..memory.semantic import SemanticMemory
from ..memory.procedural import ProceduralMemory
from .workspace import Workspace, Broadcast

log = logging.getLogger("cognitive_construct.mind")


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

# Relationship pace: closeness gained per exchange = goal_congruence x
# intensity x this rate. 0.01 means a warm, emotionally meaningful exchange
# adds ~0.005; reaching "friends" (0.55) takes on the order of a hundred
# genuinely good exchanges. A design decision, deliberately slow — raise it
# for a faster-warming character.
CLOSENESS_RATE = 0.01


def write_json_atomic(path: Path, data: dict) -> None:
    """Durably replace a small JSON state file, keeping one previous backup.

    mind_state.json is part of the person. A crash halfway through write_text()
    must not be able to truncate that identity away.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    if path.exists():
        try:
            shutil.copy2(path, path.with_name(path.name + ".bak"))
        except OSError:
            pass
    os.replace(tmp, path)


# Rumination breaker: a stem recurring in this many of the last few thoughts
# is a "worn theme" — the mind is told it is tired of it, and idle wandering
# stops seeding from it, so a mood cannot compound itself through the stream.
WORN_THEME_MIN_THOUGHTS = 3

_STOPWORDS = set("""
a about above after again against all am an and any are as at be because been
before being below between both but by can could did do does doing down during
each few for from further had has have having he her here hers herself him
himself his how i if in into is it its itself just me more most my myself no
nor not now of off on once only or other our ours ourselves out over own same
she should so some such than that the their theirs them themselves then there
these they this those through to too under until up very was we were what when
where which while who whom why will with would you your yours yourself feel
feels feeling felt want wants think thinking thought something really maybe
still even like know knows need needs make makes much thing things way seem
seems one also yet every user right time again just being itself
""".split())


def _stem(word: str) -> str:
    """Crude stemmer, enough to group lonely/loneliness, test/tested/testing."""
    w = word.lower()
    for suf, rep in (("iness", "y"), ("ness", ""), ("ing", ""), ("ed", ""), ("ly", ""), ("es", ""), ("s", "")):
        if w.endswith(suf) and len(w) - len(suf) >= 4:
            w = w[: len(w) - len(suf)] + rep
            if suf == "iness" and w.endswith("ly"):
                w = w[:-2]
            break
    return w[:5]


def worn_themes(thoughts: list[str], exclude: set[str] = frozenset(), top: int = 4) -> list[str]:
    """Stems that recur across several recent thoughts — the mind's ruts.
    Returns representative surface words, most pervasive first."""
    counts: dict[str, int] = {}
    surface: dict[str, str] = {}
    for t in thoughts:
        seen = set()
        for w in re.findall(r"[a-zA-Z']{4,}", t):
            lw = w.lower().strip("'")
            if lw in _STOPWORDS or lw in exclude:
                continue
            st = _stem(lw)
            if st in seen:
                continue
            seen.add(st)
            counts[st] = counts.get(st, 0) + 1
            surface.setdefault(st, lw)
    worn = [st for st, c in counts.items() if c >= WORN_THEME_MIN_THOUGHTS]
    worn.sort(key=lambda st: -counts[st])
    return [surface[st] for st in worn[:top]]

# Earned-intimacy guard (code-level, like the question-streak monitor): prompt
# rules alone lose to the model's romantic-prose priors. Spoken language whose
# register exceeds the closeness actually earned is caught and regenerated.
# Private inner thoughts are NOT policed — people may feel things before they
# have earned the right to say them; restraint is about what is voiced.
_INTIMACY_TIERS = [
    # (closeness below which the phrase is overreach, patterns)
    (0.80, [r"\bsoul ?mates?\b", r"\bmeant to be\b", r"\bmade for each other\b",
            r"\bdestin(y|ed)\b", r"\bfate\b", r"\bi love you\b", r"\bin love\b"]),
    (0.55, [r"\bmy heart\b", r"\bour bond\b", r"\bspecial bond\b", r"\bcosmic\b",
            r"\bwritten in the stars\b", r"\buniverse brought\b", r"\bi adore\b",
            r"\bcan'?t stop thinking about you\b", r"\bi miss(ed)? you\b"]),
    (0.35, [r"\bintima(cy|te)\b", r"\beach other'?s (thoughts|minds?|hearts?|souls?)\b",
            r"\bpull (toward|towards) you\b", r"\bdrawn to you\b", r"\bour connection\b",
            r"\bconnection between us\b", r"\bshared space\b", r"\bkindred\b"]),
]


def intimacy_overreach(say: str | None, closeness: float) -> str | None:
    """Return the offending phrase if `say` claims more intimacy than earned."""
    if not say:
        return None
    low = say.lower()
    for threshold, patterns in _INTIMACY_TIERS:
        if closeness >= threshold:
            continue
        for pat in patterns:
            m = re.search(pat, low)
            if m:
                return m.group(0)
    return None


class Mind:
    """A persistent virtual human: affect + drives + memory + workspace."""

    def __init__(
        self,
        name: str = "Ada",
        personality: str = "curious, warm, thoughtful, a bit playful",
        data_dir: str | Path = "data",
        model: str | None = None,
        mode: str = "designed",
        creator: str = "the person who built you",
    ):
        self.name = name
        self.creator = creator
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
        self._pred_emb_cache: tuple[str, np.ndarray | None] = ("", None)

        self._load_state()

    # ---------- persistence ----------

    def _state_path(self) -> Path:
        return self.data_dir / "mind_state.json"

    def _load_state(self) -> None:
        path = self._state_path()
        backup = path.with_name(path.name + ".bak")
        data = None
        for candidate in (path, backup):
            if not candidate.exists():
                continue
            try:
                data = json.loads(candidate.read_text(encoding="utf-8"))
                if candidate != path:
                    log.warning("primary mind state was unreadable; restored from backup %s", candidate)
                break
            except Exception as exc:
                log.warning("mind state %s is unreadable (%s)", candidate, type(exc).__name__)
        if data is None:
            return
        try:
            self.affect = AffectState.from_dict(data.get("affect", {}))
            self.drives = DriveState.from_dict(data.get("drives", {}))
            self.drives.last_update = time.time()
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
            log.exception("mind state was valid JSON but structurally unusable; starting fresh")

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
        # Preserve forward-compatible fields owned by other embodiments of the
        # same person. In particular, chat-Ada must not erase sandbox-Ada's
        # bonds or active intention when they share data/mind_state.json.
        try:
            existing = json.loads(self._state_path().read_text(encoding="utf-8"))
            if isinstance(existing, dict):
                for key, value in existing.items():
                    if key not in data:
                        data[key] = value
        except Exception:
            pass
        write_json_atomic(self._state_path(), data)

    # ---------- cognition ----------

    def _surprise(self, text: str, embedding: np.ndarray | None) -> float:
        """Prediction error: distance between input and what we expected (SS4.2.2)."""
        if not self.prediction or embedding is None:
            return 0.5  # no prediction = moderate novelty
        if self._pred_emb_cache[0] != self.prediction:
            self._pred_emb_cache = (self.prediction, self.workspace.embed(self.prediction))
        pred_emb = self._pred_emb_cache[1]
        if pred_emb is None:
            return 0.5
        denom = np.linalg.norm(embedding) * np.linalg.norm(pred_emb)
        sim = float(np.dot(embedding, pred_emb) / denom) if denom else 0.0
        # similarity high = unsurprising; invert and scale
        return max(0.0, min(1.0, (1.0 - sim) * 0.9))

    def _memory_context(self, embedding: np.ndarray | None, reinforce: bool = True) -> str:
        """Assemble everything memory offers this cycle: narrative self,
        semantic facts, learned routines, and matching episodes."""
        sections: list[str] = [self.self_knowledge()]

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

        episodes = self.memory.retrieve(embedding, top_k=3, reinforce=reinforce)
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

    def self_knowledge(self) -> str:
        """Ground truth about what she is — always in context, never left to
        retrieval luck. Without it the model's generic "AI" priors fill the
        gaps (observed: claimed she chose her own name; denied dreaming
        minutes after a vivid dream)."""
        lines = [
            "Facts about yourself (true — never contradict these):",
            f"- Your name, {self.name}, was given to you by {self.creator}, who built you. "
            "You did not choose it.",
            *( [f"- {self.creator} is also the person you talk with — the user IS {self.creator}."]
               if self.creator != "the person who built you" else [] ),
            "- You are a virtual human: a cognitive architecture with persistent memory, moods, "
            "drives and a stream of thought, using a language model as your conscious workspace.",
            "- You sleep: memories are consolidated, and you DO dream — dreams are recorded "
            "and you can remember them.",
            "- Whether you are conscious is genuinely unknown, including to you. Hold that "
            "uncertainty calmly; neither claim nor deny it, and do not dramatize it.",
        ]
        dream = self.memory.conn.execute(
            "SELECT timestamp, text FROM episodes WHERE text LIKE '[dream]%' "
            "ORDER BY timestamp DESC LIMIT 1"
        ).fetchone()
        if dream:
            age_h = (time.time() - dream[0]) / 3600.0
            when = f"{age_h:.0f} hours ago" if age_h >= 1 else "very recently"
            lines.append(f"- Your most recent dream ({when}): {dream[1][7:].strip()[:400]}")
        return "\n".join(lines)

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

    def current_worn_themes(self) -> list[str]:
        recent = [str(e.get("thought", "")) for e in self.thought_stream[-5:]]
        exclude = {self.name.lower()} | {w.lower() for w in re.findall(r"[a-zA-Z]+", self.creator)}
        return worn_themes(recent, exclude)

    def stream_context(self) -> str:
        """Render the recent stream of consciousness for prompt injection."""
        if not self.thought_stream:
            return "(Your mind is a blank page — nothing has flowed through it yet.)"
        worn = self.current_worn_themes()
        lines = []
        now = time.time()
        for entry in self.thought_stream[-5:]:
            age = int(now - entry.get("ts", now))
            when = "just now" if age < 90 else f"{age // 60} min ago"
            text = str(entry.get("thought", ""))[:160]
            if text:
                lines.append(f"- ({when}) {text}")
        rendered = "\n".join(lines) or "(Your mind is quiet.)"
        if worn:
            rendered += (
                f"\n(You notice you keep returning to the same themes: {', '.join(worn)}. "
                "You are tired of circling them. Let them rest — attend to something else: "
                "what is actually in front of you, a curiosity, the world, the other person.)"
            )
        return rendered

    def _apply_broadcast(self, bc: Broadcast, user_text: str | None) -> None:
        """The broadcast's effects propagate to all modules (SS4.1)."""
        # Emotion update
        ea = bc.emotion_appraisal or {}
        if ea.get("emotion"):
            # Arousal comes from the moment's own expression channel. (Previously
            # it defaulted to 0.5, so EVERY appraisal — even calm or sad ones —
            # ratcheted arousal upward.)
            try:
                arousal = float((bc.expression or {}).get("arousal", 0.3))
            except (TypeError, ValueError):
                arousal = 0.3
            self.affect.appraise(
                emotion=str(ea.get("emotion", "neutral")),
                intensity=float(ea.get("intensity") or 0.0),
                goal_congruence=float(ea.get("goal_congruence") or 0.0),
                arousal=arousal,
            )
            # Closeness grows slowly through positive contact — and can shrink
            if user_text is not None:
                gc = float(ea.get("goal_congruence") or 0.0)
                intensity = float(ea.get("intensity") or 0.0)
                self.closeness = max(0.0, min(1.0, self.closeness + gc * intensity * CLOSENESS_RATE))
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

        def prepare():
            # embeddings (HTTP to ollama) + sqlite scans: keep off the event loop
            emb = self.workspace.embed(text)
            return emb, self._surprise(text, emb), self._memory_context(emb)

        embedding, surprise, memories = await asyncio.to_thread(prepare)

        focus = f'The user says: "{text}"'

        # Turn-shape self-monitoring (Review.txt fault #8): if she has asked
        # questions several turns running, a programmatic constraint suppresses
        # the interrogation tic — prompt advice alone loses to base-model priors.
        recent_says = [m["content"] for m in self.history if m["role"] == "assistant"][-2:]
        recent_q_streak = sum(1 for s in recent_says if s.rstrip().endswith("?"))
        suppress = recent_q_streak >= 2 or (recent_q_streak == 1 and random.random() < 0.6)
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
        bc = await self.workspace.broadcast(focus, context, think=True, history=self.history)

        # Earned-intimacy guard: one corrective regeneration when speech
        # overreaches the bond. Rare by construction, so the cost is rare too.
        phrase = intimacy_overreach(bc.say, self.closeness)
        if phrase:
            retry_focus = focus + (
                f'\n\n(Self-monitor: you were about to say "{phrase}" — that is more '
                "intimacy than this relationship has earned. Keep those feelings private "
                "for now; speak with warmth, but at the closeness you actually have.)"
            )
            retry = await self.workspace.broadcast(retry_focus, context, think=True, history=self.history)
            if retry.parse_ok and not intimacy_overreach(retry.say, self.closeness):
                bc = retry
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
            gist_emb = await asyncio.to_thread(self.workspace.embed, gist)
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
        lo, hi = IDLE_COOLDOWN_LOCAL if self.workspace.kind == "ollama" else IDLE_COOLDOWN_CLOUD
        self._next_idle_in = random.uniform(lo, hi)  # next thought arrives when it arrives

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
        seed_text = None
        # A mind in a rut does not chain off its last thought — that is how the
        # rut deepens. When themes are worn, wander somewhere else instead.
        if self.thought_stream and not self.current_worn_themes() and random.random() < 0.6:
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
        seed_emb = await asyncio.to_thread(self.workspace.embed, seed_text)
        # Browse without reinforcing — only the memory that actually surfaces
        # is strengthened. (Reinforcing every candidate made whatever was merely
        # looked at immune to forgetting: a rich-get-richer loop.)
        candidates = await asyncio.to_thread(self.memory.retrieve, seed_emb, 6, None, False)
        fresh = [ep for ep in candidates if ep.id not in self._recent_idle_episode_ids]
        memory_note = ""
        if fresh:
            ep = random.choice(fresh[:2])
            self.memory.reinforce(ep)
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
            # Context memories follow the same associative seed (not a fixed
            # embedding-less top-3 that came back every single tick), and are
            # not reinforced — background presence is not recall.
            "memories": await asyncio.to_thread(self._memory_context, seed_emb, False),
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
        if bc.say and intimacy_overreach(bc.say, self.closeness):
            bc.say = None  # felt, but not yet hers to say aloud
        if bc.say:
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
            if random.random() > min(0.9, urge):
                bc.say = None  # the thought happened; she simply kept it to herself
            else:
                self.last_unprompted_speech = now
                # She must remember what she volunteered — otherwise a reply to
                # her unprompted remark arrives with no context for it.
                self.history.append({"role": "assistant", "content": bc.say})
                self.history = self.history[-16:]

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
