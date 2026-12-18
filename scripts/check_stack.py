"""Operational health check for Cognitive Construct.

Checks local dependencies, model availability, runtime services, and dangerous
conflicts before starting either the chat mind or the embodied world.

Usage:
    python scripts/check_stack.py                 # dependencies + service status
    python scripts/check_stack.py --require-services  # fail if mc/body are down
"""

from __future__ import annotations

import argparse
import glob
import importlib.util
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

failures = 0
warnings = 0


def report(status: str, name: str, detail: str = "") -> None:
    global failures, warnings
    if status == "FAIL":
        failures += 1
    elif status == "WARN":
        warnings += 1
    suffix = f" - {detail}" if detail else ""
    print(f"[{status:4}] {name}{suffix}")


def ok(name: str, detail: str = "") -> None:
    report("OK", name, detail)


def warn(name: str, detail: str = "") -> None:
    report("WARN", name, detail)


def fail(name: str, detail: str = "") -> None:
    report("FAIL", name, detail)


def installed(module: str) -> bool:
    return importlib.util.find_spec(module) is not None


def run_version(command: list[str], timeout: float = 5.0) -> str:
    try:
        proc = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
        return ((proc.stdout or "") + (proc.stderr or "")).strip()
    except Exception:
        return ""


def java_major(output: str) -> int | None:
    m = re.search(r'version "(\d+)(?:\.(\d+))?', output)
    if not m:
        return None
    first = int(m.group(1))
    return int(m.group(2) or 0) if first == 1 else first


def first_working_java() -> tuple[str, int | None, str] | None:
    candidates = []
    if shutil.which("java"):
        candidates.append("java")
    patterns = [
        str(ROOT / "vendor_bin" / "jdk" / "*" / "bin" / "java.exe"),
        str(ROOT / "vendor_bin" / "jdk" / "*" / "bin" / "java"),
    ]
    for pattern in patterns:
        candidates.extend(glob.glob(pattern))
    seen = set()
    best = None
    for cmd in candidates:
        if cmd in seen:
            continue
        seen.add(cmd)
        out = run_version([cmd, "-version"])
        major = java_major(out)
        if major is not None and (best is None or major > best[1]):
            best = (cmd, major, out.splitlines()[0] if out else "")
    return best


def first_working_node() -> tuple[str, str] | None:
    candidates = []
    if shutil.which("node"):
        candidates.append("node")
    local = os.environ.get("LOCALAPPDATA", "")
    if local:
        pattern = os.path.join(
            local, "Microsoft", "WinGet", "Packages", "OpenJS.NodeJS.22_*",
            "node-v*-win-x64", "node.exe",
        )
        candidates.extend(glob.glob(pattern))
    for cmd in candidates:
        out = run_version([cmd, "--version"])
        if out.startswith("v"):
            return cmd, out.splitlines()[0]
    return None


def port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.35) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def load_env() -> dict[str, str]:
    env = dict(os.environ)
    path = ROOT / ".env"
    if path.exists():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            env.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    return env


def check_python_dependencies() -> None:
    required = {
        "fastapi": "web server",
        "uvicorn": "web server runtime",
        "websockets": "body bridge",
        "ollama": "embeddings/local workspace",
        "httpx": "Gemini client",
        "dotenv": ".env configuration",
        "numpy": "memory embeddings",
        "yaml": "character configuration",
        "mcrcon": "Minecraft rcon",
    }
    optional = {
        "kokoro_onnx": "neural TTS",
        "faster_whisper": "speech recognition",
        "onnxruntime": "local ONNX models",
        "pytest": "reliability tests",
    }
    for module, purpose in required.items():
        (ok if installed(module) else fail)(f"python module {module}", purpose)
    for module, purpose in optional.items():
        (ok if installed(module) else warn)(f"python module {module}", purpose)


def check_executables() -> None:
    java = first_working_java()
    if java and java[1] and java[1] >= 21:
        ok("java", f"{java[2]} ({java[0]})")
    elif java:
        fail("java", f"found {java[2]} but Minecraft 1.21.4 needs Java 21+")
    else:
        fail("java", "not found; Java 21+ required")

    node = first_working_node()
    if node:
        version = node[1]
        major = int(version[1:].split(".", 1)[0]) if version.startswith("v") else 0
        (ok if major >= 22 else fail)("node", f"{version} ({node[0]})")
    else:
        fail("node", "not found; Node 22+ required for the body service")


