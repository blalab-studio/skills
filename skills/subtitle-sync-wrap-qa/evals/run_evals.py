#!/usr/bin/env python3
"""Exercise the installed CLI through files and process exit codes."""
from collections import Counter
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
AUDIT = HERE.parent / "scripts" / "audit_subtitles.py"


def run_case(case, work):
    work.mkdir()
    source = work / ("input." + case["extension"])
    raw = case["input"]
    if case["extension"] == "json":
        raw = json.dumps(raw)
    original = raw.encode("utf-8")
    source.write_bytes(original)
    args = list(case["args"])
    if "layout" in case:
        (work / "layout.json").write_text(json.dumps(case["layout"]), encoding="utf-8")
        args.extend(["--layout-json", "layout.json"])
    proc = subprocess.run([sys.executable, "-B", str(AUDIT), "--input", source.name,
                           "--format", "json", *args], cwd=work, capture_output=True,
                          encoding="utf-8", timeout=15)
    if proc.returncode != case["exit"]:
        raise ValueError(f"expected exit {case['exit']}, got {proc.returncode}: {proc.stderr or proc.stdout}")
    if proc.returncode != 2:
        report = json.loads(proc.stdout)
        findings = report["findings"]
        actual = Counter(item["code"] for item in findings)
        if actual != Counter(case["codes"]) or report["error_count"] != len(findings):
            raise ValueError(f"unexpected findings {actual}")
        if report["status"] != ("FAIL" if findings else "PASS"):
            raise ValueError("incorrect status")
        for item in findings:
            if item["severity"] != "error" or not item["fix_hint"] or not item["message"]:
                raise ValueError("incomplete finding")
            layout = item["code"].startswith("safe_zone_")
            if any((item[key] is None) != layout for key in ("cue_id", "start", "end")):
                raise ValueError("incorrect cue location")
        if "message" in case and not any(case["message"] in item["message"] for item in findings):
            raise ValueError("incorrect measurement")
    if source.read_bytes() != original:
        raise ValueError("source changed")
    out = work / "out.srt"
    if "sidecar" in case:
        if out.read_bytes() != case["sidecar"].encode("utf-8"):
            raise ValueError("incorrect sidecar bytes")
    elif out.exists():
        raise ValueError("unexpected sidecar")


def main():
    cases = json.loads((HERE / "evals.json").read_text(encoding="utf-8"))["cases"]
    failures = 0
    with tempfile.TemporaryDirectory(prefix="subtitle-evals-") as directory:
        for case in cases:
            try:
                run_case(case, Path(directory) / case["id"])
                print(f"PASS {case['id']}")
            except (OSError, KeyError, ValueError, subprocess.TimeoutExpired) as exc:
                failures += 1
                print(f"FAIL {case['id']}: {exc}")
    print(f"{len(cases) - failures}/{len(cases)} passed")
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
