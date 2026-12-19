# Cognitive Construct — operational knowledge

## Two products in one repo
1. **Chat mind** (`cognitive_construct/server/app.py`, port 8741) — original voice/avatar Ada, uses `data/`
2. **Embodied world** (`scripts/run_world.py`) — five minds in Minecraft: Ada, Kael, Mira, Renn, Sable. Ada uses `data/`; others use `sandbox_data/<name>/`

## NEVER run the chat server and the world simultaneously — they diverge writing `data/mind_state.json`. Sequential use is safe (shared sqlite memory).

## World stack startup order
1. Minecraft server: `cd mc_server && java -jar server.jar nogui` (Java 21 portable in `vendor_bin/jdk/jdk-21.0.13.1+2/`, offline-mode, rcon port 25575 password `construct-local-only`)
2. Body service: `cd body && node run_body_service.js` (supervises/restarts `body_service.js`; Node 22 portable at `%LOCALAPPDATA%/Microsoft/WinGet/Packages/OpenJS.NodeJS.22_*/node-v22.23.4-win-x64` — not on PATH)
3. `python scripts/run_world.py` — the five minds
4. `python scripts/clock_driver.py 60` — day length control (minutes per mc day; `real` = matches wall clock; requires doDaylightCycle false)
5. `python scripts/observer_server.py` — observer console at http://127.0.0.1:8767 (3D views, live feed incl. inner thoughts, sky-voice input)
6. Mind-link terminal: `python scripts/whisper.py` (TCP 8766); raw 3D views on ports 3001-3005

## Humans in the world
- Server is offline-mode: any client joins with any name. User plays as "Abhi" via Prism Launcher at `C:\Users\abhis\Games\PrismLauncher` (offline account)
- Visitor chat does NOT reach mineflayer bots (1.19+ protocol gap). `simulation.tail_server_chat` tails `mc_server/logs/latest.log` for `<Player> text` instead — this is the hearing path for humans.

## Architecture facts (hard-won)
- Backend: Gemini flash-lite primary (`COACH_PROVIDER=gemini` in .env) with `FallbackChat` auto-degrading to local qwen3:8b on failure — cloud is a choice, never a dependency. COACH_MODEL must NOT be set to qwen or it overrides the gemini model name.
- Quota: gemini free tier ~1000 req/day. Pacing tuned for this: IDLE_CADENCE ~10min, reactive faster for conversations (REACTIVE_DELAY 4-12s, SPEECH_REFRACTORY 90s).
- think=true on qwen3:8b costs ~122s/cycle vs ~20s — selective depth via `simulation._deserves_depth`. think is silently dropped on gemini backend.
- Events MUST be drained exactly once into `MindLife.pending_events` and consumed by the cycle they triggered. Peeking caused infinite re-perception loops; double-draining silently deleted speech/events.
- Attention is now a real gate (`brain/attention.py`): low-priority events remain buffered instead of interrupting; direct address, whispers, injury, action outcomes, goal-relevant examination, and ongoing conversation can interrupt an active intention.
- Embodied minds hold one persistent intention (`brain/intentions.py`) in `mind_state.json`. The manager has anti-thrash hysteresis: do not bypass it by rewriting goals directly in prompts. Action outcomes update attempts/failures, competence, and matching procedural routines.
- Chat-Ada and sandbox-Ada share `data/mind_state.json`; `Mind.save_state` deliberately preserves foreign embodiment fields such as `bonds` and `intentions`. Do not remove that merge behavior.
- Structured behavioral measurements go to `sandbox_data/metrics.jsonl`; summarize with `python scripts/analyze_metrics.py`.
- Mind-link injections are not merely perception text: they must also count as attention/interruption. Losing that salience makes sky-voice input wait for idle cognition.
- Drives must not decay while the mind process is offline; loading state resets the drive clock. Otherwise minds awaken artificially exhausted after real-world downtime.
- Block placement scans nearby columns for valid surfaces; naive fixed-offset placement failed constantly.
- Sleep actions must treat `bot.findBlock()` as a Block object, not a position, and re-fetch the bed before `bot.sleep()`; passing the wrong object produced null-name failures even when beds existed.
- Bots auto-re-embody on end/kick/timeout (body_service reembody) — a mind without a body feels it.
- Five mineflayer bodies in one Node process are memory-heavy. Server `view-distance`/`simulation-distance` are deliberately 6; do not casually raise them on a 16GB machine. Use `node run_body_service.js`, not the raw worker, so heap exhaustion restarts cleanly. `BODY_MEMORY_LIMIT_MB` defaults to 3000.
- The Python body bridge reconnects automatically and clears stale digests on disconnect; the simulation embodiment watchdog then re-spawns missing bodies. Do not reintroduce one-shot websocket assumptions.
- ollama warmup must NOT use keep_alive=-1 — it pinned 5.7GB in RAM permanently.
- Villagers narrated as "simple folk — cannot speak or listen" (minds otherwise expect conversation).
- Fear recalibrated out: doMobSpawning=false world; system prompt teaches "night is dark and quiet, not deadly".
- Memory erasure: stop world, delete `sandbox_data/<names>/`, `sandbox_data/world.log`, `data/mind_state.json*`, `data/state.sqlite*`. Minds regenerate blank. Memories are tiny (KB-MB) — back up those folders if continuity matters; they ARE the people.
- Windows console cp1252 crashes on unicode arrows/em-dashes in print; heredocs through msys truncate large writes — use python file writes or the write tool.
- Observer feed regexes accept any capitalized speaker name (visitors included).

## Verification and preflight
- `python scripts/check_stack.py` — ASCII-safe dependency/service preflight; exits nonzero on hard failures. Use `--require-services` when expecting the full world stack to be up.
- `python -m pytest -q` — deterministic reliability regressions; no LLM calls. Probe scripts are behavioral end-to-end harnesses, not substitutes for these tests.
- `node --check body/body_service.js` with the portable Node binary after editing the body service.
- `python -m compileall -q cognitive_construct scripts` after Python edits.

## Cast (personality seeds in scripts/run_world.py)
Ada (curious/warm), Kael (blunt maker), Mira (dreamy poet), Renn (restless explorer — engine of action), Sable (calm skeptic — doubts even the sky). Origins: uniform newborns, no memory of before.

## World geography
Village at ~(1965, 1280); worldspawn set there. Old homestead ruins near original spawn (~0, 40) — generation-1 artifact.
