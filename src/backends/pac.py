import subprocess
import sys
import configparser
from typing import Set, Tuple

def get_package_manager(config: configparser.ConfigParser = None) -> str:
    """Return the preferred package manager if available,
    otherwise, the order of preference is: yay > paru > pacman.
    If no supported package manager is found, raise a SystemError."""

    # Check config first
    if config and config.has_option("default", "package_manager"):
        pm = config.get("default", "package_manager").strip()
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


def get_installed_packages(pm: str) -> Tuple[Set[str], Set[str]]:
    """Return sets of explicitly installed packages and optional dependencies."""
    # Get explicitly installed packages
    cmd = f"{pm} -Qe"
    result = subprocess.run(cmd.split(), capture_output=True, text=True)

    if result.returncode != 0:
        raise RuntimeError(
            f"Failed to get explicitly installed \
        packages: {result.stderr}"
        )

    explicit = {line.split()[0] for line in result.stdout.splitlines()}

    # Get packages installed as dependencies
    cmd = f"{pm} -Qd"
    result = subprocess.run(cmd.split(), capture_output=True, text=True)

    if result.returncode != 0:
        raise RuntimeError(f"Failed to get optional packages: {result.stderr}")

    optional = {line.split()[0] for line in result.stdout.splitlines()}

    return explicit, optional


def install_packages(pm: str, packages: Set[str], as_deps: bool = False) -> None:
    """Install packages using the specified package manager."""
    if not packages:
        return

    cmd = pm.split()
    cmd.extend(["-S", "--needed", "--sysupgrade", "--refresh"])

    if as_deps:
        cmd.extend(["--asdeps"])

    cmd.extend(packages)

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
    """Remove orphaned packages."""

    if "yay" in pm or "paru" in pm:
        cmd = ["yay", "-Yc"] if "yay" in pm else ["paru", "-c"]
        try:
            subprocess.run(cmd, check=True)
        except subprocess.CalledProcessError as e:
            print(f"Error removing orphaned packages: {e}", file=sys.stderr)
            sys.exit(1)
    else:
        while True:
            orphans_result = subprocess.run(
                ["pacman", "-Qdtq"], capture_output=True, text=True
            )
            # pacman -Qdtq returns 1 for an empty result; other errors are fatal.
            if orphans_result.returncode != 0 and not (
                orphans_result.returncode == 1
                and not orphans_result.stdout.strip()
                and not orphans_result.stderr.strip()
            ):
                print(f"Error querying orphaned packages: {orphans_result.stderr}", file=sys.stderr)
                sys.exit(1)
            if not orphans_result.stdout.strip():
                print("No orphans found.")
                break

            orphans = orphans_result.stdout.strip().split("\n")
            print(f"Found {len(orphans)} orphaned packages: {', '.join(orphans)}")

            if input("Remove? (y/N): ").strip().lower() not in ("y", "yes"):
                print("Operation cancelled.")
                sys.exit(1)

            try:
                cmd = pm.split() + ["-Rns"] + orphans
                subprocess.run(cmd, check=True)
                print(f"Removed {len(orphans)} packages.")
            except subprocess.CalledProcessError as e:
                print(f"Error removing packages: {e}", file=sys.stderr)
                sys.exit(1)


def mark_as_deps(pm: str, packages: Set[str]) -> None:
    """Mark packages as dependencies."""
    if not packages:
        return

    cmd = pm.split()
    cmd.extend(["-D", "--asdeps"])
    cmd.extend(packages)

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
    cmd.extend(packages)

    if not confirm_operation(cmd, packages, "explicit"):
        print("Operation cancelled.")
        sys.exit(1)

    try:
        subprocess.run(cmd, check=True)
        print("Packages successfully marked as explicit.")
    except subprocess.CalledProcessError as e:
        print(f"Error marking packages as explicit: {e}", file=sys.stderr)
        sys.exit(1)


