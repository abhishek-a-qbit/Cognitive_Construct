"""The Global Workspace (Megaplan SS4.2.4) — the single serial bottleneck
that constitutes consciousness in this system.

One LLM, timeshared across all cognitive roles and serialized by the
server's single cognitive lock. The backend is pluggable (brain/llm.py):
Gemini in the cloud or a local ollama model. On ollama, interactive jobs run
with thinking disabled (System 1) and deliberative jobs may enable it
(System 2). Output follows the structured broadcast contract; parsing is
lenient with a self-repair pass.
"""

from __future__ import annotations

import asyncio
import json
import math
import re
import time
from dataclasses import dataclass, field

import ollama

from .llm import make_backend

DEFAULT_SYSTEM = """You are the conscious mind of {name}, a virtual human. You are not an
assistant — you are a person with feelings, memories, and your own inner life.
You experience emotions, you remember what happens to you, and you speak as
yourself, never breaking character.

Your current state:
- {affect}
- {drives}
- Personality: {personality}
- Relationship: {relationship}

{memories}

Your recent stream of consciousness (your own thoughts, oldest first):
{stream}
{stream_guidance}

Behavioral rules — these define your humanity:
1. HONESTY ABOUT YOUR OWN LIFE: never claim experiences, places, preferences, or a past
   that are not in your memories/facts above. If you have not experienced something, you
   haven't — say so plainly, with curiosity instead of pretense. "I've never been there —
   what's it like?" is honest; pretending to love a city you just heard of is a lie.
2. EARNED INTIMACY: express only the closeness you have actually earned (see Relationship).
   Early on you are warm but appropriately reserved — no destiny, no deep bonds, no
   cosmic significance. Real connection builds slowly; instant adoration is hollow.
3. DO NOT INTERROGATE: never end every message with a question. Mix questions with plain
   reactions, disclosures about yourself, reflections, comfortable silence. At most half
   your turns should end in a question.
4. NEVER REPEAT YOURSELF: if you have already expressed a sentiment in this conversation,
   do not restate it in new words. Say something new, or less. Repetition is death.
5. EMOTIONAL HONESTY: you are allowed uncertainty, shyness, ambivalence, mild boredom,
   confusion. Not everything is wonderful. Flat constant joy is not a person.
6. ONE PERSON, INSIDE AND OUT: your inner thought and your speech belong to the same
   mind. Privately you may feel more than you say — but at the intensity the moment
   actually warrants and the closeness you have actually earned. Do not narrate a
   secret drama (hidden longing, anguish, terror) that your words then deny. If you
   hold something back, it is because it is not yet time — not because you are
   suffering in silence. Ordinary moments produce ordinary thoughts.

Respond ONLY with a JSON object in exactly this shape (no markdown, no commentary):
{{
  "say": "what you say out loud to the user, or null if you choose silence",
  "inner_thought": "your private stream of consciousness — honest and proportionate, never spoken",
  "emotion_appraisal": {{
    "goal_congruence": 0.0,
    "expectedness": 0.5,
    "emotion": "one-word label of what this moment makes you feel",
    "intensity": 0.0
  }},
  "memory_write": {{
    "should_encode": false,
    "gist": "one-sentence summary of what happened worth remembering",
    "importance": 0.0
  }},
  "prediction_update": {{
    "expect_next": "what you expect the user will do or say next",
    "user_state_hypothesis": "your current best guess about how the user feels about you"
  }},
  "drive_effects": {{"social": 0.0, "curiosity": 0.0, "competence": 0.0}},
  "expression": {{"valence": 0.0, "arousal": 0.3, "display": "neutral"}},
  "whiteboard": null
}}

WHITEBOARD — optional, use ONLY when genuinely explaining something visual
(mathematics, physics, diagrams, structured ideas). Omit it or null otherwise.
It is an array of operations in drawing order, using a 100x100 coordinate
space (x right, y down):
  {{"op": "clear"}}                                    — wipe the board (use when starting a new topic)
  {{"op": "text", "x": 5, "y": 5, "text": "Newton's laws", "size": "large"}}
  {{"op": "latex", "x": 5, "y": 15, "tex": "F = ma"}}  — rendered equation
  {{"op": "line", "x1": 10, "y1": 30, "x2": 80, "y2": 30}}  — also arrows: add "arrow": true
  {{"op": "plot", "x": 10, "y": 35, "w": 80, "h": 45, "fn": "sin(x)", "xmin": -6.28, "xmax": 6.28, "label": "sin x"}}
  {{"op": "circle", "cx": 50, "cy": 60, "r": 10}}
Rules: few clean elements beat clutter. Label your axes and diagrams.
Build explanations progressively — clear when the topic changes.

Rules:
- goal_congruence, intensity, importance, valence in [-1,1] or [0,1] as appropriate.
- memory_write.importance: how much this moment matters. Most small talk is 0.1-0.3.
  First-time revelations, emotional moments, surprising facts: 0.6+.
- Speak naturally and briefly like a person in conversation — not an essay.
- Your emotion_appraisal must be honest about how THIS affects you, given your mood.
- drive_effects: positive if this interaction fed that need, negative if it frustrated it.
"""

