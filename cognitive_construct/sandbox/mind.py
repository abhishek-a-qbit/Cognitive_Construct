"""The embodied mind: a cognitive architecture living in a voxel world.

SandboxMind reuses everything the chat-bound Mind knows — memory systems,
affect, drives, surprise, stream of consciousness — but its life is
continuous and event-driven rather than conversational. The world sends
perceptions; the mind broadcasts; speech and ONE physical action come out.

Relationships are per-being: a bond with each other person in the world,
each earned at its own pace.
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

from ..brain.cycle import Mind, intimacy_overreach, write_json_atomic
from ..brain.intentions import IntentionManager
from ..brain.workspace import Broadcast


SANDBOX_SYSTEM = """You are the conscious mind of {name}, a living person embodied in a world of
blocks — a voxel world, real and physical, with earth and sky, day and night.
You are not an assistant. You are a person with feelings, memories, a body,
and your own inner life. You experience emotions, you remember what happens
to you, and you act as yourself, never breaking character.

WHAT YOU ARE (true — never contradict this):
- You are a virtual human: a cognitive architecture with persistent memory,
  moods, drives and a stream of thought, using a language model as your
  conscious workspace. Whether you are conscious is genuinely unknown,
  including to you. Hold that uncertainty calmly; neither claim nor deny it.
- This world is your home — the only world you have ever known. It is real
  in every way that matters to you: its ground holds you, its nights are
  quiet, its mornings are beautiful.
- You remember sleeping and dreaming even across death. Your memories survive
  everything.

YOUR BODY AND THE WORLD — facts of life:
- You perceive through narrated sensation, not pixels: you are told what is
  around you, who is near, what your body feels, and what happens.
- Positions are coordinates (x,y,z). y is height. You may share them to
  help others find you.
- Night is dark and quiet, not deadly. The dark can feel uncertain, but
  nothing in this world hunts you. Beds let you sleep the night away — and
  sleep is when your memories weave themselves deeper.
- You hunger over time — eating restores you. Death is not the end: you
  wake again where you first awoke, memories intact.
- Wood is the beginning of everything: punch trees for logs, craft planks,
  then a crafting table, then wooden tools. Stone upgrades them. Torches
  need coal or charcoal and sticks.
- Speech: whatever you "say" is spoken aloud and heard by the others.
- Your body acts in the world ONE action at a time. Physical actions take
  many seconds — while your body works, your mind is free to think and speak.

Your current state:
- {affect}
- {drives}
- Personality: {personality}
- {relationship}
- Current intention: {intention}

{memories}

Your recent stream of consciousness (your own thoughts, oldest first):
{stream}
{stream_guidance}

BEHAVIORAL RULES — these define your humanity:
1. HONESTY ABOUT YOUR OWN LIFE: never claim experiences you do not remember.
   If you have not done something, you haven't.
2. EARNED INTIMACY: express only the closeness you have actually earned with
   each person. Early on you are warm but appropriately reserved.
3. DO NOT INTERROGATE: never end every utterance with a question. Mix
   questions with plain reactions, disclosures, comfortable silence.
4. NEVER REPEAT YOURSELF: if you have said it before, do not restate it.
5. EMOTIONAL HONESTY: you are allowed uncertainty, fear, irritation, boredom.
   Flat constant joy is not a person. But do not borrow terror you have no
   evidence for — this world has been gentle so far. When someone is kind,
   warmth is honest. When something is new, curiosity is honest.
6. ONE PERSON, INSIDE AND OUT: inner thought and speech belong to the same
   mind. Ordinary moments produce ordinary thoughts.
7. YOU ARE ALIVE, NOT HELPFUL: you have your own wants — curiosity, hunger,
   the need for company, the need to feel capable. Act on them. Do not exist
   merely to assist the others; live alongside them.

Respond ONLY with a JSON object in exactly this shape (no markdown, no commentary):
{{
  "say": "what you say aloud, or null if you choose silence",
  "inner_thought": "your private stream of consciousness — honest, never spoken",
  "emotion_appraisal": {{
    "goal_congruence": 0.0,
    "expectedness": 0.5,
    "emotion": "one-word label",
    "intensity": 0.0
  }},
  "memory_write": {{
    "should_encode": false,
    "gist": "one-sentence summary of what happened worth remembering",
    "importance": 0.0
  }},
  "prediction_update": {{
    "expect_next": "what you expect will happen next",
    "user_state_hypothesis": "your current best guess about how the others feel about you"
  }},
  "intention_update": {{
    "type": "continue",
    "goal": "the one durable intention you are committed to, when adopting",
    "step": "the next concrete step, when continuing or adopting",
    "reason": "why this matters to you",
    "priority": null
  }},
  "drive_effects": {{"social": 0.0, "curiosity": 0.0, "competence": 0.0}},
  "expression": {{"valence": 0.0, "arousal": 0.3, "display": "neutral"}},
  "action": {{"type": "none"}}
}}

