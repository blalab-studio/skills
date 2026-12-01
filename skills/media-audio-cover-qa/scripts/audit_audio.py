#!/usr/bin/env python3
"""Audit media audio loudness, TTS stationary whistles, and master parity."""

from __future__ import annotations

import argparse
from array import array
import json
import math
import operator
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

MIN_PYTHON = (3, 10)
SAMPLE_RATE = 48000
SILENT_LUFS_FLOOR = -35.0
WHISTLE_FREQS_HZ = (4800, 9600)
WHISTLE_SIDEBAND_OFFSET_HZ = 150
WHISTLE_WINDOW_MS = 40
WHISTLE_WINDOW_SAMPLES = SAMPLE_RATE // 25
WHISTLE_THRESHOLD_DBFS = -50.0
WHISTLE_SIDEBAND_MARGIN_DB = 14.0
WHISTLE_MAX_CONTINUOUS_MS = 600
WHISTLE_BURST_MIN_MS = 120
WHISTLE_MAX_BURSTS = 3
MASTER_MAX_DURATION_DIFF_MS = 50.0
MASTER_MIN_CORRELATION = 0.99
PAUSE_WINDOW_SAMPLES = SAMPLE_RATE // 5
PAUSE_MARGIN_SAMPLES = SAMPLE_RATE // 25
PAUSE_MASTER_MAX_ABS = 3
PAUSE_NOISE_FLOOR_DBFS = -50.0

INSTALL_COMMANDS = {
    "macos": "brew install ffmpeg",
    "windows": "winget install Gyan.FFmpeg",
    "linux": "sudo apt install ffmpeg",
}

_SUMPROD = getattr(math, "sumprod", None)


def _dot(a: object, b: object) -> float:
    """Compute vector dot product using C-accelerated primitives."""
    if _SUMPROD is not None:
        return float(_SUMPROD(a, b))
    return float(sum(map(operator.mul, a, b)))


def _int_dot(a: object, b: object) -> int:
    """Compute exact integer dot product for waveform correlation."""
    if _SUMPROD is not None:
        return int(_SUMPROD(a, b))
    return int(sum(map(operator.mul, a, b)))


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


def _check_readable_file(path: Path, label: str) -> str | None:
    """Verify path exists, is a regular file, and can be opened for reading."""
    if not path.exists():
        return f"{label} file not found: {path}"
    if not path.is_file():
        return f"{label} path is not a regular file: {path}"
    try:
        with path.open("rb") as fh:
            fh.read(1)
    except OSError as exc:
        return f"Cannot read {label} file {path}: {exc}"
    return None