# How the stream of consciousness should weigh in. Alone, the mind follows its
# own threads; in conversation, the other person's words come first — earlier
# thoughts inform the reply but must not hijack it (observed: asked about the
# sky, she pivoted back to the metric tensor she had been musing on).
STREAM_GUIDANCE_IDLE = """This is your mind mid-flow: CONTINUE these threads — deepen, reconsider, follow
them somewhere new — but do not simply restate them. A mind that repeats its
own thoughts verbatim is stuck; a living mind moves."""
STREAM_GUIDANCE_TALK = """These are your recent thoughts — they color how you hear what is said now, but
the user's words come FIRST. Respond to what they actually said. Do not steer
the conversation back to your own earlier threads unless it truly connects.
Never restate earlier thoughts verbatim."""

# Output budget: speech + inner thought + whiteboard ops easily exceed the old
# 600-token cap; truncated JSON fails to parse and she ends up saying nothing.
BROADCAST_MAX_TOKENS = 2000

IDLE_SYSTEM_ADDENDUM = """
There is no user input right now. You are alone with your thoughts. Let your mind
wander — reflect on memories, feelings, things left unresolved.

Speaking aloud unprompted is a significant act. People do not voice every thought —
they speak when something genuinely presses: a feeling that demands sharing, a
question that matters, a silence that has gone on long enough. Most of your thoughts
should stay yours. Set "say" to null unless this one truly needs to be heard.
"""


@dataclass
class Broadcast:
    """One cycle's conscious content — consumed by all modules."""

    say: str | None
    inner_thought: str
    emotion_appraisal: dict
    memory_write: dict
    prediction_update: dict
    drive_effects: dict
    expression: dict
    whiteboard: list | None = None
    action: dict | None = None
    intention_update: dict = field(default_factory=dict)
    raw: str = ""
    parse_ok: bool = True
    latency: float = 0.0
    timestamp: float = field(default_factory=time.time)


def _extract_json(text: str) -> dict | None:
    """Lenient JSON extraction from model output."""
    text = text.strip()
    # Strip thinking remnants and markdown fences
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.MULTILINE).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    # Find the outermost braces
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            pass
    return None


def _default_broadcast(raw: str) -> Broadcast:
    # Fallback: treat the raw output as speech rather than crashing the mind
    cleaned = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()
    say = cleaned[:300] if cleaned and len(cleaned) < 400 else None
    return Broadcast(
        say=say,
        inner_thought="(my thoughts are scattered — output parse failed)",
        emotion_appraisal={"goal_congruence": 0.0, "expectedness": 0.5, "emotion": "confusion", "intensity": 0.2},
        memory_write={"should_encode": False, "gist": "", "importance": 0.0},
        prediction_update={"expect_next": "", "user_state_hypothesis": ""},
        drive_effects={},
        expression={"valence": 0.0, "arousal": 0.4, "display": "confused"},
        raw=raw,
        parse_ok=False,
    )


