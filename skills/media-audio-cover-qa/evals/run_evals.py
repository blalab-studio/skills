#!/usr/bin/env python3
"""Dynamic RED/GREEN subprocess eval harness for media-audio-cover-qa.

Synthesizes real temporary media assets with FFmpeg and runs preflight.py,
audit_audio.py, audit_cover.py, and repo-level sync_skills.py --check as fresh
subprocesses. Zero external Python dependencies.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

MIN_PYTHON = (3, 10)
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _configure_utf8_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _find_python_310() -> str | None:
    if sys.version_info >= MIN_PYTHON:
        return sys.executable

    candidates: list[str] = []
    for name in ("python3.14", "python3.13", "python3.12", "python3.11", "python3.10", "python3"):
        found = shutil.which(name)
        if found:
            candidates.append(found)
    if os.name != "nt":
        candidates.extend(["/opt/homebrew/bin/python3", "/usr/local/bin/python3"])

    seen: set[str] = set()
    for cand in candidates:
        if cand in seen:
            continue
        seen.add(cand)
        if not os.path.isfile(cand):
            continue
        proc = subprocess.run(
            [cand, "-c", "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)"],
            capture_output=True,
            check=False,
        )
        if proc.returncode == 0:
            return cand
    return None


def _find_binary(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    if os.name == "nt":
        exe = f"{name}.exe"
        extra = [
            Path(os.environ.get("ProgramFiles", "")) / "ffmpeg" / "bin" / exe,
            Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links" / exe,
            Path("C:/ffmpeg/bin") / exe,
        ]
    else:
        extra = [
            Path("/opt/homebrew/bin") / name,
            Path("/usr/local/bin") / name,
            Path("/usr/bin") / name,
            Path("/bin") / name,
        ]
    for cand in extra:
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return None


def _run_cmd(cmd: list[str], cwd: Path | None = None, timeout: int = 60) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


def _run_ffmpeg(ffmpeg_bin: str, args: list[str], timeout: int = 60) -> None:
    proc = _run_cmd([ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y", *args], timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed ({proc.returncode}): {proc.stderr.strip()}")


def _parse_json_stdout(proc: subprocess.CompletedProcess[str], label: str) -> dict[str, Any]:
    raw = (proc.stdout or "").strip()
    if not raw:
        raise RuntimeError(f"{label} produced empty stdout (stderr={proc.stderr.strip()!r})")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"{label} invalid JSON output: {exc}\nstdout={raw[:400]}") from exc
    if not isinstance(data, dict):
        raise RuntimeError(f"{label} JSON output must be an object")
    return data


def _build_master_and_green_media(ffmpeg_bin: str, tmp: Path) -> tuple[Path, Path]:
    """Build a -16 LUFS speech-like WAV with a clean 1.0s silence gap and matching MP4."""
    seg_a = tmp / "seg_a.wav"
    seg_gap = tmp / "seg_gap.wav"
    seg_b = tmp / "seg_b.wav"
    concat_raw = tmp / "concat_raw.wav"
    master_wav = tmp / "case3_master.wav"
    green_mp4 = tmp / "case3_green.mp4"

    # Speech-like multi-harmonic amplitude-modulated tones with smooth fade edges.
    expr_a = (
        "0.22*(0.55*sin(2*PI*220*t)+0.30*sin(2*PI*440*t)+0.15*sin(2*PI*660*t))"
        "*(0.55+0.45*sin(2*PI*4*t))"
    )
    expr_b = (
        "0.22*(0.50*sin(2*PI*260*t)+0.35*sin(2*PI*520*t)+0.15*sin(2*PI*780*t))"
        "*(0.55+0.45*sin(2*PI*3.5*t))"
    )
    _run_ffmpeg(
        ffmpeg_bin,
        [
            "-f",
            "lavfi",
            "-i",
            f"aevalsrc={expr_a}:s=48000:d=1.0",
            "-af",
            "afade=t=in:st=0:d=0.03,afade=t=out:st=0.97:d=0.03",
            "-c:a",
            "pcm_s16le",
            str(seg_a),
        ],
    )
    _run_ffmpeg(
        ffmpeg_bin,
        [
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=48000:cl=mono:d=1.0",
            "-c:a",
            "pcm_s16le",
            str(seg_gap),
        ],
    )
    _run_ffmpeg(
        ffmpeg_bin,
        [
            "-f",
            "lavfi",
            "-i",
            f"aevalsrc={expr_b}:s=48000:d=1.0",
            "-af",
            "afade=t=in:st=0:d=0.03,afade=t=out:st=0.97:d=0.03",
            "-c:a",
            "pcm_s16le",
            str(seg_b),
        ],
    )
    _run_ffmpeg(
        ffmpeg_bin,
        [
            "-i",
            str(seg_a),
            "-i",
            str(seg_gap),
            "-i",
            str(seg_b),
            "-filter_complex",
            "[0:a][1:a][2:a]concat=n=3:v=0:a=1[aout]",
            "-map",
            "[aout]",
            "-c:a",
            "pcm_s16le",
            str(concat_raw),
        ],
    )
    _run_ffmpeg(
        ffmpeg_bin,
        [
            "-i",
            str(concat_raw),
            "-af",
            "loudnorm=I=-17.1:TP=-1.5:LRA=11",
            "-ar",
            "48000",
            "-ac",
            "1",
            "-c:a",
            "pcm_s16le",
            str(master_wav),
        ],
    )
    _run_ffmpeg(
        ffmpeg_bin,
        [
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=320x240:r=30:d=3.0",
            "-i",
            str(master_wav),
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-ar",
            "48000",
            "-ac",
            "1",
            "-shortest",
            str(green_mp4),
        ],
    )
    return master_wav, green_mp4


def _case_preflight(py_bin: str, scripts_dir: Path) -> dict[str, Any]:
    t0 = time.monotonic()
    proc = _run_cmd([py_bin, "-B", str(scripts_dir / "preflight.py"), "--format", "json"])
    data = _parse_json_stdout(proc, "preflight")
    passed = proc.returncode == 0 and bool(data.get("ok"))
    return {
        "id": "prerequisite_preflight",
        "polarity": "GREEN",
        "passed": passed,
        "exit_code": proc.returncode,
        "expected_exit_code": 0,
        "duration_ms": round((time.monotonic() - t0) * 1000.0, 1),
        "details": {
            "python_version": (data.get("python") or {}).get("version"),
            "ffmpeg_ok": ((data.get("tools") or {}).get("ffmpeg") or {}).get("ok"),
            "ffprobe_ok": ((data.get("tools") or {}).get("ffprobe") or {}).get("ok"),
        },
    }


def _case_1_red_audio(py_bin: str, ffmpeg_bin: str, scripts_dir: Path, tmp: Path) -> dict[str, Any]:
    t0 = time.monotonic()
    red_wav = tmp / "case1_red_whistle_quiet.wav"
    # Stationary 4800 Hz whistle (~ -41 dBFS, > -50 dBFS) + quiet speech-like bed -> ~ -38 LUFS overall.
    expr = (
        "0.006*(0.6*sin(2*PI*220*t)+0.4*sin(2*PI*440*t))*(0.5+0.5*sin(2*PI*4*t))"
        "+0.0115*sin(2*PI*4800*t)"
    )
    _run_ffmpeg(
        ffmpeg_bin,
        [
            "-f",
            "lavfi",
            "-i",
            f"aevalsrc={expr}:s=48000:d=3.0",
            "-af",
            "afade=t=in:st=0:d=0.02,afade=t=out:st=2.98:d=0.02",
            "-c:a",
            "pcm_s16le",
            str(red_wav),
        ],
    )
    proc = _run_cmd(
        [py_bin, "-B", str(scripts_dir / "audit_audio.py"), "--input", str(red_wav), "--format", "json"]
    )
    data = _parse_json_stdout(proc, "case_1_red_audio")
    codes = {f.get("code") for f in (data.get("failures") or [])}
    lufs_val = ((data.get("checks") or {}).get("loudness") or {}).get("input_i_lufs")
    has_4800 = "whistle_4800_hz" in codes
    has_loudness = bool(codes & {"effectively_silent", "lufs_out_of_tolerance"})
    passed = proc.returncode == 1 and not data.get("ok") and has_4800 and has_loudness
    return {
        "id": "case_1_red_audio",
        "polarity": "RED",
        "passed": passed,
        "exit_code": proc.returncode,
        "expected_exit_code": 1,
        "duration_ms": round((time.monotonic() - t0) * 1000.0, 1),
        "details": {
            "input_i_lufs": lufs_val,
            "failure_codes": sorted(c for c in codes if c),
            "whistle_4800_flagged": has_4800,
            "loudness_flagged": has_loudness,
        },
    }


def _case_2_red_master_mismatch(
    py_bin: str, ffmpeg_bin: str, scripts_dir: Path, tmp: Path, master_wav: Path
) -> dict[str, Any]:
    t0 = time.monotonic()
    corrupt_mp4 = tmp / "case2_corrupt_delayed.mp4"
    # Delay master by 140 ms and mix broadband pink hiss during the pause window.
    _run_ffmpeg(
        ffmpeg_bin,
        [
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=320x240:r=30:d=3.14",
            "-i",
            str(master_wav),
            "-f",
            "lavfi",
            "-i",
            "anoisesrc=color=pink:r=48000:a=0.05:d=3.14",
            "-filter_complex",
            "[1:a]adelay=140:all=1,apad=pad_dur=0.14[del];[del][2:a]amix=inputs=2:duration=first:normalize=0[aout]",
            "-map",
            "0:v",
            "-map",
            "[aout]",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-ar",
            "48000",
            "-ac",
            "1",
            str(corrupt_mp4),
        ],
    )
    proc = _run_cmd(
        [
            py_bin,
            "-B",
            str(scripts_dir / "audit_audio.py"),
            "--input",
            str(corrupt_mp4),
            "--master",
            str(master_wav),
            "--format",
            "json",
        ]
    )
    data = _parse_json_stdout(proc, "case_2_red_master_mismatch")
    codes = {f.get("code") for f in (data.get("failures") or [])}
    mc = (data.get("checks") or {}).get("master_comparison") or {}
    has_corr = "master_correlation_low" in codes
    has_pause = "pause_noise_floor_exceeded" in codes
    passed = proc.returncode == 1 and not data.get("ok") and has_corr and has_pause
    return {
        "id": "case_2_red_master_mismatch",
        "polarity": "RED",
        "passed": passed,
        "exit_code": proc.returncode,
        "expected_exit_code": 1,
        "duration_ms": round((time.monotonic() - t0) * 1000.0, 1),
        "details": {
            "pearson_correlation": mc.get("pearson_correlation"),
            "duration_diff_ms": mc.get("duration_diff_ms"),
            "pause_peak_dbfs": mc.get("pause_peak_dbfs"),
            "failure_codes": sorted(c for c in codes if c),
        },
    }


def _case_3_green_audio(
    py_bin: str, scripts_dir: Path, master_wav: Path, green_mp4: Path
) -> dict[str, Any]:
    t0 = time.monotonic()
    proc = _run_cmd(
        [
            py_bin,
            "-B",
            str(scripts_dir / "audit_audio.py"),
            "--input",
            str(green_mp4),
            "--master",
            str(master_wav),
            "--format",
            "json",
        ]
    )
    data = _parse_json_stdout(proc, "case_3_green_audio")
    checks = data.get("checks") or {}
    mc = checks.get("master_comparison") or {}
    loud = checks.get("loudness") or {}
    whistle = checks.get("whistle_scan") or {}
    passed = (
        proc.returncode == 0
        and bool(data.get("ok"))
        and bool(loud.get("ok"))
        and bool(whistle.get("ok"))
        and bool(mc.get("ok"))
        and (mc.get("pearson_correlation") or 0.0) >= 0.99
        and (mc.get("quiet_windows") or 0) >= 1
    )
    return {
        "id": "case_3_green_audio",
        "polarity": "GREEN",
        "passed": passed,
        "exit_code": proc.returncode,
        "expected_exit_code": 0,
        "duration_ms": round((time.monotonic() - t0) * 1000.0, 1),
        "details": {
            "input_i_lufs": loud.get("input_i_lufs"),
            "input_tp_dbtp": loud.get("input_tp_dbtp"),
            "pearson_correlation": mc.get("pearson_correlation"),
            "duration_diff_ms": mc.get("duration_diff_ms"),
            "quiet_windows": mc.get("quiet_windows"),
            "pause_peak_dbfs": mc.get("pause_peak_dbfs"),
        },
    }


def _case_4_red_cover(py_bin: str, ffmpeg_bin: str, scripts_dir: Path, tmp: Path) -> dict[str, Any]:
    t0 = time.monotonic()
    red_cover = tmp / "case4_red_cover.png"
    boxes_json = tmp / "case4_boxes.json"

    # Clipped high-contrast headline band in y=30..160 (outside 3:4 crop y>=240 & 9:19.55 bezel y>=140).
    vf = ",".join(
        [
            "drawbox=x=120:y=30:w=840:h=130:color=0xFBF8F1@1.0:t=fill",
            "drawbox=x=160:y=50:w=760:h=24:color=0x11211B@1.0:t=fill",
            "drawbox=x=160:y=92:w=560:h=24:color=0x9E2A4B@1.0:t=fill",
            "drawbox=x=220:y=540:w=640:h=640:color=0x185C55@1.0:t=fill",
        ]
    )
    _run_ffmpeg(
        ffmpeg_bin,
        [
            "-f",
            "lavfi",
            "-i",
            "color=c=0x11211B:s=1080x1920:d=1",
            "-vf",
            vf,
            "-frames:v",
            "1",
            str(red_cover),
        ],
    )
    boxes_json.write_text(
        json.dumps(
            {
                "coord_mode": "pixels",
                "boxes": [
                    {"label": "clipped_headline", "role": "title", "x": 120, "y": 30, "w": 840, "h": 130},
                    {"label": "center_subject", "role": "subject", "x": 220, "y": 540, "w": 640, "h": 640},
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    proc_layout = _run_cmd(
        [
            py_bin,
            "-B",
            str(scripts_dir / "audit_cover.py"),
            "--input",
            str(red_cover),
            "--layout-json",
            str(boxes_json),
            "--aspect",
            "9:16",
            "--format",
            "json",
        ]
    )
    data_layout = _parse_json_stdout(proc_layout, "case_4_red_cover_layout")

    proc_pixel = _run_cmd(
        [
            py_bin,
            "-B",
            str(scripts_dir / "audit_cover.py"),
            "--input",
            str(red_cover),
            "--aspect",
            "9:16",
            "--format",
            "json",
        ]
    )
    data_pixel = _parse_json_stdout(proc_pixel, "case_4_red_cover_pixel")

    layout_codes = {v.get("code") for v in (data_layout.get("violations") or [])}
    pixel_codes = {v.get("code") for v in (data_pixel.get("violations") or [])}
    passed = (
        proc_layout.returncode == 1
        and proc_pixel.returncode == 1
        and "layout_box_overflow" in layout_codes
        and "pixel_danger_strip_overflow" in pixel_codes
    )
    return {
        "id": "case_4_red_cover",
        "polarity": "RED",
        "passed": passed,
        "exit_code": proc_layout.returncode,
        "expected_exit_code": 1,
        "duration_ms": round((time.monotonic() - t0) * 1000.0, 1),
        "details": {
            "layout_exit_code": proc_layout.returncode,
            "pixel_exit_code": proc_pixel.returncode,
            "layout_violation_codes": sorted(c for c in layout_codes if c),
            "pixel_violation_codes": sorted(c for c in pixel_codes if c),
            "top_danger_edge_density": ((data_pixel.get("strips") or {}).get("top_danger") or {}).get(
                "edge_density"
            ),
        },
    }


def _case_5_green_cover(
    py_bin: str, ffmpeg_bin: str, ffprobe_bin: str, scripts_dir: Path, tmp: Path
) -> dict[str, Any]:
    t0 = time.monotonic()
    green_cover = tmp / "case5_green_cover.png"
    boxes_json = tmp / "case5_boxes.json"
    overlay_pixel = tmp / "case5_overlay_pixel.png"
    overlay_layout = tmp / "case5_overlay_layout.png"

    # Centered safe-zone card & typography cleanly inside x=180..900, y=320..1500.
    vf = ",".join(
        [
            "drawbox=x=180:y=320:w=720:h=160:color=0xFBF8F1@1.0:t=fill",
            "drawbox=x=220:y=360:w=640:h=26:color=0x11211B@1.0:t=fill",
            "drawbox=x=220:y=408:w=480:h=24:color=0x185C55@1.0:t=fill",
            "drawbox=x=200:y=520:w=680:h=920:color=0x185C55@1.0:t=fill",
        ]
    )
    _run_ffmpeg(
        ffmpeg_bin,
        [
            "-f",
            "lavfi",
            "-i",
            "color=c=0x11211B:s=1080x1920:d=1",
            "-vf",
            vf,
            "-frames:v",
            "1",
            str(green_cover),
        ],
    )
    boxes_json.write_text(
        json.dumps(
            {
                "coord_mode": "pixels",
                "boxes": [
                    {"label": "safe_headline", "role": "title", "x": 180, "y": 320, "w": 720, "h": 160},
                    {"label": "safe_subject", "role": "subject", "x": 200, "y": 520, "w": 680, "h": 920},
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    proc_pixel = _run_cmd(
        [
            py_bin,
            "-B",
            str(scripts_dir / "audit_cover.py"),
            "--input",
            str(green_cover),
            "--aspect",
            "9:16",
            "--overlay-out",
            str(overlay_pixel),
            "--format",
            "json",
        ]
    )
    data_pixel = _parse_json_stdout(proc_pixel, "case_5_green_cover_pixel")

    proc_layout = _run_cmd(
        [
            py_bin,
            "-B",
            str(scripts_dir / "audit_cover.py"),
            "--input",
            str(green_cover),
            "--layout-json",
            str(boxes_json),
            "--aspect",
            "9:16",
            "--overlay-out",
            str(overlay_layout),
            "--format",
            "json",
        ]
    )
    data_layout = _parse_json_stdout(proc_layout, "case_5_green_cover_layout")

    png_valid = True
    for ov in (overlay_pixel, overlay_layout):
        if not ov.is_file() or ov.stat().st_size == 0 or ov.read_bytes()[:8] != PNG_MAGIC:
            png_valid = False
            break
        probe = _run_cmd(
            [
                ffprobe_bin,
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height",
                "-of",
                "json",
                str(ov),
            ]
        )
        if probe.returncode != 0:
            png_valid = False
            break
        pjson = json.loads(probe.stdout or "{}")
        streams = pjson.get("streams") or []
        if not streams or streams[0].get("width") != 1080 or streams[0].get("height") != 1920:
            png_valid = False
            break

    passed = (
        proc_pixel.returncode == 0
        and proc_layout.returncode == 0
        and data_pixel.get("status") == "PASS"
        and data_layout.get("status") == "PASS"
        and png_valid
    )
    return {
        "id": "case_5_green_cover",
        "polarity": "GREEN",
        "passed": passed,
        "exit_code": proc_layout.returncode,
        "expected_exit_code": 0,
        "duration_ms": round((time.monotonic() - t0) * 1000.0, 1),
        "details": {
            "pixel_exit_code": proc_pixel.returncode,
            "layout_exit_code": proc_layout.returncode,
            "overlay_png_valid": png_valid,
            "overlay_layout_bytes": overlay_layout.stat().st_size if overlay_layout.is_file() else 0,
        },
    }


def _case_6_skill_hygiene(py_bin: str, repo_root: Path) -> dict[str, Any]:
    t0 = time.monotonic()
    sync_script = repo_root / "scripts" / "sync_skills.py"
    if not sync_script.is_file():
        return {
            "id": "case_6_skill_hygiene",
            "polarity": "GREEN",
            "passed": False,
            "exit_code": 2,
            "expected_exit_code": 0,
            "duration_ms": round((time.monotonic() - t0) * 1000.0, 1),
            "details": {"error": f"Repository sync script not found at {sync_script}"},
        }

    proc = _run_cmd([py_bin, "-B", str(sync_script), "--root", str(repo_root), "--check", "--format", "json"])
    data = _parse_json_stdout(proc, "case_6_skill_hygiene")
    passed = proc.returncode == 0 and bool(data.get("ok")) and int(data.get("error_count", 1)) == 0
    return {
        "id": "case_6_skill_hygiene",
        "polarity": "GREEN",
        "passed": passed,
        "exit_code": proc.returncode,
        "expected_exit_code": 0,
        "duration_ms": round((time.monotonic() - t0) * 1000.0, 1),
        "details": {
            "checked_skills": data.get("checked_skills"),
            "checked_files": data.get("checked_files"),
            "error_count": data.get("error_count"),
        },
    }


def _case_7_green_subtle_grid_cover(
    py_bin: str, ffmpeg_bin: str, scripts_dir: Path, tmp: Path
) -> dict[str, Any]:
    t0 = time.monotonic()
    grid_cover = tmp / "case7_subtle_grid_cover.png"
    # Warm beige canvas (0xF4EFE6) with subtle 40px gridlines (~22-26 RGB delta) across full frame
    # plus a high-contrast centered safe foreground card inside x=200..880, y=380..1460.
    vf = ",".join(
        [
            "drawgrid=w=40:h=40:t=2:c=0xDCD6CB@1.0",
            "drawbox=x=200:y=380:w=680:h=160:color=0x11211B@1.0:t=fill",
            "drawbox=x=240:y=420:w=600:h=28:color=0xFBF8F1@1.0:t=fill",
            "drawbox=x=220:y=600:w=640:h=820:color=0x185C55@1.0:t=fill",
        ]
    )
    _run_ffmpeg(
        ffmpeg_bin,
        [
            "-f",
            "lavfi",
            "-i",
            "color=c=0xF4EFE6:s=1080x1920:d=1",
            "-vf",
            vf,
            "-frames:v",
            "1",
            str(grid_cover),
        ],
    )
    proc = _run_cmd(
        [
            py_bin,
            "-B",
            str(scripts_dir / "audit_cover.py"),
            "--input",
            str(grid_cover),
            "--aspect",
            "9:16",
            "--format",
            "json",
        ]
    )
    data = _parse_json_stdout(proc, "case_7_green_subtle_grid_cover")
    strips = data.get("strips") or {}
    passed = (
        proc.returncode == 0
        and data.get("status") == "PASS"
        and all((strips.get(k) or {}).get("status") == "PASS" for k in ("top_danger", "bottom_danger", "left_danger", "right_danger"))
    )
    return {
        "id": "case_7_green_subtle_grid_cover",
        "polarity": "GREEN",
        "passed": passed,
        "exit_code": proc.returncode,
        "expected_exit_code": 0,
        "duration_ms": round((time.monotonic() - t0) * 1000.0, 1),
        "details": {
            "left_edge_density": (strips.get("left_danger") or {}).get("edge_density"),
            "right_edge_density": (strips.get("right_danger") or {}).get("edge_density"),
            "core_edge_density": (data.get("core_stats") or {}).get("edge_density"),
        },
    }


def _case_8_red_video_auto_skip_intro(
    py_bin: str, ffmpeg_bin: str, scripts_dir: Path, tmp: Path
) -> dict[str, Any]:
    t0 = time.monotonic()
    blank_mp4 = tmp / "case8_blank_seg.mp4"
    active_mp4 = tmp / "case8_active_seg.mp4"
    combined_mp4 = tmp / "case8_blank_intro_then_clipped.mp4"
    overlay_png = tmp / "case8_overlay.png"

    # Segment 1 (0.0s..0.4s): blank beige grid canvas (simulates Remotion fade-in Frame 0).
    _run_ffmpeg(
        ffmpeg_bin,
        [
            "-f",
            "lavfi",
            "-i",
            "color=c=0xF4EFE6:s=1080x1920:r=30:d=0.4",
            "-vf",
            "drawgrid=w=40:h=40:t=2:c=0xDCD6CB@1.0",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(blank_mp4),
        ],
    )
    # Segment 2 (0.4s..2.0s): visible hero content + clipped headline in y=30..160.
    vf_active = ",".join(
        [
            "drawgrid=w=40:h=40:t=2:c=0xDCD6CB@1.0",
            "drawbox=x=120:y=30:w=840:h=130:color=0x11211B@1.0:t=fill",
            "drawbox=x=160:y=56:w=760:h=24:color=0xFBF8F1@1.0:t=fill",
            "drawbox=x=200:y=420:w=680:h=900:color=0x185C55@1.0:t=fill",
            "drawbox=x=240:y=500:w=600:h=40:color=0xFBF8F1@1.0:t=fill",
            "drawbox=x=240:y=600:w=600:h=40:color=0xFBF8F1@1.0:t=fill",
            "drawbox=x=240:y=700:w=600:h=40:color=0xFBF8F1@1.0:t=fill",
            "drawbox=x=240:y=800:w=600:h=40:color=0xFBF8F1@1.0:t=fill",
            "drawbox=x=240:y=900:w=600:h=40:color=0xFBF8F1@1.0:t=fill",
        ]
    )
    _run_ffmpeg(
        ffmpeg_bin,
        [
            "-f",
            "lavfi",
            "-i",
            "color=c=0xF4EFE6:s=1080x1920:r=30:d=1.6",
            "-vf",
            vf_active,
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(active_mp4),
        ],
    )
    _run_ffmpeg(
        ffmpeg_bin,
        [
            "-i",
            str(blank_mp4),
            "-i",
            str(active_mp4),
            "-filter_complex",
            "[0:v][1:v]concat=n=2:v=1:a=0[vout]",
            "-map",
            "[vout]",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(combined_mp4),
        ],
    )

    proc = _run_cmd(
        [
            py_bin,
            "-B",
            str(scripts_dir / "audit_cover.py"),
            "--input",
            str(combined_mp4),
            "--aspect",
            "9:16",
            "--timestamp",
            "auto",
            "--overlay-out",
            str(overlay_png),
            "--format",
            "json",
        ]
    )
    data = _parse_json_stdout(proc, "case_8_red_video_auto_skip_intro")
    codes = {v.get("code") for v in (data.get("violations") or [])}
    passed = (
        proc.returncode == 1
        and data.get("status") == "FAIL"
        and data.get("frame_selection") == "auto_skipped_blank_intro"
        and float(data.get("frame_timestamp_s") or 0.0) > 0.0
        and "pixel_danger_strip_overflow" in codes
        and overlay_png.is_file()
        and overlay_png.read_bytes()[:8] == PNG_MAGIC
    )
    return {
        "id": "case_8_red_video_auto_skip_intro",
        "polarity": "RED",
        "passed": passed,
        "exit_code": proc.returncode,
        "expected_exit_code": 1,
        "duration_ms": round((time.monotonic() - t0) * 1000.0, 1),
        "details": {
            "frame_timestamp_s": data.get("frame_timestamp_s"),
            "frame_selection": data.get("frame_selection"),
            "violation_codes": sorted(c for c in codes if c),
            "overlay_created": overlay_png.is_file(),
        },
    }


def run_all_evals(skill_dir: Path, evals_json: Path) -> dict[str, Any]:
    py_bin = _find_python_310()
    ffmpeg_bin = _find_binary("ffmpeg")
    ffprobe_bin = _find_binary("ffprobe")
    if not py_bin or not ffmpeg_bin or not ffprobe_bin:
        return {
            "ok": False,
            "exit_code": 2,
            "error": (
                f"Missing runtime dependencies: python3.10+={py_bin!r}, "
                f"ffmpeg={ffmpeg_bin!r}, ffprobe={ffprobe_bin!r}"
            ),
            "results": [],
        }

    scripts_dir = skill_dir / "scripts"
    repo_root = skill_dir.parent.parent
    manifest_meta = json.loads(evals_json.read_text(encoding="utf-8")) if evals_json.is_file() else {}

    results: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="media_audio_cover_qa_eval_") as tmpdir:
        tmp = Path(tmpdir)
        results.append(_case_preflight(py_bin, scripts_dir))
        master_wav, green_mp4 = _build_master_and_green_media(ffmpeg_bin, tmp)
        results.append(_case_1_red_audio(py_bin, ffmpeg_bin, scripts_dir, tmp))
        results.append(_case_2_red_master_mismatch(py_bin, ffmpeg_bin, scripts_dir, tmp, master_wav))
        results.append(_case_3_green_audio(py_bin, scripts_dir, master_wav, green_mp4))
        results.append(_case_4_red_cover(py_bin, ffmpeg_bin, scripts_dir, tmp))
        results.append(_case_5_green_cover(py_bin, ffmpeg_bin, ffprobe_bin, scripts_dir, tmp))
        results.append(_case_6_skill_hygiene(py_bin, repo_root))
        results.append(_case_7_green_subtle_grid_cover(py_bin, ffmpeg_bin, scripts_dir, tmp))
        results.append(_case_8_red_video_auto_skip_intro(py_bin, ffmpeg_bin, scripts_dir, tmp))

    passed_count = sum(1 for r in results if r["passed"])
    all_ok = passed_count == len(results)
    return {
        "ok": all_ok,
        "exit_code": 0 if all_ok else 1,
        "skill": manifest_meta.get("skill", "media-audio-cover-qa"),
        "python_executable": py_bin,
        "total_checks": len(results),
        "passed_checks": passed_count,
        "failed_checks": len(results) - passed_count,
        "results": results,
    }


def _format_human_summary(report: dict[str, Any]) -> str:
    if report.get("error"):
        return f"[evals] ERROR (exit={report['exit_code']}): {report['error']}"
    status = "PASS" if report["ok"] else "FAIL"
    lines = [
        f"[evals] {status}: {report['passed_checks']}/{report['total_checks']} checks passed "
        f"(python={report['python_executable']})"
    ]
    for item in report["results"]:
        mark = "PASS" if item["passed"] else "FAIL"
        lines.append(
            f"  - [{mark}] {item['id']} ({item['polarity']}): "
            f"exit={item['exit_code']} (expected {item['expected_exit_code']}) "
            f"[{item['duration_ms']} ms]"
        )
    return "\n".join(lines)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run dynamic RED/GREEN evals for media-audio-cover-qa.")
    parser.add_argument(
        "--format",
        choices=("both", "text", "json"),
        default="both",
        help="Output format (default: both human summary and JSON).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    _configure_utf8_streams()
    args = parse_args(argv)
    evals_dir = Path(__file__).resolve().parent
    skill_dir = evals_dir.parent
    report = run_all_evals(skill_dir, evals_dir / "evals.json")

    if args.format == "json":
        print(json.dumps(report, indent=2, ensure_ascii=False))
    elif args.format == "text":
        print(_format_human_summary(report))
    else:
        print(_format_human_summary(report))
        print(json.dumps(report, indent=2, ensure_ascii=False))
    return int(report["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())
