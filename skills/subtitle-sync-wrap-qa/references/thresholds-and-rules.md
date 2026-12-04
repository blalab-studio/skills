# Thresholds and rules

## Input

Read UTF-8, optionally with a file-leading BOM. SRT uses blank-separated cue blocks. WebVTT starts with a WEBVTT header and a blank line. Cue identifiers are optional. VTT NOTE, STYLE and REGION blocks and positioning settings are skipped. Supported inline SRT styling (b, i, u, font) and common VTT tags and inline timestamps are stripped. VTT entities are decoded. Use a layout JSON for positional checks. A sidecar is a plain-text caption track without styling or positioning metadata.

JSON accepts a list or an object with a `cues` list. Supply a nonempty string for `text`, with LF separating lines. An optional integer or string `id` defaults to the one-based cue position. Numeric `start` and `end` are seconds. A pair of `start_ms` and `end_ms` is milliseconds and takes precedence. An empty track, missing field or blank payload line is an input error.

```json
{"cues":[{"id":"intro","start_ms":250,"end_ms":2500,"text":"先聽人聲，再調音量。"}]}
```

## Timing and speed

Compare cues in file order. A negative start and an end at or before the start are errors. A positive duration under 0.35 s is a flash. A start before the previous start is out of order. A start before the previous end triggers overlap, measured as previous end minus current start. Touching ends are valid. A cue may extend up to 0.05 s past the target. Without a duration or video, there is no end-of-video test.

For positive spans, divide the reading units by cue duration in seconds. With Han ideographs, kana, Hangul or Bopomofo letters, count each such letter once and each ASCII alphanumeric word as 1.2. Internal apostrophes and hyphens join word segments. Punctuation and whitespace do not add CJK units. Otherwise count visible non-space characters including punctuation, excluding Unicode control/format and combining mark categories. Defaults are 9.5 CJK CPS and 20.0 Latin CPS. Compare before rounding the displayed rate. Equality passes.

## Glyphs and line breaks

Report each risk once per cue. U+2212 is a risky math minus. U+200B, U+FEFF inside text, U+200C, U+200D and U+00A0 flag invisible spacing or joiners. U+FFFD flags replacement. Unicode Cc characters other than a line break flag controls, including tabs. A glyph finding is a cue to inspect the font and context.

Allow two lines by default. Each East Asian wide or fullwidth character contributes 1.00 unit. Other characters, including ASCII spaces, contribute 0.52. Unicode C and M categories contribute zero. Width limits are 16 (9:16), 20 (4:5) and 28 (16:9). Equality passes.

On line two onwards, check for an orphan when the previous line uses at least half the active width limit. Flag a single CJK letter with optional punctuation, or one ASCII word with at most three alphanumeric characters. Terminal punctuation in `界。` therefore does not hide the orphan. Short stacked labels below the previous-line threshold pass.

## Geometry

Provide positive `canvas_width` and `canvas_height` in pixels, and `caption_box` with top-left `x`, `y` and positive `width`, `height`. Use the enclosing box for the caption block you want checked. The selected output aspect determines the rules.

| Aspect | Allowed x range | Allowed y range |
| --- | --- | --- |
| 9:16 | 7% to 93% | 12% to 80% |
| 4:5 | 6% to 94% | 6% to 94% |
| 16:9 | No preset | No preset |

All four edges must lie on or inside the limits. Each violated side group, top or bottom creates one layout-level finding with null cue ID and timestamps. An omitted layout or 16:9 preset reports safe zone skipped. These are editorial presets for a static box. Confirm the final frame and platform controls on the target device.