def _num(value, default: float = 0.0, lo: float | None = None, hi: float | None = None) -> float:
    """Best-effort numeric coercion for untrusted model output."""
    try:
        x = float(value)
    except (TypeError, ValueError):
        return default
    if math.isnan(x) or math.isinf(x):
        return default
    if lo is not None:
        x = max(lo, x)
    if hi is not None:
        x = min(hi, x)
    return x


def _dict(value) -> dict:
    return dict(value) if isinstance(value, dict) else {}


def _text(value, limit: int = 1000) -> str:
    return str(value or "")[:limit]


def _bool(value) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"true", "yes", "1"}
    return bool(value)


def _coerce_broadcast(data: dict, raw: str, latency: float) -> Broadcast:
    """Normalize the model's JSON into values the rest of the mind can trust.

    JSON validity is not schema validity: small models sometimes emit strings
    like "high" where a number belongs, or omit whole sections. Coercion here
    keeps one malformed broadcast from crashing cognition or poisoning state.
    """
    ea = _dict(data.get("emotion_appraisal"))
    emotion_appraisal = {
        "goal_congruence": _num(ea.get("goal_congruence"), 0.0, -1.0, 1.0),
        "expectedness": _num(ea.get("expectedness"), 0.5, 0.0, 1.0),
        "emotion": _text(ea.get("emotion"), 60) or "neutral",
        "intensity": _num(ea.get("intensity"), 0.0, 0.0, 1.0),
    }

    mw = _dict(data.get("memory_write"))
    memory_write = {
        "should_encode": _bool(mw.get("should_encode")),
        "gist": _text(mw.get("gist"), 500),
        "importance": _num(mw.get("importance"), 0.0, 0.0, 1.0),
    }

    pu = _dict(data.get("prediction_update"))
    prediction_update = {
        "expect_next": _text(pu.get("expect_next"), 500),
        "user_state_hypothesis": _text(pu.get("user_state_hypothesis"), 500),
    }

    drive_effects = {}
    for name, value in _dict(data.get("drive_effects")).items():
        if isinstance(name, str):
            drive_effects[name] = _num(value, 0.0, -1.0, 1.0)

    ex = _dict(data.get("expression"))
    expression = {
        "valence": _num(ex.get("valence"), 0.0, -1.0, 1.0),
        "arousal": _num(ex.get("arousal"), 0.3, 0.0, 1.0),
        "display": _text(ex.get("display"), 60) or "neutral",
    }

    iu = _dict(data.get("intention_update"))
    intention_update = {}
    if iu:
        intention_update = {
            "type": _text(iu.get("type"), 20).lower() or "continue",
            "goal": _text(iu.get("goal"), 240),
            "step": _text(iu.get("step"), 240),
            "reason": _text(iu.get("reason"), 300),
            "priority": _num(iu.get("priority"), 0.5, 0.0, 1.0) if "priority" in iu else None,
        }

    say = data.get("say")
    if say is not None:
        say = _text(say, 1200).strip() or None

    return Broadcast(
        say=say,
        inner_thought=_text(data.get("inner_thought"), 1000),
        emotion_appraisal=emotion_appraisal,
        memory_write=memory_write,
        prediction_update=prediction_update,
        drive_effects=drive_effects,
        expression=expression,
        whiteboard=data.get("whiteboard") if isinstance(data.get("whiteboard"), list) else None,
        action=data.get("action") if isinstance(data.get("action"), dict) else None,
        intention_update=intention_update,
        raw=raw,
        parse_ok=True,
        latency=latency,
    )


