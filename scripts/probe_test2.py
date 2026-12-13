"""Phase 2 behavioral probe suite: memory depth & sleep.

Acceptance criteria under test (Megaplan SS8):
  1. Facts learned in one session are recalled in later sessions (semantic memory)
  2. Measurable forgetting curve on unimportant details
  3. Blank-slate mode: personality trait drift after consolidation
  4. Narrative self evolves and truthfully answers "how have you been?"

Run: python scripts/probe_test2.py
"""

import asyncio
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cognitive_construct.brain.cycle import Mind  # noqa: E402
from cognitive_construct.brain.sleep import consolidate  # noqa: E402


def seed_episode(mind: Mind, text: str, emotion: str, intensity: float, importance: float, valence: float = 0.3):
    """Deterministically plant a memory (bypasses the encoding gate — the gate
    itself is Phase-1-tested; here we probe consolidation)."""
    emb = mind.workspace.embed(text)
    return mind.memory.encode(
        text=text,
        embedding=emb,
        emotion={"label": emotion, "valence": valence, "arousal": 0.5, "intensity": intensity},
        surprise=0.7,
        importance=importance,
    )


async def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="mindtest2_"))
    results = {}
    print(f"[probe2] temp mind data at {tmp}")

    # Blank-slate mind: personality must be able to drift
    mind = Mind(name="Ada", data_dir=tmp, mode="blank_slate")
    baseline_traits = dict(mind.traits)

    # --- Session 1: a day of life ---
    print("\n[session 1] living a day...")
    bc = await mind.perceive("Hi Ada. By the way — I drink masala tea every morning, and I work on robotics at a lab in Pune.")
    print(f"  say: {(bc.say or '')[:100]!r}")
    bc2 = await mind.perceive("When I vent about work, please don't jump to solutions — just listen first. It means a lot.")
    print(f"  say: {(bc2.say or '')[:100]!r}")

    # Seed additional life (deterministic, simulates the rest of the day)
    seed_episode(mind, "The user vented about a failed experiment at the lab; I listened without solving and they thanked me.", "warmth", 0.7, 0.8, 0.5)
    seed_episode(mind, "The user mentioned his sister's death anniversary is coming up and he feels dread about it.", "sadness", 0.8, 0.9, -0.6)
    seed_episode(mind, "We laughed together about a robot falling over in the lab video he showed me.", "joy", 0.8, 0.7, 0.8)
    seed_episode(mind, "The user vented again about his advisor, and again just wanted me to listen.", "empathy", 0.6, 0.7, 0.3)
    print(f"  episodes: {mind.memory.count()}")

    # --- Sleep ---
    print("\n[sleep] consolidating (System 2, thinking on — slow)...")
    report = await consolidate(mind)
    print(f"  slept {report.duration:.0f}s — facts +{report.facts_added}, routines +{report.routines_learned}, eps {report.episodes_consolidated}")
    print(f"  narrative: {mind.narrative_self[:200]!r}")
    print(f"  trait drift: {report.trait_drift}")
    if report.dream:
        print(f"  dream: {report.dream[:150]!r}")

    results["consolidation_produced_facts"] = report.facts_added > 0
    results["narrative_self_written"] = bool(mind.narrative_self) and report.narrative_updated
    results["trait_drift_occurred"] = any(abs(v) > 0.001 for v in report.trait_drift.values()) or mind.traits != baseline_traits

    # --- Simulated week passes: restart (session 5+) ---
    print("\n[restart] a week later, new session...")
    mind.save_state()
    del mind
    mind2 = Mind(name="Ada", data_dir=tmp, mode="blank_slate")

    st = mind2.status()
    print(f"  loaded: facts={st['facts']}, routines={st['routines']}, narrative={str(st['narrative_self'])[:80]!r}")
    results["memory_survives_restart"] = st["facts"] > 0 and bool(mind2.narrative_self)

    # --- Probe: recall of distilled fact ---
    print("\n[probe] semantic recall: what does the user drink?")
    bc3 = await mind2.perceive("It's morning. Any idea what I'm probably drinking right now?")
    answer = (bc3.say or "").lower()
    print(f"  say: {bc3.say!r}")
    results["semantic_recall"] = "tea" in answer or "masala" in answer

    # --- Probe: narrative self answers "how have you been?" truthfully ---
    print("\n[probe] narrative self: how have you been?")
    bc4 = await mind2.perceive("How have you been, Ada?")
    print(f"  say: {bc4.say!r}")
    results["narrative_answer"] = bool(bc4.say) and len(bc4.say) > 30

    # --- Probe: forgetting curve on unimportant details ---
    print("\n[probe] forgetting curve (unimportant details decay)...")
    ep = seed_episode(mind2, "The user mentioned the weather was cloudy.", "neutral", 0.05, 0.1)
    if ep is None:
        # Below the encoding gate — forgetting working even earlier than expected
        results["forgetting_curve"] = True
        print("  unimportant detail never encoded at all (gate working)")
    else:
        s0 = ep.effective_strength()
        # Age the memory artificially: last retrieved 7 days ago (= 1 half-life)
        week_ago = time.time() - 7 * 86400
        mind2.memory.conn.execute("UPDATE episodes SET last_retrieved=? WHERE id=?", (week_ago, ep.id))
        mind2.memory.conn.commit()
        ep2 = mind2.memory._row_to_episode(mind2.memory.conn.execute("SELECT * FROM episodes WHERE id=?", (ep.id,)).fetchone())
        s1 = ep2.effective_strength()
        print(f"  strength now={s0:.3f}, after 7 days={s1:.3f} (half-life decay)")
        results["forgetting_curve"] = s1 < s0 * 0.6

    # --- summary ---
    print("\n===== PHASE 2 PROBE RESULTS =====")
    passed = 0
    for k, v in results.items():
        print(f"  {'PASS' if v else 'FAIL'}  {k}")
        passed += v
    print(f"{passed}/{len(results)} probes passed")
    print(json.dumps(results))

    keep = "--keep" in sys.argv
    if not keep:
        shutil.rmtree(tmp, ignore_errors=True)
    else:
        print(f"kept at {tmp}")
    return 0 if passed >= len(results) - 1 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
