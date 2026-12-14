# Cognitive Construct

A human-like artificial mind built on cognitive science — Global Workspace Theory, human memory systems, emotion appraisal, and predictive processing — orchestrated around small (~8B) local LLMs via Ollama, culminating in a voice-interactive virtual human.

**Read [Megaplan.md](Megaplan.md) first** — it is the master design document and north star for this project.

## Status

Phase 0: scaffolding. See Megaplan.md §8 for the roadmap.

## Quickstart

```bash
python -m venv .venv
.venv\Scripts\activate        # Windows
pip install -r requirements.txt
python scripts/ollama_smoke.py   # requires Ollama running locally with an 8B model pulled
```

## Hardware target

Designed for a single consumer GPU (RTX 3050 6GB). One quantized 8B workspace model at a time; everything else is cheap heuristic machinery. See Megaplan.md §3.

## Voice setup

Model weights (gitignored, download once into `models/`):
- Kokoro TTS: `kokoro-v1.0.onnx` + `voices-v1.0.bin` from https://github.com/thewh1teagle/kokoro-onnx/releases/tag/model-files-v1.0
- Piper voices (optional fallback): https://huggingface.co/rhasspy/piper-voices

Lip-sync: download Rhubarb Lip Sync for Windows from
https://github.com/DanielSWolf/rhubarb-lip-sync/releases and extract into `vendor_bin/rhubarb/`
(needs `rhubarb.exe` + `res/`).
