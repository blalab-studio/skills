#!/usr/bin/env python3
"""Audit timed captions and optionally export a UTF-8 SRT sidecar."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import html
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata


WIDTHS = {"9:16": 16, "4:5": 20, "16:9": 28}
STAMP = re.compile(r"(-)?(?:(\d{2,}):)?([0-5]\d):([0-5]\d)[,.](\d{3})")
WORD = re.compile(r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*")
INVISIBLE = frozenset("\u200b\ufeff\u200c\u200d\u00a0")
VTT_TAG = re.compile(r"</?(?:b|i|u|ruby|rt|v|lang|c)(?:[. ][^<>\n]*)?>|<\d{2}:(?:\d{2}:)?\d{2}\.\d{3}>")
SRT_TAG = re.compile(r"</?(?:b|i|u|font)(?: [^<>\n]*)?>", re.I)


@dataclass
class Cue:
    id: str | int
    start: Decimal
    end: Decimal
    text: str


def number(value, label):
    if isinstance(value, bool):
        raise ValueError(f"{label} must be a finite number")
    try:
        result = Decimal(str(value))
        if result.is_finite() and math.isfinite(float(result)):
            return result
    except (InvalidOperation, ValueError, OverflowError):
        pass
    raise ValueError(f"{label} must be a finite number")


def timestamp(value):
    match = STAMP.fullmatch(value)
    if not match:
        raise ValueError(f"Invalid timestamp: {value!r}")
    sign, hours, minutes, seconds, millis = match.groups()
    total = int(hours or 0) * 3600 + int(minutes) * 60 + int(seconds)
    time = Decimal(total) + Decimal(millis) / 1000
    return -time if sign else time


def plain_text(value):
    if not isinstance(value, str):
        raise ValueError("Cue text must be a string")
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    if any(not line.strip(" \t") for line in value.split("\n")):
        raise ValueError("Empty cue or blank line inside a cue")
    # Reject invalid Unicode scalars that can enter through JSON escapes.
    value.encode("utf-8")
    return value


def json_cues(raw):
    rows = json.loads(raw, parse_float=Decimal)
    if isinstance(rows, dict):
        rows = rows.get("cues")
    if not isinstance(rows, list):
        raise ValueError("Expected a cue list or an object containing cues")
    cues = []
    for position, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise ValueError(f"Cue {position} must be an object")
        cue_id = row.get("id", position)
        if type(cue_id) not in (str, int):
            raise ValueError(f"Invalid ID in cue {position}")
        if isinstance(cue_id, str):
            cue_id.encode("utf-8")
        if "start_ms" in row or "end_ms" in row:
            start = number(row.get("start_ms"), "start_ms") / 1000
            end = number(row.get("end_ms"), "end_ms") / 1000
        else:
            start = number(row.get("start"), "start")
            end = number(row.get("end"), "end")
        cues.append(Cue(cue_id, start, end, plain_text(row.get("text"))))
    return cues


def timed_cues(raw, vtt):
    # Use real line breaks only. A form feed in the payload is audit evidence.
    blocks = re.split(r"\n[ \t]*\n(?:[ \t]*\n)*", raw.strip("\n"))
    if vtt:
        header = blocks.pop(0).split("\n")
        if not re.fullmatch(r"WEBVTT(?:[ \t].*)?", header[0]) or any("-->" in s for s in header):
            raise ValueError("Expected a WEBVTT header followed by a blank line")
    cues = []
    for block in blocks:
        lines = block.split("\n")
        if vtt and (re.fullmatch(r"NOTE(?:[ \t].*)?", lines[0]) or lines[0] in ("STYLE", "REGION")):
            continue
        cue_id = len(cues) + 1
        if "-->" not in lines[0]:
            cue_id = lines.pop(0)
        if not lines:
            raise ValueError(f"Missing timing line for cue {cue_id!r}")
        timing = re.fullmatch(r"\s*(\S+)[ \t]+-->[ \t]+(\S+)(?:[ \t]+.*)?", lines.pop(0))
        if not timing:
            raise ValueError(f"Invalid timing line for cue {cue_id!r}")
        if any(re.match(r"\s*-?\d+:\d+\S*\s+-->", line) for line in lines):
            raise ValueError(f"Missing blank separator after cue {cue_id!r}")
        payload = "\n".join(lines)
        if vtt:
            payload = html.unescape(VTT_TAG.sub("", payload))
        else:
            payload = SRT_TAG.sub("", payload)
        cues.append(Cue(cue_id, timestamp(timing[1]), timestamp(timing[2]), plain_text(payload)))
    return cues


def read_cues(path):
    raw = path.read_text(encoding="utf-8-sig")
    suffix = path.suffix.lower()
    if suffix == ".json":
        cues = json_cues(raw)
    elif suffix in (".srt", ".vtt"):
        cues = timed_cues(raw, suffix == ".vtt")
    else:
        raise ValueError("Input must be .srt, .vtt or .json")
    if not cues:
        raise ValueError("Input contains no cues")
    return cues


def cjk_letter(ch):
    return unicodedata.name(ch, "").startswith((
        "CJK UNIFIED IDEOGRAPH", "CJK COMPATIBILITY IDEOGRAPH", "HIRAGANA LETTER",
        "KATAKANA LETTER", "HALFWIDTH KATAKANA LETTER", "HANGUL ", "BOPOMOFO LETTER",
    )) and ch.isalpha()


def width(line):
    return sum(100 if unicodedata.east_asian_width(ch) in ("W", "F") else 52
               for ch in line if unicodedata.category(ch)[0] not in "CM") / 100


def orphan(line):
    letters = "".join(ch for ch in line if ch.isalnum())
    if any(cjk_letter(ch) for ch in letters):
        return len(letters) == 1
    return len(WORD.findall(line)) == 1 and 0 < len(letters) <= 3


def finding(code, cue, message, hint):
    return dict(code=code, severity="error", cue_id=cue.id if cue else None,
                start=float(cue.start) if cue else None, end=float(cue.end) if cue else None,
                message=message, fix_hint=hint)


def timing_checks(cue, prev, duration):
    if cue.start < 0:
        yield finding("negative_start", cue, "Cue starts before zero.", "Move its start into the timeline.")
    span = cue.end - cue.start
    if span <= 0:
        yield finding("negative_or_zero_duration", cue, "End is at or before start.", "Set a later end.")
    elif span < Decimal("0.35"):
        yield finding("flash_too_short", cue, f"Visible for {span} s.", "Allow at least 0.35 s.")
    if prev and cue.start < prev.start:
        yield finding("out_of_order", cue, "Start precedes the previous start.", "Review cue order.")
    if prev and cue.start < prev.end:
        ms = (prev.end - cue.start) * 1000
        yield finding("overlap", cue, f"Starts {ms:f} ms before the previous end.", "Adjust the shared cut.")
    if duration is not None and cue.end > duration + Decimal("0.05"):
        yield finding("exceeds_duration", cue, f"End exceeds the {duration} s target plus 0.05 s.",
                      "Trim to the target or verify the supplied duration.")


def text_checks(cue, args):
    lines = cue.text.split("\n")
    count = sum(cjk_letter(ch) for ch in cue.text)
    if count:
        units = Decimal(count) + Decimal("1.2") * len(WORD.findall(cue.text))
        limit, mode = args.max_cjk_cps, "CJK"
    else:
        units = sum(not ch.isspace() and unicodedata.category(ch)[0] not in "CM" for ch in cue.text)
        limit, mode = args.max_en_cps, "Latin"
    span = cue.end - cue.start
    if span > 0 and units > limit * span:
        yield finding("cps_too_fast", cue, f"{mode} {units / span:.1f} CPS exceeds {limit} CPS.",
                      "Tighten the copy or leave it on screen longer.")
    invisible_points = ", ".join(f"U+{ord(ch):04X}" for ch in sorted(INVISIBLE.intersection(cue.text)))
    risks = (
        ("tofu_risk_minus", "\u2212" in cue.text, "Math minus (U+2212)", "Use a plain ASCII hyphen."),
        ("invisible_char", bool(invisible_points), f"Invisible spacing or joiner ({invisible_points})",
         "Inspect the marked code point and confirm intentional use."),
        ("replacement_char", "\ufffd" in cue.text, "Replacement character", "Recover the original glyph."),
        ("control_char", any(unicodedata.category(ch) == "Cc" and ch != "\n" for ch in cue.text),
         "Control character", "Remove the control character from the caption."),
    )
    for code, present, message, hint in risks:
        if present:
            yield finding(code, cue, message, hint)
    if len(lines) > args.max_lines:
        yield finding("too_many_lines", cue, f"{len(lines)} lines exceed {args.max_lines}.", "Rebalance cue breaks.")
    prev_width = 0
    for index, line in enumerate(lines, 1):
        current = width(line)
        if current > args.max_width:
            yield finding("line_too_wide", cue, f"Line {index} width {current:.2f} exceeds {args.max_width}.",
                          "Move the break or shorten the line.")
        if prev_width >= args.max_width / 2 and orphan(line):
            yield finding("orphan_wrap", cue, f"Line {index} leaves a short word or single character.",
                          "Move a phrase onto this line or join the lines if they fit.")
        prev_width = current


def layout_checks(path, aspect):
    layout = json.loads(path.read_text(encoding="utf-8-sig"), parse_float=Decimal)
    if not isinstance(layout, dict) or not isinstance(layout.get("caption_box"), dict):
        raise ValueError("Expected a layout object with caption_box")
    w, h = (number(layout.get(key), key) for key in ("canvas_width", "canvas_height"))
    x, y, bw, bh = (number(layout["caption_box"].get(key), key) for key in ("x", "y", "width", "height"))
    if min(w, h, bw, bh) <= 0:
        raise ValueError("Canvas and caption dimensions must be positive")
    if aspect == "16:9":
        return
    side, top, bottom = (7, 12, 20) if aspect == "9:16" else (6, 6, 6)
    edges = (
        ("side", x * 100 < w * side or (x + bw) * 100 > w * (100 - side), f"Keep {side}% on both sides."),
        ("top", y * 100 < h * top, f"Keep the top {top}% clear."),
        ("bottom", (y + bh) * 100 > h * (100 - bottom), f"Keep the bottom {bottom}% clear."),
    )
    for edge, unsafe, hint in edges:
        if unsafe:
            yield finding(f"safe_zone_{edge}", None,
                          f"Box x={x}..{x + bw}, y={y}..{y + bh} enters the {edge} margin "
                          f"on a {w} x {h} canvas.", hint)


def probe_duration(path):
    if not path.is_file():
        raise ValueError("Video file is missing")
    if not shutil.which("ffprobe"):
        raise ValueError("--video requires ffprobe on PATH")
    proc = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                           "-of", "default=nw=1:nk=1", str(path.resolve())],
                          capture_output=True, text=True, timeout=30)
    if proc.returncode:
        raise ValueError("ffprobe could not read the video duration")
    return positive(proc.stdout.strip(), "video duration")


def positive(value, label):
    value = number(value, label)
    if value <= 0:
        raise ValueError(f"{label} must be positive")
    return value


def srt_time(seconds):
    if seconds < 0:
        raise ValueError("SRT cannot represent negative timestamps")
    millis = int((seconds * 1000).to_integral_value(rounding=ROUND_HALF_UP))
    minutes, millis = divmod(millis, 60000)
    hours, minutes = divmod(minutes, 60)
    seconds, millis = divmod(millis, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def export(cues, path, sources):
    if path.suffix.lower() != ".srt":
        raise ValueError("--export-srt needs an .srt sidecar path")
    for source in filter(None, sources):
        if path.resolve() == source.resolve() or (path.exists() and path.samefile(source)):
            raise ValueError("Use a separate sidecar path")
    data = "".join(f"{i}\n{srt_time(c.start)} --> {srt_time(c.end)}\n{c.text}\n\n"
                   for i, c in enumerate(cues, 1))
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        name = tmp.name
    try:
        Path(name).write_bytes(data.encode("utf-8"))
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--aspect", choices=WIDTHS, default="9:16")
    parser.add_argument("--duration")
    parser.add_argument("--video", type=Path)
    parser.add_argument("--layout-json", type=Path)
    parser.add_argument("--max-lines", type=int, default=2)
    parser.add_argument("--max-cjk-cps", default="9.5")
    parser.add_argument("--max-en-cps", default="20.0")
    parser.add_argument("--max-width", type=float)
    parser.add_argument("--format", choices=["text", "json"], default="text")
    parser.add_argument("--export-srt", type=Path)
    parser.add_argument("--force-export", action="store_true")
    args = parser.parse_args()
    try:
        if args.force_export and not args.export_srt:
            raise ValueError("--force-export needs --export-srt")
        positive(args.max_lines, "--max-lines")
        args.max_width = float(positive(args.max_width if args.max_width is not None else WIDTHS[args.aspect],
                                        "--max-width"))
        args.max_cjk_cps = positive(args.max_cjk_cps, "--max-cjk-cps")
        args.max_en_cps = positive(args.max_en_cps, "--max-en-cps")
        duration = positive(args.duration, "--duration") if args.duration is not None else None
        if args.video:
            measured = probe_duration(args.video)
            duration = measured if duration is None else min(duration, measured)
        cues = read_cues(args.input)
        findings = []
        prev = None
        for cue in cues:
            findings.extend(timing_checks(cue, prev, duration))
            findings.extend(text_checks(cue, args))
            prev = cue
        if args.layout_json:
            findings.extend(layout_checks(args.layout_json, args.aspect))
        exported = bool(args.export_srt and (not findings or args.force_export))
        if exported:
            export(cues, args.export_srt, (args.input, args.video, args.layout_json))
    except (OSError, ValueError, ArithmeticError, subprocess.TimeoutExpired) as exc:
        parser.exit(2, f"Input or export error: {exc}\n")
    zone = "checked" if args.layout_json and args.aspect != "16:9" else "skipped"
    status = "FAIL" if findings else "PASS"
    report = dict(status=status, cue_count=len(cues), error_count=len(findings), aspect=args.aspect,
                  duration=float(duration) if duration is not None else None, safe_zone=zone,
                  exported=exported, findings=findings)
    if args.format == "json":
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"{status} | {len(cues)} cues | {len(findings)} errors | {args.aspect} | safe zone {zone}")
        for f in findings:
            location = "layout" if f["cue_id"] is None else f"cue {f['cue_id']!r} [{f['start']}, {f['end']}]"
            print(f"{location} | {f['code']} | {f['message']} {f['fix_hint']}")
        if exported:
            print("SRT sidecar exported.")
    return int(bool(findings))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
