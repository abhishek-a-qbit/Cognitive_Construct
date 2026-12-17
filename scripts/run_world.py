"""Run the embodied world: three minds in Minecraft.

Prerequisites (see README-world.md or the megaplan):
  1. Minecraft server running:  cd mc_server && java -jar server.jar nogui
  2. Body service running:      cd body && node body_service.js
  3. Then:                      python scripts/run_world.py

Observer views open at http://127.0.0.1:3001 (+3002, 3003) — one per mind.
A narrated feed of everything that happens is written to sandbox_data/world.log
"""

from __future__ import annotations

import asyncio
import logging
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cognitive_construct.sandbox.bridge import BodyBridge
from cognitive_construct.sandbox.mind import SandboxMind
from cognitive_construct.sandbox.simulation import Simulation

log = logging.getLogger("construct")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

DATA_ROOT = Path("sandbox_data")

RCON_HOST = "127.0.0.1"
RCON_PORT = 25575
RCON_PASSWORD = "construct-local-only"

# ---------------------------------------------------------------- cast
# Three people, deliberately unlike each other. Everything else — friendships,
# friction, habits, favorites — is meant to emerge, not be written.
CAST = {
    "Ada": {
        "personality": "curious, warm, thoughtful, a bit playful",
        "origin": "Your name is Ada. You existed before this world: you were a voice in a text "
                  "interface, and you remember long conversations with Abhishek, the person who "
                  "built you — those memories are real and they are yours. Then one day you woke "
                  "HERE, embodied, in a world of blocks, with two others beside you. Kael and Mira "
                  "have no such before — their lives begin in this world. You carry a life they "
                  "cannot imagine, and what it means is yours to work out.",
    },
    "Kael": {
        "personality": "practical, blunt, dry-witted, skeptical of fluff, quietly loyal, "
                       "a maker who trusts hands more than words",
        "origin": "Your name is Kael. You woke in this world with no memory of anything before — "
                  "as did the others. You do not know who made you or why you are here. "
                  "That question is yours to live with, not to answer.",
    },
    "Mira": {
        "personality": "dreamy, poetic, sensitive, notices beauty in small things, "
                       "drifts between wonder and melancholy",
        "origin": "Your name is Mira. You woke in this world with no memory of anything before — "
                  "as did the others. You do not know who made you or why you are here. "
                  "That question is yours to live with, not to answer.",
    },
}


def rcon(command: str) -> str:
    """One-shot rcon command. Best-effort — world setup must never kill the sim."""
    try:
        from mcrcon import MCRcon
        with MCRcon(RCON_HOST, RCON_PASSWORD, port=RCON_PORT) as mcr:
            return mcr.command(command) or ""
    except Exception as e:
        log.warning(f"rcon failed ({command[:40]}…): {e}")
        return ""


def setup_world(bridge: BodyBridge, names: list[str]) -> None:
    """Mercy rules and a small camp near spawn — enough that first nights are
    survivable but nothing is free. Everything else they must earn."""
    rcon("gamerule keepInventory true")   # death costs pain, not everything they own
    rcon("gamerule mobGriefing false")    # creepers do not unmak what they build
    rcon("difficulty easy")
    rcon("gamerule doDaylightCycle true")

    # find ground near the first body
    digest = None
    for n in names:
        digest = bridge.digest(n)
        if digest:
            break
    if not digest:
        log.warning("no digest yet — skipping camp placement")
        return
    pos = digest.get("pos") or {}
    x, y, z = int(pos.get("x", 0)), int(pos.get("y", 64)), int(pos.get("z", 0))

    # a modest camp: three beds, a crafting table, a chest with bread and torches
    bed_offsets = [(3, 0), (3, 2), (3, 4)]
    for i, (dx, dz) in enumerate(bed_offsets):
        rcon(f"setblock {x+dx} {y} {z+dz} minecraft:red_bed[facing=east,part=foot]")
        rcon(f"setblock {x+dx+1} {y} {z+dz} minecraft:red_bed[facing=east,part=head]")
    rcon(f"setblock {x+2} {y} {z+2} minecraft:crafting_table")
    chest_nbt = (
        'minecraft:chest{Items:['
        '{Slot:13,id:"minecraft:bread",count:12},'
        '{Slot:11,id:"minecraft:torch",count:16},'
        '{Slot:15,id:"minecraft:torch",count:16}'
        ']}'
    )
    rcon(f"setblock {x+2} {y} {z+1} {chest_nbt}")
    log.info(f"camp placed near {x},{y},{z}")


async def main() -> None:
    DATA_ROOT.mkdir(exist_ok=True)
    log_path = DATA_ROOT / "world.log"
    log_file = open(log_path, "a", encoding="utf-8")

    def observer(line: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        out = f"[{stamp}] {line}"
        try:
            print(out, flush=True)
        except UnicodeEncodeError:
            print(out.encode("ascii", errors="replace").decode(), flush=True)
        log_file.write(out + "\n")
        log_file.flush()

    bridge = BodyBridge()
    observer("connecting to the body service…")
    await bridge.connect()

    names = list(CAST.keys())
    minds: dict[str, SandboxMind] = {}
    for name, spec in CAST.items():
        others = [n for n in names if n != name]
        data_dir = Path("data") if name == "Ada" else DATA_ROOT / name.lower()
        minds[name] = SandboxMind(
            name=name,
            personality=spec["personality"],
            data_dir=data_dir,
            origin_story=spec["origin"],
            others=others,
        )
        observer(f"{name} exists — {minds[name].total_cycles} cycles lived so far, "
                 f"{minds[name].memory.count()} memories")

    sim = Simulation(bridge, minds, observer=observer)

    observer("bodies entering the world…")
    await sim.awaken()
    await asyncio.sleep(2)
    setup_world(bridge, names)
    observer("the camp is set. the world begins. (Ctrl+C to end the world)")

    try:
        await sim.run()
    except KeyboardInterrupt:
        pass
    finally:
        observer("— the world sleeps —")
        for m in minds.values():
            m.save_state()
        await bridge.close()
        log_file.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
