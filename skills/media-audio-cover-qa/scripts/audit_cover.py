#!/usr/bin/env python3
"""Deterministic cover safe-zone auditor using Python stdlib + FFmpeg/ffprobe.

Audits 9:16 (iPhone 9:19.55 bezel + platform 3:4 discovery feed center-crop)
and 4:5 (6% outer margin) vertical covers via either:
  - Mode A (--layout-json): exact bounding-box overflow math in pixels
  - Mode B (default): raw RGB24 foreground edge-band scan via FFmpeg

Exit codes:
  0 = PASS
  1 = QA FAIL (layout overflow, clipped danger-strip pixels, or aspect error)
  2 = ENV / INPUT ERROR (missing ffmpeg/ffprobe, unreadable input, bad args)
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

# Safe-zone ratios (relative to width / height)
MIN_PYTHON = (3, 10)
RATIO_9_16 = 9.0 / 16.0
RATIO_4_5 = 4.0 / 5.0

BEZEL_X_MIN = 0.1185  # 128 / 1080
BEZEL_X_MAX = 0.8815  # 952 / 1080
BEZEL_Y_MIN = 0.0730  # 140 / 1920
BEZEL_Y_MAX = 0.9060  # 1740 / 1920

CROP_3_4_Y_MIN = 0.1250  # 240 / 1920
CROP_3_4_Y_MAX = 0.8750  # 1680 / 1920

SAFE_4_5_MARGIN = 0.0600  # 6% outer margin on 4:5

ALLOWED_ROLES = {"title", "subtitle", "subject", "watermark"}
STRICT_ROLES = {"title", "subtitle", "subject"}

# Edge contrast threshold tuned to ignore subtle background grids/paper textures
# and faint drop shadows while reliably catching sharp foreground text/UI edges.
EDGE_DIFF_THRESHOLD = 48
STRIP_EDGE_DENSITY_LIMIT = 0.0035
BAND_EDGE_DENSITY_LIMIT = 0.0120

BLANK_CORE_DENSITY_THRESHOLD = 0.020
ACTIVE_CORE_DENSITY_THRESHOLD = 0.035
AUTO_VIDEO_PROBE_TIMESTAMPS = (0.5, 1.0, 1.5, 2.0)
STILL_IMAGE_CODECS = {"png", "mjpeg", "webp", "bmp", "tiff", "gif", "qoi", "avif"}


def _configure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def find_binary(name: str) -> str | None:
    """Locate an executable on PATH or standard OS install directories."""
    found = shutil.which(name)
    if found:
        return found

    candidates: list[Path] = []
    if os.name == "nt":
        exe = f"{name}.exe"
        for env_key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            base = os.environ.get(env_key)
            if base:
                candidates.extend(
                    [
                        Path(base) / "ffmpeg" / "bin" / exe,
                        Path(base) / "Microsoft" / "WinGet" / "Links" / exe,
                        Path(base) / "Gyan" / "FFmpeg" / "bin" / exe,
                    ]
                )
        candidates.append(Path("C:/ffmpeg/bin") / exe)
    else:
        candidates.extend(
            [
                Path("/opt/homebrew/bin") / name,
                Path("/usr/local/bin") / name,
                Path("/usr/bin") / name,
                Path("/bin") / name,
            ]
        )

    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def probe_media(ffprobe_bin: str, input_path: Path) -> dict[str, Any]:
    """Probe primary video/image stream dimensions, duration, and rotation via ffprobe."""
    cmd = [
        ffprobe_bin,
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        (
            "stream=width,height,codec_name,codec_type,duration,nb_frames:"
            "stream_tags=rotate:stream_side_data=rotation:"
            "format=duration,format_name"
        ),
        "-of",
        "json",
        str(input_path),
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"ffprobe failed ({proc.returncode}): {proc.stderr.strip() or 'unknown error'}"
        )

    try:
        payload = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"ffprobe returned invalid JSON: {exc}") from exc

    streams = payload.get("streams") or []
    if not streams:
        raise RuntimeError("No video or image stream found in input media.")

    stream = streams[0]
    fmt_info = payload.get("format") or {}
    width = int(stream.get("width") or 0)
    height = int(stream.get("height") or 0)
    if width <= 0 or height <= 0:
        raise RuntimeError(f"Invalid stream dimensions reported by ffprobe: {width}x{height}")

    rotation = 0
    tags = stream.get("tags") or {}
    if "rotate" in tags:
        try:
            rotation = int(float(tags["rotate"]))
        except (TypeError, ValueError):
            rotation = 0
    for side in stream.get("side_data_list") or []:
        if "rotation" in side:
            try:
                rotation = int(round(float(side["rotation"])))
            except (TypeError, ValueError):
                pass

    if abs(rotation) % 180 == 90:
        width, height = height, width

    codec = str(stream.get("codec_name") or "unknown").lower()
    duration_s: float | None = None
    for raw_dur in (stream.get("duration"), fmt_info.get("duration")):
        if raw_dur not in (None, "", "N/A"):
            try:
                val = float(raw_dur)
                if val > 0.0:
                    duration_s = round(val, 4)
                    break
            except (TypeError, ValueError):
                pass

    nb_frames: int | None = None
    raw_frames = stream.get("nb_frames")
    if raw_frames not in (None, "", "N/A"):
        try:
            nb_frames = int(raw_frames)
        except (TypeError, ValueError):
            nb_frames = None

    fmt_name = str(fmt_info.get("format_name") or "").lower()
    is_image_fmt = any(tok in fmt_name for tok in ("image2", "png_pipe", "jpeg_pipe", "webp_pipe"))
    is_video = (
        codec not in STILL_IMAGE_CODECS
        and not is_image_fmt
        and ((duration_s is not None and duration_s > 0.2) or (nb_frames is not None and nb_frames > 1))
    )

    return {
        "width": width,
        "height": height,
        "rotation": rotation,
        "codec": codec,
        "duration_s": duration_s,
        "is_video": is_video,
    }


def resolve_aspect_and_zones(
    width: int, height: int, requested: str
) -> tuple[str | None, dict[str, dict[str, int]], dict[str, Any] | None]:
    """Validate aspect ratio and compute pixel safe-zone rectangles."""
    ratio = width / float(height)
    resolved: str | None = None

    if requested == "auto":
        if 0.45 <= ratio <= 0.68:
            resolved = "9:16"
        elif 0.68 < ratio <= 0.88:
            resolved = "4:5"
        else:
            return (
                None,
                {},
                {
                    "code": "unsupported_aspect",
                    "message": (
                        f"Unsupported cover aspect ratio {width}x{height} ({ratio:.3f}); "
                        "expected vertical 9:16 or 4:5."
                    ),
                },
            )
    elif requested == "9:16":
        if abs(ratio - RATIO_9_16) > 0.08:
            return (
                None,
                {},
                {
                    "code": "aspect_mismatch",
                    "message": (
                        f"Requested aspect 9:16 (~0.563) does not match input "
                        f"{width}x{height} ({ratio:.3f})."
                    ),
                },
            )
        resolved = "9:16"
    elif requested == "4:5":
        if abs(ratio - RATIO_4_5) > 0.06:
            return (
                None,
                {},
                {
                    "code": "aspect_mismatch",
                    "message": (
                        f"Requested aspect 4:5 (0.800) does not match input "
                        f"{width}x{height} ({ratio:.3f})."
                    ),
                },
            )
        resolved = "4:5"
    else:
        raise ValueError(f"Unsupported --aspect value: {requested}")

    if resolved == "9:16":
        bx0 = round(BEZEL_X_MIN * width)
        bx1 = round(BEZEL_X_MAX * width)
        by0 = round(BEZEL_Y_MIN * height)
        by1 = round(BEZEL_Y_MAX * height)
        cy0 = round(CROP_3_4_Y_MIN * height)
        cy1 = round(CROP_3_4_Y_MAX * height)
        zones = {
            "bezel_9_1955": {"x_min": bx0, "x_max": bx1, "y_min": by0, "y_max": by1},
            "crop_3_4": {"x_min": bx0, "x_max": bx1, "y_min": cy0, "y_max": cy1},
            "core_safe": {"x_min": bx0, "x_max": bx1, "y_min": cy0, "y_max": cy1},
        }
    else:
        sx0 = round(SAFE_4_5_MARGIN * width)
        sx1 = round((1.0 - SAFE_4_5_MARGIN) * width)
        sy0 = round(SAFE_4_5_MARGIN * height)
        sy1 = round((1.0 - SAFE_4_5_MARGIN) * height)
        zones = {
            "safe_4_5": {"x_min": sx0, "x_max": sx1, "y_min": sy0, "y_max": sy1},
            "core_safe": {"x_min": sx0, "x_max": sx1, "y_min": sy0, "y_max": sy1},
        }

    return resolved, zones, None


def _detect_coord_mode(
    boxes: list[Any], width: int, height: int, coord_mode: str | None
) -> str:
    if coord_mode in ("pixels", "normalized"):
        return coord_mode
    if width <= 10 or height <= 10 or not boxes:
        return "pixels"
    try:
        all_unit = all(
            0.0 <= float(b[k]) <= 1.0
            for b in boxes
            if isinstance(b, dict)
            for k in ("x", "y", "w", "h")
            if k in b
        )
    except (TypeError, ValueError):
        return "pixels"
    return "normalized" if all_unit else "pixels"


def _parse_box_coords(
    box: dict[str, Any], width: int, height: int, resolved_mode: str
) -> tuple[float, float, float, float]:
    for key in ("x", "y", "w", "h"):
        if key not in box:
            raise ValueError(f"Box missing required field '{key}'.")
    x = float(box["x"])
    y = float(box["y"])
    w = float(box["w"])
    h = float(box["h"])
    if w <= 0 or h <= 0:
        raise ValueError(f"Box width/height must be positive (got w={w}, h={h}).")

    if resolved_mode == "normalized":
        return x * width, y * height, w * width, h * height
    return x, y, w, h


def audit_layout_json(
    layout_path: Path,
    width: int,
    height: int,
    aspect: str,
    zones: dict[str, dict[str, int]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Validate boxes.json against aspect safe zones and compute overflow deltas."""
    try:
        raw_text = layout_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise RuntimeError(f"Cannot read layout JSON '{layout_path}': {exc}") from exc

    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Invalid JSON in '{layout_path}': {exc}") from exc

    if not isinstance(data, dict) or not isinstance(data.get("boxes"), list):
        raise RuntimeError(f"Layout JSON '{layout_path}' must contain a 'boxes' list.")

    coord_mode = data.get("coord_mode")
    if coord_mode is not None and coord_mode not in ("pixels", "normalized"):
        raise RuntimeError(f"Unsupported coord_mode '{coord_mode}' in '{layout_path}'.")
    resolved_mode = _detect_coord_mode(data["boxes"], width, height, coord_mode)

    core = zones["core_safe"]
    bezel = zones.get("bezel_9_1955", core)

    box_results: list[dict[str, Any]] = []
    violations: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    for idx, item in enumerate(data["boxes"]):
        if not isinstance(item, dict):
            raise RuntimeError(f"Box at index {idx} must be a JSON object.")

        label = str(item.get("label") or f"box_{idx}")
        role = str(item.get("role") or "").strip().lower()
        if role not in ALLOWED_ROLES:
            raise RuntimeError(
                f"Box '{label}' has invalid role '{role}'; expected one of {sorted(ALLOWED_ROLES)}."
            )

        try:
            px, py, pw, ph = _parse_box_coords(item, width, height, resolved_mode)
        except (TypeError, ValueError) as exc:
            raise RuntimeError(f"Box '{label}' invalid coordinates: {exc}") from exc

        x0, y0, x1, y1 = px, py, px + pw, py + ph

        overflow_core = {
            "left_px": round(max(0.0, core["x_min"] - x0), 2),
            "right_px": round(max(0.0, x1 - core["x_max"]), 2),
            "top_px": round(max(0.0, core["y_min"] - y0), 2),
            "bottom_px": round(max(0.0, y1 - core["y_max"]), 2),
        }
        overflow_bezel = {
            "left_px": round(max(0.0, bezel["x_min"] - x0), 2),
            "right_px": round(max(0.0, x1 - bezel["x_max"]), 2),
            "top_px": round(max(0.0, bezel["y_min"] - y0), 2),
            "bottom_px": round(max(0.0, y1 - bezel["y_max"]), 2),
        }

        core_breached = any(v > 0.0 for v in overflow_core.values())
        bezel_breached = any(v > 0.0 for v in overflow_bezel.values())
        failed = core_breached and (role in STRICT_ROLES)

        entry = {
            "label": label,
            "role": role,
            "rect_px": {
                "x": round(px, 2),
                "y": round(py, 2),
                "w": round(pw, 2),
                "h": round(ph, 2),
                "x1": round(x1, 2),
                "y1": round(y1, 2),
            },
            "status": "FAIL" if failed else "PASS",
            "overflow_px": overflow_core,
            "bezel_overflow_px": overflow_bezel if aspect == "9:16" else overflow_core,
        }
        box_results.append(entry)

        if failed:
            parts: list[str] = []
            if overflow_core["left_px"] > 0:
                parts.append(f"left +{overflow_core['left_px']}px (< x={core['x_min']})")
            if overflow_core["right_px"] > 0:
                parts.append(f"right +{overflow_core['right_px']}px (> x={core['x_max']})")
            if overflow_core["top_px"] > 0:
                zone_tag = "9:19.55 bezel & 3:4 crop" if overflow_bezel["top_px"] > 0 else "3:4 crop"
                parts.append(
                    f"top +{overflow_core['top_px']}px into {zone_tag} (< y={core['y_min']})"
                )
            if overflow_core["bottom_px"] > 0:
                zone_tag = (
                    "9:19.55 bezel & 3:4 crop" if overflow_bezel["bottom_px"] > 0 else "3:4 crop"
                )
                parts.append(
                    f"bottom +{overflow_core['bottom_px']}px into {zone_tag} (> y={core['y_max']})"
                )
            violations.append(
                {
                    "code": "layout_box_overflow",
                    "label": label,
                    "role": role,
                    "overflow_px": overflow_core,
                    "bezel_overflow_px": entry["bezel_overflow_px"],
                    "message": f"{role} '{label}' overflows safe zone: {', '.join(parts)}.",
                }
            )
        elif bezel_breached or core_breached:
            warnings.append(
                {
                    "code": "watermark_margin_notice",
                    "label": label,
                    "role": role,
                    "overflow_px": overflow_core,
                    "message": (
                        f"watermark '{label}' sits outside core safe margin "
                        "(informational; non-blocking)."
                    ),
                }
            )

    return box_results, violations, warnings


