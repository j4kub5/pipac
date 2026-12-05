import os
import re
import sys
from typing import List, Set, Tuple
from config import get_config_dir

def parse_package_lists(filenames: List[str]) -> Tuple[Set[str], Set[str]]:
    """Parse package lists and return sets of regular and optional packages."""
    regular_packages = set()
    optional_packages = set()

    for filename in filenames:
        try:
            with open(filename, "r") as f:
                for line in f:
                    # Remove comments and strip whitespace
                    line = re.split(r"[#*;]", line)[0].strip()
                    if not line:
                        continue

                    # Split line into packages
                    packages = line.split()
                    for pkg in packages:
                        if pkg.startswith("&"):
                            optional_packages.add(pkg[1:])  # Remove & prefix
                        else:
                            regular_packages.add(pkg)

        except FileNotFoundError:
            print(
                f"Error: Package list '{filename}' \
            not found",
                file=sys.stderr,
            )
            sys.exit(1)

    return regular_packages, optional_packages


def initialize_package_list(packages: Set[str]) -> None:
    """Offer to create the default list, never replacing an existing file."""
    path = os.path.join(get_config_dir(), "packages.txt")
    print(f"No package lists found. Create {path}? (y/N)", file=sys.stderr)
    if input().strip().lower() not in ("y", "yes"):
        print("Operation cancelled.", file=sys.stderr)
        sys.exit(1)

    try:
        os.makedirs(get_config_dir(), exist_ok=True)
        with open(path, "x", encoding="utf-8") as f:
            f.writelines(f"{package}\n" for package in sorted(packages))
    except OSError as e:
        print(f"Error creating package list: {e}", file=sys.stderr)
        sys.exit(1)

    print(f"Created {path} with currently installed packages.", file=sys.stderr)


