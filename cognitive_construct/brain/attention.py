"""Attention arbitration for embodied cognition.

This is deliberately cheap and programmatic, as the Megaplan intends: the
arbiter is not another LLM call. It decides whether pending world events are
strong enough to interrupt the current mental set now, or whether they should
remain buffered until an idle/goal-directed cycle consumes them.

The first implementation is coarse: events compete as a group, not as fully
separate conscious contents. Even so, it creates the important architectural
fact that perception does not automatically become attention.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# Base priority of event types before social/contextual modulation.
EVENT_PRIORITIES = {
    "death": 1.00,
    "respawned": 0.95,
    "hurt": 0.95,
    "kicked": 0.90,
    "disconnected": 0.90,
    "whisper": 0.88,
    "chat": 0.58,
    "woke": 0.65,
    "examine_result": 0.60,
    "weather": 0.22,
}

# Without an active intention the mind is fairly permeable. With one, casual
# background chatter and low-grade stimuli must be stronger to interrupt.
OPEN_THRESHOLD = 0.50
FOCUSED_THRESHOLD = 0.72


@dataclass
class AttentionAssessment:
    score: float = 0.0
    threshold: float = OPEN_THRESHOLD
    interrupting: bool = False
    winner: str | None = None
    reasons: list[str] = field(default_factory=list)


def event_priority(ev: dict, mind_name: str, bonds: dict[str, float] | None = None,
                   intention_active: bool = False, conversation_partner: str | None = None) -> tuple[float, list[str]]:
    """Score one raw body event for attentional urgency."""
    if not isinstance(ev, dict):
        return 0.0, []
    typ = str(ev.get("type") or "")
    score = EVENT_PRIORITIES.get(typ, 0.35)
    reasons = [f"{typ or 'unknown'} base {score:.2f}"]

    if typ in {"chat", "whisper"}:
        speaker = str(ev.get("from") or "")
        text = str(ev.get("text") or "")
        if mind_name.lower() in text.lower():
            score += 0.22
            reasons.append("directly addressed +0.22")
        if conversation_partner and speaker == conversation_partner:
            score += 0.18
            reasons.append("ongoing conversation +0.18")
        bond = (bonds or {}).get(speaker, 0.0)
        if bond:
            bonus = min(0.10, max(0.0, bond) * 0.10)
            score += bonus
            reasons.append(f"bond +{bonus:.2f}")

    # Examination is often instrumental to the active intention; treat it as
    # goal-relevant rather than ordinary background sensation.
    if typ == "examine_result" and intention_active:
        score += 0.15
        reasons.append("goal-relevant examination +0.15")

    return max(0.0, min(1.0, score)), reasons


def assess_events(events: list[dict], mind_name: str, bonds: dict[str, float] | None = None,
                  intention_active: bool = False, conversation_partner: str | None = None) -> AttentionAssessment:
    """Choose whether pending events should interrupt cognition now.

    Non-winning events are not discarded by this function. They merely do not
    trigger a cycle yet; the simulation keeps them buffered until a later
    attention winner, intention cycle, or idle cycle consumes them.
    """
    threshold = FOCUSED_THRESHOLD if intention_active else OPEN_THRESHOLD
    if not events:
        return AttentionAssessment(threshold=threshold)

    best_score = 0.0
    best_type = None
    best_reasons: list[str] = []
    for ev in events:
        score, reasons = event_priority(ev, mind_name, bonds, intention_active, conversation_partner)
        if score > best_score:
            best_score = score
            best_type = str(ev.get("type") or "unknown")
            best_reasons = reasons

    return AttentionAssessment(
        score=best_score,
        threshold=threshold,
        interrupting=best_score >= threshold,
        winner=best_type,
        reasons=best_reasons,
    )
