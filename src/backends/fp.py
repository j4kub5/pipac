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


def unused_refs(scope: str) -> set[str]:
    """Read native unused runtime refs without starting a transaction."""
    if scope not in ("system", "user"):
        raise ValueError(f"Invalid Flatpak scope: {scope}")
    try:
        import gi
        gi.require_version("Flatpak", "1.0")
        from gi.repository import Flatpak, GLib
    except (ImportError, ValueError, OSError) as exc:
        raise RuntimeError("Flatpak unused cleanup requires PyGObject (python-gobject) "
                           "and the Flatpak 1.0 typelib") from exc
    try:
        create = (Flatpak.Installation.new_system if scope == "system"
                  else Flatpak.Installation.new_user)
        installation = create(None)
        refs = set()
        for ref in installation.list_unused_refs(None, None):
            value = ref.format_ref()
            if (not isinstance(value, str) or not value.startswith("runtime/")
                    or _flatten(_refs(value, "runtime")) != {value}):
                raise RuntimeError(f"Unrecognized unused Flatpak ref: {value!r}")
            refs.add(value)
        return refs
    except (GLib.Error, AttributeError, TypeError) as exc:
        raise RuntimeError(f"Flatpak unused-ref query failed: {exc}") from exc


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
    while True:
        targets = unused_refs(scope)
        if not targets <= before_runtimes:
            raise RuntimeError("Unused Flatpak refs do not match runtime inventory; stopped")
        if not targets:
            return True

        print(f"Unused Flatpak runtimes in {scope} scope:", file=sys.stderr)
        for ref in sorted(targets):
            print(f"  {ref}", file=sys.stderr)
        print("Remove unused Flatpak runtimes? (y/N)", file=sys.stderr)
        if input().strip().lower() not in ("y", "yes"):
            return False
        if (inventory(scope) != before_apps or runtime_refs(scope) != before_runtimes
                or unused_refs(scope) != targets):
            raise RuntimeError("Flatpak inventory or unused refs changed during confirmation; stopped")

        result = subprocess.run(["flatpak", "uninstall", f"--{scope}", "--unused", "--assumeyes"],
                                capture_output=True, text=True, env={**os.environ, "LC_ALL": "C"})
        for output in (result.stdout, result.stderr):
            if output:
                print(output.rstrip(), file=sys.stderr)
        if result.returncode:
            raise RuntimeError(f"Flatpak unused cleanup failed ({result.returncode})")
        after_runtimes = runtime_refs(scope)
        removed = before_runtimes - after_runtimes
        if (inventory(scope) != before_apps or not after_runtimes <= before_runtimes
                or not removed <= targets):
            raise RuntimeError("Unexpected Flatpak inventory change during cleanup")
        if "Nothing unused to uninstall" in result.stdout.splitlines() or not removed:
            raise RuntimeError("Cannot verify Flatpak unused runtime removal; stopped")
        # Strict progress bounds the loop. Each new batch needs fresh consent.
        before_runtimes = after_runtimes
