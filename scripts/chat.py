"""CLI chat interface — Phase 1 acceptance-test harness for the text mind.

Usage:
    python scripts/chat.py [--name Ada] [--data data]

Commands during chat:
    /state   — show the mind's internal state (mood, drives, memory count)
    /memories — dump recent episodic memories
    /quit    — exit (state persists to disk)
"""

import argparse
import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cognitive_construct.brain.cycle import Mind  # noqa: E402

IDLE_POLL = 5.0


async def idle_watcher(mind: Mind, speaking: asyncio.Event) -> None:
    """Background default-mode loop: lets the mind wander when you're silent."""
    while True:
        await asyncio.sleep(IDLE_POLL)
        if speaking.is_set():
            continue
        try:
            bc = await mind.idle_tick()
        except Exception as exc:
            print(f"\n[idle error: {exc}]")
            continue
        if bc is not None:
            print(f"\n  (inner) {bc.inner_thought}")
            if bc.say:
                print(f"\n{mind.name} (unprompted): {bc.say}")
            print("you: ", end="", flush=True)


async def ainput(prompt: str = "") -> str:
    return await asyncio.to_thread(input, prompt)


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--name", default="Ada")
    parser.add_argument("--personality", default="curious, warm, thoughtful, a bit playful")
    parser.add_argument("--data", default="data")
    parser.add_argument("--model", default="qwen3:8b")
    args = parser.parse_args()

    mind = Mind(name=args.name, personality=args.personality, data_dir=args.data, model=args.model)
    st = mind.status()
    print(f"{mind.name} wakes up. {st['affect']}; {st['drives']}; memories: {st['episodes']}")
    print("(type /state, /memories, or /quit)\n")

    speaking = asyncio.Event()
    watcher = asyncio.create_task(idle_watcher(mind, speaking))

    try:
        while True:
            try:
                text = (await ainput("you: ")).strip()
            except (EOFError, KeyboardInterrupt):
                break
            if not text:
                continue
            if text == "/quit":
                break
            if text == "/state":
                for k, v in mind.status().items():
                    print(f"  {k}: {v}")
                continue
            if text == "/memories":
                for ep in mind.memory.retrieve(None, top_k=8):
                    print(f"  [{ep.emotion_label} {ep.emotion_intensity:.1f}, imp {ep.importance:.1f}, str {ep.effective_strength():.2f}] {ep.text}")
                continue
            if text == "/sleep":
                from cognitive_construct.brain.sleep import consolidate
                print(f"{mind.name} closes her eyes... (consolidating, this is slow deep thinking)")
                report = await consolidate(mind)
                print(f"  slept {report.duration:.0f}s — facts +{report.facts_added}, routines +{report.routines_learned}, "
                      f"episodes consolidated {report.episodes_consolidated}")
                if report.narrative_updated:
                    print(f"  narrative self: {mind.narrative_self}")
                if report.trait_drift:
                    print(f"  personality drifted: {report.trait_drift}")
                if report.dream:
                    print(f"  she dreamed: {report.dream}")
                continue

            mind.last_interaction = time.time()
            speaking.set()
            try:
                bc = await mind.perceive(text)
            except Exception as exc:
                print(f"[cycle error: {exc}]")
                speaking.clear()
                continue
            speaking.clear()

            if bc.say:
                print(f"{mind.name}: {bc.say}")
            else:
                dominant = mind.affect.dominant_emotion()
                feel = f" — looks {dominant.label}" if dominant else ""
                print(f"{mind.name}: *silent*{feel}")
            print(f"  (inner) {bc.inner_thought}  [{bc.latency:.1f}s{'' if bc.parse_ok else ', parse-fallback'}]")
    finally:
        watcher.cancel()
        mind.save_state()
        print(f"\n{mind.name} sleeps. State saved — she will remember.")


if __name__ == "__main__":
    asyncio.run(main())