def extract_rgb24_frame(
    ffmpeg_bin: str,
    input_path: Path,
    width: int,
    height: int,
    timestamp_s: float = 0.0,
) -> bytes:
    """Decode one frame at timestamp_s as raw RGB24 bytes via FFmpeg."""
    cmd = [
        ffmpeg_bin,
        "-v",
        "error",
    ]
    if timestamp_s > 0.0:
        cmd.extend(["-ss", f"{timestamp_s:.3f}"])
    cmd.extend(
        [
            "-i",
            str(input_path),
            "-frames:v",
            "1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "pipe:1",
        ]
    )
    proc = subprocess.run(cmd, capture_output=True, check=False)
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ffmpeg RGB24 decode failed ({proc.returncode}): {err}")

    expected = width * height * 3
    if len(proc.stdout) != expected:
        raise RuntimeError(
            f"Unexpected RGB24 byte length at t={timestamp_s:.3f}s: got {len(proc.stdout)}, "
            f"expected {expected} ({width}x{height})."
        )
    return proc.stdout


def _scan_core_edge_density(
    buf: bytes, width: int, height: int, zones: dict[str, dict[str, int]]
) -> float:
    core = zones["core_safe"]
    band_h = max(12, round(height * 0.0125))
    stats = _scan_rect_edges(
        buf,
        width,
        height,
        core["x_min"],
        core["y_min"],
        core["x_max"],
        core["y_max"],
        "horizontal",
        band_h,
    )
    return float(stats["edge_density"])


