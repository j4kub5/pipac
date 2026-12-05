import os
import re
import sys
from config import get_config_dir

BACKENDS = ("pac", "fp", "uv")
PAC_NAME = re.compile(r"[A-Za-z0-9_@+][A-Za-z0-9@._+-]*")
FP_NAME = re.compile(r"(?:[A-Za-z_][A-Za-z0-9_]*\.){2,}[A-Za-z_][A-Za-z0-9_-]*")
UV_NAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?")


def normalize_uv(name: str) -> str:
    if not UV_NAME.fullmatch(name):
        raise ValueError(f"Invalid UV tool name: {name!r}")
    return re.sub(r"[-_.]+", "-", name).lower()


def parse_package_lists(paths: list[str]) -> tuple[dict[str, set[str]], set[str]]:
    regular = {backend: set() for backend in BACKENDS}
    dependencies = set()
    for path in paths:
        try:
            with open(path, encoding="utf-8") as file:
                for lineno, line in enumerate(file, 1):
                    for token in re.split(r"[#*;]", line, maxsplit=1)[0].split():
                        optional = token.startswith("&")
                        name = token[1:] if optional else token
                        backend, sep, suffix = name.partition(":")
                        backend, name = (backend, suffix) if sep else ("pac", name)
                        try:
                            if optional and backend != "pac":
                                raise ValueError("Only Arch supports &")
                            if backend == "pac":
                                if not PAC_NAME.fullmatch(name):
                                    raise ValueError("Invalid Arch package name; use an unqualified identifier")
                                if name in (regular["pac"] if optional else dependencies):
                                    raise ValueError("Conflicting Arch install reasons")
                            elif backend == "fp":
                                if not FP_NAME.fullmatch(name):
                                    raise ValueError("Invalid Flatpak application ID")
                            elif backend == "uv":
                                name = normalize_uv(name)
                            else:
                                raise ValueError(f"Unknown backend {backend!r}")
                        except ValueError as exc:
                            raise ValueError(f"{path}:{lineno}: {token!r}: {exc}") from exc
                        (dependencies if optional else regular[backend]).add(name)
        except OSError as exc:
            print(f"Error reading package list {path!r}: {exc}", file=sys.stderr)
            raise SystemExit(1) from exc
    return regular, dependencies


def format_entries(packages: dict[str, set[str]]) -> list[str]:
    return [name if backend == "pac" else f"{backend}:{name}"
            for backend in BACKENDS for name in sorted(packages.get(backend, set()))]


def initialize_package_list(packages: set[str]) -> None:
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


