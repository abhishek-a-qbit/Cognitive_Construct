"""Summarize structured embodied-world metrics.

Usage:
    python scripts/analyze_metrics.py [sandbox_data/metrics.jsonl]

The world log is for reading; metrics.jsonl is for measurement. This report is
intentionally simple: parse failures, cycle cost, action outcomes, repetitive
action loops, and intention transitions.
"""

from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path


def load_rows(path: Path) -> list[dict]:
    rows = []
    if not path.exists():
        return rows
    with path.open(encoding="utf-8") as f:
        for line in f:
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows


def pct(num: int | float, den: int | float) -> str:
    return f"{(100.0 * num / den):.0f}%" if den else "-"


def main() -> int:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("sandbox_data/metrics.jsonl")
    rows = load_rows(path)
    if not rows:
        print(f"no metrics found at {path}")
        return 1

    cycles = [r for r in rows if r.get("kind") == "cycle"]
    actions = [r for r in rows if r.get("kind") == "action"]
    results = [r for r in rows if r.get("kind") == "action_result"]

    print(f"metrics: {path}")
    print(f"rows {len(rows)} | cycles {len(cycles)} | actions {len(actions)} | results {len(results)}")

    if cycles:
        parse_fail = sum(1 for r in cycles if not r.get("parse_ok", True))
        latencies = [float(r.get("latency", 0.0)) for r in cycles if r.get("latency") is not None]
        deep = sum(1 for r in cycles if r.get("think"))
        print("\ncognition")
        print(f"  parse failures: {parse_fail}/{len(cycles)} ({pct(parse_fail, len(cycles))})")
        if latencies:
            print(f"  latency: mean {sum(latencies)/len(latencies):.1f}s, max {max(latencies):.1f}s")
        print(f"  System-2 cycles: {deep}/{len(cycles)} ({pct(deep, len(cycles))})")

        transitions = Counter(str(r.get("intention_transition")) for r in cycles if r.get("intention_transition"))
        interesting = {k: v for k, v in transitions.items() if k not in {"none", "kept", "continued", "no-active"}}
        if interesting:
            print("  intention transitions: " + ", ".join(f"{k} x{v}" for k, v in sorted(interesting.items())))

    by_mind = defaultdict(list)
    for r in sorted(actions, key=lambda x: x.get("ts", 0.0)):
        by_mind[str(r.get("mind", "?"))].append(str(r.get("action", "?")))

    print("\naction outcomes")
    by_type = defaultdict(lambda: [0, 0])
    for r in results:
        atype = str(r.get("action", "?"))
        by_type[atype][0] += 1
        if r.get("ok"):
            by_type[atype][1] += 1
    if by_type:
        for atype, (total, ok) in sorted(by_type.items(), key=lambda kv: -kv[1][0]):
            print(f"  {atype}: {ok}/{total} succeeded ({pct(ok, total)})")
    else:
        print("  no action results yet")

    print("\nrepetition")
    any_repetition = False
    for mind, seq in sorted(by_mind.items()):
        longest = 1
        run = 1
        last = None
        repeated = 0
        for atype in seq:
            if atype == last:
                run += 1
                repeated += 1
            else:
                run = 1
            longest = max(longest, run)
            last = atype
        if repeated:
            any_repetition = True
            print(f"  {mind}: {repeated} immediate repeats, longest run {longest}, actions {len(seq)}")
    if not any_repetition:
        print("  no immediate repeated-action runs")

    print("\nper mind")
    for mind in sorted({str(r.get("mind", "?")) for r in rows if r.get("mind")}):
        mcycles = [r for r in cycles if r.get("mind") == mind]
        mresults = [r for r in results if r.get("mind") == mind]
        ok = sum(1 for r in mresults if r.get("ok"))
        print(f"  {mind}: {len(mcycles)} cycles, {len(mresults)} action results, success {pct(ok, len(mresults))}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
