#!/usr/bin/env python3
"""Cross-platform installer for media-audio-cover-qa (Python 3.8+ stdlib only)."""

import fnmatch
import os
from pathlib import Path
import shutil
import subprocess
import sys

SKILL_NAME = "media-audio-cover-qa"
EXCLUDE_NAMES = {"__pycache__", ".DS_Store", ".git", ".pytest_cache"}
EXCLUDE_GLOBS = ("*.pyc", "*.pyo")


def _configure_stdio():
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8")
            except Exception:
                pass


def _ignore_filter(_src, names):
    ignored = set()
    for name in names:
        if name in EXCLUDE_NAMES or any(fnmatch.fnmatch(name, pat) for pat in EXCLUDE_GLOBS):
            ignored.add(name)
    return ignored


def _find_python310():
    candidates = []
    if sys.executable:
        candidates.append([sys.executable])
    if sys.platform == "darwin":
        candidates.extend([["/opt/homebrew/bin/python3"], ["/usr/local/bin/python3"]])
    if sys.platform == "win32":
        candidates.extend([["py", "-3"], ["python"], ["python3"]])
    else:
        candidates.extend([["python3"], ["python"]])

    seen = set()
    for cmd in candidates:
        key = tuple(cmd)
        if key in seen:
            continue
        seen.add(key)
        exe = cmd[0]
        if os.path.sep not in exe and shutil.which(exe) is None:
            continue
        if os.path.sep in exe and not os.path.isfile(exe):
            continue
        try:
            proc = subprocess.run(
                cmd + ["-c", "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
            )
            if proc.returncode == 0:
                return cmd
        except Exception:
            continue
    return None


def main():
    _configure_stdio()
    script_dir = Path(__file__).resolve().parent
    skill_dir = script_dir.parent

    if not (skill_dir / "SKILL.md").is_file():
        print("[ERROR] SKILL.md not found in %s" % skill_dir)
        return 2

    home = Path.home()
    targets = [
        home / ".codex" / "skills" / SKILL_NAME,
        home / ".agents" / "skills" / SKILL_NAME,
    ]

    print("Installing %s..." % SKILL_NAME)
    for dest in targets:
        if dest.exists() or dest.is_symlink():
            shutil.rmtree(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(skill_dir, dest, ignore=_ignore_filter, symlinks=False)
        print("[OK] Installed to %s" % dest)

    py310 = _find_python310()
    print("")
    if py310 is None:
        print("[WARN] Skill copied, but Python 3.10+ was not found.")
        if sys.platform == "darwin":
            print("       Install on macOS via: brew install python ffmpeg")
        elif sys.platform == "win32":
            print("       Install on Windows via: winget install Python.Python.3.12 Gyan.FFmpeg")
        else:
            print("       Install Python 3.10+ and FFmpeg via your system package manager.")
        return 2

    preflight = targets[0] / "scripts" / "preflight.py"
    print("Running preflight check with %s..." % " ".join(py310))
    proc = subprocess.run(py310 + ["-B", str(preflight), "--format", "text"])
    if proc.returncode == 0:
        print("[READY] %s is installed and ready." % SKILL_NAME)
        return 0

    print("[WARN] Skill copied, but FFmpeg/ffprobe preflight reported missing dependencies.")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
