"""Deterministic reliability regressions for the mind's support machinery.

These tests deliberately do not call an LLM. They protect the plumbing that
makes the cognitive behavior possible: events are not lost, state survives
crashes, memory facts are not silently rewritten, and backend degradation
preserves cognition depth.
"""

import asyncio
import json
import time

import numpy as np
import pytest
import websockets

from cognitive_construct.brain.attention import assess_events
from cognitive_construct.brain.cycle import Mind, write_json_atomic
from cognitive_construct.brain.intentions import IntentionManager
from cognitive_construct.brain.llm import FallbackChat
from cognitive_construct.brain.workspace import Broadcast, Workspace, _coerce_broadcast, _extract_json
from cognitive_construct.memory.episodic import EpisodicMemory
from cognitive_construct.memory.procedural import ProceduralMemory
from cognitive_construct.memory.semantic import SemanticMemory
import cognitive_construct.sandbox.simulation as sim_mod
from cognitive_construct.sandbox.bridge import BodyBridge
from cognitive_construct.sandbox.mind import SandboxMind, SANDBOX_SYSTEM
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
        self.results = {}
        self._result_events = {}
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


def test_load_state_does_not_apply_offline_drive_drift(tmp_path, monkeypatch):
    monkeypatch.setenv("COACH_PROVIDER", "ollama")
    stale = time.time() - 16 * 3600
    (tmp_path / "mind_state.json").write_text(json.dumps({
        "drives": {
            "levels": {"social": 0.4, "curiosity": 0.5, "competence": 0.6, "rest": 0.7},
            "last_update": stale,
        }
    }), encoding="utf-8")
    before_load = time.time()

    mind = Mind(name="Ada", data_dir=tmp_path)

    assert mind.drives.levels["rest"] == pytest.approx(0.7)
    assert mind.drives.last_update >= before_load, "drives must not decay while the mind process is offline"


def test_intention_manager_resists_goal_thrash_and_tracks_outcomes():
    manager = IntentionManager()
    assert manager.apply_update({
        "type": "adopt",
        "goal": "gather wood for tools",
        "step": "find an oak tree",
        "reason": "I want to feel capable",
        "priority": 0.6,
    }) == "adopted"

    assert manager.apply_update({
        "type": "adopt",
        "goal": "Gather wood for tools!",
    }) == "updated"
    assert manager.active.priority == pytest.approx(0.6), "same-goal updates without priority must not reset it"

    assert manager.apply_update({
        "type": "adopt",
        "goal": "pick flowers instead",
        "priority": 0.5,
    }) == "shielded"
    assert manager.active.goal == "gather wood for tools"

    manager.note_action({"type": "collect", "block": "oak_log"})
    manager.note_result({"ok": False, "detail": "too far away"})
    assert manager.active.attempts == 1
    assert manager.active.failures == 1

    restored = IntentionManager.from_dict(manager.to_dict())
    assert restored.active.goal == "gather wood for tools"
    assert restored.active.step == "find an oak tree"
    assert restored.active.failures == 1

    assert manager.apply_update({
        "type": "adopt",
        "goal": "help an injured friend",
        "priority": 0.9,
    }) == "adopted"
    assert manager.active.goal == "help an injured friend"
    assert manager.archive[-1].status == "replaced"

    assert manager.apply_update({"type": "complete"}) == "completed"
    assert manager.active is None
    assert manager.archive[-1].status == "completed"


def test_attention_prioritizes_direct_speech_over_background_when_focused():
    weather = assess_events([{"type": "weather", "raining": True}], "Ada")
    assert not weather.interrupting

    open_chat = assess_events([{"type": "chat", "from": "Kael", "text": "hello everyone"}], "Ada")
    assert open_chat.interrupting

    focused_background = assess_events(
        [{"type": "chat", "from": "Kael", "text": "hello everyone"}],
        "Ada",
        intention_active=True,
    )
    assert not focused_background.interrupting

    focused_direct = assess_events(
        [{"type": "chat", "from": "Kael", "text": "Ada, are you there?"}],
        "Ada",
        intention_active=True,
    )
    assert focused_direct.interrupting

    ongoing = assess_events(
        [{"type": "chat", "from": "Kael", "text": "I see"}],
        "Ada",
        intention_active=True,
        conversation_partner="Kael",
    )
    assert ongoing.interrupting

    examine = assess_events(
        [{"type": "examine_result", "detail": []}],
        "Ada",
        intention_active=True,
    )
    assert examine.interrupting


