"""Pluggable LLM backends for the workspace (Megaplan SS4.2.4 note).

The mind was built on a local ollama model; this layer lets the same cognitive
architecture run on a cloud model (Gemini free tier) without touching any
cognitive code. Embeddings ALWAYS stay local, so the memory index never
leaves the machine — but on a cloud backend, every prompt carries her
narrative self, retrieved memories, facts and thought stream, and sleep
sends the day's episodes. That is a deliberate trade (Megaplan SS3.4).

Backend selection (from .env / environment):
  COACH_PROVIDER = ollama | gemini     (default: ollama)
  COACH_MODEL    = model name          (default: qwen3:8b / gemini-3.1-flash-lite)
  GEMINI_API_KEY = key for gemini provider
"""

from __future__ import annotations

import os
import time

from dotenv import load_dotenv

load_dotenv()

# Keys sometimes get pasted into .env with surrounding quotes — never propagate those.
def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    return value.strip().strip('"').strip("'")


def env_config() -> tuple[str, str]:
    provider = (_clean(os.environ.get("COACH_PROVIDER")) or "ollama").lower()
    default_model = "gemini-3.1-flash-lite" if provider == "gemini" else "qwen3:8b"
    model = _clean(os.environ.get("COACH_MODEL")) or default_model
    # Correct the common typo'd/renamed model rather than failing mysteriously
    if provider == "gemini" and model == "gemini-3.5-flash-lite":
        model = "gemini-3.1-flash-lite"
    return provider, model


class GeminiChat:
    """Minimal REST client for the Gemini generateContent API.

    Presents the same normalized interface the workspace uses: messages in,
    text out. JSON mode via responseMimeType keeps the broadcast contract
    reliable without a repair pass most of the time.
    """

    BASE = "https://generativelanguage.googleapis.com/v1beta/models"

    def __init__(self, model: str):
        import httpx

        key = _clean(os.environ.get("GEMINI_API_KEY"))
        if not key:
            raise RuntimeError("COACH_PROVIDER=gemini but GEMINI_API_KEY is not set (.env)")
        self.model = model
        self.url = f"{self.BASE}/{model}:generateContent"
        # Key travels in the header, NOT the query string — httpx exceptions
        # embed request URLs in tracebacks/logs, and a key must never leak there.
        self.http = httpx.Client(
            timeout=httpx.Timeout(150.0, connect=15.0),
            headers={"x-goog-api-key": key},
        )

    def chat(
        self,
        messages: list[dict],
        temperature: float = 0.7,
        num_predict: int = 600,
        json_mode: bool = True,
    ) -> str:
        system_parts = []
        contents = []
        for m in messages:
            role, content = m.get("role", "user"), m.get("content", "")
            if role == "system":
                system_parts.append(content)
            else:
                contents.append({
                    "role": "model" if role == "assistant" else "user",
                    "parts": [{"text": content}],
                })
        # Gemini requires the conversation to start with a user turn — drop
        # leading assistant turns if the history begins oddly.
        while contents and contents[0]["role"] == "model":
            contents.pop(0)

        body: dict = {
            "contents": contents or [{"role": "user", "parts": [{"text": ""}]}],
            "generationConfig": {
                "temperature": temperature,
                "maxOutputTokens": num_predict,
            },
        }
        if system_parts:
            body["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}
        if json_mode:
            body["generationConfig"]["responseMimeType"] = "application/json"

        # Free tier is rate-limited (429s); back off and retry a few times.
        last_err: Exception | None = None
        for attempt in range(4):
            try:
                resp = self.http.post(self.url, json=body)
                if resp.status_code == 429:
                    wait = 8 * (attempt + 1)
                    time.sleep(wait)
                    continue
                resp.raise_for_status()
                data = resp.json()
                candidates = data.get("candidates") or []
                if not candidates:
                    return ""
                parts = candidates[0].get("content", {}).get("parts", [])
                return "".join(p.get("text", "") for p in parts)
            except Exception as e:  # network/parse — retry briefly, then give up
                last_err = e
                time.sleep(3 * (attempt + 1))
        if last_err:
            raise last_err
        return ""


class OllamaChat:
    """Adapter over the ollama client matching the same normalized interface."""

    def __init__(self, model: str, host: str = "http://localhost:11434"):
        import ollama

        self.model = model
        self.client = ollama.Client(host=host)

    def chat(
        self,
        messages: list[dict],
        temperature: float = 0.7,
        num_predict: int = 600,
        think: bool = False,
        json_mode: bool = False,
        keep_alive=None,
    ) -> str:
        resp = self.client.chat(
            model=self.model,
            messages=messages,
            think=think,
            keep_alive=keep_alive,
            options={"temperature": temperature, "num_predict": num_predict, "repeat_penalty": 1.15},
        )
        return resp.message.content or ""


class FallbackChat:
    """Gemini primary with automatic degradation to the local ollama brain.

    The cloud is a choice, never a dependency: when quota or network fails,
    the mind seamlessly continues on the local model — slower and simpler,
    but alive. After a cooldown the cloud is retried, so recovery is
    automatic too. Exposes .model like the others so workspace introspection
    keeps working.
    """

    def __init__(self, primary: "GeminiChat", fallback_model: str = "qwen3:8b",
                 host: str = "http://localhost:11434", cooldown_s: float = 1800.0):
        self.primary = primary
        self.model = primary.model
        self.fallback = OllamaChat(fallback_model, host)
        self.cooldown_s = cooldown_s
        self._fell_back_at: float | None = None

    def chat(self, messages: list[dict], temperature: float = 0.7,
             num_predict: int = 600, json_mode: bool = True, think: bool = False, **_) -> str:
        import logging, time as _time
        log = logging.getLogger("cognitive_construct.llm")
        now = _time.time()
        primary_ok = self._fell_back_at is None or (now - self._fell_back_at) > self.cooldown_s
        if primary_ok:
            try:
                out = self.primary.chat(messages, temperature=temperature,
                                        num_predict=num_predict, json_mode=json_mode)
                if out:
                    if self._fell_back_at is not None:
                        log.warning("cloud backend recovered — returning to gemini")
                    self._fell_back_at = None
                    return out
            except Exception as exc:
                log.warning("gemini failed (%s) — degrading to local brain", type(exc).__name__)
            self._fell_back_at = now
            log.warning("mind now running on local fallback (qwen) — cloud retries in %.0f min",
                        self.cooldown_s / 60)
        try:
            return self.fallback.chat(messages, temperature=temperature, num_predict=num_predict, think=think)
        except Exception as exc:
            log.error("local fallback also failed: %s", exc)
            return ""


def make_backend(model_override: str | None = None, host: str = "http://localhost:11434"):
    """Choose the workspace backend from env config. Returns (backend, kind)."""
    provider, model = env_config()
    if model_override:
        model = model_override
    if provider == "gemini":
        primary = GeminiChat(model)
        try:
            return FallbackChat(primary, host=host), "gemini"
        except Exception:
            return primary, "gemini"
    return OllamaChat(model, host), "ollama"
