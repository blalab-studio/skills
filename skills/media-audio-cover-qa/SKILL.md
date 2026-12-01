---
name: media-audio-cover-qa
description: Audit rendered vertical Shorts, Remotion, and HyperFrames videos and cover frames before publishing. Run this skill whenever checking -16 LUFS loudness, true-peak headroom, 4800/9600 Hz TTS whistles, master WAV sync correlation, pause noise floor, or 9:16 (iPhone 9:19.55 bezel + 3:4 discovery feed crop) and 4:5 cover safe zones. Zero pip or Node dependencies.
compatibility: Python 3.10+ and FFmpeg/ffprobe on macOS, Linux, or Windows
license: MIT
metadata:
  version: "1.1.0"
  category: media-qa
---

# Media Audio & Cover QA

Deterministic local QA gate for Remotion, HyperFrames, and vertical Shorts (`9:16` / `4:5`) built strictly on Python 3.10+ stdlib and `ffmpeg`/`ffprobe`. Designed for Codex CLI/App, Antigravity, Cursor, Gemini CLI, and OpenCode.

All commands below assume your working directory is this skill folder (or prefix script paths with the skill directory path).

## Step 1: Preflight Check

Verify Python `>= 3.10`, `ffmpeg`, and `ffprobe` before inspecting media:

```bash
python3 scripts/preflight.py --format json
```

- On macOS, if `python3` resolves to Xcode CLT Python 3.9, invoke your Python 3.10+ binary directly (for example `/opt/homebrew/bin/python3 scripts/preflight.py --format json`).
- If `exit_code == 2`, install the missing tool (`brew install ffmpeg`, `winget install Gyan.FFmpeg`, or `sudo apt install ffmpeg`) and re-run Step 1 before continuing.

## Step 2: Audio & Master Sync Audit

Audit loudness (`-16.0 LUFS` target), true peak (`<= -1.0 dBTP`), `4800 / 9600 Hz` stationary TTS whistles, and optional master WAV alignment (`>= 0.99` correlation, `<= 50 ms` drift, `<= -50 dBFS` pause noise floor):

```bash
python3 scripts/audit_audio.py --input path/to/render.mp4 --format json
```

When you have a clean pre-encode WAV master and/or speech timing cues:

```bash
python3 scripts/audit_audio.py \
  --input path/to/render.mp4 \
  --master path/to/master.wav \
  --cues path/to/cues.json \
  --target-lufs -16.0 \
  --lufs-tol 2.0 \
  --max-tp -1.0 \
  --format json
```

## Step 3: Cover Safe-Zone Audit

Audit `9:16` vertical covers against BOTH the iPhone `9:19.55` bezel (`x` in `11.85%..88.15%`, `y` in `7.3%..90.6%`) AND the platform `3:4` discovery feed center-crop (`y` in `12.5%..87.5%`), or `4:5` covers against a `6%` outer safe margin:

**Mode A — Exact bounding boxes (`--layout-json`):**

```bash
python3 scripts/audit_cover.py \
  --input path/to/cover.png \
  --layout-json path/to/boxes.json \
  --aspect auto \
  --overlay-out path/to/guide.png \
  --format json
```

`boxes.json` schema: `{"boxes": [{"label": "headline", "role": "title", "x": 180, "y": 320, "w": 720, "h": 140}]}` (`role`: `title`, `subtitle`, `subject`, or `watermark`; supports pixel or `[0..1]` normalized coordinates).

**Mode B — Pixel edge-band scan (no `--layout-json`):**

```bash
python3 scripts/audit_cover.py \
  --input path/to/cover_or_video.mp4 \
  --aspect auto \
  --timestamp auto \
  --overlay-out path/to/guide.png \
  --format json
```

Mode B extracts raw RGB24 bytes via `ffmpeg` and fails if sharp foreground text or card edges enter any danger strip, while permitting solid, smooth gradient, or subtle grid/texture backgrounds. For video inputs, `--timestamp auto` automatically skips blank fade-in intro frames (or pass an explicit second such as `--timestamp 1.0`).

## Step 4: Interpret Exit Codes & Remediate

| Exit Code | Status | Agent Action |
| :--- | :--- | :--- |
| `0` | `PASS` | Audio and cover satisfy all checks; proceed to packaging or publish review. |
| `1` | `FAIL` | Parse JSON findings (`violations` / overflow deltas / whistle timestamps), adjust audio levels/TTS/layout margins, and re-run Steps 2–3 until `0`. |
| `2` | `ERROR` | Fix missing input path, malformed JSON, or missing `ffmpeg`/`ffprobe`, then retry. |

If you ran this skill from an unzipped temporary folder outside `~/.codex/skills/` or `~/.agents/skills/`, ask the user once after reporting the QA results whether they want you to run `python3 installers/install.py` to install the skill permanently.

## References

- Exact pixel percentages, loudness rules, and overlay legend: [references/safe-zones-and-thresholds.md](references/safe-zones-and-thresholds.md)