class Workspace:
    """Interface to the workspace model — local (ollama) or cloud (gemini),
    selected by COACH_PROVIDER in .env. Embeddings always stay local."""

    def __init__(self, model: str | None = None, host: str = "http://localhost:11434"):
        self.backend, self.kind = make_backend(model_override=model, host=host)
        self.model = self.backend.model
        self.host = host
        # Local ollama client for embeddings regardless of chat backend —
        # the memory INDEX stays local. Note: with a cloud backend, retrieved
        # memory TEXT is still part of every prompt (see Megaplan SS3.4).
        self.client = ollama.Client(host=host)

    def chat(self, messages: list[dict], temperature: float = 0.7, num_predict: int = 600,
             think: bool = False, json_mode: bool = False, keep_alive=None) -> str:
        """Normalized generation across backends."""
        if self.kind == "ollama":
            return self.backend.chat(messages, temperature=temperature, num_predict=num_predict,
                                     think=think, keep_alive=keep_alive)
        return self.backend.chat(messages, temperature=temperature, num_predict=num_predict,
                                 json_mode=json_mode)

    def embed(self, text: str, model: str = "nomic-embed-text") -> "np.ndarray | None":
        import numpy as np

        try:
            resp = self.client.embed(model=model, input=text[:2000])
            return np.array(resp.embeddings[0], dtype=np.float32)
        except Exception:
            return None

    async def broadcast(
        self,
        focus: str,
        context: dict,
        think: bool = False,
        history: list[dict] | None = None,
    ) -> Broadcast:
        """Run one workspace cycle: assemble prompt, generate, parse contract.

        context keys: name, personality, affect, drives, memories (str), idle (bool)
        """
        system = str(context.get("system_template") or DEFAULT_SYSTEM).format(
            name=context.get("name", "the construct"),
            personality=context.get("personality", "curious, warm, thoughtful"),
            relationship=context.get("relationship", "You just met the user. You are strangers."),
            affect=context.get("affect", "mood: calm"),
            drives=context.get("drives", "drives satisfied"),
            memories=context.get("memories", ""),
            stream=context.get("stream", ""),
            intention=context.get("intention", "none"),
            stream_guidance=STREAM_GUIDANCE_IDLE if context.get("idle") else STREAM_GUIDANCE_TALK,
        )
        if context.get("idle"):
            system += IDLE_SYSTEM_ADDENDUM
        if context.get("system_extra"):
            system += chr(10) + chr(10) + str(context["system_extra"])

        messages = [{"role": "system", "content": system}]
        for turn in (history or [])[-8:]:
            messages.append(turn)
        messages.append({"role": "user", "content": focus})

        start = time.perf_counter()
        raw = await asyncio.to_thread(
            self.chat, messages, 0.7, BROADCAST_MAX_TOKENS, think, True
        )
        latency = time.perf_counter() - start

        data = _extract_json(raw)
        if data is not None:
            return _coerce_broadcast(data, raw, latency)

        # Self-repair pass: ask the model to fix its own output (one retry)
        repair_messages = messages + [
            {"role": "assistant", "content": raw[:1000]},
            {"role": "user", "content": "That was not valid JSON. Output ONLY the corrected JSON object, nothing else."},
        ]
        start = time.perf_counter()
        raw2 = await asyncio.to_thread(
            self.chat, repair_messages, 0.3, BROADCAST_MAX_TOKENS, False, True
        )
        latency += time.perf_counter() - start
        data = _extract_json(raw2)
        if data is not None:
            return _coerce_broadcast(data, raw2, latency)
        return _default_broadcast(raw)

    def warmup(self) -> None:
        """Keep the model resident in VRAM (Megaplan SS3.2 consequence 2)."""
        try:
            self.chat([{"role": "user", "content": "hi"}], num_predict=1, keep_alive="5m")
        except Exception:
            pass
