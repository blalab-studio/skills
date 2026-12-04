#!/usr/bin/env python3
"""Check the caption audit runtime without installing anything."""
import argparse
import json
import shutil
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args()
    try:
        utf8 = "字幕".encode("utf-8").decode("utf-8") == "字幕"
    except (UnicodeError, LookupError):
        utf8 = False
    ready = sys.version_info >= (3, 9) and utf8
    probe = shutil.which("ffprobe") is not None
    report = dict(ready=ready, python=sys.version.split()[0], utf8=utf8, ffprobe=probe)
    if args.format == "json":
        print(json.dumps(report))
    else:
        print(f"{'READY' if ready else 'UNAVAILABLE'} | Python {report['python']} | UTF-8 {utf8}")
        print(f"ffprobe {'available' if probe else 'missing'} (needed only for --video)")
    return 0 if ready else 2


if __name__ == "__main__":
    raise SystemExit(main())
