"""Episodic memory (Megaplan SS4.2.5): autobiographical event storage.

Phase-1 storage decision (Megaplan SS9 open question): embeddings are stored as
blobs in SQLite and similarity is computed in numpy — at the scale of a single
mind (thousands of episodes, not millions) this is fast and dependency-free.
sqlite-vec remains the upgrade path if episode counts grow large.

Encoding is GATED: routine moments are never stored (humans don't remember
everything — forgetting is a feature). Retrieval rewards similarity, recency,
strength, and emotional intensity.
"""

from __future__ import annotations

import json
import math
import sqlite3
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

import numpy as np

# Forgetting curve: baseline strength half-life in days (Megaplan SS4.2.5)
STRENGTH_HALF_LIFE_DAYS = 7.0
# Encoding gate threshold on: importance x (0.6+surprise) x (0.6+emotion)
# (Rebalanced Dec 2025 after Review.txt analysis showed starvation: the old
# formula dropped ordinary personal revelation along with small talk.)
ENCODE_THRESHOLD = 0.12
# Retrieval re-strengthening (spacing effect)
RETRIEVAL_BOOST = 0.15

SCHEMA = """
CREATE TABLE IF NOT EXISTS episodes (
    id TEXT PRIMARY KEY,
    timestamp REAL,
    text TEXT,
    embedding BLOB,
    participants TEXT,
    emotion_label TEXT,
    emotion_valence REAL,
    emotion_arousal REAL,
    emotion_intensity REAL,
    surprise REAL,
    importance REAL,
    strength REAL,
    last_retrieved REAL,
    retrieval_count INTEGER,
    consolidated INTEGER DEFAULT 0
);
"""


@dataclass
class Episode:
    id: str
    timestamp: float
    text: str
    embedding: np.ndarray | None
    participants: list[str]
    emotion_label: str
    emotion_valence: float
    emotion_arousal: float
    emotion_intensity: float
    surprise: float
    importance: float
    strength: float
    last_retrieved: float
    retrieval_count: int
    consolidated: bool

    def effective_strength(self, now: float | None = None) -> float:
        """Strength after time-decay (Ebbinghaus-style exponential forgetting)."""
        now = now or time.time()
        age_days = (now - self.last_retrieved) / 86400.0
        return self.strength * math.exp(-math.log(2) * age_days / STRENGTH_HALF_LIFE_DAYS)


def should_encode(importance: float, surprise: float, emotional_intensity: float) -> bool:
    """The memory gate (Megaplan SS4.2.5): selective encoding."""
    return importance * (0.6 + surprise) * (0.6 + emotional_intensity) > ENCODE_THRESHOLD


class EpisodicMemory:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False, timeout=5.0)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.execute("PRAGMA busy_timeout=5000")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def encode(
        self,
        text: str,
        embedding: np.ndarray | None,
        emotion: dict,
        surprise: float,
        importance: float,
        participants: list[str] | None = None,
    ) -> Episode | None:
        """Store an episode if it passes the encoding gate; returns None if forgotten."""
        emotional_intensity = emotion.get("intensity", 0.0)
        if not should_encode(importance, surprise, emotional_intensity):
            return None
        now = time.time()
        ep = Episode(
            id=str(uuid.uuid4()),
            timestamp=now,
            text=text,
            embedding=embedding,
            participants=participants or ["user"],
            emotion_label=emotion.get("label", "neutral"),
            emotion_valence=emotion.get("valence", 0.0),
            emotion_arousal=emotion.get("arousal", 0.0),
            emotion_intensity=emotional_intensity,
            surprise=surprise,
            importance=importance,
            strength=min(1.0, 0.4 + importance * 0.4 + emotional_intensity * 0.2),
            last_retrieved=now,
            retrieval_count=0,
            consolidated=False,
        )
        blob = embedding.astype(np.float32).tobytes() if embedding is not None else None
        self.conn.execute(
            """INSERT INTO episodes VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                ep.id, ep.timestamp, ep.text, blob, json.dumps(ep.participants),
                ep.emotion_label, ep.emotion_valence, ep.emotion_arousal,
                ep.emotion_intensity, ep.surprise, ep.importance, ep.strength,
                ep.last_retrieved, ep.retrieval_count, int(ep.consolidated),
            ),
        )
        self.conn.commit()
        return ep

    def _row_to_episode(self, row: tuple) -> Episode:
        blob = row[3]
        emb = np.frombuffer(blob, dtype=np.float32) if blob else None
        return Episode(
            id=row[0], timestamp=row[1], text=row[2], embedding=emb,
            participants=json.loads(row[4]), emotion_label=row[5],
            emotion_valence=row[6], emotion_arousal=row[7],
            emotion_intensity=row[8], surprise=row[9], importance=row[10],
            strength=row[11], last_retrieved=row[12], retrieval_count=row[13],
            consolidated=bool(row[14]),
        )

    def retrieve(
        self,
        query_embedding: np.ndarray | None,
        top_k: int = 4,
        since: float | None = None,
        reinforce: bool = True,
    ) -> list[Episode]:
        """Similarity x strength x recency x emotion retrieval (Megaplan SS4.2.5).

        Retrieval re-strengthens the memory (spacing effect) — but only when
        the memory is genuinely recalled. Browsing candidates (reinforce=False)
        must not count, or whatever is merely *looked at* never decays.
        """
        rows = self.conn.execute("SELECT * FROM episodes").fetchall()
        if not rows:
            return []
        now = time.time()
        scored: list[tuple[float, Episode]] = []
        for row in rows:
            ep = self._row_to_episode(row)
            if since and ep.timestamp < since:
                continue
            sim = 0.0
            if query_embedding is not None and ep.embedding is not None:
                a, b = query_embedding, ep.embedding
                denom = (np.linalg.norm(a) * np.linalg.norm(b))
                sim = float(np.dot(a, b) / denom) if denom else 0.0
                sim = max(0.0, sim)
            else:
                # Without embeddings: fall back to recency+emotion only
                sim = 0.3
            recency = math.exp(-math.log(2) * (now - ep.timestamp) / 86400.0 / 3.0)
            score = sim * ep.effective_strength(now) * (0.5 + 0.5 * recency) * (1.0 + ep.emotion_intensity)
            scored.append((score, ep))

        scored.sort(key=lambda x: x[0], reverse=True)
        results = []
        for score, ep in scored[:top_k]:
            if score < 0.05:
                break
            results.append(ep)
        if reinforce:
            for ep in results:
                self.reinforce(ep, commit=False)
            self.conn.commit()
        return results

    def reinforce(self, ep: Episode, commit: bool = True) -> None:
        """Spacing effect: actually recalling a memory strengthens the trace."""
        new_strength = min(1.0, ep.strength + RETRIEVAL_BOOST * (1 - ep.strength))
        self.conn.execute(
            "UPDATE episodes SET strength=?, last_retrieved=?, retrieval_count=? WHERE id=?",
            (new_strength, time.time(), ep.retrieval_count + 1, ep.id),
        )
        if commit:
            self.conn.commit()

    def count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM episodes").fetchone()[0]

    def close(self) -> None:
        self.conn.close()
