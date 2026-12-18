"""Deterministic reliability regressions for the mind's support machinery.

These tests deliberately do not call an LLM. They protect the plumbing that
makes the cognitive behavior possible: events are not lost, state survives
crashes, memory facts are not silently rewritten, and backend degradation
preserves cognition depth.
"""

import json
import time

import pytest

from cognitive_construct.brain.cycle import Mind, write_json_atomic
from cognitive_construct.brain.llm import FallbackChat
from cognitive_construct.brain.workspace import Broadcast, _coerce_broadcast, _extract_json
from cognitive_construct.memory.episodic import EpisodicMemory
from cognitive_construct.memory.semantic import SemanticMemory
import cognitive_construct.sandbox.simulation as sim_mod
from cognitive_construct.sandbox.simulation import Simulation


def broadcast() -> Broadcast:
    return Broadcast(
        say=None,
        inner_thought="",
        emotion_appraisal={},
        memory_write={},
        prediction_update={},
        drive_effects={},
        expression={},
    )


class FakeAffect:
    def dominant_emotion(self):
        return None


class FakeMind:
    def __init__(self, name):
        self.name = name
        self.affect = FakeAffect()
        self.perceptions = []

    async def experience(self, perception, interlocutor=None, idle=False, think=False):
        self.perceptions.append({
            "perception": perception,
            "interlocutor": interlocutor,
            "idle": idle,
            "think": think,
        })
        return broadcast()


class FakeBridge:
    def __init__(self):
        self.events = {
            "Ada": [{"type": "chat", "from": "Kael", "text": "hello Ada"}]
        }
        self.digests = {
            "Ada": {
                "pos": {"x": 0.0, "y": 64.0, "z": 0.0},
                "health": 20,
                "food": 20,
                "timeOfDay": 1000,
                "inventory": {},
                "nearbyEntities": [],
            }
        }

    def drain_events(self, bot):
        events = self.events.get(bot, [])
        self.events[bot] = []
        return events

    def digest(self, bot):
        return self.digests.get(bot)


@pytest.mark.asyncio
async def test_salient_event_survives_until_reactive_perception(monkeypatch):
    """Regression: salience checking must not consume the event it detects."""
    monkeypatch.setattr(sim_mod, "MIN_CYCLE_GAP", 0.0)
    monkeypatch.setattr(sim_mod, "REACTIVE_DELAY", (0.0, 0.0))

    bridge = FakeBridge()
    mind = FakeMind("Ada")
    sim = Simulation(bridge, {"Ada": mind}, observer=lambda _: None)
    life = sim.lives["Ada"]
    life.last_cycle = 0.0
    life.next_idle_at = time.time() + 9999

    await sim._life_tick(life)

    assert mind.perceptions, "the salient chat never produced a cognitive cycle"
    perception = mind.perceptions[0]["perception"]
    assert 'Kael says: "hello Ada"' in perception
    assert mind.perceptions[0]["idle"] is False


def test_atomic_json_write_replaces_state_and_keeps_backup(tmp_path):
    path = tmp_path / "mind_state.json"
    write_json_atomic(path, {"version": 1})
    write_json_atomic(path, {"version": 2})

    assert json.loads(path.read_text(encoding="utf-8")) == {"version": 2}
    backup = tmp_path / "mind_state.json.bak"
    assert json.loads(backup.read_text(encoding="utf-8")) == {"version": 1}
    assert not (tmp_path / "mind_state.json.tmp").exists()


def test_episodic_memory_uses_durable_sqlite_modes(tmp_path):
    memory = EpisodicMemory(tmp_path / "state.sqlite")
    mode = memory.conn.execute("PRAGMA journal_mode").fetchone()[0]
    busy = memory.conn.execute("PRAGMA busy_timeout").fetchone()[0]
    assert mode.lower() == "wal"
    assert busy == 5000
    memory.close()


def test_semantic_facts_with_same_predicate_but_different_objects_coexist(tmp_path):
    memory = SemanticMemory(tmp_path / "state.sqlite")
    memory.add("user", "likes", "masala tea", 0.6, None)
    memory.add("user", "likes", "coffee", 0.6, None)
    assert memory.count() == 2

    memory.add("user", "likes", "masala tea", 0.6, None)
    assert memory.count() == 2
    rendered = [f.render() for f in memory.all_facts()]
    assert "user likes masala tea" in rendered
    assert "user likes coffee" in rendered


def test_workspace_json_extraction_strips_model_noise():
    raw = """<think>private reasoning</think>
```json
{"say": "hello", "inner_thought": "thinking"}
```
"""
    data = _extract_json(raw)
    assert data == {"say": "hello", "inner_thought": "thinking"}


def test_coerce_broadcast_sanitizes_malformed_model_values():
    broadcast = _coerce_broadcast(
        {
            "say": "  hello  ",
            "emotion_appraisal": {
                "goal_congruence": "high",
                "expectedness": float("nan"),
                "emotion": "joy",
                "intensity": 42,
            },
            "memory_write": {"should_encode": "false", "gist": "test", "importance": "lots"},
            "drive_effects": {"curiosity": "0.8", "affiliation": float("inf")},
            "expression": {"valence": -99, "arousal": "calm", "display": "soft smile"},
        },
        raw="{}",
        latency=0.1,
    )

    assert broadcast.say == "hello"
    assert broadcast.parse_ok is True
    assert broadcast.emotion_appraisal["goal_congruence"] == 0.0
    assert broadcast.emotion_appraisal["expectedness"] == 0.5
    assert broadcast.emotion_appraisal["intensity"] == 1.0
    assert broadcast.memory_write["should_encode"] is False
    assert broadcast.memory_write["importance"] == 0.0
    assert broadcast.drive_effects == {"curiosity": 0.8, "affiliation": 0.0}
    assert broadcast.expression["valence"] == -1.0
    assert broadcast.expression["arousal"] == 0.3


def test_fallback_backend_preserves_think_flag():
    class FailingPrimary:
        model = "primary"

        def chat(self, *args, **kwargs):
            raise RuntimeError("cloud unavailable")

    class RecordingFallback:
        def __init__(self):
            self.think = None

        def chat(self, messages, temperature=0.7, num_predict=600, think=False):
            self.think = think
            return "ok"

    backend = FallbackChat(FailingPrimary())
    recorder = RecordingFallback()
    backend.fallback = recorder

    assert backend.chat([], think=True) == "ok"
    assert recorder.think is True


def test_corrupt_primary_mind_state_falls_back_to_backup(tmp_path, monkeypatch):
    monkeypatch.setenv("COACH_PROVIDER", "ollama")
    (tmp_path / "mind_state.json").write_text("{truncated", encoding="utf-8")
    (tmp_path / "mind_state.json.bak").write_text(json.dumps({
        "closeness": 0.42,
        "total_cycles": 17,
        "narrative_self": "I have lived before.",
    }), encoding="utf-8")

    mind = Mind(name="Ada", data_dir=tmp_path)

    assert mind.closeness == 0.42
    assert mind.total_cycles == 17
    assert mind.narrative_self == "I have lived before."
