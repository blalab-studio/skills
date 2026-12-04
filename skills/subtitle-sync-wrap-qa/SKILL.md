---
name: subtitle-sync-wrap-qa
description: Audit SRT, WebVTT or JSON subtitle cues before video export. Use for timing conflicts, fast bilingual captions, risky glyphs, awkward line breaks or checking a known caption box against portrait safe zones.
---

# Subtitle Sync & Wrap QA

Run the commands from this skill's folder. Quote paths containing spaces. The MIT tool inspects captions, reports findings and exports a clean UTF-8 SRT sidecar. It does not rewrite your script.

## Audit a cut

```sh
python3 scripts/preflight.py --format json
python3 scripts/audit_subtitles.py --input captions.srt --aspect 9:16 --duration 42.0 --layout-json layout.json --format json
```

Use the aspect of the final delivery. Supply the caption box in canvas pixels, with the origin at top left. For example, this box clears the 9:16 margins on a 1080 by 1920 frame.

```json
{"canvas_width":1080,"canvas_height":1920,"caption_box":{"x":100,"y":1340,"width":880,"height":124}}
```

To measure the container duration and export on a pass, run

```sh
python3 scripts/audit_subtitles.py --input captions.vtt --video short.mp4 --aspect 4:5 --layout-json layout.json --export-srt captions.clean.srt
```

To use editorial limits for a horizontal cut, run

```sh
python3 scripts/audit_subtitles.py --input cues.json --aspect 16:9 --max-lines 2 --max-cjk-cps 9.5 --max-en-cps 20 --max-width 28 --format json
```

## Report and handoff

- Exit 0 means the checks that ran passed. State the cue count, duration used and whether the safe zone was checked. Supply `--duration` for a target length or `--video` for a probed duration. With both, the shorter bound applies.
- Exit 1 means editorial review is needed. Give the cue ID, time range, measured issue and fix hint. A layout finding applies to the full frame. Let the editor choose wording and timing, then rerun on the revised input.
- Exit 2 means the invocation, input or export failed. Read stderr before interpreting any existing sidecar.
- Choose a separate `.srt` output path. A passing export renumbers cues, rounds timestamps to milliseconds and preserves plain wording and line breaks. An explicit `--force-export` with `--export-srt` also exports representable failed cues and retains exit 1. Export replaces an existing sidecar only when it writes.
- Check font rendering, actual line breaks, platform overlays and alignment with speech in the final player. The tool uses text metrics and supplied geometry. It does not listen to audio or measure rendered pixels.

For accepted input shapes, width units, cutoffs and equality rules, read [Thresholds and rules](references/thresholds-and-rules.md).
