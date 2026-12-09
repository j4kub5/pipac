#!/usr/bin/env python3
"""pipac - Prune and Install PACkages

Maintain Arch linux system packages based on package lists
(declarative package management).

This program is free software: you can redistribute it and/or modify
it under the terms of the GNU General Public License as published by
the Free Software Foundation, either version 3 of the License, or (at
your option) any later version.

This program is distributed in the hope that it will be useful, but
WITHOUT ANY WARRANTY; without even the implied warranty of
MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU
General Public License for more details.

You should have received a copy of the GNU General Public License
along with this program. If not, see <https://www.gnu.org/licenses/>.
"""

import argparse
import configparser
import shutil
import os
import sys
import subprocess
from config import get_config_dir, load_config, get_lists, flatpak_settings
from lists import BACKENDS, parse_package_lists, initialize_package_list, format_entries
from backends.pac import (get_package_manager, get_installed_packages, install_packages,
                          mark_install_reason, remove_orphans, orphan_names)
from backends import fp, uv

__version__ = "0.3.0"

def create_parser() -> argparse.ArgumentParser:
    """Create and return the argument parser with documentation.

    This function sets up the command-line interface for managing
    package lists. The parser includes options to install packages
    that are not currently installed or prune packages that are not in
    the list, and specify one or more package list files as arguments.
    """

    parser = argparse.ArgumentParser(
        description="Maintain system with package lists.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="More usage info: https://github.com/j4kub5/pipac",
    )

    parser.add_argument("--version", action="version", version=f"pipac {__version__}")

    parser.add_argument(
        "-p",
        "--prune",
        action="store_true",
        help="prune Arch install reasons; report undeclared Flatpak apps and UV tools (-po removes them)",
    )

    parser.add_argument("-o", "--orphans", action="store_true", help="remove undeclared Arch orphans (protect declared dependencies) and unused Flatpak runtimes when declared; no UV cleanup")

    parser.add_argument(
        "-i",
        "--install",
        action="store_true",
        help="install packages from lists that are not currently installed",
    )

    parser.add_argument(
        "-n",
        "--new",
        action="store_true",
        help="print undeclared explicit Arch packages, Flatpak apps and UV tools",
    )

    parser.add_argument("--backend", metavar="pac,fp,uv",
                        help="select one or more comma-separated backends")
    parser.add_argument(
        "package_lists",
        nargs="*",
        metavar="package_list",
        help="one or more package list files",
    )

    return parser


def parse_selection(selection: str | None) -> set[str]:
    selected = set(BACKENDS) if selection is None else set(selection.split(","))
    if not selected <= set(BACKENDS):
        raise ValueError("Invalid backend selection; choose pac,fp,uv")
    return selected


def select_backends(selection: str | None, available: set[str],
                    declared: dict[str, set[str]], pac_deps: set[str], *,
                    prune: bool, install: bool, orphans: bool, new: bool) -> set[str]:
    selected = parse_selection(selection)
    regular = {b for b in selected if declared[b]}
    managed = regular | ({"pac"} if pac_deps and "pac" in selected else set())
    if prune:
        if not regular or (selection is not None and regular != selected):
            raise ValueError("No regular packages declared for a selected pruning backend")
        if "pac" in managed and "pac" not in regular:
            raise ValueError("Arch pruning requires regular packages, not only dependencies")
    required = managed if (prune or install or new) else regular & {"fp"}
    if orphans and selection is not None and "pac" in selected:
        required.add("pac")
    if new and selection is not None:
        required |= selected
    if required - available:
        raise ValueError("Unavailable required backend(s): " + ", ".join(sorted(required - available)))
    if not available & selected:
        raise ValueError("No selected package manager available")
    if new:
        return selected & available
    result = regular if prune else managed if install else set()
    if orphans and not prune:
        result |= (selected & available & {"pac"}) | (regular & {"fp"})
    return result


def _confirm(message: str) -> bool:
    print(message + "? (y/N)", file=sys.stderr)
    return input().strip().lower() in ("y", "yes")


def _flatpak_targets(apps: dict[str, set[str]], desired: set[str]) -> set[str]:
    targets = set()
    for name in sorted(apps.keys() - desired):
        if len(apps[name]) != 1:
            raise RuntimeError(f"Ambiguous undeclared Flatpak app: {name}")
        targets.update(apps[name])
    return targets


