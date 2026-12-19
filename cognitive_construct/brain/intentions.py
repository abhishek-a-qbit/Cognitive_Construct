"""Persistent intentions — the beginning of executive continuity.

The workspace can imagine a plan, but without persistent state that plan is
only prose. This module keeps one active intention outside the LLM: it
survives cycles, accumulates attempts and failures, resists casual goal
drift, and is injected back into later broadcasts as a fact of the mind.

This is deliberately small: one active intention, not a full planner. The
aim is continuity of purpose, not yet hierarchical task decomposition.
"""

from __future__ import annotations

import re
import time
import uuid
from dataclasses import asdict, dataclass, field

ARCHIVE_LIMIT = 12
REPLACE_MARGIN = 0.20
STALE_AFTER_S = 1800.0


def _clamp01(value, default: float = 0.5) -> float:
    try:
        x = float(value)
    except (TypeError, ValueError):
        return default
    return max(0.0, min(1.0, x))


def _text(value, limit: int = 300) -> str:
    return str(value or "").strip()[:limit]


def _norm_goal(text: str) -> str:
    compact = re.sub(r"[^\w\s]", "", text.lower())
    return " ".join(compact.split())


@dataclass
class Intention:
    goal: str
    reason: str = ""
    step: str = ""
    priority: float = 0.5
    status: str = "active"  # active | completed | abandoned | replaced
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    attempts: int = 0
    successes: int = 0
    failures: int = 0
    last_action: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Intention | None":
        if not isinstance(data, dict) or not data.get("goal"):
            return None
        try:
            return cls(
                goal=_text(data.get("goal"), 240),
                reason=_text(data.get("reason"), 300),
                step=_text(data.get("step"), 240),
                priority=_clamp01(data.get("priority"), 0.5),
                status=_text(data.get("status"), 20) or "active",
                id=_text(data.get("id"), 80) or str(uuid.uuid4()),
                created_at=float(data.get("created_at", time.time())),
                updated_at=float(data.get("updated_at", time.time())),
                attempts=int(data.get("attempts", 0)),
                successes=int(data.get("successes", 0)),
                failures=int(data.get("failures", 0)),
                last_action=_text(data.get("last_action"), 80),
            )
        except Exception:
            return None

    def same_goal(self, other_goal: str) -> bool:
        return _norm_goal(self.goal) == _norm_goal(other_goal)


