#!/usr/bin/env python3
"""Verify Python 3.10+, ffmpeg, and ffprobe availability for media QA."""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys

MIN_PYTHON = (3, 10)

INSTALL_COMMANDS = {
    "macos": "brew install ffmpeg",
    "windows": "winget install Gyan.FFmpeg",
    "linux": "sudo apt install ffmpeg",
}


def _configure_utf8_streams() -> None:
    """Reconfigure standard output streams to UTF-8 when supported."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _standard_search_paths() -> list[str]:
    """Return standard OS-level binary directories without user-specific paths."""
    if os.name == "nt":
        candidates: list[str] = []
        for env_key, rel_path in (
            ("ProgramFiles", "ffmpeg\\bin"),
            ("ProgramFiles", "Gyan\\FFmpeg\\bin"),
            ("ProgramFiles(x86)", "ffmpeg\\bin"),
            ("LOCALAPPDATA", "Microsoft\\WinGet\\Links"),
            ("ProgramData", "chocolatey\\bin"),
        ):
            base = os.environ.get(env_key)
            if base:
                candidates.append(os.path.join(base, rel_path))
        candidates.append("C:\\ffmpeg\\bin")
        return candidates
    return ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"]


def find_binary(name: str) -> str | None:
    """Locate an executable via PATH first, then standard OS directories."""
    found = shutil.which(name)
    if found:
        return found
    fallback_dirs = [d for d in _standard_search_paths() if os.path.isdir(d)]
    if not fallback_dirs:
        return None
    return shutil.which(name, path=os.pathsep.join(fallback_dirs))


def probe_tool(name: str) -> dict[str, object]:
    """Locate a CLI media tool and verify its -version output."""
    path = find_binary(name)
    if not path:
        return {
            "ok": False,
            "path": None,
            "version": None,
            "error": f"{name} executable not found on PATH or standard OS locations.",
        }
    try:
        proc = subprocess.run(
            [path, "-version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
    except OSError as exc:
        return {
            "ok": False,
            "path": path,
            "version": None,
            "error": f"Failed to execute {name}: {exc}",
        }
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "path": path,
            "version": None,
            "error": f"Timed out running {name} -version.",
        }

    first_line = ""
    for line in (proc.stdout or proc.stderr or "").splitlines():
        stripped = line.strip()
        if stripped:
            first_line = stripped
            break

    if proc.returncode != 0 or not first_line:
        detail = (proc.stderr or proc.stdout or "").strip()
        return {
            "ok": False,
            "path": path,
            "version": first_line or None,
            "error": detail or f"{name} -version exited with code {proc.returncode}.",
        }

    return {
        "ok": True,
        "path": path,
        "version": first_line,
        "error": None,
    }


def run_preflight() -> dict[str, object]:
    """Run all runtime environment checks and return structured status."""
    py_ver = sys.version_info[:3]
    py_ver_str = f"{py_ver[0]}.{py_ver[1]}.{py_ver[2]}"
    py_ok = sys.version_info >= MIN_PYTHON

    ffmpeg_info = probe_tool("ffmpeg")
    ffprobe_info = probe_tool("ffprobe")

    errors: list[str] = []
    if not py_ok:
        errors.append(
            f"Python >= {MIN_PYTHON[0]}.{MIN_PYTHON[1]} required; found {py_ver_str}."
        )
    if not ffmpeg_info["ok"]:
        errors.append(str(ffmpeg_info["error"]))
    if not ffprobe_info["ok"]:
        errors.append(str(ffprobe_info["error"]))

    ok = bool(py_ok and ffmpeg_info["ok"] and ffprobe_info["ok"])
    exit_code = 0 if ok else 2

    return {
        "status": "ok" if ok else "error",
        "ok": ok,
        "exit_code": exit_code,
        "platform": platform.system().lower(),
        "python": {
            "ok": py_ok,
            "version": py_ver_str,
            "required": f">={MIN_PYTHON[0]}.{MIN_PYTHON[1]}",
            "executable": sys.executable,
        },
        "tools": {
            "ffmpeg": ffmpeg_info,
            "ffprobe": ffprobe_info,
        },
        "errors": errors,
        "install_commands": INSTALL_COMMANDS,
    }


def format_text_report(report: dict[str, object]) -> str:
    """Format preflight result for human-readable terminal output."""
    py = report["python"]
    tools = report["tools"]
    ffmpeg_info = tools["ffmpeg"]
    ffprobe_info = tools["ffprobe"]

    lines = [
        f"Preflight status: {'PASS' if report['ok'] else 'FAIL'}",
        f"[{'PASS' if py['ok'] else 'FAIL'}] Python: {py['version']} (required {py['required']})",
    ]
    for name, info in (("ffmpeg", ffmpeg_info), ("ffprobe", ffprobe_info)):
        if info["ok"]:
            lines.append(f"[PASS] {name}: {info['path']} ({info['version']})")
        else:
            lines.append(f"[FAIL] {name}: {info['error']}")

    if not report["ok"]:
        lines.append("")
        if not py["ok"]:
            lines.append("Upgrade Python to 3.10+ before running QA scripts.")
        if not (ffmpeg_info["ok"] and ffprobe_info["ok"]):
            cmds = report["install_commands"]
            lines.extend(
                [
                    "Install FFmpeg/ffprobe using your OS package manager:",
                    f"  macOS:   {cmds['macos']}",
                    f"  Windows: {cmds['windows']}",
                    f"  Linux:   {cmds['linux']}",
                ]
            )
    return "\n".join(lines)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(
        description="Verify Python 3.10+, ffmpeg, and ffprobe availability."
    )
    parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="Output format (default: text).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Entry point for preflight check."""
    _configure_utf8_streams()
    args = parse_args(argv)
    report = run_preflight()
    if args.format == "json":
        print(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False))
    else:
        print(format_text_report(report))
    return int(report["exit_code"])


if __name__ == "__main__":
    sys.exit(main())
