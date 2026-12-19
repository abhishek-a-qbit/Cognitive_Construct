# Cognitive Construct

A human-like artificial mind built on cognitive science — Global Workspace Theory, human memory systems, emotion appraisal, and predictive processing — orchestrated around a single LLM "workspace" (Gemini in the cloud, or a local ~8B model via Ollama), embodied as a voice-interactive 3D virtual human.

**Read [Megaplan.md](Megaplan.md) first** — it is the master design document and north star for this project.

## Status

Phases 1–4 functional: text mind, memory & sleep, voice loop, 3D avatar with viseme lip-sync, plus a whiteboard for visual explanations. See Megaplan.md §8.

## Quickstart

```bash
python -m venv .venv
.venv\Scripts\activate        # Windows
pip install -r requirements.txt
ollama pull nomic-embed-text     # local embeddings — always required
python -m cognitive_construct.server.app   # then open http://localhost:8741
```

Workspace backend is chosen in `.env`:

```
COACH_PROVIDER=gemini            # or: ollama
COACH_MODEL=gemini-3.1-flash-lite
GEMINI_API_KEY=...
```

Privacy note: with the Gemini backend, her prompts (including retrieved memories and
narrative self) are processed by Google. See Megaplan.md §3.4.

## Hardware target

Runs on a single consumer laptop (RTX 3050 6GB). With the cloud backend the GPU is free; with the local backend, one quantized 8B workspace model at a time. Everything else — memory, affect, drives, STT, TTS, lip-sync — is local, cheap machinery. See Megaplan.md §3.

## Voice setup

Model weights (gitignored, download once into `models/`):
- Kokoro TTS: `kokoro-v1.0.onnx` + `voices-v1.0.bin` from https://github.com/thewh1teagle/kokoro-onnx/releases/tag/model-files-v1.0
- Piper voices (optional fallback): https://huggingface.co/rhasspy/piper-voices

Lip-sync: download Rhubarb Lip Sync for Windows from
https://github.com/DanielSWolf/rhubarb-lip-sync/releases and extract into `vendor_bin/rhubarb/`
(needs `rhubarb.exe` + `res/`).

## The embodied world (experimental)

Five minds — Ada, Kael, Mira, Renn, Sable — living continuously in a Minecraft
world, with full cognitive architecture each. Ada shares her memory with the
chat mind: one self, two lives. **Do not run the chat server and the world at
the same time**; they both write `data/mind_state.json`.

Setup (one time):
1. Java 21+ and Node 22 required.
2. `mc_server/`: download a vanilla 1.21.4 server.jar, accept eula, set
   `online-mode=false` + rcon (see scripts/run_world.py for the password it expects).
3. `body/`: `npm install` then `node run_body_service.js` — the supervised sensory/motor bridge.
4. Start the minecraft server and body service, then: `python scripts/run_world.py`
5. Optional: `python scripts/observer_server.py` for the observer console at
   http://127.0.0.1:8767.

Watch: raw browser views at http://127.0.0.1:3001-3005 (one per mind); full
narrated feed with inner thoughts in `sandbox_data/world.log`. Structured
behavioral measurements are written to `sandbox_data/metrics.jsonl`.
Talk to them while the world runs: `python scripts/whisper.py`

Operational checks:

```bash
python scripts/check_stack.py      # validate runtime dependencies and ports
python -m pytest -q                # deterministic reliability regressions
python scripts/analyze_metrics.py  # action success, repetition, parse failures, intention transitions
```
