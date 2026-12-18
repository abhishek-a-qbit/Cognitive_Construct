"""Semantic memory (Megaplan SS4.2.6): decontextualized facts distilled
from episodes during sleep consolidation.

Contradictions lower confidence rather than overwrite — knowledge is
tentative and revisable, like human belief.
"""

from __future__ import annotations

import sqlite3
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

import numpy as np

SCHEMA = """
CREATE TABLE IF NOT EXISTS facts (
    id TEXT PRIMARY KEY,
    subject TEXT,
    predicate TEXT,
    object TEXT,
    confidence REAL,
    embedding BLOB,
    source_episodes TEXT,
    created REAL,
    last_confirmed REAL
);
"""

CONFIRMATION_BOOST = 0.1
CONTRADICTION_PENALTY = 0.25


@dataclass
class Fact:
    id: str
    subject: str
    predicate: str
    object: str
    confidence: float
    embedding: np.ndarray | None
    source_episodes: list[str]
    created: float
    last_confirmed: float

    def render(self) -> str:
        return f"{self.subject} {self.predicate} {self.object}"


class SemanticMemory:
    def __init__(self, db_path: str | Path):
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(db_path), check_same_thread=False, timeout=5.0)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.execute("PRAGMA busy_timeout=5000")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def add(
        self,
        subject: str,
        predicate: str,
        obj: str,
        confidence: float,
        embedding: np.ndarray | None,
        source_episodes: list[str] | None = None,
    ) -> Fact:
        """Add a fact — or merge with a near-duplicate if one exists."""
        existing = self._find_duplicate(subject, predicate, obj, embedding)
        now = time.time()
        if existing is not None:
            # Corroboration strengthens belief
            new_conf = min(1.0, existing.confidence + CONFIRMATION_BOOST)
            sources = list(set(existing.source_episodes) | set(source_episodes or []))
            self.conn.execute(
                "UPDATE facts SET confidence=?, last_confirmed=?, source_episodes=?, object=? WHERE id=?",
                (new_conf, now, str(sources), obj, existing.id),
            )
            self.conn.commit()
            existing.confidence = new_conf
            existing.object = obj
            return existing

        fid = str(uuid.uuid4())
        blob = embedding.astype(np.float32).tobytes() if embedding is not None else None
        self.conn.execute(
            "INSERT INTO facts VALUES (?,?,?,?,?,?,?,?,?)",
            (fid, subject, predicate, obj, confidence, blob, str(source_episodes or []), now, now),
        )
        self.conn.commit()
        return Fact(fid, subject, predicate, obj, confidence, embedding, source_episodes or [], now, now)

    def contradict(self, fact_id: str) -> None:
        """Contradicting evidence weakens belief rather than deleting it."""
        rows = self.conn.execute("SELECT confidence FROM facts WHERE id=?", (fact_id,)).fetchall()
        if rows:
            new_conf = max(0.0, rows[0][0] - CONTRADICTION_PENALTY)
            self.conn.execute("UPDATE facts SET confidence=? WHERE id=?", (new_conf, fact_id))
            self.conn.commit()

    def _find_duplicate(
        self, subject: str, predicate: str, obj: str, embedding: np.ndarray | None
    ) -> Fact | None:
        rows = self.conn.execute(
            "SELECT * FROM facts WHERE subject=? AND predicate=?", (subject, predicate)
        ).fetchall()
        # Only the same object counts as corroboration. "user likes tea" and
        # "user likes coffee" are distinct facts, not newer versions of one
        # another; treating them as duplicates silently rewrote knowledge.
        want_obj = "" if obj is None else str(obj).strip().lower()
        candidates = [self._row_to_fact(row) for row in rows]
        for f in candidates:
            if f.object.strip().lower() == want_obj:
                return f
        if embedding is not None:
            for f in candidates:
                if f.embedding is not None:
                    denom = np.linalg.norm(embedding) * np.linalg.norm(f.embedding)
                    if denom and float(np.dot(embedding, f.embedding) / denom) > 0.9:
                        return f
        return None

    def _row_to_fact(self, row: tuple) -> Fact:
        blob = row[5]
        emb = np.frombuffer(blob, dtype=np.float32) if blob else None
        import ast
        try:
            sources = ast.literal_eval(row[6]) if row[6] else []
        except Exception:
            sources = []
        return Fact(row[0], row[1], row[2], row[3], row[4], emb, sources, row[7], row[8])

    def retrieve(self, query_embedding: np.ndarray | None, top_k: int = 5, min_confidence: float = 0.2) -> list[Fact]:
        rows = self.conn.execute("SELECT * FROM facts").fetchall()
        facts = [self._row_to_fact(r) for r in rows]
        facts = [f for f in facts if f.confidence >= min_confidence]
        if not facts:
            return []
        if query_embedding is None:
            return sorted(facts, key=lambda f: f.confidence, reverse=True)[:top_k]
        scored = []
        for f in facts:
            if f.embedding is not None:
                denom = np.linalg.norm(query_embedding) * np.linalg.norm(f.embedding)
                sim = float(np.dot(query_embedding, f.embedding) / denom) if denom else 0.0
            else:
                sim = 0.3
            scored.append((max(0.0, sim) * f.confidence, f))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [f for s, f in scored[:top_k] if s > 0.05]

    def about(self, subject: str) -> list[Fact]:
        rows = self.conn.execute("SELECT * FROM facts WHERE subject=?", (subject,)).fetchall()
        return [self._row_to_fact(r) for r in rows]

    def count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM facts").fetchone()[0]

    def all_facts(self) -> list[Fact]:
        return [self._row_to_fact(r) for r in self.conn.execute("SELECT * FROM facts").fetchall()]