def _mark(pm: str, state: tuple[set[str], set[str]], names: set[str],
          *, explicit: bool) -> tuple[set[str], set[str]]:
    if not names:
        return state
    if get_installed_packages(pm) != state:
        raise RuntimeError("Arch install reasons changed; stopped")
    regular, deps = state
    if explicit:
        mark_install_reason(pm, names, explicit=True, expected_state=state)
        expected = regular | names, deps - names
    else:
        mark_install_reason(pm, names, explicit=False, expected_state=state)
        expected = regular - names, deps | names
    actual = get_installed_packages(pm)
    if actual != expected:
        raise RuntimeError("Could not verify Arch install reason change; stopped")
    print("Verified Arch install reasons.", file=sys.stderr)
    return actual


def _install_arch(pm: str, regular: set[str], deps: set[str]) -> None:
    state = get_installed_packages(pm)
    state = _mark(pm, state, regular & state[1], explicit=True)
    missing = regular - state[0]
    if missing:
        install_packages(pm, missing)
        state = get_installed_packages(pm)
        if not regular <= state[0]:
            raise RuntimeError("Could not verify Arch regular package installation")
        print("Verified Arch regular package installation.", file=sys.stderr)
    # Re-read after the Arch transaction: it may have installed dependencies.
    missing_deps = deps - (state[0] | state[1])
    if missing_deps:
        install_packages(pm, missing_deps, as_deps=True)
        state = get_installed_packages(pm)
        if not missing_deps <= state[1] or not regular <= state[0]:
            raise RuntimeError("Could not verify Arch dependency installation")
        print("Verified Arch dependency installation.", file=sys.stderr)
    if not regular <= state[0] or not deps <= (state[0] | state[1]):
        raise RuntimeError("Could not verify all declared Arch packages")