def select_frame_for_audit(
    ffmpeg_bin: str,
    input_path: Path,
    dims: dict[str, Any],
    zones: dict[str, dict[str, int]],
    timestamp_arg: str,
) -> tuple[bytes, float, str]:
    """Select and decode the target frame, auto-skipping blank video intro frames."""
    width, height = dims["width"], dims["height"]
    is_video = bool(dims.get("is_video"))
    duration_s = dims.get("duration_s")

    if timestamp_arg != "auto":
        ts = float(timestamp_arg)
        buf = extract_rgb24_frame(ffmpeg_bin, input_path, width, height, timestamp_s=ts)
        return buf, round(ts, 3), "explicit"

    buf0 = extract_rgb24_frame(ffmpeg_bin, input_path, width, height, timestamp_s=0.0)
    if not is_video:
        return buf0, 0.0, "static_image"

    best_buf = buf0
    best_ts = 0.0
    best_density = _scan_core_edge_density(buf0, width, height, zones)
    if best_density >= BLANK_CORE_DENSITY_THRESHOLD:
        return buf0, 0.0, "auto_frame_0"

    candidates: list[float] = []
    max_seek = max(0.0, float(duration_s) - 0.1) if isinstance(duration_s, (int, float)) else None
    for cand in AUTO_VIDEO_PROBE_TIMESTAMPS:
        ts = min(cand, max_seek) if max_seek is not None else cand
        ts = round(max(0.0, ts), 3)
        if ts > 0.0 and ts not in candidates:
            candidates.append(ts)

    for ts in candidates:
        try:
            cand_buf = extract_rgb24_frame(ffmpeg_bin, input_path, width, height, timestamp_s=ts)
        except RuntimeError:
            continue
        density = _scan_core_edge_density(cand_buf, width, height, zones)
        if density > best_density:
            best_buf = cand_buf
            best_ts = ts
            best_density = density
        if density >= ACTIVE_CORE_DENSITY_THRESHOLD:
            return cand_buf, ts, "auto_skipped_blank_intro"

    if best_ts > 0.0:
        return best_buf, best_ts, "auto_skipped_blank_intro"
    return buf0, 0.0, "auto_frame_0"