def check_files() -> None:
    for rel, purpose, required in [
        ("mc_server/server.jar", "Minecraft server", True),
        ("body/node_modules", "body-service dependencies", True),
        ("models/kokoro-v1.0.onnx", "Kokoro TTS model", False),
        ("models/voices-v1.0.bin", "Kokoro voices", False),
        ("vendor_bin/rhubarb/rhubarb.exe", "viseme lip-sync", False),
    ]:
        path = ROOT / rel
        if path.exists():
            ok(rel, purpose)
        elif required:
            fail(rel, f"missing - {purpose}")
        else:
            warn(rel, f"missing - {purpose} will be degraded/unavailable")


def check_ollama(env: dict[str, str]) -> None:
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=2.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        fail("ollama service", f"not reachable at 127.0.0.1:11434 ({type(exc).__name__})")
        return

    names = {m.get("name") or m.get("model", "") for m in data.get("models", [])}

    def has(model: str) -> bool:
        return any(n == model or n.startswith(model + ":") for n in names)

    if has("nomic-embed-text"):
        ok("ollama model nomic-embed-text", "local memory embeddings")
    else:
        fail("ollama model nomic-embed-text", "missing - run: ollama pull nomic-embed-text")

    provider = (env.get("COACH_PROVIDER") or "ollama").lower()
    if has("qwen3:8b"):
        ok("ollama model qwen3:8b", "local workspace/fallback")
    elif provider == "ollama":
        fail("ollama model qwen3:8b", "missing and required when COACH_PROVIDER=ollama")
    else:
        warn("ollama model qwen3:8b", "missing - cloud minds have no local fallback")


def check_llm_config(env: dict[str, str]) -> None:
    provider = (env.get("COACH_PROVIDER") or "ollama").lower()
    model = env.get("COACH_MODEL") or ("gemini-3.1-flash-lite" if provider == "gemini" else "qwen3:8b")
    ok("workspace provider", f"{provider} / {model}")
    if provider == "gemini" and not env.get("GEMINI_API_KEY"):
        fail("GEMINI_API_KEY", "COACH_PROVIDER=gemini but no key is set")
    elif provider == "gemini":
        ok("GEMINI_API_KEY", "set (value not shown)")
    if provider not in {"gemini", "ollama"}:
        fail("COACH_PROVIDER", f"unknown provider {provider!r}")


def check_services(require_services: bool) -> None:
    service_status = [
        ("minecraft server", 25565, True),
        ("minecraft rcon", 25575, True),
        ("body service", 8765, True),
        ("mind-link", 8766, False),
        ("observer console", 8767, False),
    ]
    for name, port, world_required in service_status:
        up = port_open(port)
        if up:
            ok(name, f"listening on 127.0.0.1:{port}")
        elif require_services and world_required:
            fail(name, f"required but not listening on 127.0.0.1:{port}")
        else:
            warn(name, f"not currently listening on 127.0.0.1:{port}")

    chat_up = port_open(8741)
    world_up = port_open(8766)
    if chat_up and world_up:
        fail("mind-state conflict", "chat server (8741) and world mind-link (8766) are both running; stop one before continuing")
    elif chat_up:
        ok("chat server", "listening on 127.0.0.1:8741")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--require-services", action="store_true", help="fail if minecraft/rcon/body are not running")
    args = parser.parse_args()

    print("Cognitive Construct stack check")
    print(f"root: {ROOT}")
    if sys.version_info < (3, 11):
        fail("python", f"{sys.version.split()[0]} is too old; use 3.11+")
    else:
        ok("python", sys.version.split()[0])

    env = load_env()
    check_python_dependencies()
    check_executables()
    check_files()
    check_ollama(env)
    check_llm_config(env)
    check_services(args.require_services)

    print(f"\nsummary: {failures} failure(s), {warnings} warning(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