def _execute(args: argparse.Namespace) -> int:
    selected = parse_selection(args.backend)
    config = load_config()
    paths = args.package_lists or get_lists(config)
    desired, desired_deps = parse_package_lists(paths)
    if args.prune:
        # Validate declaration guards before even looking for managers.
        select_backends(args.backend, selected, desired, desired_deps,
                        prune=True, install=args.install, orphans=args.orphans, new=args.new)

    available = set()
    pm = None
    if "pac" in selected:
        try:
            pm = get_package_manager(config)
            available.add("pac")
        except SystemError:
            pass
    for backend, executable in (("fp", "flatpak"), ("uv", "uv")):
        if backend in selected and shutil.which(executable):
            available.add(backend)
    active = select_backends(args.backend, available, desired, desired_deps,
                             prune=args.prune, install=args.install,
                             orphans=args.orphans, new=args.new)
    if not active:
        print("No selected backend requires action.", file=sys.stderr)
        return 0

    # Complete all relevant read-only queries before the first mutation.
    scope, remote = flatpak_settings(config) if "fp" in active else ("system", "flathub")
    pac_state = get_installed_packages(pm) if "pac" in active else (set(), set())
    apps = fp.inventory(scope) if "fp" in active else {}
    tools = uv.inventory() if "uv" in active else set()

    if args.new:
        installed = {"pac": pac_state[0], "fp": set(apps), "uv": tools}
        if not paths and sys.stdin.isatty() and sys.stdout.isatty():
            print("Selected backends: " + ", ".join(b for b in BACKENDS if b in active),
                  file=sys.stderr)
            if "fp" in active:
                print(f"Flatpak scope: {scope}", file=sys.stderr)
            path = os.path.join(get_config_dir(), "packages.txt")
            if not initialize_package_list(path, format_entries(installed)):
                print("Operation cancelled.", file=sys.stderr)
                return 1
            if not config.getboolean("default", "use_default_lists", fallback=True):
                print("Default lists are disabled; supply packages.txt explicitly or enable them.",
                      file=sys.stderr)
            return 0
        extras = {b: installed[b] - desired[b] for b in BACKENDS}
        extras["pac"] -= desired_deps
        sys.stdout.writelines(entry + "\n" for entry in format_entries(extras))
        return 1

    fp_targets = set()
    uv_targets = set()
    resolved = {}
    if args.prune and args.orphans:
        if "fp" in active:
            fp_targets = _flatpak_targets(apps, desired["fp"])
        if "uv" in active:
            uv_targets = tools - desired["uv"]
    if args.orphans and "pac" in active:
        orphan_names()  # Validate access to the native orphan inventory.
    if args.orphans and "fp" in active:
        runtimes = fp.runtime_refs(scope)  # Validate runtime inventory before any mutation.
        if not fp.unused_refs(scope) <= runtimes:
            raise RuntimeError("Unused Flatpak refs do not match runtime inventory; stopped")
    if args.install and "fp" in active:
        missing = desired["fp"] - apps.keys()
        if missing:
            resolved = fp.resolve_missing(scope, remote, missing)

    if args.prune:
        if "pac" in active:
            pac_state = _mark(pm, pac_state, desired["pac"] & pac_state[1], explicit=True)
            pac_state = _mark(pm, pac_state, pac_state[0] - desired["pac"], explicit=False)
        for backend, installed in (("fp", set(apps)), ("uv", tools)):
            if backend in active:
                extras = installed - desired[backend]
                if extras:
                    print(f"Undeclared {backend} packages: " + ", ".join(sorted(extras)),
                          file=sys.stderr)

    if args.orphans:
        if "pac" in active:
            if get_installed_packages(pm) != pac_state:
                raise RuntimeError("Arch inventory changed before orphan cleanup; stopped")
            protected = desired["pac"] | desired_deps
            completed = remove_orphans(pm, protected)
            after = get_installed_packages(pm)
            if any((before & protected) != (current & protected)
                   for before, current in zip(pac_state, after)):
                raise RuntimeError("Declared Arch packages changed during orphan cleanup")
            print("Verified Arch orphan cleanup." if completed else
                  "Arch orphan cleanup skipped by user.", file=sys.stderr)
        if "fp" in active:
            if fp.inventory(scope) != apps:
                raise RuntimeError("Flatpak inventory changed; stopped before removal")
            if fp_targets:
                if _confirm(f"Remove Flatpak apps in {scope}: " + ", ".join(sorted(fp_targets))):
                    if fp.inventory(scope) != apps:
                        raise RuntimeError("Flatpak removal targets changed after confirmation")
                    expected = {name: refs for name, refs in apps.items() if not refs & fp_targets}
                    if fp.uninstall(scope, fp_targets) != expected:
                        raise RuntimeError("Could not verify exact Flatpak removal")
                    print("Verified Flatpak app removal.", file=sys.stderr)
                else:
                    print("Flatpak app removal skipped by user.", file=sys.stderr)
            completed = fp.remove_unused(scope)
            print("Verified Flatpak unused cleanup." if completed else
                  "Flatpak unused cleanup skipped by user.", file=sys.stderr)
        if "uv" in active and uv_targets:
            if uv.inventory() != tools:
                raise RuntimeError("UV inventory changed; stopped before removal")
            if _confirm("Remove UV tools: " + ", ".join(sorted(uv_targets))):
                expected = tools.copy()
                for name in sorted(uv_targets):
                    if uv.inventory() != expected:
                        raise RuntimeError("UV removal targets changed after confirmation")
                    expected.remove(name)
                    if uv.uninstall(name) != expected:
                        raise RuntimeError("Could not verify exact UV tool removal")
                    print(f"Verified UV removal of {name}.", file=sys.stderr)
            else:
                print("UV tool removal skipped by user.", file=sys.stderr)

    if args.install:
        if "pac" in active:
            _install_arch(pm, desired["pac"], desired_deps)
        if "fp" in active:
            current = fp.inventory(scope)
            missing = desired["fp"] - current.keys()
            if missing - resolved.keys():
                raise RuntimeError("New missing Flatpak app after preflight; rerun PiPac")
            if missing:
                verified = fp.install(scope, remote, {resolved[name] for name in missing})
                if verified is None or not desired["fp"] <= verified.keys():
                    raise RuntimeError("Could not verify declared Flatpak apps")
                print("Verified Flatpak app installation.", file=sys.stderr)
        if "uv" in active:
            current = uv.inventory()
            for name in sorted(desired["uv"] - current):
                current = uv.inventory()
                if name not in current:
                    current = uv.install(name)
                    if name not in current:
                        raise RuntimeError(f"Could not verify UV installation of {name}")
                    print(f"Verified UV installation of {name}.", file=sys.stderr)
            if not desired["uv"] <= current:
                raise RuntimeError("Could not verify all declared UV tools")

    return 0


def main(argv: list[str] | None = None) -> int:
    parser = create_parser()
    args = parser.parse_args(argv)
    if not (args.install or args.prune or args.new or args.orphans):
        parser.print_help()
        return 0
    try:
        return _execute(args)
    except KeyboardInterrupt:
        print("\nInterrupted; completed changes are not rolled back.", file=sys.stderr)
        return 130
    except SystemExit as exc:
        print("Stopped; completed changes are not rolled back.", file=sys.stderr)
        return exc.code if isinstance(exc.code, int) else 1
    except (ValueError, RuntimeError, OSError, EOFError, configparser.Error,
            subprocess.CalledProcessError) as exc:
        print(f"Error: {exc}. Stopped; completed changes are not rolled back.", file=sys.stderr)
        return 1