def test_broadcast_coercion_includes_safe_intention_update():
    bc = _coerce_broadcast(
        {"intention_update": {
            "type": "ADOPT",
            "goal": "learn to craft",
            "step": "find wood",
            "priority": 99,
        }},
        raw="{}",
        latency=0.0,
    )
    assert bc.intention_update["type"] == "adopt"
    assert bc.intention_update["goal"] == "learn to craft"
    assert bc.intention_update["priority"] == 1.0

    continuing = _coerce_broadcast(
        {"intention_update": {"type": "continue", "step": "keep going"}},
        raw="{}",
        latency=0.0,
    )
    assert continuing.intention_update["priority"] is None


class IntentionFakeMind(FakeMind):
    def __init__(self, name):
        super().__init__(name)
        self.intentions = IntentionManager()


@pytest.mark.asyncio
async def test_visitor_voice_can_be_interlocutor(monkeypatch):
    monkeypatch.setattr(sim_mod, "MIN_CYCLE_GAP", 0.0)
    monkeypatch.setattr(sim_mod, "REACTIVE_DELAY", (0.0, 0.0))

    bridge = FakeBridge()
    bridge.events["Ada"] = [{"type": "chat", "from": "Abhi", "text": "hello Ada"}]
    mind = FakeMind("Ada")
    sim = Simulation(bridge, {"Ada": mind}, observer=lambda _: None)
    life = sim.lives["Ada"]
    life.last_cycle = 0.0
    life.next_idle_at = time.time() + 9999

    await sim._life_tick(life)

    assert mind.perceptions[0]["interlocutor"] == "Abhi"


@pytest.mark.asyncio
async def test_mind_link_sky_voice_interrupts_attention(monkeypatch):
    monkeypatch.setattr(sim_mod, "MIN_CYCLE_GAP", 0.0)
    monkeypatch.setattr(sim_mod, "REACTIVE_DELAY", (0.0, 0.0))

    bridge = FakeBridge()
    bridge.events["Ada"] = []
    mind = FakeMind("Ada")
    sim = Simulation(bridge, {"Ada": mind}, observer=lambda _: None)
    life = sim.lives["Ada"]
    life.last_cycle = 0.0
    life.next_idle_at = time.time() + 9999
    life.next_intention_at = time.time() + 9999
    life.injections.append("Ada, what do you mean to do today?")

    await sim._life_tick(life)

    assert mind.perceptions, "a voice from the sky must not wait for an idle cycle"
    assert "words arrive from the sky" in mind.perceptions[0]["perception"]
    assert mind.perceptions[0]["interlocutor"] == "Abhishek"
    assert mind.perceptions[0]["idle"] is False


@pytest.mark.asyncio
async def test_active_intention_shields_background_chatter_but_not_direct_address(monkeypatch):
    monkeypatch.setattr(sim_mod, "MIN_CYCLE_GAP", 0.0)
    monkeypatch.setattr(sim_mod, "REACTIVE_DELAY", (0.0, 0.0))

    bridge = FakeBridge()
    mind = IntentionFakeMind("Ada")
    mind.intentions.apply_update({"type": "adopt", "goal": "finish the shelter", "priority": 0.7})
    sim = Simulation(bridge, {"Ada": mind}, observer=lambda _: None)
    life = sim.lives["Ada"]
    life.last_cycle = 0.0
    life.next_idle_at = time.time() + 9999
    life.next_intention_at = time.time() + 9999

    bridge.events["Ada"] = [{"type": "chat", "from": "Kael", "text": "hello everyone"}]
    await sim._life_tick(life)
    assert not mind.perceptions
    assert len(life.pending_events) == 1, "non-winning events must remain buffered, not disappear"

    bridge.events["Ada"] = [{"type": "chat", "from": "Kael", "text": "Ada, are you there?"}]
    await sim._life_tick(life)
    assert mind.perceptions
    assert 'Ada, are you there?' in mind.perceptions[0]["perception"]
    assert not life.pending_events


