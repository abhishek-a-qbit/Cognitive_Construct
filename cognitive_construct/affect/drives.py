"""Homeostatic drives (Megaplan SS4.2.10) — the source of proactive behavior.

Each drive is a level in [0,1] where LOW means deprived. Deprivation creates
goal pressure into the attention competition: the mind wants things.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

# Per-second drift rates (toward deprivation) when a drive is not being fed.
DRIFT_RATES = {
    "social": 1.0 / 1800.0,      # lonely after ~30 min alone
    "curiosity": 1.0 / 3600.0,   # bored after ~an hour of routine
    "competence": 1.0 / 7200.0,  # slow erosion
    "rest": 1.0 / 3600.0,        # tires over an hour of cognition
}

# Rest recovers while idle rather than drifting down
IDLE_REST_RECOVERY = 1.0 / 900.0

DRIVE_DESCRIPTIONS = {
    "social": "need for connection and interaction",
    "curiosity": "need for novelty and interesting things",
    "competence": "need to feel capable and useful",
    "rest": "need for quiet and low stimulation",
}


@dataclass
class DriveState:
    levels: dict[str, float] = field(
        default_factory=lambda: {"social": 0.7, "curiosity": 0.7, "competence": 0.7, "rest": 0.9}
    )
    last_update: float = field(default_factory=time.time)

    def update(self, idle: bool = False) -> None:
        """Apply drift since last update. Call regularly from the cognitive cycle."""
        now = time.time()
        dt = now - self.last_update
        if dt <= 0:
            return
        for name, rate in DRIFT_RATES.items():
            if name == "rest" and idle:
                self.levels[name] = min(1.0, self.levels[name] + IDLE_REST_RECOVERY * dt)
            else:
                self.levels[name] = max(0.0, self.levels[name] - rate * dt)
        self.last_update = now

    def feed(self, effects: dict[str, float]) -> None:
        """Apply workspace-reported drive effects, each in -1..1 scaled as fractions."""
        for name, effect in effects.items():
            if name in self.levels:
                self.levels[name] = max(0.0, min(1.0, self.levels[name] + effect * 0.3))

    def pressure(self) -> dict[str, float]:
        """Deprivation pressure per drive: 0 = satisfied, 1 = desperate."""
        self.update()
        return {name: max(0.0, 0.7 - level) / 0.7 for name, level in self.levels.items()}

    def strongest_pressure(self) -> tuple[str, float] | None:
        pressures = self.pressure()
        if not pressures:
            return None
        name = max(pressures, key=pressures.get)
        if pressures[name] < 0.15:
            return None
        return name, pressures[name]

    def describe(self) -> str:
        self.update()
        parts = []
        for name, level in self.levels.items():
            if level < 0.4:
                parts.append(f"{name}: deprived ({level:.2f})")
            elif level < 0.65:
                parts.append(f"{name}: fading ({level:.2f})")
        return "; ".join(parts) if parts else "drives satisfied"

    def to_dict(self) -> dict:
        return {"levels": dict(self.levels), "last_update": self.last_update}

    @classmethod
    def from_dict(cls, data: dict) -> "DriveState":
        return cls(
            levels=data.get("levels") or {"social": 0.7, "curiosity": 0.7, "competence": 0.7, "rest": 0.9},
            last_update=data.get("last_update", time.time()),
        )
