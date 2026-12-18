"""Observer console — watch the world, read their lives, speak from the sky.

Serves a single-page UI on http://127.0.0.1:8767:
  - 3D viewer embed (switchable between Ada / Kael / Mira perspectives)
  - live feed of speech, actions and inner thoughts (tailed from world.log)
  - input box that forwards your words to the mind-link (they arrive as a
    voice from the sky)

Usage: python scripts/observer_server.py   (while the world is running)
"""

import asyncio
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse

LOG = Path("sandbox_data/world.log")
MINDLINK = ("127.0.0.1", 8766)
PORT = 8767

app = FastAPI()

PAGE = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Observer — the village</title>
<style>
  html,body{margin:0;height:100%;background:#0d0f12;color:#cfd8dc;font-family:Georgia,serif}
  #wrap{display:flex;height:100%}
  #view{flex:1.6;position:relative;background:#000}
  #view iframe{width:100%;height:100%;border:0}
  #tabs{position:absolute;top:8px;left:8px;z-index:5}
  #tabs button{background:#1c2430cc;color:#9fb3c8;border:1px solid #33414f;border-radius:4px;
    padding:4px 12px;margin-right:6px;cursor:pointer;font-family:inherit}
  #tabs button.on{background:#2e4a67;color:#fff}
  #side{flex:1;display:flex;flex-direction:column;border-left:1px solid #222;min-width:340px}
  #feed{flex:1;overflow-y:auto;padding:12px 14px;font-size:14px;line-height:1.55}
  .row{margin-bottom:7px}
  .t{color:#546e7a;font-size:11px;margin-right:6px;font-family:monospace}
  .say b{color:#ffd54f}
  .think{color:#7986cb;font-style:italic;padding-left:14px;font-size:13px}
  .act{color:#8d6e63;padding-left:14px;font-size:13px;font-family:monospace}
  .sys{color:#4db6ac;font-style:italic;font-size:12.5px}
  .link{color:#ce93d8;font-style:italic}
  #inrow{display:flex;border-top:1px solid #222;padding:8px;gap:6px;background:#111419}
  #who{background:#1c2430;color:#cfd8dc;border:1px solid #33414f;border-radius:4px;padding:6px;font-family:inherit}
  #msg{flex:1;background:#0d0f12;color:#e0e0e0;border:1px solid #33414f;border-radius:4px;
    padding:8px;font-family:inherit;font-size:14px}
  #msg:focus{outline:none;border-color:#4db6ac}
  #hint{padding:4px 10px;font-size:11px;color:#455a64;font-family:monospace}
</style></head><body>
<div id="wrap">
  <div id="view">
    <div id="tabs">
      <button data-p="3001" class="on">Ada</button><button data-p="3002">Kael</button><button data-p="3003">Mira</button><button data-p="3004">Renn</button><button data-p="3005">Sable</button>
    </div>
    <iframe id="vframe" src="http://127.0.0.1:3001"></iframe>
  </div>
  <div id="side">
    <div id="feed"></div>
    <div id="hint">enter = speak from the sky &nbsp;·&nbsp; choose who hears you</div>
    <div id="inrow">
      <select id="who"><option>Ada</option><option>Kael</option><option>Mira</option><option>Renn</option><option>Sable</option><option>everyone</option></select>
      <input id="msg" placeholder="speak from the sky…" autofocus>
    </div>
  </div>
</div>
<script>
const feed = document.getElementById('feed');
function addRow(cls, time, html) {
  const d = document.createElement('div');
  d.className = 'row ' + cls;
  d.innerHTML = (time ? `<span class="t">${time}</span>` : '') + html;
  feed.appendChild(d);
  feed.scrollTop = feed.scrollHeight;
  while (feed.children.length > 400) feed.removeChild(feed.firstChild);
}
function esc(s){const d=document.createElement('span');d.textContent=s;return d.innerHTML;}
const proto = location.protocol === 'https:' ? 'wss' : 'ws';
const ws = new WebSocket(proto + '://' + location.host + '/ws');
ws.onmessage = ev => {
  const m = JSON.parse(ev.data);
  if (m.type === 'say') addRow('say', m.time, `<b>${esc(m.who)}:</b> ${esc(m.text)}`);
  else if (m.type === 'think') addRow('think', m.time, `(${esc(m.who)} thinks: ${esc(m.text)})`);
  else if (m.type === 'act') addRow('act', m.time, `[${esc(m.who)} ${esc(m.text)}]`);
  else if (m.type === 'link') addRow('link', m.time, `☁ ${esc(m.text)}`);
  else addRow('sys', m.time, esc(m.text));
};
ws.onclose = () => addRow('sys', '', '— connection to the observer lost; reload —');
document.querySelectorAll('#tabs button').forEach(b => b.onclick = () => {
  document.querySelectorAll('#tabs button').forEach(x => x.classList.remove('on'));
  b.classList.add('on');
  document.getElementById('vframe').src = 'http://127.0.0.1:' + b.dataset.p;
});
const msg = document.getElementById('msg'), who = document.getElementById('who');
msg.addEventListener('keydown', e => {
  if (e.key !== 'Enter' || !msg.value.trim()) return;
  ws.send(JSON.stringify({who: who.value, text: msg.value.trim()}));
  addRow('link', '', `<b>you, from the sky → ${who.value}:</b> ${esc(msg.value.trim())}`);
  msg.value = '';
});
</script></body></html>"""


@app.get("/")
async def index():
    return HTMLResponse(PAGE)


LINE_SAY = re.compile(r"^\[(?P<t>[\d:]+)\] (?P<who>[A-Z][A-Za-z]+): (?P<text>.+)$")
LINE_THINK = re.compile(r"^\[(?P<t>[\d:]+)\]\s+\((?P<who>Ada|Kael|Mira|Renn|Sable) thinks: (?P<text>.+?)\)?$")
LINE_ACT = re.compile(r"^\[(?P<t>[\d:]+)\]\s+\[(?P<who>Ada|Kael|Mira|Renn|Sable) acts: (?P<text>.+?)\]?$")
LINE_LINK = re.compile(r"^\[(?P<t>[\d:]+)\] \(mind-link .+: (?P<text>.+)\)$")
LINE_TIME = re.compile(r"^\[(?P<t>[\d:]+)\] (?P<text>.+)$")


def parse_line(line: str) -> dict | None:
    line = line.rstrip("\n")
    for rx, kind in ((LINE_SAY, "say"), (LINE_THINK, "think"), (LINE_ACT, "act")):
        m = rx.match(line)
        if m:
            return {"type": kind, "time": m.group("t"), "who": m.group("who"), "text": m.group("text")}
    m = LINE_LINK.match(line)
    if m:
        return {"type": "link", "time": m.group("t"), "text": m.group("text")}
    m = LINE_TIME.match(line)
    if m:
        text = m.group("text")
        if "parse failed" in text or "scattered" in text:
            return None
        return {"type": "sys", "time": m.group("t"), "text": text}
    return None


async def tail_feed(ws: WebSocket) -> None:
    """Stream world.log lines as they appear. Re-reads from the start on open
    so the observer sees the recent day, then follows live."""
    pos = 0
    if LOG.exists():
        # start from the last ~120 lines, not the whole file
        try:
            lines = LOG.read_text(encoding="utf-8", errors="replace").splitlines()
            for line in lines[-120:]:
                evt = parse_line(line)
                if evt:
                    await ws.send_text(json.dumps(evt, ensure_ascii=False))
            pos = LOG.stat().st_size
        except Exception:
            pos = 0
    while True:
        await asyncio.sleep(1.0)
        try:
            if not LOG.exists():
                continue
            size = LOG.stat().st_size
            if size < pos:  # log rotated/reset
                pos = 0
            if size == pos:
                continue
            with open(LOG, encoding="utf-8", errors="replace") as f:
                f.seek(pos)
                chunk = f.read()
                pos = f.tell()
            for line in chunk.splitlines():
                evt = parse_line(line)
                if evt:
                    await ws.send_text(json.dumps(evt, ensure_ascii=False))
        except (WebSocketDisconnect, RuntimeError):
            raise
        except Exception:
            continue


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    await ws.accept()

    async def to_mindlink(payload: dict) -> None:
        who, text = payload.get("who", "Ada"), str(payload.get("text", "")).strip()
        if not text:
            return
        targets = ["Ada", "Kael", "Mira", "Renn", "Sable"] if who == "everyone" else [who]
        try:
            for t in targets:
                reader, writer = await asyncio.open_connection(*MINDLINK)
                writer.write((f"{t}: {text}\n").encode("utf-8"))
                await writer.drain()
                writer.close()
        except Exception:
            pass  # world may be asleep — silent, the sky does not always answer itself
    async def receiver() -> None:
        try:
            while True:
                raw = await ws.receive_text()
                try:
                    await to_mindlink(json.loads(raw))
                except json.JSONDecodeError:
                    pass
        except (WebSocketDisconnect, RuntimeError):
            pass

    recv_task = asyncio.create_task(receiver())
    try:
        await tail_feed(ws)
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        recv_task.cancel()


if __name__ == "__main__":
    print(f"observer console at http://127.0.0.1:{PORT}")
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
