"""FastAPI server: web UI + WebSocket bridge to the mind.

Run:  python -m cognitive_construct.server.app
Then open http://localhost:8741
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from cognitive_construct.brain.cycle import Mind  # noqa: E402
from cognitive_construct.brain.sleep import consolidate  # noqa: E402

FRONTEND = Path(__file__).resolve().parent.parent.parent / "frontend"
PORT = 8741

app = FastAPI(title="Cognitive Construct")
mind = Mind(name="Ada", data_dir="data")


@app.get("/")
async def index():
    return FileResponse(str(FRONTEND / "index.html"))


@app.get("/state")
async def state():
    return mind.status()


async def idle_loop(ws: WebSocket):
    """Push unprompted idle cognition to the client when the mind wanders."""
    try:
        while True:
            await asyncio.sleep(5)
            bc = await mind.idle_tick()
            if bc is not None:
                await ws.send_json({
                    "type": "idle",
                    "say": bc.say,
                    "inner": bc.inner_thought,
                    "latency": round(bc.latency, 1),
                })
                await ws.send_json({"type": "state", "state": mind.status()})
    except (WebSocketDisconnect, RuntimeError, asyncio.CancelledError):
        pass
    except Exception:
        pass


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await ws.accept()
    await ws.send_json({"type": "state", "state": mind.status()})
    idle_task = asyncio.create_task(idle_loop(ws))
    # A lock so user messages and sleep never interleave workspace jobs
    lock = asyncio.Lock()

    try:
        while True:
            msg = json.loads(await ws.receive_text())
            mtype = msg.get("type")

            if mtype == "message":
                text = str(msg.get("text", "")).strip()
                if not text:
                    continue
                mind.last_interaction = time.time()
                async with lock:
                    bc = await mind.perceive(text)
                await ws.send_json({
                    "type": "say",
                    "say": bc.say,
                    "inner": bc.inner_thought,
                    "latency": round(bc.latency, 1),
                    "expression": bc.expression,
                })
                await ws.send_json({"type": "state", "state": mind.status()})

            elif mtype == "sleep":
                await ws.send_json({"type": "sleeping"})
                async with lock:
                    report = await consolidate(mind)
                await ws.send_json({
                    "type": "slept",
                    "facts_added": report.facts_added,
                    "routines_learned": report.routines_learned,
                    "episodes": report.episodes_consolidated,
                    "duration": round(report.duration),
                    "narrative": mind.narrative_self,
                    "dream": report.dream,
                    "trait_drift": report.trait_drift,
                })
                await ws.send_json({"type": "state", "state": mind.status()})

    except WebSocketDisconnect:
        pass
    finally:
        idle_task.cancel()
        mind.save_state()


app.mount("/static", StaticFiles(directory=str(FRONTEND)), name="static")


def main():
    print(f"Cognitive Construct — {mind.name} is awake at http://localhost:{PORT}")
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")


if __name__ == "__main__":
    main()
