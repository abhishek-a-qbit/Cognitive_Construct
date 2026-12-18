"""Drives the world's clock at a chosen rate — a minecraft day per N real minutes.

Vanilla cycle must be frozen (doDaylightCycle false); this adds ticks slowly
instead. 24000 ticks per minecraft day. Restart this script to change the rate.

Usage: python scripts/clock_driver.py [minutes_per_day]   (default 60)
"""

import sys
import time

MINUTES = float(sys.argv[1]) if len(sys.argv) > 1 else 60.0
TICKS_PER_DAY = 24000
STEP_S = 30  # advance every 30 real seconds
step_ticks = int(TICKS_PER_DAY / (MINUTES * 60 / STEP_S))


def rcon(command: str) -> None:
    try:
        from mcrcon import MCRcon
        with MCRcon("127.0.0.1", "construct-local-only", port=25575) as m:
            m.command(command)
    except Exception:
        pass


rcon("gamerule doDaylightCycle false")
print(f"clock driver: 1 minecraft day = {MINUTES} real minutes ({step_ticks} ticks / {STEP_S}s)")
while True:
    time.sleep(STEP_S)
    rcon(f"time add {step_ticks}")
