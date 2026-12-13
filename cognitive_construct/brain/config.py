"""Configuration loading for the cognitive construct.

Every cognitive constant is a config value (Megaplan §4.4) — the system is
an experiment platform. `character.yaml` selects designed-character vs
blank-slate mode, model names, attention weights, decay constants, and
drive/emotion baselines.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml


@dataclass
class ModelConfig:
    workspace_model: str = "llama3.1:8b-instruct-q4_K_M"
    embedding_model: str = "nomic-embed-text"
    ollama_host: str = "http://localhost:11434"


@dataclass
class AttentionWeights:
    """Salience scoring weights (Megaplan §4.2.3)."""

    surprise: float = 1.0
    emotional_intensity: float = 0.8
    drive_relevance: float = 0.6
    recency: float = 0.4
    user_override: float = 2.0


@dataclass
class CharacterConfig:
    """Identity and cognitive parameters for one virtual human."""

    name: str = "Unnamed"
    mode: str = "designed"  # "designed" | "blank_slate"
    models: ModelConfig = field(default_factory=ModelConfig)
    attention: AttentionWeights = field(default_factory=AttentionWeights)
    raw: dict = field(default_factory=dict)


def load_character(path: str | Path) -> CharacterConfig:
    """Load a character.yaml into a CharacterConfig (lenient, defaults fill gaps)."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    models = ModelConfig(**data.get("models", {}))
    attention = AttentionWeights(**data.get("attention", {}))
    return CharacterConfig(
        name=data.get("name", "Unnamed"),
        mode=data.get("mode", "designed"),
        models=models,
        attention=attention,
        raw=data,
    )
