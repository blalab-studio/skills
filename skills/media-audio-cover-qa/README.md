# Media Audio & Cover QA

Deterministic local QA skill for **Remotion**, **HyperFrames**, and vertical **Shorts / Reels (`9:16` & `4:5`)** pipelines.

Built with **zero `pip` packages**, **zero Node dependencies**, and **pure Python 3.10+ stdlib + `ffmpeg`/`ffprobe`** — cross-platform and UTF-8 safe across macOS, Linux, and Windows.

## What It Catches Before You Publish

1. **Environment Preflight (`scripts/preflight.py`)**
   - Verifies Python `>= 3.10`, `ffmpeg`, and `ffprobe` (`-version`).
   - Emits exact OS install commands (`brew`, `winget`, `apt`) on exit `2`.
2. **Audio & TTS Defect Audit (`scripts/audit_audio.py`)**
   - Measures integrated loudness (`-16.0 LUFS` default) and true peak (`-1.0 dBTP` max) via FFmpeg `loudnorm`.
   - Scans decoded 48 kHz mono PCM using a pure-Python Hann-windowed DFT for stationary **4800 Hz & 9600 Hz TTS synthesis whistles**.
   - Optional `--master` WAV comparison checks duration drift (`<= 50 ms`), decoded Pearson correlation (`>= 0.99`), and pause-window noise floor (`<= -50 dBFS`).
3. **Dual Safe-Zone Cover Audit (`scripts/audit_cover.py`)**
   - Enforces **iPhone `9:19.55` bezel safe margins** (`x` in `11.85%..88.15%`, `y` in `7.3%..90.6%`) AND **platform `3:4` discovery feed center-crop** (`y` in `12.5%..87.5%`) on `9:16` assets (`1080x1920`), plus a `6%` outer safe margin on `4:5` (`1080x1350`).
   - Supports **Mode A (`--layout-json`)** with exact pixel overflow deltas and **Mode B (pixel edge-band scan)** directly from raw RGB24 bytes (ignores subtle grid/paper backgrounds and auto-skips blank fade-in video intro frames via `--timestamp auto`).
   - Renders `--overlay-out` visual safe-zone guides via pure `ffmpeg drawbox` on the exact audited frame.

## Prerequisites

- **Python 3.10+**
- **FFmpeg & ffprobe**:
  - macOS: `brew install ffmpeg`
  - Windows: `winget install Gyan.FFmpeg`
  - Ubuntu/Debian: `sudo apt install ffmpeg`

## Installation

### Option 1: Cross-Agent CLI (`skills.sh` / `agentskills.io`)

```bash
npx skills add blalab-studio/skills --skill media-audio-cover-qa
```

Compatible with Codex CLI/App, Antigravity, Cursor, Gemini CLI, and OpenCode.

### Option 2: Zero-Popup Setup for Non-Coders (ZIP Download)

1. Unzip `media-audio-cover-qa.zip` and open `START-HERE.txt`.
2. Drag the unzipped `media-audio-cover-qa` folder into Codex App, Antigravity, Cursor, Gemini CLI, or OpenCode and paste:
   > `Install the media-audio-cover-qa skill from this folder by running installers/install.py, then tell me if my computer is ready.`
3. Or run one line in Terminal / PowerShell:
   ```bash
   python3 installers/install.py
   ```

`installers/install.py` works on macOS, Windows, and Linux without triggering macOS Finder `.command` provenance blocks or Windows SmartScreen warnings. It copies the skill into `~/.codex/skills/media-audio-cover-qa` and `~/.agents/skills/media-audio-cover-qa` and runs a preflight check.

## Quickstart CLI

```bash
# 1. Verify environment
python3 scripts/preflight.py --format json

# 2. Audit video audio & master WAV alignment
python3 scripts/audit_audio.py \
  --input render.mp4 \
  --master master.wav \
  --format json

# 3. Audit cover pixels + render safe-zone overlay PNG
python3 scripts/audit_cover.py \
  --input cover.png \
  --aspect auto \
  --overlay-out guide.png \
  --format json

# 4. Audit explicit typography/subject bounding boxes
python3 scripts/audit_cover.py \
  --input cover.png \
  --layout-json boxes.json \
  --format json
```

## Exit Codes

- `0`: **PASS** — all checks passed
- `1`: **FAIL** — deterministic audio or cover safe-zone defect found
- `2`: **ENV / INPUT ERROR** — missing `ffmpeg`/`ffprobe`, bad file path, or invalid arguments

## More Details

- Threshold & pixel geometry reference: [references/safe-zones-and-thresholds.md](references/safe-zones-and-thresholds.md)
- License: [MIT](LICENSE)
