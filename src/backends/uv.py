"""Persistent uv tools only (not project environments or cache)."""
import os
import re
import subprocess

from lists import normalize_uv


def inventory() -> set[str]:
    env = {**os.environ, "LC_ALL": "C", "NO_COLOR": "1", "UV_NO_PROGRESS": "1"}
    for key in ("UV_QUIET", "UV_VERBOSE", "UV_COLOR"):
        env.pop(key, None)
    result = subprocess.run(["uv", "tool", "list", "--color", "never"],
                            capture_output=True, text=True, env=env)
    if result.returncode:
        raise RuntimeError(f"UV inventory failed: {result.stderr.strip() or result.returncode}")
    if result.stderr.strip() and not (not result.stdout.strip()
                                      and result.stderr.strip() == "No tools installed"):
        raise RuntimeError(f"Uncertain UV inventory: {result.stderr.strip()}")
    names: set[str] = set()
    for line in result.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("- ") and names:
            continue
        match = re.fullmatch(r"(\S+) v([0-9][A-Za-z0-9.!+_-]*)", line)
        if not match:
            raise RuntimeError(f"Unrecognized UV inventory line: {line!r}")
        name = normalize_uv(match[1])
        if name in names:
            raise RuntimeError(f"Duplicate UV tool: {name}")
        names.add(name)
    return names


def install(name: str) -> set[str]:
    name = normalize_uv(name)
    subprocess.run(["uv", "tool", "install", name], check=True)
    after = inventory()
    if name not in after:
        raise RuntimeError(f"Could not verify UV installation of {name}")
    return after


def uninstall(name: str) -> set[str]:
    name = normalize_uv(name)
    subprocess.run(["uv", "tool", "uninstall", name], check=True)
    after = inventory()
    if name in after:
        raise RuntimeError(f"Could not verify UV removal of {name}")
    return after