def _scan_rect_edges(
    buf: bytes,
    img_w: int,
    img_h: int,
    rx0: int,
    ry0: int,
    rx1: int,
    ry1: int,
    axis: str,
    band_size: int,
) -> dict[str, Any]:
    """Scan rectangular region for sharp foreground step edges (1px/2px central diff)."""
    x_start = max(2, rx0)
    x_end = min(img_w - 2, rx1)
    y_start = max(2, ry0)
    y_end = min(img_h - 2, ry1)

    if x_end <= x_start or y_end <= y_start:
        return {
            "pixels": 0,
            "edge_pixels": 0,
            "edge_density": 0.0,
            "peak_band_edge_density": 0.0,
            "peak_band_edges": 0,
        }

    stride = img_w * 3
    thresh = EDGE_DIFF_THRESHOLD
    row_w = x_end - x_start
    col_h = y_end - y_start
    total_pixels = row_w * col_h

    row_counts = [0] * col_h
    col_counts = [0] * row_w
    total_edges = 0

    for y in range(y_start, y_end):
        row_off = y * stride
        up1 = row_off - stride
        dn1 = row_off + stride
        up2 = row_off - (stride * 2)
        dn2 = row_off + (stride * 2)
        rc = 0
        ry_idx = y - y_start

        for x in range(x_start, x_end):
            p = row_off + x * 3
            # Fast single-channel pre-check across R, G, B 1px & 2px neighbors
            r = buf[p]
            g = buf[p + 1]
            b = buf[p + 2]

            # Horizontal neighbors: -6, -3, +3, +6
            if (
                abs(r - buf[p - 3]) >= thresh
                or abs(r - buf[p + 3]) >= thresh
                or abs(r - buf[p - 6]) >= thresh
                or abs(r - buf[p + 6]) >= thresh
                or abs(g - buf[p - 2]) >= thresh
                or abs(g - buf[p + 4]) >= thresh
                or abs(g - buf[p - 5]) >= thresh
                or abs(g - buf[p + 7]) >= thresh
                or abs(b - buf[p - 1]) >= thresh
                or abs(b - buf[p + 5]) >= thresh
                or abs(b - buf[p - 4]) >= thresh
                or abs(b - buf[p + 8]) >= thresh
            ):
                rc += 1
                col_counts[x - x_start] += 1
                continue

            # Vertical neighbors: -1row, +1row, -2row, +2row
            px_off = x * 3
            if (
                abs(r - buf[up1 + px_off]) >= thresh
                or abs(r - buf[dn1 + px_off]) >= thresh
                or abs(r - buf[up2 + px_off]) >= thresh
                or abs(r - buf[dn2 + px_off]) >= thresh
                or abs(g - buf[up1 + px_off + 1]) >= thresh
                or abs(g - buf[dn1 + px_off + 1]) >= thresh
                or abs(g - buf[up2 + px_off + 1]) >= thresh
                or abs(g - buf[dn2 + px_off + 1]) >= thresh
                or abs(b - buf[up1 + px_off + 2]) >= thresh
                or abs(b - buf[dn1 + px_off + 2]) >= thresh
                or abs(b - buf[up2 + px_off + 2]) >= thresh
                or abs(b - buf[dn2 + px_off + 2]) >= thresh
            ):
                rc += 1
                col_counts[x - x_start] += 1

        row_counts[ry_idx] = rc
        total_edges += rc

    if axis == "horizontal":
        line_counts = row_counts
        line_len = row_w
    else:
        line_counts = col_counts
        line_len = col_h

    win = max(1, min(band_size, len(line_counts)))
    cur = sum(line_counts[:win])
    peak_band_edges = cur
    for i in range(win, len(line_counts)):
        cur += line_counts[i] - line_counts[i - win]
        if cur > peak_band_edges:
            peak_band_edges = cur

    peak_band_area = max(1, win * line_len)
    return {
        "pixels": total_pixels,
        "edge_pixels": total_edges,
        "edge_density": round(total_edges / total_pixels, 6),
        "peak_band_edge_density": round(peak_band_edges / peak_band_area, 6),
        "peak_band_edges": peak_band_edges,
        "band_thickness_px": win,
    }