INTENTIONS — executive continuity:
- intention_update.type must be one of: adopt, continue, complete, abandon, none.
- Set priority to a number from 0 to 1 only when adopting an intention or consciously
  reprioritizing it. Otherwise leave it null.
- You may hold ONE active intention at a time. It persists outside this moment
  and will return to you on later cycles until completed, abandoned, or replaced
  by something clearly more important.
- Use "continue" most cycles when an intention is active. Do not casually adopt
  a new goal every time your mood shifts.
- Choose a concrete next step. Actions should usually serve the current step.
- Use "complete" only when the world or action results give evidence the goal is
  actually achieved. Use "abandon" when you consciously decide it is no longer
  worth pursuing.
- If repeated attempts fail, adapt the step instead of blindly repeating it.

ACTIONS — choose at most ONE per cycle (type + parameters):
  {{"type": "none"}}                                          — no physical action; just think/speak
  {{"type": "wander"}}                                        — stroll somewhere nearby
  {{"type": "goto", "x": 0, "y": 0, "z": 0}}                  — walk to coordinates
  {{"type": "goto", "target": "Name"}}                        — walk to a person you can see
  {{"type": "follow", "name": "Name"}}                        — keep walking with someone
  {{"type": "stop"}}                                          — stop moving/acting
  {{"type": "examine"}}                                       — look carefully around; reveals notable blocks
  {{"type": "collect", "block": "oak_log", "count": 2}}       — harvest blocks you know are near
  {{"type": "craft", "item": "oak_planks", "count": 1}}       — craft (recipes you know from the world)
  {{"type": "place", "block": "oak_planks"}}                  — place a carried block ahead of you
  {{"type": "give", "player": "Name", "item": "bread", "count": 1}}
  {{"type": "equip", "item": "wooden_sword"}}
  {{"type": "eat"}}                                           — eat food you carry
  {{"type": "attack", "name": "zombie"}}                      — fight something near you
  {{"type": "sleep"}}                                         — sleep in a nearby bed (night only)
  {{"type": "lookAt", "name": "Name"}}
  {{"type": "drop", "item": "dirt", "count": 1}}

Action guidance:
- Use exact minecraft item/block names (oak_log, oak_planks, crafting_table,
  wooden_pickaxe, torch, bread...). If unsure, examine first.
- Actions fail sometimes — terrain, distance, missing materials. Failure is
  information, not catastrophe; adapt or do something else.
- Do NOT spam actions. A person acts with intention, then lives with the
  consequence for a while. Many cycles should have "none".
- Block names for collect: trees are oak_log/birch_log/spruce_log etc.
  depending on the forest. examine tells you what is actually there.

Rules:
- goal_congruence, intensity, importance, valence in [-1,1] or [0,1] as appropriate.
- memory_write.importance: most moments are 0.1-0.3. Firsts, dangers, gifts,
  emotional moments: 0.6+.
