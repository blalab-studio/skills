# BLAlab Studio — Open-Source Agent Skills

Deterministic, zero-dependency Agent Skills for short-form video creators, Remotion / HyperFrames builders, and AI-assisted media pipelines.

Built on the open [`agentskills.io`](https://agentskills.io) standard — works with **Codex CLI/App**, **Antigravity**, **Cursor**, **Gemini CLI**, and **OpenCode**.

---

## Available Skills

### 1. `media-audio-cover-qa` (Free · MIT · v1.1.0)

Deterministic pre-publish audio and cover safe-zone QA gate built strictly on **Python 3.10+ stdlib + FFmpeg/ffprobe** (zero `pip` packages, zero Node dependencies).

**What it catches before you publish:**
- **Broadcast Loudness & Peak**: Measures integrated loudness (`-16.0 LUFS` default) and true peak (`<= -1.0 dBTP`) via FFmpeg `loudnorm`.
- **TTS Synthesis Whistles**: Pure-Python Hann-windowed DFT scans decoded 48 kHz mono PCM for stationary `4800 Hz` and `9600 Hz` TTS whistles.
- **Master WAV Sync & Pause Floor**: Optional `--master` check verifies duration drift (`<= 50 ms`), Pearson waveform correlation (`>= 0.99`), and pause noise floor (`<= -50 dBFS`).
- **Dual Safe-Zone Cover Audit (`9:16` & `4:5`)**: Checks BOTH the iPhone `9:19.55` bezel safe area AND the platform `3:4` discovery feed center-crop, auto-skips blank fade-in video intro frames (`--timestamp auto`), ignores subtle grid/paper backgrounds, and renders a color-coded PNG guide (`--overlay-out`).

#### Install via CLI (`skills.sh`)

```bash
npx skills add blalab-studio/skills --skill media-audio-cover-qa
```

#### Install Without Terminal (Non-Coders / Video Creators)

1. Download **`media-audio-cover-qa.zip`** from the [Latest Release](https://github.com/blalab-studio/skills/releases/latest) and unzip it.
2. Open `START-HERE.txt` or drag the unzipped `media-audio-cover-qa` folder into Codex App, Antigravity, Cursor, Gemini CLI, or OpenCode and paste:
   > `Install the media-audio-cover-qa skill from this folder by running installers/install.py, then tell me if my computer is ready.`

Full documentation & thresholds: [`skills/media-audio-cover-qa/README.md`](skills/media-audio-cover-qa/README.md)

---

## License

MIT License — see [`LICENSE`](LICENSE).
