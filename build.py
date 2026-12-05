"""Build the single-file PiPac executable, without development artifacts."""
import sys
import zipapp
from pathlib import Path


if __name__ == "__main__":
    source = Path(__file__).resolve().parent / "src"
    target = Path(sys.argv[1] if len(sys.argv) > 1 else "pipac").resolve()
    if target.is_relative_to(source):
        raise SystemExit("Build target must be outside src/")
    zipapp.create_archive(
        source, target, interpreter="/usr/bin/env python3",
        filter=lambda p: not any(part.startswith(".") or part == "__pycache__" for part in p.parts)
        and (p.suffix == ".py" or (source / p).is_dir()),
    )