class IntentionManager:
    """Owns the mind's one active commitment and a short archive."""

    def __init__(self, active: Intention | None = None, archive: list[Intention] | None = None):
        self.active = active
        self.archive = list(archive or [])[-ARCHIVE_LIMIT:]

    def to_dict(self) -> dict:
        return {
            "active": self.active.to_dict() if self.active else None,
            "archive": [i.to_dict() for i in self.archive[-ARCHIVE_LIMIT:]],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "IntentionManager":
        if not isinstance(data, dict):
            return cls()
        active = Intention.from_dict(data.get("active") or {})
        archive = []
        for item in data.get("archive") or []:
            parsed = Intention.from_dict(item)
            if parsed:
                archive.append(parsed)
        return cls(active=active, archive=archive)

    def describe(self) -> str:
        """Compact state-of-executive text for the workspace prompt."""
        if not self.active:
            return "none — no committed intention; choose deliberately if something matters"
        i = self.active
        age_m = max(0, int((time.time() - i.created_at) / 60))
        parts = [f'active intention: "{i.goal}" (priority {i.priority:.2f}, held for {age_m}m)']
        if i.step:
            parts.append(f"current step: {i.step}")
        if i.reason:
            parts.append(f"reason: {i.reason}")
        if i.attempts:
            parts.append(f"attempts {i.attempts}, successes {i.successes}, failures {i.failures}")
        if i.failures >= 2:
            parts.append("it is not working yet — adapt the step rather than repeating yourself blindly")
        return "; ".join(parts)

    def pressure(self) -> float:
        """How strongly the active intention presses for attention/action."""
        if not self.active:
            return 0.0
        frustration = min(0.18, self.active.failures * 0.04)
        age_hours = max(0.0, (time.time() - self.active.updated_at) / 3600.0)
        staleness = min(0.08, age_hours * 0.03)
        return max(0.0, min(1.0, self.active.priority + frustration + staleness))

    def executive_note(self) -> str:
        if not self.active:
            return ""
        i = self.active
        step = f" Current step: {i.step}." if i.step else ""
        return (
            f'(inner executive pressure) Your unresolved intention returns to mind: "{i.goal}".{step} '
            "Do not merely restate the goal — either advance it, adapt it, complete it, or consciously abandon it."
        )

    def apply_update(self, update: dict | None) -> str:
        """Apply the workspace's intention decision with anti-thrash hysteresis.

        Returns a compact outcome string for tests/metrics. The LLM may propose
        goal changes, but this manager decides whether they are state changes.
        """
        if not isinstance(update, dict):
            return "none"
        typ = _text(update.get("type"), 20).lower() or "continue"
        now = time.time()

        if typ in {"none", "no_change", "keep"}:
            return "kept"

        if typ == "adopt":
            goal = _text(update.get("goal"), 240)
            if not goal:
                return "ignored"
            same_active = bool(self.active and self.active.same_goal(goal))
            if same_active and update.get("priority") is None:
                priority = self.active.priority
            else:
                priority = _clamp01(update.get("priority"), 0.5)
            reason = _text(update.get("reason"), 300)
            step = _text(update.get("step"), 240)
            if same_active:
                self.active.priority = priority
                self.active.reason = reason or self.active.reason
                self.active.step = step or self.active.step
                self.active.updated_at = now
                return "updated"
            if self.active and not self._replaceable(priority):
                return "shielded"
            if self.active:
                self._finish("replaced", now)
            self.active = Intention(goal=goal, reason=reason, step=step, priority=priority)
            return "adopted"

        if typ == "continue":
            if not self.active:
                return "no-active"
            changed = False
            if update.get("step"):
                step = _text(update.get("step"), 240)
                if step != self.active.step:
                    self.active.step = step
                    changed = True
            if update.get("reason"):
                reason = _text(update.get("reason"), 300)
                if reason != self.active.reason:
                    self.active.reason = reason
                    changed = True
            if update.get("priority") is not None:
                priority = _clamp01(update.get("priority"), self.active.priority)
                if abs(priority - self.active.priority) > 1e-9:
                    self.active.priority = priority
                    changed = True
            if changed:
                self.active.updated_at = now
            return "continued"

        if typ in {"complete", "completed", "abandon", "abandoned"}:
            if not self.active:
                return "no-active"
            status = "completed" if typ.startswith("complete") else "abandoned"
            self._finish(status, now)
            return status

        return "ignored"

    def _replaceable(self, new_priority: float) -> bool:
        if not self.active:
            return True
        if self.active.failures >= 3:
            return True
        if time.time() - self.active.updated_at > STALE_AFTER_S:
            return True
        return new_priority >= self.active.priority + REPLACE_MARGIN

    def _finish(self, status: str, now: float) -> None:
        if not self.active:
            return
        self.active.status = status
        self.active.updated_at = now
        self.archive.append(self.active)
        self.archive = self.archive[-ARCHIVE_LIMIT:]
        self.active = None

    def note_action(self, action: dict | None) -> None:
        if not self.active or not isinstance(action, dict):
            return
        atype = str(action.get("type") or "none")
        if atype in {"none", "ponder", "say"}:
            return
        self.active.attempts += 1
        self.active.last_action = atype
        self.active.updated_at = time.time()

    def note_result(self, result: dict | None) -> None:
        if not self.active or not isinstance(result, dict):
            return
        if result.get("ok"):
            self.active.successes += 1
        else:
            self.active.failures += 1
        self.active.updated_at = time.time()