@pytest.mark.asyncio
async def test_unresolved_intention_can_press_for_a_goal_directed_cycle(monkeypatch):
    monkeypatch.setattr(sim_mod, "MIN_CYCLE_GAP", 0.0)
    monkeypatch.setattr(sim_mod, "REACTIVE_DELAY", (0.0, 0.0))

    bridge = FakeBridge()
    bridge.events["Ada"] = []
    mind = IntentionFakeMind("Ada")
    mind.intentions.apply_update({
        "type": "adopt",
        "goal": "gather wood for tools",
        "step": "find an oak tree",
        "priority": 0.7,
    })
    sim = Simulation(bridge, {"Ada": mind}, observer=lambda _: None)
    life = sim.lives["Ada"]
    life.last_cycle = 0.0
    life.next_idle_at = time.time() + 9999
    life.next_intention_at = time.time() - 1

    await sim._life_tick(life)

    assert mind.perceptions
    perception = mind.perceptions[0]["perception"]
    assert "inner executive pressure" in perception
    assert "gather wood for tools" in perception


class RecordingDrives:
    def __init__(self):
        self.effects = []

    def feed(self, effects):
        self.effects.append(dict(effects))


class OutcomeWorkspace:
    def embed(self, text):
        return None


class OutcomeProcedural:
    def reinforce_relevant(self, embedding, success):
        return None


class OutcomeFakeMind(IntentionFakeMind):
    def __init__(self, name):
        super().__init__(name)
        self.drives = RecordingDrives()
        self.workspace = OutcomeWorkspace()
        self.procedural = OutcomeProcedural()
        self.saved = 0

    def save_state(self):
        self.saved += 1


@pytest.mark.asyncio
async def test_action_result_updates_intention_competence_and_perception_queue():
    bridge = FakeBridge()
    mind = OutcomeFakeMind("Ada")
    mind.intentions.apply_update({"type": "adopt", "goal": "collect oak logs", "priority": 0.7})
    action = {"type": "collect", "block": "oak_log", "count": 1}
    mind.intentions.note_action(action)
    sim = Simulation(bridge, {"Ada": mind}, observer=lambda _: None)
    life = sim.lives["Ada"]

    ev = asyncio.Event()
    ev.set()
    bridge._result_events[1] = ev
    bridge.results[1] = {"ok": False, "detail": "the tree is too far away"}

    await sim._collect_result(life, 1, action)

    assert mind.intentions.active.failures == 1
    assert mind.drives.effects[-1]["competence"] == -0.10
    assert life.action_results[0]["detail"] == "the tree is too far away"
    assert mind.saved == 1


def test_procedural_reinforcement_updates_only_relevant_routine(tmp_path):
    memory = ProceduralMemory(tmp_path / "state.sqlite")
    trigger = np.array([1.0, 0.0], dtype=np.float32)
    memory.learn("collecting wood", "look for the nearest tree first", trigger)

    matched = memory.reinforce_relevant(trigger, True, min_sim=0.5)
    assert matched is not None
    score = memory.conn.execute("SELECT success_score FROM routines").fetchone()[0]
    assert score == pytest.approx(0.6)

    unrelated = memory.reinforce_relevant(np.array([0.0, 1.0], dtype=np.float32), True, min_sim=0.9)
    assert unrelated is None
    score_after = memory.conn.execute("SELECT success_score FROM routines").fetchone()[0]
    assert score_after == pytest.approx(0.6)


@pytest.mark.asyncio
async def test_sandbox_experience_applies_intention_update(tmp_path, monkeypatch):
    monkeypatch.setenv("COACH_PROVIDER", "ollama")
    mind = SandboxMind(
        name="Ada",
        personality="curious",
        data_dir=tmp_path,
        origin_story="You woke here.",
        others=["Kael"],
    )

    class FakeWorkspace:
        kind = "ollama"
        seen_context = None

        def embed(self, text):
            return None

        async def broadcast(self, focus, context, think=False, history=None):
            self.seen_context = dict(context)
            bc = broadcast()
            bc.intention_update = {
                "type": "adopt",
                "goal": "gather wood for tools",
                "step": "find an oak tree",
                "priority": 0.7,
            }
            return bc

    mind.workspace = FakeWorkspace()
    await mind.experience("You stand in the forest.", idle=True)

    assert mind.intentions.active is not None
    assert mind.intentions.active.goal == "gather wood for tools"
    assert mind.intentions.active.step == "find an oak tree"
    assert mind.last_intention_transition == "adopted"
    assert mind.workspace.seen_context["intention"].startswith("none")


