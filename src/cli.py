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
import os
import sys
import subprocess
from config import get_config_dir, load_config, get_lists
from lists import BACKENDS, parse_package_lists, initialize_package_list
from backends.pac import (get_package_manager, get_installed_packages, install_packages,
                          mark_as_deps, mark_as_explicit, remove_orphans)

__version__ = "0.2.5"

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
        help="prune packages not in lists (mark them as dependencies)",
    )

    parser.add_argument("-o", "--orphans", action="store_true", help="remove orphans")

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
        help="print installed explicit packages missing from the lists",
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


def main(argv=None):
    # Parse options before loading config, so --version and --help have no side effects.
    parser = create_parser()
    args = parser.parse_args(argv)

    # If no action specified, show help and exit
    if not (args.install or args.prune or args.new or args.orphans):
        parser.print_help()
        sys.exit(0)

    config = load_config()
    package_lists = args.package_lists or get_lists(config)
    try:
        declarations, desired_optional = parse_package_lists(package_lists)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)
    desired_packages = declarations["pac"]
    if declarations["fp"] or declarations["uv"]:
        print("Error: non-Arch backends not yet wired", file=sys.stderr)
        sys.exit(1)

    if args.prune and not desired_packages:
        print("Error: No regular packages declared. Operation aborted for safety.", file=sys.stderr)
        sys.exit(1)

    # Get package manager
    try:
        pm = get_package_manager(config)
    except SystemError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

    # Get currently installed packages
    installed_explicit, installed_optional = get_installed_packages(pm)

    if args.new and not package_lists and sys.stdin.isatty() and sys.stdout.isatty():
        initialize_package_list(installed_explicit)
        sys.exit(0)

    bad_install_reason = desired_packages.intersection(installed_optional)

    if args.new:
        new_packages = installed_explicit - desired_packages
        print(*new_packages, sep="\n")
        sys.exit(1)

    # Prune packages not in lists
    if args.prune:
        if bad_install_reason:
            print(
                f"Fixing install reason to explicit: \
            {', '.join(sorted(bad_install_reason))}"
            )
            mark_as_explicit(pm, bad_install_reason)

        to_prune = installed_explicit - desired_packages
        if to_prune:
            print(f"Marking as dependencies: {', '.join(sorted(to_prune))}")
            mark_as_deps(pm, to_prune)

    if args.orphans:
        remove_orphans(pm)

    # Install missing packages
    if args.install:
        missing_regular = desired_packages - installed_explicit
        missing_optional = desired_optional - installed_optional

        if bad_install_reason:
            print(
                f"Fixing install reason to explicit: \
            {', '.join(sorted(bad_install_reason))}"
            )
            mark_as_explicit(pm, bad_install_reason)
            missing_regular = missing_regular - bad_install_reason

        if missing_regular:
            print(f"Installing packages: {', '.join(sorted(missing_regular))}")
            install_packages(pm, missing_regular)

        if missing_optional:
            print(
                f"Installing optional dependencies: \
            {', '.join(sorted(missing_optional))}"
            )
            install_packages(pm, missing_optional, as_deps=True)


