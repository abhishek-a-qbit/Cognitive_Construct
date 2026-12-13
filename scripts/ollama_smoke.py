"""Phase 0 smoke test: verify local Ollama connectivity and round-trip a generation.

Usage:
    python scripts/ollama_smoke.py [model]

Requires Ollama running locally (https://ollama.com) with the model pulled, e.g.:
    ollama pull llama3.1:8b-instruct-q4_K_M
"""

import sys
import time

import ollama


def main() -> int:
    model = sys.argv[1] if len(sys.argv) > 1 else "llama3.1:8b-instruct-q4_K_M"
    print(f"Smoke test: model={model}")

    try:
        models = ollama.list()
    except Exception as exc:
        print(f"FAIL: cannot reach Ollama — is it running? ({exc})")
        return 1

    available = [m.model for m in models.models]
    print(f"Ollama reachable. Local models: {available or '(none)'}")

    if not any(m.startswith(model.split(":")[0]) for m in available):
        print(f"FAIL: {model!r} not pulled. Run: ollama pull {model}")
        return 1

    start = time.perf_counter()
    first_token_at = None
    chunks = []
    stream = ollama.chat(
        model=model,
        messages=[{"role": "user", "content": "Say hello in one short sentence."}],
        stream=True,
    )
    for chunk in stream:
        if first_token_at is None:
            first_token_at = time.perf_counter() - start
        chunks.append(chunk.message.content)

    total = time.perf_counter() - start
    text = "".join(chunks).strip()
    print(f"Response: {text!r}")
    print(f"First token: {first_token_at:.2f}s | total: {total:.2f}s")

    if not text:
        print("FAIL: empty response")
        return 1

    print("PASS: Ollama round-trip OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