@pytest.mark.asyncio
async def test_workspace_formats_sandbox_intention_prompt(monkeypatch):
    monkeypatch.setenv("COACH_PROVIDER", "ollama")
    workspace = Workspace()
    seen = {}

    def fake_chat(messages, temperature=0.7, num_predict=600, think=False, json_mode=False, keep_alive=None):
        seen["system"] = messages[0]["content"]
        return '{"say": null, "inner_thought": "test"}'

    workspace.chat = fake_chat
    bc = await workspace.broadcast("You stand in the forest.", {
        "system_template": SANDBOX_SYSTEM,
        "name": "Ada",
        "personality": "curious",
        "relationship": "Kael is nearby",
        "affect": "mood: calm",
        "drives": "drives satisfied",
        "memories": "",
        "stream": "",
        "idle": True,
        "intention": 'active intention: "finish the shelter"',
    })

    assert bc.parse_ok is True
    assert 'Current intention: active intention: "finish the shelter"' in seen["system"]


def test_chat_save_preserves_sandbox_only_state_fields(tmp_path, monkeypatch):
    monkeypatch.setenv("COACH_PROVIDER", "ollama")
    mind = Mind(name="Ada", data_dir=tmp_path)
    (tmp_path / "mind_state.json").write_text(json.dumps({
        "bonds": {"Kael": 0.31},
        "intentions": {"active": {"goal": "finish the shelter", "priority": 0.7}},
    }), encoding="utf-8")

    mind.save_state()
    saved = json.loads((tmp_path / "mind_state.json").read_text(encoding="utf-8"))

    assert saved["bonds"] == {"Kael": 0.31}
    assert saved["intentions"]["active"]["goal"] == "finish the shelter"


def test_sandbox_backup_restores_bonds_and_active_intention(tmp_path, monkeypatch):
    monkeypatch.setenv("COACH_PROVIDER", "ollama")
    intention = IntentionManager()
    intention.apply_update({"type": "adopt", "goal": "finish the shelter", "priority": 0.7})
    (tmp_path / "mind_state.json").write_text("{truncated", encoding="utf-8")
    (tmp_path / "mind_state.json.bak").write_text(json.dumps({
        "bonds": {"Kael": 0.31},
        "intentions": intention.to_dict(),
    }), encoding="utf-8")

    mind = SandboxMind(
        name="Ada",
        personality="curious",
        data_dir=tmp_path,
        origin_story="You woke here.",
        others=["Kael"],
    )

    assert mind.bonds["Kael"] == pytest.approx(0.31)
    assert mind.intentions.active is not None
    assert mind.intentions.active.goal == "finish the shelter"


@pytest.mark.asyncio
async def test_bridge_reconnects_and_drops_stale_body_perception():
    connections = []

    async def handler(ws):
        connections.append(ws)
        await ws.send(json.dumps({"type": "digest", "bot": "Ada", "data": {"pos": {"x": 1}}}))
        try:
            await ws.wait_closed()
        except Exception:
            pass

    server = await websockets.serve(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    bridge = BodyBridge(f"ws://127.0.0.1:{port}")

    async def wait_for(predicate, timeout=5):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if predicate():
                return
            await asyncio.sleep(0.05)
        raise AssertionError("condition not reached")

    try:
        await bridge.connect()
        await wait_for(lambda: "Ada" in bridge.digests)
        assert bridge.digests["Ada"]["pos"]["x"] == 1

        await connections[0].close()
        await wait_for(lambda: not bridge.connected.is_set() and not bridge.digests)
        await wait_for(lambda: len(connections) >= 2 and bridge.connected.is_set())
        await wait_for(lambda: "Ada" in bridge.digests)

        assert bridge.digests["Ada"]["pos"]["x"] == 1
    finally:
        await bridge.close()
        server.close()
        await server.wait_closed()
