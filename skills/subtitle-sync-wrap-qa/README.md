# Subtitle Sync & Wrap QA

A caption can fit in two lines and still disappear too quickly to read. Audit a Short's subtitle file before rendering, then use the cue IDs and timestamps to find the edits in your timeline.

| Check | What the report shows |
| --- | --- |
| Timing | Overlap in milliseconds, reversed or short cues, ordering and target overruns |
| Reading speed | Measured CJK or Latin characters per second against the selected limit |
| Glyph hygiene | Math minus, invisible spacing and joiners, replacement glyphs and controls |
| Line breaks | Excess lines, estimated line width and short trailing fragments |
| Caption placement | Top, side and bottom margin violations for a supplied 9:16 or 4:5 box |

## Quick start

Extract the skill, open a terminal in its folder and run

```sh
python3 scripts/audit_subtitles.py --input captions.srt --duration 42
python3 scripts/audit_subtitles.py --input captions.vtt --aspect 4:5 --layout-json layout.json --format json
python3 scripts/audit_subtitles.py --input cues.json --export-srt captions.clean.srt
python3 evals/run_evals.py
```

Python 3.9+ and its standard library handle the audit and export. For the exact container duration, add `--video short.mp4` with `ffprobe` on PATH. Exit 0 is a pass, 1 reports caption findings, and 2 reports an input or usage problem.

## Free MIT edition and Pro roadmap

All five checks, machine-readable reports, the installer, tests and SRT export are included under the [MIT License](LICENSE). Batch review across a series of Shorts is a possible Pro direction. This release contains the single-file audit.

See [Start here](START-HERE.txt) for installation and [Thresholds and rules](references/thresholds-and-rules.md) for cutoffs, supported formats and layout limits.