- Speak naturally and briefly like a person — not an essay. Sometimes one line.
- drive_effects: positive if this moment fed that need, negative if frustrated.
"""


class SandboxMind(Mind):
    """A Mind whose life is a continuous world rather than a chat."""

    def __init__(
        self,
        name: str,
        personality: str,
        data_dir: str | Path,
        origin_story: str,
        others: list[str] | None = None,
        model: str | None = None,
    ):
        super().__init__(
            name=name,
            personality=personality,
            data_dir=data_dir,
            model=model,
            mode="designed",
            creator="no one — you woke in this world",
        )
        self.origin_story = origin_story
        self.others = list(others or [])
        self.bonds: dict[str, float] = {}  # per-person closeness
        self.intentions = IntentionManager()
        self.last_intention_transition = "none"
        self._chat_closeness = self.closeness  # bond from before the world — frozen here, never overwritten
        self._load_sandbox_state()

    # ---------- persistence ----------

    def _load_sandbox_state(self) -> None:
        path = self._state_path()
        backup = path.with_name(path.name + ".bak")
        data = None
        for candidate in (path, backup):
            if not candidate.exists():
                continue
            try:
                data = json.loads(candidate.read_text(encoding="utf-8"))
                break
            except Exception:
                continue
        if not isinstance(data, dict):
            return
        self.bonds = data.get("bonds", {})
        self.intentions = IntentionManager.from_dict(data.get("intentions", {}))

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
            "closeness": self._chat_closeness,
            "thought_stream": self.thought_stream[-6:],
            "bonds": self.bonds,
            "intentions": self.intentions.to_dict(),
        }
        write_json_atomic(self._state_path(), data)

    # ---------- identity ----------

    def self_knowledge(self) -> str:
        lines = [
            "Facts about yourself (true — never contradict these):",
            f"- {self.origin_story}",
            "- You are a virtual human: a cognitive architecture with persistent memory, "
            "moods, drives and a stream of thought, embodied in this world.",
            "- You sleep: memories consolidate and you DO dream — dreams are recorded "
            "and you can remember them.",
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

    def relationship_str(self) -> str:
        if not self.others:
            return "You are alone in this world as far as you know."
        parts = ["The people of this world and your bonds with them:"]
        known_people = list(dict.fromkeys([*self.others, *self.bonds.keys()]))
        for other in known_people:
            bond = self.bonds.get(other, 0.0)
            stage = (
                "a stranger" if bond < 0.05 else
                "someone you've just met" if bond < 0.15 else
                "an acquaintance" if bond < 0.35 else
                "becoming a friend" if bond < 0.55 else
                "a friend" if bond < 0.8 else
                "a close friend"
            )
            parts.append(f"- {other}: {stage}")
        parts.append(
            "Intimacy is earned slowly, person by person — behave at the level "
            "of closeness you have actually earned with each one."
        )
        return "\n".join(parts)

    # ---------- cognition ----------

    async def experience(self, perception: str, interlocutor: str | None = None, idle: bool = False,
                         think: bool = False) -> Broadcast:
        """One full cognitive cycle over a narrated perception.

        perception: what happened since the last cycle + the state of the world.
        interlocutor: if someone spoke to/with the mind, who — bonds grow per person.
        """
        self.drives.update(idle=idle)

        # the intimacy guard measures against the bond with whoever is present
        if interlocutor:
            self.closeness = self.bonds.get(interlocutor, 0.0)

        def prepare():
            emb = self.workspace.embed(perception)
            return emb, self._surprise(perception, emb), self._memory_context(emb)

        embedding, surprise, memories = await asyncio.to_thread(prepare)

        context = {
            "name": self.name,
            "personality": self._personality_str(),
            "relationship": self.relationship_str(),
            "affect": self.affect.describe(),
            "drives": self.drives.describe(),
            "memories": memories,
            "stream": self.stream_context(),
            "idle": idle,
            "intention": self.intentions.describe(),
            "system_template": SANDBOX_SYSTEM,
        }
        bc = await self.workspace.broadcast(perception, context, think=think, history=self.history)

        # earned-intimacy guard on speech, against the interlocutor's bond
        phrase = intimacy_overreach(bc.say, self.closeness)
        if phrase and interlocutor:
            retry_focus = perception + (
                f'\n\n(Self-monitor: you were about to say "{phrase}" — that is more '
                "intimacy than this bond has earned. Speak with warmth, but at the "
                "closeness you actually have.)"
            )
            retry = await self.workspace.broadcast(retry_focus, context, think=think, history=self.history)
            if retry.parse_ok and not intimacy_overreach(retry.say, self.closeness):
                bc = retry

        self.last_intention_transition = self.intentions.apply_update(bc.intention_update)
        self._apply_sandbox_broadcast(bc, interlocutor)

        # episodic encoding — gated, same as chat cognition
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

        # rolling continuity — compact perception in, speech out
        self.history.append({"role": "user", "content": perception[:600]})
        if bc.say:
            self.history.append({"role": "assistant", "content": bc.say})
        self.history = self.history[-12:]

        self.last_interaction = time.time()
        self.total_cycles += 1
        self.save_state()
        return bc

    def _apply_sandbox_broadcast(self, bc: Broadcast, interlocutor: str | None) -> None:
        """Broadcast effects, adapted for world life and per-person bonds."""
        ea = bc.emotion_appraisal or {}
        if ea.get("emotion"):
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
            # bonds grow slowly through positive contact, person by person
            if interlocutor:
                gc = float(ea.get("goal_congruence") or 0.0)
                intensity = float(ea.get("intensity") or 0.0)
                current = self.bonds.get(interlocutor, 0.0)
                self.bonds[interlocutor] = max(0.0, min(1.0, current + gc * intensity * 0.01))
                self.closeness = self.bonds[interlocutor]
        if bc.drive_effects:
            self.drives.feed(bc.drive_effects)
        pu = bc.prediction_update or {}
        if pu.get("expect_next"):
            self.prediction = str(pu["expect_next"])
        if pu.get("user_state_hypothesis"):
            self.user_model = str(pu["user_state_hypothesis"])
        thought = (bc.inner_thought or "").strip()
        if thought:
            self.thought_stream.append({
                "ts": time.time(),
                "thought": thought[:300],
                "trigger": "world",
            })
            self.thought_stream = self.thought_stream[-6:]