def _merge_intervals(intervals: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Sort and merge overlapping speech cue intervals."""
    if not intervals:
        return []
    ordered = sorted(intervals)
    merged = [ordered[0]]
    for start, end in ordered[1:]:
        prev_start, prev_end = merged[-1]
        if start <= prev_end:
            merged[-1] = (prev_start, max(prev_end, end))
        else:
            merged.append((start, end))
    return merged


def _parse_cue_entry(entry: object, index: int) -> tuple[float, float]:
    """Parse one cue item into a validated (start, end) pair in seconds."""
    if isinstance(entry, dict):
        raw_start = entry.get("start", entry.get("start_s"))
        raw_end = entry.get("end", entry.get("end_s"))
    elif isinstance(entry, (list, tuple)) and len(entry) >= 2:
        raw_start, raw_end = entry[0], entry[1]
    else:
        raise ValueError(f"Cue entry #{index} must be an object with start/end or [start, end] list.")

    if isinstance(raw_start, bool) or isinstance(raw_end, bool):
        raise ValueError(f"Cue entry #{index} has invalid boolean timing values.")
    try:
        start = float(raw_start)
        end = float(raw_end)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Cue entry #{index} timings must be numeric: {exc}") from exc

    if not (math.isfinite(start) and math.isfinite(end)) or start < 0.0 or end <= start:
        raise ValueError(f"Cue entry #{index} must satisfy 0 <= start < end (got {start}, {end}).")
    return (start, end)


def load_cues(path: Path) -> list[tuple[float, float]]:
    """Load and validate speech cue intervals from a UTF-8 JSON file."""
    err = _check_readable_file(path, "Cues")
    if err:
        raise ValueError(err)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid cues JSON in {path}: {exc}") from exc

    if isinstance(data, dict):
        items = None
        for key in ("cues", "segments", "intervals"):
            if key in data:
                items = data[key]
                break
        if items is None:
            raise ValueError(
                f"Cues JSON object in {path} must contain 'cues', 'segments', or 'intervals'."
            )
    elif isinstance(data, list):
        items = data
    else:
        raise ValueError(f"Cues JSON in {path} must be a list or object with 'cues'.")

    if not isinstance(items, list):
        raise ValueError(f"Cue list in {path} must be a JSON array.")

    parsed = [_parse_cue_entry(entry, idx) for idx, entry in enumerate(items)]
    return _merge_intervals(parsed)


def probe_media(ffprobe_path: str, media_path: Path) -> tuple[dict[str, object], list[dict[str, object]]]:
    """Probe media file streams via ffprobe."""
    cmd = [
        ffprobe_path,
        "-v",
        "error",
        "-show_entries",
        "stream=index,codec_type,codec_name,sample_rate,channels,duration",
        "-show_entries",
        "format=duration,format_name",
        "-of",
        "json",
        str(media_path),
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"ffprobe failed for {media_path}: {detail or f'exit {proc.returncode}'}")

    try:
        info = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"ffprobe returned invalid JSON for {media_path}: {exc}") from exc

    streams = info.get("streams")
    if not isinstance(streams, list):
        raise RuntimeError(f"ffprobe returned unexpected stream structure for {media_path}.")
    fmt = info.get("format") if isinstance(info.get("format"), dict) else {}
    return fmt, streams


def _safe_float(raw: object) -> tuple[float | None, str | None]:
    """Parse FFmpeg JSON numeric string, handling -inf/inf/nan cleanly for RFC JSON."""
    raw_str = str(raw).strip() if raw is not None else None
    if raw is None:
        return None, None
    try:
        val = float(raw_str)
    except (TypeError, ValueError):
        return None, raw_str
    if math.isfinite(val):
        return round(val, 4), raw_str
    return None, raw_str


def _extract_loudnorm_json(stderr: str) -> dict[str, object]:
    """Extract the loudnorm JSON measurement payload from FFmpeg stderr."""
    matches = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", stderr, flags=re.DOTALL)
    if not matches:
        raise RuntimeError("FFmpeg loudnorm pass did not emit measurement JSON.")
    try:
        payload = json.loads(matches[-1])
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Failed to parse FFmpeg loudnorm JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise RuntimeError("FFmpeg loudnorm JSON payload was not an object.")
    return payload


def run_loudness_check(
    ffmpeg_path: str,
    media_path: Path,
    target_lufs: float,
    lufs_tol: float,
    max_tp: float,
) -> tuple[dict[str, object], list[dict[str, str]]]:
    """Run FFmpeg loudnorm measurement pass and evaluate loudness/peak thresholds."""
    cmd = [
        ffmpeg_path,
        "-hide_banner",
        "-nostdin",
        "-nostats",
        "-i",
        str(media_path),
        "-map",
        "0:a:0",
        "-af",
        "loudnorm=I=-16:TP=-1.0:LRA=11:print_format=json",
        "-f",
        "null",
        "-",
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"FFmpeg loudnorm pass failed: {detail or f'exit {proc.returncode}'}")

    raw_json = _extract_loudnorm_json(proc.stderr)
    input_i, input_i_raw = _safe_float(raw_json.get("input_i"))
    input_tp, input_tp_raw = _safe_float(raw_json.get("input_tp"))
    input_lra, input_lra_raw = _safe_float(raw_json.get("input_lra"))
    input_thresh, _ = _safe_float(raw_json.get("input_thresh"))

    is_digital_silence = input_i is None and (input_i_raw or "").lower() == "-inf"
    failures: list[dict[str, str]] = []

    if is_digital_silence:
        failures.append(
            {
                "check": "loudness",
                "code": "effectively_silent",
                "message": "Integrated loudness is -inf LUFS (digital silence, below -35.0 LUFS floor).",
            }
        )
    elif input_i is None:
        failures.append(
            {
                "check": "loudness",
                "code": "invalid_loudness_measurement",
                "message": f"Non-finite loudness reading ({input_i_raw}).",
            }
        )
    else:
        if input_i < SILENT_LUFS_FLOOR:
            failures.append(
                {
                    "check": "loudness",
                    "code": "effectively_silent",
                    "message": (
                        f"Integrated loudness {input_i:.2f} LUFS is below "
                        f"{SILENT_LUFS_FLOOR:.1f} LUFS silence floor."
                    ),
                }
            )
        if abs(input_i - target_lufs) > lufs_tol:
            failures.append(
                {
                    "check": "loudness",
                    "code": "lufs_out_of_tolerance",
                    "message": (
                        f"Integrated loudness {input_i:.2f} LUFS is outside target "
                        f"{target_lufs:.2f} +/- {lufs_tol:.2f} LUFS."
                    ),
                }
            )

    if input_tp is None:
        if not is_digital_silence:
            failures.append(
                {
                    "check": "loudness",
                    "code": "invalid_true_peak",
                    "message": f"Non-finite true peak reading ({input_tp_raw}).",
                }
            )
    elif input_tp > max_tp:
        failures.append(
            {
                "check": "loudness",
                "code": "true_peak_exceeded",
                "message": f"True peak {input_tp:.2f} dBTP exceeds maximum {max_tp:.2f} dBTP.",
            }
        )

    lufs_delta = round(input_i - target_lufs, 4) if input_i is not None else None
    result: dict[str, object] = {
        "ok": len(failures) == 0,
        "input_i_lufs": input_i,
        "input_i_raw": input_i_raw,
        "input_tp_dbtp": input_tp,
        "input_tp_raw": input_tp_raw,
        "input_lra_lu": input_lra,
        "input_lra_raw": input_lra_raw,
        "input_thresh_lufs": input_thresh,
        "is_digital_silence": is_digital_silence,
        "target_lufs": target_lufs,
        "lufs_tol": lufs_tol,
        "max_tp_dbtp": max_tp,
        "lufs_delta": lufs_delta,
    }
    return result, failures


def decode_mono_pcm(ffmpeg_path: str, media_path: Path) -> array:
    """Decode first audio stream to 48 kHz mono signed 16-bit PCM samples."""
    cmd = [
        ffmpeg_path,
        "-nostdin",
        "-v",
        "error",
        "-i",
        str(media_path),
        "-map",
        "0:a:0",
        "-ac",
        "1",
        "-ar",
        str(SAMPLE_RATE),
        "-f",
        "s16le",
        "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, timeout=120, check=False)
    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"FFmpeg PCM decode failed for {media_path}: {detail or f'exit {proc.returncode}'}")

    raw = proc.stdout
    even_len = len(raw) - (len(raw) % 2)
    samples = array("h")
    samples.frombytes(raw[:even_len])
    if sys.byteorder == "big":
        samples.byteswap()
    return samples


def _in_cues(center_sec: float, cues: list[tuple[float, float]] | None) -> bool:
    """Return True if timestamp falls within speech cues (or when no cues filter is set)."""
    if cues is None:
        return True
    for start, end in cues:
        if center_sec < start:
            return False
        if start <= center_sec <= end:
            return True
    return False


def run_whistle_scan(
    samples: array,
    cues: list[tuple[float, float]] | None = None,
) -> tuple[dict[str, object], list[dict[str, str]]]:
    """Run Hann-windowed DFT scan for stationary 4800/9600 Hz TTS whistles."""
    window = WHISTLE_WINDOW_SAMPLES
    hann = [0.5 - 0.5 * math.cos(2.0 * math.pi * n / (window - 1)) for n in range(window)]
    hann_sum = sum(hann)

    mv = memoryview(samples)
    total_windows = max(0, (len(samples) - window) // window + 1) if len(samples) >= window else 0
    per_freq: dict[str, dict[str, object]] = {}
    failures: list[dict[str, str]] = []

    if len(samples) == 0:
        failures.append(
            {
                "check": "whistle_scan",
                "code": "empty_decoded_audio",
                "message": "Decoded audio stream contains 0 PCM samples.",
            }
        )

    for hz in WHISTLE_FREQS_HZ:
        basis: list[tuple[list[float], list[float]]] = []
        for freq in (hz - WHISTLE_SIDEBAND_OFFSET_HZ, hz, hz + WHISTLE_SIDEBAND_OFFSET_HZ):
            cos_vec = [
                math.cos(2.0 * math.pi * freq * n / SAMPLE_RATE) * w
                for n, w in enumerate(hann)
            ]
            sin_vec = [
                math.sin(2.0 * math.pi * freq * n / SAMPLE_RATE) * w
                for n, w in enumerate(hann)
            ]
            basis.append((cos_vec, sin_vec))

        runs: list[int] = []
        current_run = 0
        tone_windows = 0
        evaluated_windows = 0
        max_center_dbfs: float | None = None
        max_above_sideband_db: float | None = None

        for start in range(0, len(samples) - window + 1, window):
            center_sec = (start + window * 0.5) / SAMPLE_RATE
            is_tone = False
            if _in_cues(center_sec, cues):
                evaluated_windows += 1
                chunk = mv[start : start + window]
                left_pow, center_pow, right_pow = (
                    _dot(chunk, c_vec) ** 2 + _dot(chunk, s_vec) ** 2
                    for c_vec, s_vec in basis
                )
                center_amp = 2.0 * math.sqrt(center_pow) / hann_sum
                center_dbfs = 20.0 * math.log10(max(1e-12, center_amp / 32768.0))
                sideband_avg = 0.5 * (left_pow + right_pow)
                above_sideband_db = 10.0 * math.log10(
                    max(1e-18, center_pow) / max(1e-18, sideband_avg)
                )

                if max_center_dbfs is None or center_dbfs > max_center_dbfs:
                    max_center_dbfs = center_dbfs
                if max_above_sideband_db is None or above_sideband_db > max_above_sideband_db:
                    max_above_sideband_db = above_sideband_db

                is_tone = (
                    center_dbfs > WHISTLE_THRESHOLD_DBFS
                    and above_sideband_db > WHISTLE_SIDEBAND_MARGIN_DB
                )

            if is_tone:
                tone_windows += 1
                current_run += 1
            elif current_run:
                runs.append(current_run)
                current_run = 0

        if current_run:
            runs.append(current_run)

        longest_ms = max(runs, default=0) * WHISTLE_WINDOW_MS
        bursts_ge_120ms = sum(
            1 for r in runs if r * WHISTLE_WINDOW_MS >= WHISTLE_BURST_MIN_MS
        )
        freq_ok = not (
            longest_ms >= WHISTLE_MAX_CONTINUOUS_MS
            or bursts_ge_120ms >= WHISTLE_MAX_BURSTS
        )
        if not freq_ok:
            failures.append(
                {
                    "check": "whistle_scan",
                    "code": f"whistle_{hz}_hz",
                    "message": (
                        f"Stationary {hz} Hz TTS whistle detected "
                        f"(longest {longest_ms} ms, {bursts_ge_120ms} bursts >= 120 ms)."
                    ),
                }
            )

        per_freq[str(hz)] = {
            "ok": freq_ok,
            "longest_ms": longest_ms,
            "bursts_ge_120ms": bursts_ge_120ms,
            "tone_windows": tone_windows,
            "evaluated_windows": evaluated_windows,
            "total_windows": total_windows,
            "max_center_dbfs": round(max_center_dbfs, 2) if max_center_dbfs is not None else None,
            "max_above_sideband_db": (
                round(max_above_sideband_db, 2) if max_above_sideband_db is not None else None
            ),
        }

    scan_ok = len(failures) == 0
    result: dict[str, object] = {
        "ok": scan_ok,
        "sample_rate_hz": SAMPLE_RATE,
        "decoded_samples": len(samples),
        "decoded_duration_s": round(len(samples) / SAMPLE_RATE, 3),
        "window_ms": WHISTLE_WINDOW_MS,
        "cues_applied": cues is not None,
        "frequencies": per_freq,
    }
    return result, failures


def run_master_comparison(
    master_samples: array,
    input_samples: array,
) -> tuple[dict[str, object], list[dict[str, str]]]:
    """Compare decoded input PCM against reference master WAV PCM."""
    failures: list[dict[str, str]] = []
    master_len = len(master_samples)
    input_len = len(input_samples)
    duration_diff_samples = abs(master_len - input_len)
    duration_diff_ms = round(duration_diff_samples * 1000.0 / SAMPLE_RATE, 3)
    duration_ok = (
        master_len > 0
        and input_len > 0
        and duration_diff_samples <= (SAMPLE_RATE // 20)
    )
    if not duration_ok:
        failures.append(
            {
                "check": "master_comparison",
                "code": "master_duration_mismatch",
                "message": (
                    f"Duration mismatch vs master: {duration_diff_ms:.1f} ms "
                    f"(max {MASTER_MAX_DURATION_DIFF_MS:.1f} ms)."
                ),
            }
        )

    overlap = min(master_len, input_len)
    correlation: float | None = None
    corr_ok = False
    quiet_windows = 0
    pause_peak_dbfs: float | None = None
    pause_ok = True

    if overlap == 0:
        failures.append(
            {
                "check": "master_comparison",
                "code": "master_correlation_low",
                "message": "Cannot correlate against master because overlap is 0 samples.",
            }
        )
    else:
        src = memoryview(master_samples)[:overlap]
        dst = memoryview(input_samples)[:overlap]
        sum_x = sum(src)
        sum_y = sum(dst)
        sum_xx = _int_dot(src, src)
        sum_yy = _int_dot(dst, dst)
        sum_xy = _int_dot(src, dst)

        cov = overlap * sum_xy - sum_x * sum_y
        var_x = overlap * sum_xx - sum_x * sum_x
        var_y = overlap * sum_yy - sum_y * sum_y

        if var_x <= 0 or var_y <= 0:
            correlation = 0.0
            corr_ok = False
            failures.append(
                {
                    "check": "master_comparison",
                    "code": "master_correlation_low",
                    "message": "Master or decoded waveform has zero variance; Pearson correlation is 0.0000.",
                }
            )
        else:
            raw_r = cov / math.sqrt(var_x * var_y)
            raw_r = max(-1.0, min(1.0, raw_r))
            correlation = round(raw_r, 6)
            corr_ok = raw_r >= MASTER_MIN_CORRELATION
            if not corr_ok:
                failures.append(
                    {
                        "check": "master_comparison",
                        "code": "master_correlation_low",
                        "message": (
                            f"Pearson correlation {raw_r:.4f} is below required "
                            f"{MASTER_MIN_CORRELATION:.2f}."
                        ),
                    }
                )

        gap_peaks: list[int] = []
        win = PAUSE_WINDOW_SAMPLES
        margin = PAUSE_MARGIN_SAMPLES
        for start in range(0, overlap - win + 1, win):
            m_win = src[start : start + win]
            if max(m_win) <= PAUSE_MASTER_MAX_ABS and min(m_win) >= -PAUSE_MASTER_MAX_ABS:
                d_inner = dst[start + margin : start + win - margin]
                peak = max(max(d_inner), -min(d_inner))
                gap_peaks.append(int(peak))

        quiet_windows = len(gap_peaks)
        if quiet_windows > 0:
            max_gap_peak = max(gap_peaks)
            pause_peak_dbfs = (
                round(20.0 * math.log10(max_gap_peak / 32768.0), 2)
                if max_gap_peak > 0
                else -120.0
            )
            pause_ok = pause_peak_dbfs <= PAUSE_NOISE_FLOOR_DBFS
            if not pause_ok:
                failures.append(
                    {
                        "check": "master_comparison",
                        "code": "pause_noise_floor_exceeded",
                        "message": (
                            f"Decoded pause-window noise floor {pause_peak_dbfs:.2f} dBFS "
                            f"exceeds {PAUSE_NOISE_FLOOR_DBFS:.1f} dBFS."
                        ),
                    }
                )

    result: dict[str, object] = {
        "ok": len(failures) == 0,
        "skipped": False,
        "master_duration_s": round(master_len / SAMPLE_RATE, 3),
        "input_duration_s": round(input_len / SAMPLE_RATE, 3),
        "duration_diff_ms": duration_diff_ms,
        "duration_ok": duration_ok,
        "pearson_correlation": correlation,
        "correlation_ok": corr_ok,
        "quiet_windows": quiet_windows,
        "pause_peak_dbfs": pause_peak_dbfs,
        "pause_ok": pause_ok,
    }
    return result, failures


def format_text_report(report: dict[str, object]) -> str:
    """Format audio QA report for human-readable terminal output."""
    status = str(report["status"]).upper()
    lines = [f"Audio QA: {status} (exit {report['exit_code']}) — {report['input']}"]

    if report["status"] == "error":
        lines.append(f"Error: {report.get('error', 'Unknown error')}")
        if report.get("missing_tools"):
            lines.extend(
                [
                    "Install FFmpeg/ffprobe:",
                    f"  macOS:   {INSTALL_COMMANDS['macos']}",
                    f"  Windows: {INSTALL_COMMANDS['windows']}",
                    f"  Linux:   {INSTALL_COMMANDS['linux']}",
                ]
            )
        return "\n".join(lines)

    checks = report["checks"]
    probe = checks.get("stream_probe")
    if isinstance(probe, dict):
        tag = "PASS" if probe.get("ok") else "FAIL"
        lines.append(
            f"[{tag}] Stream Probe: streams={probe.get('audio_stream_count')}, "
            f"codec={probe.get('codec_name')}, rate={probe.get('sample_rate_hz')} Hz"
        )

    loudness = checks.get("loudness")
    if isinstance(loudness, dict):
        tag = "PASS" if loudness.get("ok") else "FAIL"
        lufs_str = (
            f"{loudness['input_i_lufs']:.2f}"
            if loudness.get("input_i_lufs") is not None
            else str(loudness.get("input_i_raw"))
        )
        tp_str = (
            f"{loudness['input_tp_dbtp']:.2f}"
            if loudness.get("input_tp_dbtp") is not None
            else str(loudness.get("input_tp_raw"))
        )
        lra_str = (
            f"{loudness['input_lra_lu']:.2f}"
            if loudness.get("input_lra_lu") is not None
            else str(loudness.get("input_lra_raw"))
        )
        lines.append(
            f"[{tag}] Loudness: input_i={lufs_str} LUFS "
            f"(target {loudness['target_lufs']} +/- {loudness['lufs_tol']}), "
            f"input_tp={tp_str} dBTP (max {loudness['max_tp_dbtp']}), "
            f"input_lra={lra_str} LU"
        )

    whistle = checks.get("whistle_scan")
    if isinstance(whistle, dict):
        tag = "PASS" if whistle.get("ok") else "FAIL"
        freqs = whistle.get("frequencies", {})
        parts = []
        for hz_key in ("4800", "9600"):
            info = freqs.get(hz_key, {})
            parts.append(
                f"{hz_key}Hz(longest={info.get('longest_ms')}ms,"
                f"bursts={info.get('bursts_ge_120ms')})"
            )
        lines.append(f"[{tag}] Whistle Scan: {', '.join(parts)}")

    master = checks.get("master_comparison")
    if isinstance(master, dict):
        if master.get("skipped"):
            lines.append("[SKIP] Master Comparison: --master not supplied")
        else:
            tag = "PASS" if master.get("ok") else "FAIL"
            lines.append(
                f"[{tag}] Master Comparison: diff={master.get('duration_diff_ms')} ms, "
                f"corr={master.get('pearson_correlation')}, "
                f"quiet_windows={master.get('quiet_windows')}, "
                f"pause_peak={master.get('pause_peak_dbfs')} dBFS"
            )

    failures = report.get("failures", [])
    if failures:
        lines.append("Failures:")
        for item in failures:
            lines.append(f"  - [{item['check']}:{item['code']}] {item['message']}")

    return "\n".join(lines)


def _emit_and_exit(report: dict[str, object], output_format: str) -> int:
    """Print report in requested format and return its exit code."""
    if output_format == "json":
        print(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False))
    else:
        print(format_text_report(report))
    return int(report["exit_code"])


def _error_report(
    input_path: str,
    master_path: str | None,
    cues_path: str | None,
    message: str,
    missing_tools: bool = False,
) -> dict[str, object]:
    """Build a structured exit-2 error report."""
    return {
        "status": "error",
        "ok": False,
        "exit_code": 2,
        "input": input_path,
        "master": master_path,
        "cues": {"path": cues_path} if cues_path else None,
        "error": message,
        "missing_tools": missing_tools,
        "checks": {},
        "failures": [],
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(
        description="Audit audio loudness, TTS stationary whistles, and master parity."
    )
    parser.add_argument("--input", required=True, help="Media file path to audit.")
    parser.add_argument("--master", default=None, help="Optional reference master WAV path.")
    parser.add_argument("--cues", default=None, help="Optional speech cue JSON path.")
    parser.add_argument(
        "--target-lufs",
        type=float,
        default=-16.0,
        help="Target integrated loudness in LUFS (default: -16.0).",
    )
    parser.add_argument(
        "--lufs-tol",
        type=float,
        default=2.0,
        help="Allowed LUFS deviation from target (default: 2.0).",
    )
    parser.add_argument(
        "--max-tp",
        type=float,
        default=-1.0,
        help="Maximum allowed true peak in dBTP (default: -1.0).",
    )
    parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="Output format (default: text).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Entry point for audio QA audit."""
    _configure_utf8_streams()
    args = parse_args(argv)
    input_path = Path(args.input)
    master_path = Path(args.master) if args.master else None
    cues_path = Path(args.cues) if args.cues else None

    if sys.version_info < MIN_PYTHON:
        return _emit_and_exit(
            _error_report(
                str(input_path),
                str(master_path) if master_path else None,
                str(cues_path) if cues_path else None,
                f"Python >= {MIN_PYTHON[0]}.{MIN_PYTHON[1]} required; found {sys.version.split()[0]}.",
            ),
            args.format,
        )

    for label, val in (
        ("--target-lufs", args.target_lufs),
        ("--lufs-tol", args.lufs_tol),
        ("--max-tp", args.max_tp),
    ):
        if not math.isfinite(val):
            return _emit_and_exit(
                _error_report(
                    str(input_path),
                    str(master_path) if master_path else None,
                    str(cues_path) if cues_path else None,
                    f"{label} must be a finite number.",
                ),
                args.format,
            )
    if args.lufs_tol < 0.0:
        return _emit_and_exit(
            _error_report(
                str(input_path),
                str(master_path) if master_path else None,
                str(cues_path) if cues_path else None,
                "--lufs-tol must be >= 0.",
            ),
            args.format,
        )

    ffmpeg_path = find_binary("ffmpeg")
    ffprobe_path = find_binary("ffprobe")
    if not ffmpeg_path or not ffprobe_path:
        missing = [
            name
            for name, found in (("ffmpeg", ffmpeg_path), ("ffprobe", ffprobe_path))
            if not found
        ]
        return _emit_and_exit(
            _error_report(
                str(input_path),
                str(master_path) if master_path else None,
                str(cues_path) if cues_path else None,
                f"Missing required media tool(s): {', '.join(missing)}.",
                missing_tools=True,
            ),
            args.format,
        )

    input_err = _check_readable_file(input_path, "Input")
    if input_err:
        return _emit_and_exit(
            _error_report(
                str(input_path),
                str(master_path) if master_path else None,
                str(cues_path) if cues_path else None,
                input_err,
            ),
            args.format,
        )

    if master_path is not None:
        master_err = _check_readable_file(master_path, "Master")
        if master_err:
            return _emit_and_exit(
                _error_report(
                    str(input_path),
                    str(master_path),
                    str(cues_path) if cues_path else None,
                    master_err,
                ),
                args.format,
            )

    cues: list[tuple[float, float]] | None = None
    if cues_path is not None:
        try:
            cues = load_cues(cues_path)
        except ValueError as exc:
            return _emit_and_exit(
                _error_report(
                    str(input_path),
                    str(master_path) if master_path else None,
                    str(cues_path),
                    str(exc),
                ),
                args.format,
            )

    # Step A: Probe audio stream via ffprobe
    try:
        fmt, streams = probe_media(ffprobe_path, input_path)
    except (RuntimeError, subprocess.TimeoutExpired) as exc:
        return _emit_and_exit(
            _error_report(
                str(input_path),
                str(master_path) if master_path else None,
                str(cues_path) if cues_path else None,
                str(exc),
            ),
            args.format,
        )

    audio_streams = [s for s in streams if s.get("codec_type") == "audio"]
    thresholds = {
        "target_lufs": args.target_lufs,
        "lufs_tol": args.lufs_tol,
        "silent_lufs_floor": SILENT_LUFS_FLOOR,
        "max_tp_dbtp": args.max_tp,
        "whistle_freqs_hz": list(WHISTLE_FREQS_HZ),
        "whistle_threshold_dbfs": WHISTLE_THRESHOLD_DBFS,
        "whistle_sideband_margin_db": WHISTLE_SIDEBAND_MARGIN_DB,
        "whistle_max_continuous_ms": WHISTLE_MAX_CONTINUOUS_MS,
        "whistle_max_bursts_ge_120ms": WHISTLE_MAX_BURSTS,
        "master_max_duration_diff_ms": MASTER_MAX_DURATION_DIFF_MS,
        "master_min_correlation": MASTER_MIN_CORRELATION,
        "pause_noise_floor_dbfs": PAUSE_NOISE_FLOOR_DBFS,
    }

    if not audio_streams:
        report: dict[str, object] = {
            "status": "fail",
            "ok": False,
            "exit_code": 1,
            "input": str(input_path),
            "master": str(master_path) if master_path else None,
            "cues": {"path": str(cues_path), "count": len(cues)} if cues is not None else None,
            "thresholds": thresholds,
            "checks": {
                "stream_probe": {
                    "ok": False,
                    "audio_stream_count": 0,
                    "codec_name": None,
                    "sample_rate_hz": None,
                    "channels": None,
                    "duration_s": _safe_float(fmt.get("duration"))[0],
                }
            },
            "failures": [
                {
                    "check": "stream_probe",
                    "code": "no_audio_stream",
                    "message": f"Media file contains no audio stream: {input_path}",
                }
            ],
        }
        return _emit_and_exit(report, args.format)

    primary = audio_streams[0]
    stream_dur, _ = _safe_float(primary.get("duration") or fmt.get("duration"))
    sample_rate_raw = primary.get("sample_rate")
    try:
        probed_rate = int(sample_rate_raw) if sample_rate_raw is not None else None
    except (TypeError, ValueError):
        probed_rate = None

    stream_probe = {
        "ok": True,
        "audio_stream_count": len(audio_streams),
        "codec_name": primary.get("codec_name"),
        "sample_rate_hz": probed_rate,
        "channels": primary.get("channels"),
        "duration_s": stream_dur,
    }

    master_samples: array | None = None
    if master_path is not None:
        try:
            _, master_streams = probe_media(ffprobe_path, master_path)
            if not any(s.get("codec_type") == "audio" for s in master_streams):
                raise RuntimeError(f"Master file contains no audio stream: {master_path}")
            master_samples = decode_mono_pcm(ffmpeg_path, master_path)
            if len(master_samples) == 0:
                raise RuntimeError(f"Master file decoded to 0 samples: {master_path}")
        except (RuntimeError, subprocess.TimeoutExpired) as exc:
            return _emit_and_exit(
                _error_report(
                    str(input_path),
                    str(master_path),
                    str(cues_path) if cues_path else None,
                    str(exc),
                ),
                args.format,
            )

    # Step B & Step C: Execute both loudness measurement and PCM whistle scan
    failures: list[dict[str, str]] = []
    try:
        loudness_result, loudness_failures = run_loudness_check(
            ffmpeg_path,
            input_path,
            args.target_lufs,
            args.lufs_tol,
            args.max_tp,
        )
        failures.extend(loudness_failures)
        input_samples = decode_mono_pcm(ffmpeg_path, input_path)
    except (RuntimeError, subprocess.TimeoutExpired) as exc:
        return _emit_and_exit(
            _error_report(
                str(input_path),
                str(master_path) if master_path else None,
                str(cues_path) if cues_path else None,
                str(exc),
            ),
            args.format,
        )

    whistle_result, whistle_failures = run_whistle_scan(input_samples, cues=cues)
    failures.extend(whistle_failures)

    # Step D: Master WAV comparison when supplied
    if master_samples is not None:
        master_result, master_failures = run_master_comparison(master_samples, input_samples)
        failures.extend(master_failures)
    else:
        master_result = {"ok": True, "skipped": True}

    all_ok = len(failures) == 0
    final_report: dict[str, object] = {
        "status": "pass" if all_ok else "fail",
        "ok": all_ok,
        "exit_code": 0 if all_ok else 1,
        "input": str(input_path),
        "master": str(master_path) if master_path else None,
        "cues": {"path": str(cues_path), "count": len(cues)} if cues is not None else None,
        "thresholds": thresholds,
        "checks": {
            "stream_probe": stream_probe,
            "loudness": loudness_result,
            "whistle_scan": whistle_result,
            "master_comparison": master_result,
        },
        "failures": failures,
    }
    return _emit_and_exit(final_report, args.format)


if __name__ == "__main__":
    sys.exit(main())
