import subprocess
import sys
import configparser
from typing import Set, Tuple
from lists import PAC_NAME

def get_package_manager(config: configparser.ConfigParser = None) -> str:
    """Return the preferred package manager if available,
    otherwise, the order of preference is: yay > paru > pacman.
    If no supported package manager is found, raise a SystemError."""

    # Check config first
    if config and config.has_option("default", "package_manager"):
        pm = config.get("default", "package_manager").strip()
        if pm and pm not in ("yay", "paru", "pacman"):
            raise ValueError(f"Unsupported Arch package manager: {pm}")
        if pm:
            result = subprocess.run(["which", pm], capture_output=True)
            if result.returncode == 0:
                return "sudo pacman" if pm == "pacman" else pm
            print(
                f"Warning: Configured package manager '{pm}' not found, falling back to auto-detection",
                file=sys.stderr,
            )

    # Auto-detection
    for pm in ["yay", "paru", "pacman"]:
        result = subprocess.run(["which", pm], capture_output=True)
        if result.returncode == 0:
            return "sudo pacman" if pm == "pacman" else pm

    raise SystemError("No supported package manager found.")


def _query_names(cmd: list[str], *, versions: bool) -> set[str]:
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode == 1 and not result.stdout.strip() and not result.stderr.strip():
        return set()
    if result.returncode or result.stderr.strip():
        raise RuntimeError(f"Arch inventory query failed: {result.stderr.strip() or result.returncode}")
    names = set()
    for line in result.stdout.splitlines():
        parts = line.split()
        if not parts:
            continue
        if len(parts) != (2 if versions else 1) or not PAC_NAME.fullmatch(parts[0]):
            raise RuntimeError(f"Unrecognized Arch inventory line: {line!r}")
        names.add(parts[0])
    return names


def get_installed_packages(pm: str) -> tuple[set[str], set[str]]:
    # Read-only pacman queries do not require sudo.
    executable = pm.split()[-1]
    explicit = _query_names([executable, "-Qe"], versions=True)
    dependencies = _query_names([executable, "-Qd"], versions=True)
    if explicit & dependencies:
        raise RuntimeError("Arch package install reasons changed during inventory")
    return explicit, dependencies


def orphan_names() -> set[str]:
    return _query_names(["pacman", "-Qdtq"], versions=False)


def install_packages(pm: str, packages: Set[str], as_deps: bool = False) -> None:
    """Install packages using the specified package manager."""
    if not packages:
        return

    cmd = pm.split()
    cmd.extend(["-S", "--needed", "--sysupgrade", "--refresh"])

    if as_deps:
        cmd.extend(["--asdeps"])

    cmd.extend(sorted(packages))

    try:
        subprocess.run(cmd, check=True)
    except subprocess.CalledProcessError as e:
        print(f"Error installing packages: {e}", file=sys.stderr)
        sys.exit(1)


def confirm_operation(cmd: list, packages: Set[str], operation: str) -> bool:
    """Ask for operation confirmation."""
    print(f"About to execute: {' '.join(cmd)}")
    confirm = input("Proceed? (y/N): ").strip().lower()
    return confirm in ["y", "yes"]


def remove_orphans(pm: str) -> None:
    orphans = orphan_names()
    if not orphans:
        print("No orphans found.")
        return
    if pm in ("yay", "paru"):
        subprocess.run(["yay", "-Yc"] if pm == "yay" else ["paru", "-c"], check=True)
        explicit, deps = get_installed_packages(pm)
        if orphans & (explicit | deps) or orphan_names():
            raise RuntimeError("Could not verify Arch orphan cleanup; stopped")
        return

    while orphans:
        print(f"Found {len(orphans)} orphaned packages: {', '.join(sorted(orphans))}")
        if input("Remove? (y/N): ").strip().lower() not in ("y", "yes"):
            raise SystemExit(1)
        if orphan_names() != orphans:
            raise RuntimeError("Arch orphan targets changed; stopped")
        subprocess.run(pm.split() + ["-Rns", *sorted(orphans)], check=True)
        explicit, deps = get_installed_packages(pm)
        if orphans & (explicit | deps):
            raise RuntimeError("Could not verify Arch orphan removal; stopped")
        print(f"Verified removal of {len(orphans)} orphaned packages.")
        orphans = orphan_names()


def mark_as_deps(pm: str, packages: Set[str]) -> None:
    """Mark packages as dependencies."""
    if not packages:
        return

    cmd = pm.split()
    cmd.extend(["-D", "--asdeps"])
    cmd.extend(sorted(packages))

    if not confirm_operation(cmd, packages, "dependencies"):
        print("Operation cancelled.")
        sys.exit(1)

    try:
        subprocess.run(cmd, check=True)
        print("Packages successfully marked as dependencies.")
    except subprocess.CalledProcessError as e:
        print(f"Error marking packages as dependencies: {e}", file=sys.stderr)
        sys.exit(1)


def mark_as_explicit(pm: str, packages: Set[str]) -> None:
    """Mark packages as explicit."""
    if not packages:
        return

    cmd = pm.split()
    cmd.extend(["-D", "--asexplicit"])
    cmd.extend(sorted(packages))

    if not confirm_operation(cmd, packages, "explicit"):
        print("Operation cancelled.")
        sys.exit(1)

    try:
        subprocess.run(cmd, check=True)
        print("Packages successfully marked as explicit.")
    except subprocess.CalledProcessError as e:
        print(f"Error marking packages as explicit: {e}", file=sys.stderr)
        sys.exit(1)


