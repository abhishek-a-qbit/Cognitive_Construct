"""Procedural memory (Megaplan SS4.2.7): learned interaction routines.

Routines are prompt fragments with trigger embeddings — "when X happens,
I have learned to do Y". Written during sleep consolidation from repeated
interaction patterns; success scores strengthen or weaken them.
"""

from __future__ import annotations

import sqlite3
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

import numpy as np

SCHEMA = """
CREATE TABLE IF NOT EXISTS routines (
    id TEXT PRIMARY KEY,
    trigger_text TEXT,
    trigger_embedding BLOB,
    routine_text TEXT,
    success_score REAL,
    uses INTEGER,
    created REAL,
    last_used REAL
);
"""


@dataclass
class Routine:
    id: str
    trigger_text: str
    routine_text: str
    success_score: float
    uses: int

    def render(self) -> str:
        return f"When {self.trigger_text}: {self.routine_text}"


class ProceduralMemory:
    def __init__(self, db_path: str | Path):
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(db_path), check_same_thread=False, timeout=5.0)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.execute("PRAGMA busy_timeout=5000")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def learn(
        self,
        trigger_text: str,
        routine_text: str,
        trigger_embedding: np.ndarray | None,
    ) -> Routine:
        rid = str(uuid.uuid4())
        now = time.time()
        blob = trigger_embedding.astype(np.float32).tobytes() if trigger_embedding is not None else None
        # Check for existing similar routine first — reinforcement, not duplication
        existing = self.retrieve(trigger_embedding, top_k=1, min_sim=0.9)
        if existing:
            self.conn.execute(
                "UPDATE routines SET success_score=MIN(1.0, success_score + 0.1), uses=uses+1, last_used=? WHERE id=?",
                (now, existing[0].id),
            )
            self.conn.commit()
            return existing[0]
        self.conn.execute(
            "INSERT INTO routines VALUES (?,?,?,?,?,?,?,?)",
            (rid, trigger_text, blob, routine_text, 0.5, 1, now, now),
        )
        self.conn.commit()
        return Routine(rid, trigger_text, routine_text, 0.5, 1)

    def retrieve(self, query_embedding: np.ndarray | None, top_k: int = 2, min_sim: float = 0.55) -> list[Routine]:
        rows = self.conn.execute("SELECT * FROM routines").fetchall()
        if not rows or query_embedding is None:
            return []
        scored = []
        for row in rows:
            blob = row[2]
            if not blob:
                continue
            emb = np.frombuffer(blob, dtype=np.float32)
            denom = np.linalg.norm(query_embedding) * np.linalg.norm(emb)
            sim = float(np.dot(query_embedding, emb) / denom) if denom else 0.0
            if sim >= min_sim:
                scored.append((sim * row[4], row))  # sim x success_score
        scored.sort(key=lambda x: x[0], reverse=True)
        results = []
        now = time.time()
        for _, row in scored[:top_k]:
            self.conn.execute("UPDATE routines SET uses=uses+1, last_used=? WHERE id=?", (now, row[0]))
            results.append(Routine(row[0], row[1], row[3], row[4], row[5]))
        self.conn.commit()
        return results

    def reinforce(self, routine_id: str, success: bool) -> None:
        delta = 0.1 if success else -0.15
        self.conn.execute(
            "UPDATE routines SET success_score=MAX(0.0, MIN(1.0, success_score + ?)) WHERE id=?",
            (delta, routine_id),
        )
        self.conn.commit()

    def reinforce_relevant(
        self,
        query_embedding: np.ndarray | None,
        success: bool,
        min_sim: float = 0.72,
    ) -> Routine | None:
        """Reinforce the closest matching routine after an action outcome.

        Retrieval alone is not learning. This closes the loop: when an action
        resembles a known routine trigger, its success or failure updates that
        routine's future influence.
        """
        if query_embedding is None:
            return None
        rows = self.conn.execute("SELECT * FROM routines").fetchall()
        best = None
        best_sim = 0.0
        for row in rows:
            blob = row[2]
            if not blob:
                continue
            emb = np.frombuffer(blob, dtype=np.float32)
            denom = np.linalg.norm(query_embedding) * np.linalg.norm(emb)
            sim = float(np.dot(query_embedding, emb) / denom) if denom else 0.0
            if sim > best_sim:
                best_sim = sim
                best = row
        if best is None or best_sim < min_sim:
            return None
        self.reinforce(best[0], success)
        return Routine(best[0], best[1], best[3], best[4], best[5])

    def count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM routines").fetchone()[0]

    def all_routines(self) -> list[Routine]:
        rows = self.conn.execute("SELECT * FROM routines").fetchall()
        return [Routine(r[0], r[1], r[3], r[4], r[5]) for r in rows]
