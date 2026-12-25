#!/usr/bin/env python3
"""Claude Code statusLine tap for Herdr `harness-usage`.

Reads the official Claude Code statusLine JSON from stdin, atomically writes
only `rate_limits` (5-hour and 7-day percentages + reset timestamps) and
`updated_at` to ~/.cache/herdr-harness-usage/claude-rate-limits.json, and
emits a subtle, compact status line (or nothing when rate limits aren't ready).
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

CACHE_PATH = Path.home() / ".cache" / "herdr-harness-usage" / "claude-rate-limits.json"


def main() -> None:
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return

    rl = payload.get("rate_limits")
    if isinstance(rl, dict) and (rl.get("five_hour") or rl.get("seven_day")):
        try:
            CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
            out = {
                "updated_at": int(time.time()),
                "rate_limits": {
                    k: rl[k] for k in ("five_hour", "seven_day") if isinstance(rl.get(k), dict)
                },
            }
            tmp = CACHE_PATH.with_suffix(".tmp")
            tmp.write_text(json.dumps(out), encoding="utf-8")
            tmp.replace(CACHE_PATH)
        except OSError:
            pass

    parts = []
    if isinstance(rl, dict):
        fh = rl.get("five_hour")
        sd = rl.get("seven_day")
        if isinstance(fh, dict) and fh.get("used_percentage") is not None:
            parts.append(f"5h {round(float(fh['used_percentage']))}%")
        if isinstance(sd, dict) and sd.get("used_percentage") is not None:
            parts.append(f"7d {round(float(sd['used_percentage']))}%")
    if parts:
        sys.stdout.write(" · ".join(parts))


if __name__ == "__main__":
    main()
