import subprocess
import shutil
import sys
import configparser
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
            if shutil.which(pm):
                return "sudo pacman" if pm == "pacman" else pm
            print(
                f"Warning: Configured package manager '{pm}' not found, falling back to auto-detection",
                file=sys.stderr,
            )

    # Auto-detection
    for pm in ["yay", "paru", "pacman"]:
        if shutil.which(pm):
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


def install_packages(pm: str, packages: set[str], as_deps: bool = False) -> None:
    """Install packages using the specified package manager."""
    if not packages:
        return

    cmd = pm.split()
    cmd.extend(["-S", "--needed", "--sysupgrade", "--refresh"])

    if as_deps:
        cmd.extend(["--asdeps"])

    cmd.extend(sorted(packages))

    subprocess.run(cmd, check=True)


def confirm_operation(cmd: list[str]) -> None:
    """Ask for operation confirmation."""
    print(f"About to execute: {' '.join(cmd)}")
    if input("Proceed? (y/N): ").strip().lower() not in ("y", "yes"):
        raise RuntimeError("Operation cancelled.")


def remove_orphans(pm: str, protected: set[str]) -> bool:
    """Remove only undeclared native orphans, one consented batch at a time."""
    state = get_installed_packages(pm)
    while True:
        orphans = orphan_names()
        explicit, deps = state
        if not orphans <= deps:
            raise RuntimeError("Inconsistent Arch orphan inventory; stopped")
        targets = orphans - protected
        if not targets:
            return True

        print(f"Found {len(targets)} undeclared orphaned packages: {', '.join(sorted(targets))}")
        if input("Remove? (y/N): ").strip().lower() not in ("y", "yes"):
            return False
        if get_installed_packages(pm) != state or orphan_names() != orphans:
            raise RuntimeError("Arch orphan targets changed; stopped")

        subprocess.run(["sudo", "pacman", "-R", "--noconfirm", *sorted(targets)], check=True)
        expected = explicit, deps - targets
        state = get_installed_packages(pm)
        if state != expected:
            raise RuntimeError("Could not verify exact Arch orphan removal; stopped")
        print(f"Verified removal of {len(targets)} orphaned packages.")


def mark_install_reason(pm: str, packages: set[str], *, explicit: bool,
                        expected_state: tuple[set[str], set[str]]) -> None:
    """Change the install reason of Arch packages after confirmation."""
    if not packages:
        return

    flag = "--asexplicit" if explicit else "--asdeps"
    cmd = pm.split() + ["-D", flag, *sorted(packages)]
    confirm_operation(cmd)
    if get_installed_packages(pm) != expected_state:
        raise RuntimeError("Arch install reasons changed during confirmation; stopped")
    subprocess.run(cmd, check=True)
    label = "explicit" if explicit else "dependencies"
    print(f"Packages successfully marked as {label}.")