def scan_pixel_strips(
    buf: bytes,
    width: int,
    height: int,
    aspect: str,
    zones: dict[str, dict[str, int]],
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    """Scan danger strips in Mode B for sharp clipped foreground text/UI edges."""
    core = zones["core_safe"]
    band_h = max(12, round(height * 0.0125))
    band_w = max(12, round(width * 0.0222))

    strip_specs: list[tuple[str, tuple[int, int, int, int], str, int, str]] = [
        (
            "top_danger",
            (0, 0, width, core["y_min"]),
            "horizontal",
            band_h,
            "9:19.55 bezel / 3:4 top crop" if aspect == "9:16" else "4:5 top margin",
        ),
        (
            "bottom_danger",
            (0, core["y_max"], width, height),
            "horizontal",
            band_h,
            "9:19.55 bezel / 3:4 bottom crop" if aspect == "9:16" else "4:5 bottom margin",
        ),
        (
            "left_danger",
            (0, core["y_min"], core["x_min"], core["y_max"]),
            "vertical",
            band_w,
            "9:19.55 left bezel" if aspect == "9:16" else "4:5 left margin",
        ),
        (
            "right_danger",
            (core["x_max"], core["y_min"], width, core["y_max"]),
            "vertical",
            band_w,
            "9:19.55 right bezel" if aspect == "9:16" else "4:5 right margin",
        ),
    ]

    strips_report: dict[str, Any] = {}
    violations: list[dict[str, Any]] = []

    for name, (x0, y0, x1, y1), axis, bsize, desc in strip_specs:
        stats = _scan_rect_edges(buf, width, height, x0, y0, x1, y1, axis, bsize)
        strip_pixels = max(1, stats["pixels"])
        min_band_edges = max(60, round(0.0006 * strip_pixels))
        failed = (
            stats["edge_density"] >= STRIP_EDGE_DENSITY_LIMIT
            or (
                stats["peak_band_edge_density"] >= BAND_EDGE_DENSITY_LIMIT
                and stats["peak_band_edges"] >= min_band_edges
            )
        )

        strip_entry: dict[str, Any] = {
            "region": {"x0": x0, "y0": y0, "x1": x1, "y1": y1},
            "description": desc,
            "status": "FAIL" if failed else "PASS",
            **stats,
        }

        if aspect == "9:16" and name in ("top_danger", "bottom_danger"):
            bezel = zones["bezel_9_1955"]
            if name == "top_danger":
                bz = _scan_rect_edges(buf, width, height, 0, 0, width, bezel["y_min"], "horizontal", band_h)
                cr = _scan_rect_edges(buf, width, height, 0, bezel["y_min"], width, core["y_min"], "horizontal", band_h)
                strip_entry["subbands"] = {
                    "bezel_9_1955": bz,
                    "crop_3_4_bleed": cr,
                }
            else:
                cr = _scan_rect_edges(buf, width, height, 0, core["y_max"], width, bezel["y_max"], "horizontal", band_h)
                bz = _scan_rect_edges(buf, width, height, 0, bezel["y_max"], width, height, "horizontal", band_h)
                strip_entry["subbands"] = {
                    "crop_3_4_bleed": cr,
                    "bezel_9_1955": bz,
                }

        strips_report[name] = strip_entry
        if failed:
            violations.append(
                {
                    "code": "pixel_danger_strip_overflow",
                    "strip": name,
                    "edge_density": stats["edge_density"],
                    "peak_band_edge_density": stats["peak_band_edge_density"],
                    "edge_pixels": stats["edge_pixels"],
                    "message": (
                        f"Sharp foreground edges overflow into {name} outside safe zone ({desc}): "
                        f"edge_density={stats['edge_density']:.4f}, "
                        f"peak_band_edge_density={stats['peak_band_edge_density']:.4f} "
                        f"({stats['edge_pixels']} px)."
                    ),
                }
            )

    core_stats = _scan_rect_edges(
        buf,
        width,
        height,
        core["x_min"],
        core["y_min"],
        core["x_max"],
        core["y_max"],
        "horizontal",
        band_h,
    )
    return strips_report, core_stats, violations


def render_overlay_png(
    ffmpeg_bin: str,
    input_path: Path,
    overlay_out: Path,
    width: int,
    height: int,
    aspect: str,
    zones: dict[str, dict[str, int]],
    box_results: list[dict[str, Any]],
    timestamp_s: float = 0.0,
) -> None:
    """Render visual safe-zone guide PNG via pure FFmpeg drawbox."""
    overlay_out.parent.mkdir(parents=True, exist_ok=True)
    core = zones["core_safe"]
    filters: list[str] = []

    if aspect == "9:16":
        bezel = zones["bezel_9_1955"]
        bx0, bx1, by0, by1 = bezel["x_min"], bezel["x_max"], bezel["y_min"], bezel["y_max"]
        cy0, cy1 = core["y_min"], core["y_max"]

        # Red outer 9:19.55 bezel danger tint + bezel outline
        filters.extend(
            [
                f"drawbox=x=0:y=0:w={width}:h={by0}:color=red@0.14:t=fill",
                f"drawbox=x=0:y={by1}:w={width}:h={height - by1}:color=red@0.14:t=fill",
                f"drawbox=x=0:y={by0}:w={bx0}:h={by1 - by0}:color=red@0.14:t=fill",
                f"drawbox=x={bx1}:y={by0}:w={width - bx1}:h={by1 - by0}:color=red@0.14:t=fill",
                f"drawbox=x={bx0}:y={by0}:w={bx1 - bx0}:h={by1 - by0}:color=red@0.95:t=4",
                # Amber 3:4 discovery feed crop lines (full width) + bleed tint
                f"drawbox=x={bx0}:y={by0}:w={bx1 - bx0}:h={max(1, cy0 - by0)}:color=0xF59E0B@0.14:t=fill",
                f"drawbox=x={bx0}:y={cy1}:w={bx1 - bx0}:h={max(1, by1 - cy1)}:color=0xF59E0B@0.14:t=fill",
                f"drawbox=x=0:y={cy0}:w={width}:h=4:color=0xF59E0B@0.95:t=fill",
                f"drawbox=x=0:y={max(0, cy1 - 4)}:w={width}:h=4:color=0xF59E0B@0.95:t=fill",
                # Green safe core boundary
                f"drawbox=x={bx0 + 4}:y={cy0 + 4}:w={max(1, bx1 - bx0 - 8)}:h={max(1, cy1 - cy0 - 8)}:color=0x22C55E@0.95:t=4",
            ]
        )
    else:
        sx0, sx1, sy0, sy1 = core["x_min"], core["x_max"], core["y_min"], core["y_max"]
        filters.extend(
            [
                f"drawbox=x=0:y=0:w={width}:h={sy0}:color=red@0.14:t=fill",
                f"drawbox=x=0:y={sy1}:w={width}:h={height - sy1}:color=red@0.14:t=fill",
                f"drawbox=x=0:y={sy0}:w={sx0}:h={sy1 - sy0}:color=red@0.14:t=fill",
                f"drawbox=x={sx1}:y={sy0}:w={width - sx1}:h={sy1 - sy0}:color=red@0.14:t=fill",
                f"drawbox=x=2:y=2:w={max(1, width - 4)}:h={max(1, height - 4)}:color=red@0.90:t=4",
                f"drawbox=x={sx0}:y={sy0}:w={max(1, sx1 - sx0)}:h={max(1, sy1 - sy0)}:color=0x22C55E@0.95:t=4",
            ]
        )

    for box in box_results:
        r = box["rect_px"]
        bx = max(0, min(width - 1, round(r["x"])))
        by = max(0, min(height - 1, round(r["y"])))
        bw = max(1, min(width - bx, round(r["w"])))
        bh = max(1, min(height - by, round(r["h"])))
        color = "red@0.92" if box["status"] == "FAIL" else "0x38BDF8@0.90"
        filters.append(f"drawbox=x={bx}:y={by}:w={bw}:h={bh}:color={color}:t=3")

    vf_expr = ",".join(filters)
    cmd = [
        ffmpeg_bin,
        "-y",
        "-v",
        "error",
    ]
    if timestamp_s > 0.0:
        cmd.extend(["-ss", f"{timestamp_s:.3f}"])
    cmd.extend(
        [
            "-i",
            str(input_path),
            "-frames:v",
            "1",
            "-vf",
            vf_expr,
            str(overlay_out),
        ]
    )
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0 or not overlay_out.is_file() or overlay_out.stat().st_size == 0:
        raise RuntimeError(
            f"ffmpeg overlay render failed ({proc.returncode}): "
            f"{proc.stderr.strip() or 'output PNG missing/empty'}"
        )


def _format_text(report: dict[str, Any]) -> str:
    lines = [
        f"audit_cover: {report['status']} (exit={report['exit_code']})",
        f"input: {report['input']}",
    ]
    dims = report.get("dimensions")
    if dims:
        lines.append(
            f"dimensions: {dims['width']}x{dims['height']} "
            f"(aspect={report.get('aspect_resolved')}, mode={report.get('mode')})"
        )
    if report.get("frame_selection") is not None:
        lines.append(
            f"frame: t={report.get('frame_timestamp_s', 0.0):.3f}s "
            f"({report.get('frame_selection')})"
        )
    if report.get("overlay_out"):
        lines.append(f"overlay_out: {report['overlay_out']} (PNG)")

    for v in report.get("violations") or []:
        lines.append(f"FAIL: {v.get('message')}")
    for w in report.get("warnings") or []:
        lines.append(f"WARN: {w.get('message')}")
    if report["status"] == "PASS":
        lines.append("PASS: Cover satisfies all safe-zone constraints.")
    return "\n".join(lines)


def _emit(report: dict[str, Any], fmt: str) -> int:
    if fmt == "json":
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(_format_text(report))
    return int(report["exit_code"])


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Audit 9:16 (9:19.55 bezel + 3:4 crop) and 4:5 cover safe zones."
    )
    parser.add_argument("--input", required=True, help="Path to cover image or video.")
    parser.add_argument(
        "--layout-json",
        default=None,
        help="Optional JSON layout file: {boxes: [{label, role, x, y, w, h}]}.",
    )
    parser.add_argument(
        "--aspect",
        choices=("auto", "9:16", "4:5"),
        default="auto",
        help="Target cover aspect ratio (default: auto).",
    )
    parser.add_argument(
        "--timestamp",
        default="auto",
        help="Video frame timestamp in seconds or 'auto' (default: auto; skips blank intro frames).",
    )
    parser.add_argument(
        "--overlay-out",
        default=None,
        help="Optional output PNG path for pure FFmpeg drawbox visual safe-zone guide.",
    )
    parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="Output format (default: text).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    _configure_utf8_stdio()
    parser = build_arg_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code != 0 else 0

    report: dict[str, Any] = {
        "tool": "audit_cover",
        "status": "ERROR",
        "exit_code": 2,
        "input": args.input,
        "aspect_requested": args.aspect,
        "aspect_resolved": None,
        "dimensions": None,
        "mode": "layout_json" if args.layout_json else "pixel_scan",
        "frame_timestamp_s": 0.0,
        "frame_selection": None,
        "safe_zones": {},
        "boxes": [],
        "strips": {},
        "core_stats": None,
        "violations": [],
        "warnings": [],
        "overlay_out": args.overlay_out,
    }

    timestamp_arg = str(args.timestamp).strip().lower()
    if timestamp_arg != "auto":
        try:
            parsed_ts = float(timestamp_arg)
            if parsed_ts < 0.0 or not (parsed_ts == parsed_ts) or parsed_ts == float("inf"):
                raise ValueError("must be a non-negative finite number")
        except ValueError as exc:
            report["violations"].append(
                {
                    "code": "invalid_timestamp",
                    "message": f"Invalid --timestamp value '{args.timestamp}': {exc}.",
                }
            )
            return _emit(report, args.format)

    input_path = Path(args.input)
    if sys.version_info < MIN_PYTHON:
        py_ver = f"{sys.version_info[0]}.{sys.version_info[1]}.{sys.version_info[2]}"
        report["violations"].append(
            {
                "code": "python_version_error",
                "message": f"Python >= {MIN_PYTHON[0]}.{MIN_PYTHON[1]} required; found {py_ver}.",
            }
        )
        return _emit(report, args.format)

    if not input_path.is_file():
        report["violations"].append(
            {"code": "input_not_found", "message": f"Input file not found: {args.input}"}
        )
        return _emit(report, args.format)

    ffmpeg_bin = find_binary("ffmpeg")
    ffprobe_bin = find_binary("ffprobe")
    if not ffmpeg_bin or not ffprobe_bin:
        missing = [n for n, b in (("ffmpeg", ffmpeg_bin), ("ffprobe", ffprobe_bin)) if not b]
        report["violations"].append(
            {
                "code": "missing_dependency",
                "missing": missing,
                "message": (
                    f"Missing required binary: {', '.join(missing)}. "
                    "Install FFmpeg (macOS: brew install ffmpeg; "
                    "Windows: winget install Gyan.FFmpeg; Linux: sudo apt install ffmpeg)."
                ),
            }
        )
        return _emit(report, args.format)

    try:
        dims = probe_media(ffprobe_bin, input_path)
    except RuntimeError as exc:
        report["violations"].append({"code": "probe_error", "message": str(exc)})
        return _emit(report, args.format)

    report["dimensions"] = dims
    width, height = dims["width"], dims["height"]

    resolved_aspect, zones, aspect_err = resolve_aspect_and_zones(width, height, args.aspect)
    if aspect_err or not resolved_aspect:
        report["status"] = "FAIL"
        report["exit_code"] = 1
        report["violations"].append(aspect_err)
        return _emit(report, args.format)

    report["aspect_resolved"] = resolved_aspect
    report["safe_zones"] = zones

    frame_ts = 0.0
    if args.layout_json:
        layout_path = Path(args.layout_json)
        try:
            box_results, violations, warnings = audit_layout_json(
                layout_path, width, height, resolved_aspect, zones
            )
        except RuntimeError as exc:
            report["violations"].append({"code": "layout_json_error", "message": str(exc)})
            return _emit(report, args.format)
        report["boxes"] = box_results
        report["violations"].extend(violations)
        report["warnings"].extend(warnings)

        if timestamp_arg != "auto":
            frame_ts = round(float(timestamp_arg), 3)
            report["frame_timestamp_s"] = frame_ts
            report["frame_selection"] = "explicit"
        elif args.overlay_out and dims.get("is_video"):
            try:
                _, frame_ts, frame_sel = select_frame_for_audit(
                    ffmpeg_bin, input_path, dims, zones, "auto"
                )
                report["frame_timestamp_s"] = frame_ts
                report["frame_selection"] = frame_sel
            except RuntimeError:
                report["frame_timestamp_s"] = 0.0
                report["frame_selection"] = "auto_frame_0"
        else:
            report["frame_timestamp_s"] = 0.0
            report["frame_selection"] = "static_image" if not dims.get("is_video") else "layout_only"
    else:
        try:
            rgb_buf, frame_ts, frame_sel = select_frame_for_audit(
                ffmpeg_bin, input_path, dims, zones, timestamp_arg
            )
        except RuntimeError as exc:
            report["violations"].append({"code": "decode_error", "message": str(exc)})
            return _emit(report, args.format)

        report["frame_timestamp_s"] = frame_ts
        report["frame_selection"] = frame_sel
        strips, core_stats, violations = scan_pixel_strips(
            rgb_buf, width, height, resolved_aspect, zones
        )
        report["strips"] = strips
        report["core_stats"] = core_stats
        report["violations"].extend(violations)

    if args.overlay_out:
        try:
            render_overlay_png(
                ffmpeg_bin,
                input_path,
                Path(args.overlay_out),
                width,
                height,
                resolved_aspect,
                zones,
                report["boxes"],
                timestamp_s=frame_ts,
            )
            report["overlay_format"] = "png"
        except RuntimeError as exc:
            report["status"] = "ERROR"
            report["exit_code"] = 2
            report["violations"].append({"code": "overlay_render_error", "message": str(exc)})
            return _emit(report, args.format)

    if report["violations"]:
        report["status"] = "FAIL"
        report["exit_code"] = 1
    else:
        report["status"] = "PASS"
        report["exit_code"] = 0

    return _emit(report, args.format)


if __name__ == "__main__":
    raise SystemExit(main())
