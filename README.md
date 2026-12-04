# BLAlab Studio — Open-Source Agent Skills

Local Agent Skills for short-form video creators, Remotion / HyperFrames builders, and AI-assisted media pipelines.

Built on the open [`agentskills.io`](https://agentskills.io) standard — works with **Codex CLI/App**, **Antigravity**, **Cursor**, **Gemini CLI**, and **OpenCode**.

---

## Available Skills

### 1. `media-audio-cover-qa` (Free · MIT · v1.1.0)

Deterministic pre-publish audio and cover safe-zone QA gate built strictly on **Python 3.10+ stdlib + FFmpeg/ffprobe** (zero `pip` packages, zero Node dependencies).

**What it catches before you publish:**
- **Broadcast Loudness & Peak**: Measures integrated loudness (`-16.0 LUFS` default) and true peak (`<= -1.0 dBTP`) via FFmpeg `loudnorm`.
- **TTS Synthesis Whistles**: Pure-Python Hann-windowed DFT scans decoded 48 kHz mono PCM for stationary `4800 Hz` and `9600 Hz` TTS whistles.
- **Master WAV Sync & Pause Floor**: Optional `--master` check verifies duration drift (`<= 50 ms`), Pearson waveform correlation (`>= 0.99`), and pause noise floor (`<= -50 dBFS`).
- **Cover safe zones.** On `9:16` covers, checks the iPhone `9:19.55` bezel safe area and the `3:4` discovery-feed center crop. On `4:5` covers, checks a 6% outer margin. The audit can skip blank intro frames (`--timestamp auto`), ignore subtle grid or paper backgrounds, and render a PNG guide (`--overlay-out`).

#### Install via CLI (`skills.sh`)

```bash
npx skills add blalab-studio/skills --skill media-audio-cover-qa
```

#### Install Without Terminal (Non-Coders / Video Creators)

1. Download and unzip **`media-audio-cover-qa.zip`** from the [v1.1.0 release](https://github.com/blalab-studio/skills/releases/tag/v1.1.0).
2. Open `START-HERE.txt` or drag the unzipped `media-audio-cover-qa` folder into Codex App, Antigravity, Cursor, Gemini CLI, or OpenCode and paste:
   > `Install the media-audio-cover-qa skill from this folder by running installers/install.py, then tell me if my computer is ready.`

Full documentation & thresholds: [`skills/media-audio-cover-qa/README.md`](skills/media-audio-cover-qa/README.md)

---

### 2. `subtitle-sync-wrap-qa` (Free · MIT · v1.0.0)

Check an SRT, WebVTT or JSON caption file before rendering a Short. The report gives the cue ID and time range for each subtitle that needs an edit.

- **Timing and reading speed.** Flags overlapping subtitles, zero-duration cues and cues that disappear too quickly to read. A zero-gap cut passes when one cue starts exactly as the previous cue ends.
- **Missing-glyph risks.** Flags characters that may render as an empty box ("tofu"), such as the non-ASCII math minus (`U+2212`). It also identifies replacement characters and invisible spacing.
- **Mobile line wrapping.** Estimates line width for the selected aspect ratio and flags overflow, too many lines and short fragments left on the next line.
- **Vertical safe zones.** Supply the canvas dimensions and caption box from your editor to check for clipping near the bottom HUD on `9:16` and `4:5` videos. The report identifies which edge crosses a margin.

After correcting any flagged cues, use `--export-srt captions.clean.srt` to save a separate UTF-8 SRT. The export preserves dialogue words and line breaks, renumbers cues and rounds timestamps to milliseconds.

The audit and SRT export use only the **Python 3.9+ standard library**, with zero external packages. Supply the runtime with `--duration`, or use the optional `--video` lookup if you have `ffprobe`.

#### Install via CLI

```bash
npx skills add blalab-studio/skills --skill subtitle-sync-wrap-qa
```

#### Install without a terminal

1. Download **`subtitle-sync-wrap-qa.zip`** from the [Subtitle Sync & Wrap QA v1.0.0 release](https://github.com/blalab-studio/skills/releases/tag/subtitle-sync-wrap-qa-v1.0.0).
2. Unzip it and open [`START-HERE.txt`](skills/subtitle-sync-wrap-qa/START-HERE.txt).
3. Open your project in Codex, Antigravity, Cursor, Gemini CLI or OpenCode. Drag the extracted `subtitle-sync-wrap-qa` folder into the conversation. In a terminal chat, paste its quoted path. Then send this prompt.

   > Run installers/install.py from this folder and show the preflight result.

4. Drop your captions into the chat. For a 42-second Short, the example prompt is below. Adjust the runtime and aspect for your own cut.

   > Check these captions for a 42-second 9:16 Short. Show each cue I need to review. If everything passes, export captions.clean.srt.

For accepted formats, layout examples and thresholds, see the [subtitle skill README](skills/subtitle-sync-wrap-qa/README.md).

---

## License

MIT License — see [`LICENSE`](LICENSE).
