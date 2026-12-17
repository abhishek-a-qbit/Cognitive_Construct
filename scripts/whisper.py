"""Mind-link client — talk to a mind inside the running world.

Usage:
    python scripts/whisper.py

Type a line and press enter — it reaches Ada as your voice arriving in her
mind (she knows you from her life before the world). Prefix with a name to
reach someone else:   Kael: how are you holding up?

Everything the minds say, think, and do streams back here live.
Ctrl+C to leave the link. The world runs on without you.
"""

import asyncio
import sys

HOST, PORT = "127.0.0.1", 8766


async def main() -> None:
    try:
        reader, writer = await asyncio.open_connection(HOST, PORT)
    except OSError:
        print("the world is not running (or the mind-link isn't up yet)")
        return

    print("— mind-link open — type to speak, 'Name: text' for others, Ctrl+C to leave —\n")

    async def pump_in() -> None:
        loop = asyncio.get_event_loop()
        while True:
            line = await loop.run_in_executor(None, sys.stdin.readline)
            if not line:
                break
            writer.write((line.strip() + "\n").encode())
            await writer.drain()

    async def pump_out() -> None:
        while True:
            data = await reader.readline()
            if not data:
                print("— the link closed —")
                break
            print(data.decode("utf-8", errors="replace").rstrip())

    try:
        await asyncio.gather(pump_in(), pump_out())
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        writer.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
