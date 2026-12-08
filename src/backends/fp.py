"""Scoped Flatpak application operations."""
import os
import re
import subprocess
import sys

from lists import FP_NAME


def _query(args: list[str]) -> str:
    result = subprocess.run(["flatpak", *args], capture_output=True, text=True,
                            env={**os.environ, "LC_ALL": "C"})
    if result.returncode or result.stderr.strip():
        raise RuntimeError(f"Flatpak query failed: {result.stderr.strip() or result.returncode}")
    return result.stdout


def _refs(output: str, kind: str) -> dict[str, set[str]]:
    refs: dict[str, set[str]] = {}
    for line in output.splitlines():
        ref = line.strip()
        if not ref or ref == "Ref":
            continue
        parts = ref.split("/")
        if len(parts) == 3:
            parts.insert(0, kind)
        if (len(parts) != 4 or parts[0] != kind or not FP_NAME.fullmatch(parts[1])
                or any(not re.fullmatch(r"[A-Za-z0-9._-]+", p) for p in parts[2:])):
            raise RuntimeError(f"Unrecognized Flatpak {kind} ref: {ref!r}")
        refs.setdefault(parts[1], set()).add("/".join(parts))
    return refs


def inventory(scope: str) -> dict[str, set[str]]:
    return _refs(_query(["list", "--app", f"--{scope}", "--columns=ref:full"]), "app")


def runtime_refs(scope: str) -> set[str]:
    return _flatten(_refs(_query(["list", "--runtime", "--all", f"--{scope}", "--columns=ref:full"]), "runtime"))


def _flatten(refs: dict[str, set[str]]) -> set[str]:
    return {ref for values in refs.values() for ref in values}


def resolve_missing(scope: str, remote: str, names: set[str]) -> dict[str, str]:
    if not names:
        return {}
    # remote-ls defaults to the host architecture.
    refs = _refs(_query(["remote-ls", "--app", f"--{scope}", "--columns=ref:full", remote]), "app")
    resolved = {}
    for name in sorted(names):
        candidates = refs.get(name, set())
        if len(candidates) != 1:
            raise RuntimeError(f"Flatpak {name}: expected one ref in {remote}, found {len(candidates)}")
        resolved[name] = next(iter(candidates))
    return resolved


def install(scope: str, remote: str, refs: set[str]) -> dict[str, set[str]] | None:
    if not refs:
        return
    subprocess.run(["flatpak", "install", f"--{scope}", remote, *sorted(refs)], check=True)
    after = inventory(scope)
    if not refs <= _flatten(after):
        raise RuntimeError("Could not verify Flatpak installation; stopped")
    return after


def uninstall(scope: str, refs: set[str]) -> dict[str, set[str]] | None:
    if not refs:
        return
    before = _flatten(inventory(scope))
    if not refs <= before:
        raise RuntimeError("Flatpak removal targets changed; stopped")
    subprocess.run(["flatpak", "uninstall", f"--{scope}", "--app", "--assumeyes", *sorted(refs)], check=True)
    after = inventory(scope)
    if _flatten(after) != before - refs:
        raise RuntimeError("Could not verify exact Flatpak removal; stopped")
    return after


def remove_unused(scope: str) -> bool:
    before_apps = inventory(scope)
    before_runtimes = runtime_refs(scope)
    print(f"Remove unused Flatpak runtimes in {scope} scope? (y/N)", file=sys.stderr)
    if input().strip().lower() not in ("y", "yes"):
        return False
    if inventory(scope) != before_apps or runtime_refs(scope) != before_runtimes:
        raise RuntimeError("Flatpak inventory changed during confirmation; stopped")
    while True:
        result = subprocess.run(["flatpak", "uninstall", f"--{scope}", "--unused", "--assumeyes"],
                                capture_output=True, text=True, env={**os.environ, "LC_ALL": "C"})
        for output in (result.stdout, result.stderr):
            if output:
                print(output.rstrip(), file=sys.stderr)
        if result.returncode:
            raise RuntimeError(f"Flatpak unused cleanup failed ({result.returncode})")
        after_runtimes = runtime_refs(scope)
        if inventory(scope) != before_apps or not after_runtimes <= before_runtimes:
            raise RuntimeError("Unexpected Flatpak inventory change during cleanup")
        # A native no-op proves there are no unused refs. Require an unchanged
        # inventory as well; otherwise the result contradicts the native report.
        if "Nothing unused to uninstall" in result.stdout.splitlines():
            if after_runtimes != before_runtimes:
                raise RuntimeError("Flatpak inventory changed despite native no-op")
            return True
        # Every retry must follow verified strict progress. This bounds the
        # number of iterations by the initial number of installed runtime refs.
        if not after_runtimes < before_runtimes:
            raise RuntimeError("Cannot verify all unused Flatpak runtimes were removed; stopped")
        before_runtimes = after_runtimes
