#!/usr/bin/env python3
"""Install a local copy in the Codex and shared agent skill directories."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile

NAME = "subtitle-sync-wrap-qa"
IGNORE = shutil.ignore_patterns("__pycache__", ".DS_Store", ".git", ".pytest_cache", "*.pyc", "*.pyo")


def install(source, target):
    if target.is_symlink():
        raise ValueError(f"Installation target is a symbolic link: {target}")
    if source == target.resolve():
        return
    if target.resolve() in source.parents or source in target.resolve().parents:
        raise ValueError("Extract the skill outside the target directory before installing")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as staging:
        new = Path(staging) / "new"
        previous = Path(staging) / "previous"
        shutil.copytree(source, new, ignore=IGNORE)
        if target.exists():
            if not (target / "SKILL.md").is_file():
                raise ValueError(f"Existing target is not an installed skill: {target}")
            os.replace(target, previous)
        try:
            os.replace(new, target)
        except OSError:
            if previous.exists():
                os.replace(previous, target)
            raise


def main():
    source = Path(__file__).resolve().parent.parent
    if not (source / "SKILL.md").is_file():
        print("Extract the entire skill folder before running this installer.", file=sys.stderr)
        return 2
    check = ["-B", str(source / "scripts" / "preflight.py")]
    if subprocess.run([sys.executable, *check]).returncode:
        return 2
    try:
        for folder in (".codex", ".agents"):
            install(source, Path.home() / folder / "skills" / NAME)
            print(f"Installed in ~/{folder}/skills/{NAME}")
    except (OSError, ValueError) as exc:
        print(f"Install error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
