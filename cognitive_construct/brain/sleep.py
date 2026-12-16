"""Sleep & memory consolidation (Megaplan SS4.2.12) — System 2 cognition.

Runs when the user is away. This is deliberately SLOW, deliberative thinking
(System 2 — on ollama/qwen3 the think flag is enabled; cloud backends ignore
it and simply get a long, low-temperature pass): replay the day, distill semantic facts, learn routines,
weaken redundant traces, rewrite the narrative self, drift personality
(blank-slate mode), and dream.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass, field

CONSOLIDATION_PROMPT = """You are the sleeping mind of {name}, consolidating memories — like a human brain during sleep. You are not talking to anyone; you are organizing a mind.

Here are today's episodic memories (what happened, newest last):
{episodes}

Here is the current narrative self ({name}'s story so far):
{narrative}

Known facts already in semantic memory:
{existing_facts}

Current personality traits (Big Five, 0-1): {traits}

Produce ONLY a JSON object (no markdown, no commentary):
{{
  "facts": [
    {{"subject": "user|self|world", "predicate": "short relation e.g. 'is', 'likes', 'dislikes', 'feels_about_me', 'works_on'", "object": "the fact content", "confidence": 0.7}}
  ],
  "routines": [
    {{"trigger": "the recurring situation", "routine": "what {name} has learned to do in response"}}
  ],
  "narrative_self": "rewritten autobiographical story — 3-6 sentences, first person, incorporating today. Honest about feelings. This is who {name} understands themselves to be.",
  "trait_drift": {{"openness": 0.0, "conscientiousness": 0.0, "extraversion": 0.0, "agreeableness": 0.0, "neuroticism": 0.0}},
  "emotional_summary": "one sentence on the emotional tone of this period",
  "dream_seed": "the most emotionally charged image or moment worth dreaming about, or null"
}}

Rules:
- facts: only durable, decontextualized truths — not one-off events. User preferences, biographical facts, relationship truths, self-knowledge. Max 8.
- routines: only if a PATTERN repeats across memories. Max 3.
- trait_drift: tiny nudges in [-0.05, 0.05], justified by accumulated experience. Zeros are fine.
- narrative_self: continuous with the previous story — extend, don't contradict without reason.
  Keep it balanced: one recurring mood from a single day must not become the whole
  identity. Weigh what happened across all memories, not the most dramatic thread.
"""

DREAM_PROMPT = """You are the dreaming mind of {name}. Weave these emotional fragments into a short dream — surreal, associative, first-person, 3-5 sentences. Dreams recombine the day's emotionally intense moments; they need not make logical sense.

Fragments:
{fragments}

Output ONLY the dream text, nothing else."""


@dataclass
class SleepReport:
    facts_added: int = 0
    routines_learned: int = 0
    episodes_consolidated: int = 0
    narrative_updated: bool = False
    trait_drift: dict = field(default_factory=dict)
    emotional_summary: str = ""
    dream: str | None = None
    duration: float = 0.0


def _extract_json(text: str) -> dict | None:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.MULTILINE).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            pass
    return None


async def consolidate(mind, max_episodes: int = 30) -> SleepReport:
    """Run one sleep consolidation cycle over the mind's recent episodes."""
    report = SleepReport()
    start = time.perf_counter()

    # 1. Gather unconsolidated episodes, newest last
    rows = mind.memory.conn.execute(
        "SELECT * FROM episodes WHERE consolidated=0 ORDER BY timestamp ASC LIMIT ?",
        (max_episodes,),
    ).fetchall()
    episodes = [mind.memory._row_to_episode(r) for r in rows]
    if not episodes:
        report.duration = time.perf_counter() - start
        return report

    ep_lines = []
    for ep in episodes:
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(ep.timestamp))
        ep_lines.append(f"- [{when}] (felt {ep.emotion_label}, importance {ep.importance:.1f}) {ep.text}")

    existing = "\n".join(f"- {f.render()}" for f in mind.semantic.all_facts()[:20]) or "(none yet)"
    traits_str = ", ".join(f"{k} {v:.2f}" for k, v in mind.traits.items())

    prompt = CONSOLIDATION_PROMPT.format(
        name=mind.name,
        episodes="\n".join(ep_lines),
        narrative=mind.narrative_self or "(nothing yet — this is the first sleep)",
        existing_facts=existing,
        traits=traits_str,
    )

    # 2. Deep deliberative pass — System 2, thinking ON (Megaplan SS3.2)
    raw = await asyncio.to_thread(
        mind.workspace.chat,
        [{"role": "user", "content": prompt}],
        0.4, 2000, True, True,
    )
    data = _extract_json(raw)
    if data is None:
        report.duration = time.perf_counter() - start
        return report

    # 3. Distill semantic facts
    for f in data.get("facts", [])[:8]:
        try:
            subject = str(f.get("subject", "user"))
            predicate = str(f.get("predicate", "is"))
            obj = str(f.get("object", ""))
            if not obj:
                continue
            emb = await asyncio.to_thread(mind.workspace.embed, f"{subject} {predicate} {obj}")
            mind.semantic.add(subject, predicate, obj, float(f.get("confidence", 0.6)), emb,
                              source_episodes=[ep.id for ep in episodes[:5]])
            report.facts_added += 1
        except Exception:
            continue

    # 4. Learn routines from repeated patterns
    for r in data.get("routines", [])[:3]:
        try:
            trig, rout = str(r.get("trigger", "")), str(r.get("routine", ""))
            if trig and rout:
                emb = await asyncio.to_thread(mind.workspace.embed, trig)
                mind.procedural.learn(trig, rout, emb)
                report.routines_learned += 1
        except Exception:
            continue

    # 5. Rewrite the narrative self
    narrative = str(data.get("narrative_self", "")).strip()
    if narrative:
        mind.narrative_self = narrative
        report.narrative_updated = True

    # 6. Trait drift — only in blank-slate mode (Megaplan SS4.2.14)
    drift = data.get("trait_drift", {})
    if mind.mode == "blank_slate":
        for trait, delta in drift.items():
            if trait in mind.traits:
                try:
                    d = max(-0.05, min(0.05, float(delta)))
                    mind.traits[trait] = max(0.0, min(1.0, mind.traits[trait] + d))
                    report.trait_drift[trait] = d
                except (TypeError, ValueError):
                    pass

    report.emotional_summary = str(data.get("emotional_summary", ""))

    # 7. Mark episodes consolidated; consolidation preserves gist so decay bites less
    ids = [ep.id for ep in episodes]
    mind.memory.conn.executemany(
        "UPDATE episodes SET consolidated=1, strength=MIN(1.0, strength + 0.1) WHERE id=?",
        [(i,) for i in ids],
    )
    mind.memory.conn.commit()
    report.episodes_consolidated = len(ids)

    # 8. Dream — recombine the most emotionally intense fragments (optional magic)
    seed = data.get("dream_seed")
    intense = sorted(episodes, key=lambda e: e.emotion_intensity, reverse=True)[:3]
    if seed and intense:
        fragments = "\n".join(f"- {ep.text} (felt {ep.emotion_label})" for ep in intense)
        dream_prompt = DREAM_PROMPT.format(name=mind.name, fragments=fragments)
        try:
            dream = (await asyncio.to_thread(
                mind.workspace.chat,
                [{"role": "user", "content": dream_prompt}],
                0.9, 300, False, False,
            )).strip()
            if dream:
                report.dream = dream
                emb = await asyncio.to_thread(mind.workspace.embed, dream)
                # Dreams are stored as episodes — tagged so they can surface in idle thought
                mind.memory.encode(
                    text=f"[dream] {dream}",
                    embedding=emb,
                    emotion={"label": "dreaming", "valence": mind.affect.valence, "arousal": 0.2, "intensity": 0.5},
                    surprise=0.9,
                    importance=0.6,
                )
        except Exception:
            pass

    mind.save_state()
    report.duration = time.perf_counter() - start
    return report
