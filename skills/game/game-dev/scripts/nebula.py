"""Probe installed game tools or run a local Planner request from JSON."""

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

# Each tuple holds alternative commands, in order of preference.
SERVERS = {
    "sculta": ("sculta-mcp",),
    "bonedry": ("bonedry-mcp",),
    "hullyeah": ("hullyeah-mcp", "hullyeah-3d-mcp"),
    "jolteon": ("jolteon-mcp",),
    "clipen": ("clipen-mcp", "clipen mcp"),
    "rootcause": ("rootcause-mcp", "rootcause mcp"),
    "caulker": ("caulker-mcp",),
    "planner": ("wrong-planner", "goal-planner"),
}


def command(engine):
    for candidate in SERVERS[engine]:
        binary, *args = candidate.split()
        path = shutil.which(binary)
        if path:
            return [path, *args]
    raise FileNotFoundError(f"{engine} server missing from PATH")


def rpc(cmd, method, params, timeout):
    init = {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "game-dev", "version": "1"}}
    requests = [
        {"id": 1, "method": "initialize", "params": init},
        {"method": "notifications/initialized"},
        {"id": 2, "method": method, "params": params},
    ]
    batch = "".join(json.dumps({"jsonrpc": "2.0", **req}) + "\n" for req in requests)
    proc = subprocess.run(cmd, input=batch, capture_output=True, timeout=timeout, encoding="utf-8", check=False)
    if proc.returncode:
        raise RuntimeError(proc.stderr[-500:] or f"server exited {proc.returncode}")
    for line in proc.stdout.splitlines():
        message = json.loads(line)
        if message.get("id") == 2:
            if "error" in message:
                raise RuntimeError(str(message["error"]))
            result = message["result"]
            if result.get("isError"):
                raise RuntimeError(str(result["content"]))
            return result
    raise RuntimeError(f"missing MCP response: {proc.stderr[-300:]}")


def doctor():
    for engine in SERVERS:
        try:
            cmd = command(engine)
            tools = rpc(cmd, "tools/list", {}, 15)["tools"]
            names = [t["name"] for t in tools]
            if not names or (engine == "planner" and "achieve" not in names):
                raise RuntimeError("expected tools missing")
            print(f"{engine}: {cmd[0]} -> {', '.join(names)}")
        except (OSError, RuntimeError, ValueError, KeyError, subprocess.TimeoutExpired) as exc:
            print(f"{engine}: unavailable ({exc})")
    print("hypbr CLI:", shutil.which("hypbr") or "unavailable")


def verify(receipt, output, goals):
    products = receipt.get("products", {})
    if not goals or not set(goals).issubset(products):
        raise ValueError("missing goal in receipt")
    for goal in goals:
        product = products[goal]
        if not product.get("files"):
            raise ValueError(f"{goal} produced no files")
        for name, value in product["files"].items():
            path = Path(value).resolve()
            if not path.is_relative_to(output.resolve()) or not path.is_file() or not path.stat().st_size:
                raise ValueError(f"missing, empty or unexpected output: {path}")
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(block)
            if product["sha256"][name] != digest.hexdigest():
                raise ValueError(f"hash mismatch: {path}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("doctor")
    plan = sub.add_parser("run")
    plan.add_argument("request", type=Path)
    plan.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if args.action == "doctor":
        doctor()
        return
    spec = json.loads(args.request.read_text(encoding="utf-8-sig"))
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    cmd = [*command("planner"), "--output", str(output)]
    result = rpc(cmd, "tools/call", {"name": "achieve", "arguments": spec}, 300)
    receipt = json.loads(result["content"][0]["text"])
    verify(receipt, output, spec["goals"])
    print(json.dumps(receipt, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.TimeoutExpired) as error:
        sys.exit(f"Game pipeline: {error}")
