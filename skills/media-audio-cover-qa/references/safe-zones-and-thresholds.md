# Safe Zones & QA Thresholds Reference

## 1. Audio QA Thresholds (`scripts/audit_audio.py`)

| Check | Default Threshold | Notes |
| :--- | :--- | :--- |
| Integrated Loudness | `-16.0 LUFS` (`±2.0 LUFS`) | Fails immediately if `< -35.0 LUFS` (silent/near-silent track). |
| True Peak Ceiling | `<= -1.0 dBTP` | Measured via FFmpeg `loudnorm` pass (`TP=-1.0:LRA=11`). |
| TTS Whistle Scan (`4800 Hz`, `9600 Hz`) | Center `> -50 dBFS` and `> 14 dB` above `±150 Hz` sidebands | 40 ms Hann-windowed DFT on 48 kHz mono PCM; fails if continuous run `>= 600 ms` or `>= 3` bursts `>= 120 ms`. Optional `--cues` ignores non-speech spans. |
| Master Duration Drift (`--master`) | `<= 50 ms` | Compares rendered audio stream duration against master WAV. |
| Master Waveform Correlation (`--master`) | `Pearson r >= 0.99` | Verifies codec/mux pipeline did not corrupt phase, timing, or audio content. |
| Pause Noise Floor (`--master`) | `<= -50 dBFS` | Checks inner 60% of decoded pause windows where master amplitude `<= 3`. |

---

## 2. Cover Safe-Zone Geometry (`scripts/audit_cover.py`)

### 9:16 Vertical Shorts (`1080x1920` canonical)

| Zone | Normalized X | Normalized Y | `1080x1920` Pixels | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| **iPhone `9:19.55` Bezel Safe** | `11.85% – 88.15%` | `7.30% – 90.60%` | `x: 128..952`, `y: 140..1740` | Avoids side bezel crop, Dynamic Island/notch, and bottom home indicator. |
| **Platform `3:4` Feed Crop** | `0.00% – 100.00%` | `12.50% – 87.50%` | `x: 0..1080`, `y: 240..1680` | Preserves headlines/subjects in centered `3:4` discovery feed thumbnails. |
| **Combined Core Safe Zone** | `11.85% – 88.15%` | `12.50% – 87.50%` | `x: 128..952`, `y: 240..1680` | Required safe interior for all `title`, `subtitle`, and `subject` boxes. |

### 4:5 Feed Portrait (`1080x1350` canonical)

| Zone | Normalized X | Normalized Y | `1080x1350` Pixels | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| **6% Outer Safe Margin** | `6.00% – 94.00%` | `6.00% – 94.00%` | `x: 65..1015`, `y: 81..1269` | Protects foreground text and subjects from feed card edge clipping. |

---

## 3. `--layout-json` Schema (Mode A)

```json
{
  "boxes": [
    {"label": "main_title", "role": "title", "x": 180, "y": 320, "w": 720, "h": 140},
    {"label": "hero_card", "role": "subject", "x": 180, "y": 500, "w": 720, "h": 920},
    {"label": "corner_mark", "role": "watermark", "x": 160, "y": 160, "w": 120, "h": 40}
  ]
}
```

- **Strict roles (`title`, `subtitle`, `subject`)**: Any overflow beyond the Combined Core Safe Zone triggers Exit `1` with exact pixel overflow deltas (`left_px`, `right_px`, `top_px`, `bottom_px`).
- **Non-blocking role (`watermark`)**: Emits a warning if placed outside core safe margins.
- **Coordinates**: Automatically detects pixel coordinates or normalized `[0.0..1.0]` values (or force with `"coord_mode": "pixels"` / `"normalized"`).

---

## 4. Pixel Edge-Band Scan (Mode B) & Overlay Legend

When `--layout-json` is omitted, `audit_cover.py` decodes the target frame as raw `rgb24` via `ffmpeg` and scans the four danger strips (`top_danger`, `bottom_danger`, `left_danger`, `right_danger`):

- For video inputs with `--timestamp auto` (default), if frame `t=0.0s` has a blank fade-in interior (`core_stats.edge_density < 0.020`), `audit_cover.py` probes `0.5s`, `1.0s`, `1.5s`, `2.0s` and audits the first visible cover frame (or pass `--timestamp <seconds>` explicitly).
- Smooth solid, gradient, or subtle grid/paper backgrounds (`RGB step delta < 48`) pass cleanly without false margin failures.
- Sharp foreground text strokes, badges, or UI card borders (`RGB step delta >= 48`) in danger strips fail (`edge_density >= 0.0035` or `peak_band_edge_density >= 0.012`).
- **`--overlay-out <guide.png>`** draws:
  - **Red**: Outer `9:19.55` bezel danger zone (or `4:5` `6%` outer edge)
  - **Amber**: `3:4` discovery feed top/bottom crop lines
  - **Green**: Safe core interior for foreground typography and subjects
