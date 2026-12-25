#!/usr/bin/env python3
"""Multi-harness usage collector for the Herdr `harness-usage` mod.

Reads local session telemetry and official quota signals across:
  - Claude Code: ~/.claude/projects/**/*.jsonl + optional official statusLine tap
  - OpenAI Codex: ~/.codex/sessions/**/*.jsonl (token_count + rate_limits)
  - Google Antigravity: `agy usage --json` (cached 90s) + ~/.gemini/antigravity-cli/brain/

Outputs aggregate metrics only: no prompts, file paths, conversation IDs, or
credentials are ever read from keychains or emitted.
"""
from __future__ import annotations

import argparse
import datetime
import glob
import json
import os
import shutil
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

CACHE_DIR = Path.home() / ".cache" / "herdr-harness-usage"
AGY_USAGE_CACHE = CACHE_DIR / "agy-usage.json"
CLAUDE_QUOTA_CACHE = CACHE_DIR / "claude-rate-limits.json"
AGY_CACHE_TTL_SECONDS = 90

# Reference API rates in USD per 1,000,000 tokens (checked 2026-12-25).
# Used strictly for API-equivalent benchmarking; unknown/newer models still
# count toward requests, tokens, and cache hit %.
# Claude: (fresh_input, write_5m, write_1h, cache_read, output)
CLAUDE_RATE_RULES: Tuple[Tuple[Tuple[str, ...], Tuple[float, float, float, float, float]], ...] = (
    (("fable",), (8.00, 10.00, 16.00, 0.20, 40.00)),
    (("opus-4-1", "opus-4-0", "opus-4.1", "opus-4.0"), (15.00, 18.75, 30.00, 1.50, 75.00)),
    (("opus-4-5", "opus-4-6", "opus-4.5", "opus-4.6"), (5.00, 6.25, 10.00, 0.50, 25.00)),
    (("opus",), (4.00, 5.00, 8.00, 0.20, 20.00)),
    (("sonnet-4", "sonnet-3"), (3.00, 3.75, 6.00, 0.30, 15.00)),
    (("sonnet",), (2.00, 2.50, 4.00, 0.10, 10.00)),
    (("haiku-4-5", "haiku-4.5"), (1.00, 1.25, 2.00, 0.10, 5.00)),
    (("haiku-3-5", "haiku-3.5"), (0.80, 1.00, 1.60, 0.08, 4.00)),
    (("haiku",), (0.10, 0.125, 0.20, 0.01, 0.50)),
)

# Codex / OpenAI: (fresh_input, cache_read, output)
CODEX_RATE_RULES: Tuple[Tuple[Tuple[str, ...], Tuple[float, float, float]], ...] = (
    (("astra",), (8.00, 0.40, 40.00)),
    (("sol",), (2.00, 0.10, 10.00)),
    (("terra",), (1.00, 0.05, 5.00)),
    (("o4-mini",), (1.10, 0.275, 4.40)),
    (("o3-mini",), (1.10, 0.55, 4.40)),
    (("o3",), (2.00, 0.50, 8.00)),
    (("gpt-5", "codex"), (1.25, 0.125, 10.00)),
    (("mini",), (0.25, 0.025, 2.00)),
)

# Antigravity / Google: (fresh_input, cache_read, output)
AGY_RATE_RULES: Tuple[Tuple[Tuple[str, ...], Tuple[float, float, float]], ...] = (
    (("carbon",), (4.00, 0.20, 20.00)),
    (("neon",), (3.00, 0.15, 15.00)),
    (("helium", "hydrogen"), (1.50, 0.075, 7.50)),
    (("flash",), (0.30, 0.03, 2.50)),
    (("pro",), (1.25, 0.125, 10.00)),
)

WINDOWS = (
    ("5h", 5 * 3600),
    ("24h", 24 * 3600),
    ("7d", 7 * 86400),
)


def parse_iso_ts(raw: Any) -> Optional[float]:
    if isinstance(raw, (int, float)):
        return float(raw)
    if not isinstance(raw, str) or not raw:
        return None
    s = raw.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.timestamp()
    except ValueError:
        return None


def find_cli(name: str) -> Optional[str]:
    found = shutil.which(name)
    if found:
        return found
    candidate = Path.home() / ".local" / "bin" / name
    if candidate.exists():
        return str(candidate)
    return None


def empty_bucket() -> Dict[str, Any]:
    return {
        "requests": 0,
        "fresh_input": 0,
        "cache_write": 0,
        "cache_read": 0,
        "output": 0,
        "usd": 0.0,
        "no_cache_usd": 0.0,
    }


def finalize_bucket(b: Dict[str, Any]) -> Dict[str, Any]:
    total_in = b["fresh_input"] + b["cache_write"] + b["cache_read"]
    cache_hit_pct = round((b["cache_read"] / total_in) * 100.0, 1) if total_in > 0 else None
    usd = round(b["usd"], 2)
    no_cache = round(b["no_cache_usd"], 2)
    return {
        "requests": b["requests"],
        "fresh_input": b["fresh_input"],
        "cache_write": b["cache_write"],
        "cache_read": b["cache_read"],
        "output": b["output"],
        "total_tokens": total_in + b["output"],
        "cache_hit_pct": cache_hit_pct,
        "usd": usd,
        "no_cache_usd": no_cache,
        "cache_saved_usd": round(max(0.0, no_cache - usd), 2),
    }


def aggregate_events(
    events: List[Dict[str, Any]], now: float
) -> Tuple[Dict[str, Dict[str, Any]], List[Dict[str, Any]]]:
    buckets = {label: empty_bucket() for label, _ in WINDOWS}
    model_stats: Dict[str, Dict[str, Any]] = defaultdict(
        lambda: {"requests": 0, "usd": 0.0, "tokens": 0}
    )

    for ev in events:
        ts = ev["ts"]
        age = now - ts
        if age < -300:
            continue
        for label, span in WINDOWS:
            if age <= span:
                b = buckets[label]
                b["requests"] += 1
                b["fresh_input"] += ev["fresh"]
                b["cache_write"] += ev["write"]
                b["cache_read"] += ev["cached"]
                b["output"] += ev["out"]
                b["usd"] += ev["usd"]
                b["no_cache_usd"] += ev["no_cache_usd"]
        if age <= 7 * 86400:
            ms = model_stats[ev["model"]]
            ms["requests"] += 1
            ms["usd"] += ev["usd"]
            ms["tokens"] += ev["fresh"] + ev["write"] + ev["cached"] + ev["out"]

    final_windows = {label: finalize_bucket(buckets[label]) for label, _ in WINDOWS}
    tot_usd = sum(m["usd"] for m in model_stats.values())
    tot_tokens = sum(m["tokens"] for m in model_stats.values())
    models_7d = []
    for name, m in sorted(
        model_stats.items(), key=lambda kv: (kv[1]["usd"], kv[1]["tokens"]), reverse=True
    ):
        if tot_usd > 0:
            share = round((m["usd"] / tot_usd) * 100.0, 1)
        elif tot_tokens > 0:
            share = round((m["tokens"] / tot_tokens) * 100.0, 1)
        else:
            share = 0.0
        models_7d.append(
            {
                "model": name,
                "requests": m["requests"],
                "usd": round(m["usd"], 2),
                "tokens": m["tokens"],
                "share_pct": share,
            }
        )
    return final_windows, models_7d


def normalize_quota_window(
    used_pct: Optional[float], resets_at: Optional[float], now: float
) -> Optional[Dict[str, Any]]:
    if used_pct is None:
        return None
    reset_passed = resets_at is not None and resets_at <= now
    effective_used = 0.0 if reset_passed else max(0.0, min(100.0, round(float(used_pct), 1)))
    return {
        "used_pct": effective_used,
        "remaining_pct": round(max(0.0, 100.0 - effective_used), 1),
        "resets_at": int(resets_at) if resets_at is not None else None,
        "reset_passed": reset_passed,
    }


def classify_claude_model(raw: str) -> Tuple[str, Optional[Tuple[float, float, float, float, float]]]:
    low = (raw or "").lower()
    parts = low.replace("claude-", "").split("-")
    if len(parts) >= 3 and parts[1].isdigit() and parts[2].isdigit():
        label = f"{parts[0]}-{parts[1]}.{parts[2]}"
    else:
        label = low.replace("claude-", "") or "unknown"

    for needles, rate in CLAUDE_RATE_RULES:
        if any(n in low for n in needles):
            return label, rate
    return label, None


def collect_claude(now: float, _force_refresh: bool = False) -> Dict[str, Any]:
    cutoff = now - 7 * 86400 - 3600
    events: List[Dict[str, Any]] = []
    projects_dir = Path.home() / ".claude" / "projects"

    if projects_dir.exists():
        for path in glob.glob(str(projects_dir / "**" / "*.jsonl"), recursive=True):
            try:
                if os.path.getmtime(path) < cutoff:
                    continue
            except OSError:
                continue
            reqs: Dict[str, Dict[str, Any]] = {}
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as f:
                    for line in f:
                        if '"usage"' not in line:
                            continue
                        try:
                            d = json.loads(line)
                        except ValueError:
                            continue
                        if d.get("type") != "assistant":
                            continue
                        msg = d.get("message")
                        if not isinstance(msg, dict):
                            continue
                        u = msg.get("usage")
                        if not isinstance(u, dict):
                            continue
                        raw_model = msg.get("model") or ""
                        if raw_model == "<synthetic>":
                            continue
                        label, rates = classify_claude_model(raw_model)
                        ts = parse_iso_ts(d.get("timestamp"))
                        if ts is None or ts < cutoff:
                            continue
                        key = msg.get("id") or f"{path}:{ts}"
                        cc = u.get("cache_creation") or {}
                        total_w = int(u.get("cache_creation_input_tokens") or 0)
                        w1 = int(cc.get("ephemeral_1h_input_tokens") or 0)
                        w5 = max(0, total_w - w1)
                        fresh = int(u.get("input_tokens") or 0)
                        cached = int(u.get("cache_read_input_tokens") or 0)
                        out = int(u.get("output_tokens") or 0)
                        old = reqs.get(key)
                        if old is not None:
                            out = max(out, old["out"])
                        reqs[key] = {
                            "ts": ts,
                            "model": label,
                            "rates": rates,
                            "is_haiku_5": "haiku-5" in label,
                            "fresh": fresh,
                            "w5": w5,
                            "w1": w1,
                            "cached": cached,
                            "out": out,
                        }
            except OSError:
                continue

            for r in reqs.values():
                ctx = r["fresh"] + r["w5"] + r["w1"] + r["cached"]
                if r["rates"] is not None:
                    p_in, p_w5, p_w1, p_cr, p_out = r["rates"]
                    mult = 5.0 if (r["is_haiku_5"] and ctx > 100_000) else 1.0
                    usd = (
                        (
                            r["fresh"] * p_in
                            + r["w5"] * p_w5
                            + r["w1"] * p_w1
                            + r["cached"] * p_cr
                            + r["out"] * p_out
                        )
                        / 1e6
                        * mult
                    )
                    no_cache_usd = (ctx * p_in + r["out"] * p_out) / 1e6 * mult
                else:
                    usd = 0.0
                    no_cache_usd = 0.0
                events.append(
                    {
                        "ts": r["ts"],
                        "model": r["model"],
                        "fresh": r["fresh"],
                        "write": r["w5"] + r["w1"],
                        "cached": r["cached"],
                        "out": r["out"],
                        "usd": usd,
                        "no_cache_usd": no_cache_usd,
                    }
                )

    windows, models_7d = aggregate_events(events, now)

    tap_enabled = False
    settings_path = Path.home() / ".claude" / "settings.json"
    if settings_path.exists():
        try:
            cs = json.loads(settings_path.read_text(encoding="utf-8"))
            sl = cs.get("statusLine") or {}
            tap_enabled = "claude_statusline_tap.py" in str(sl.get("command") or "")
        except (OSError, ValueError):
            pass

    quota: Dict[str, Any] = {
        "source": "none",
        "five_hour": None,
        "weekly": None,
        "updated_at": None,
        "note": (
            "Tap enabled — waiting for next Claude response"
            if tap_enabled
            else "Enable statusLine tap for live %"
        ),
    }
    if CLAUDE_QUOTA_CACHE.exists():
        try:
            qdata = json.loads(CLAUDE_QUOTA_CACHE.read_text(encoding="utf-8"))
            rl = qdata.get("rate_limits") or {}
            fh = rl.get("five_hour") or {}
            sd = rl.get("seven_day") or {}
            five_h = normalize_quota_window(
                fh.get("used_percentage"), parse_iso_ts(fh.get("resets_at")), now
            )
            weekly = normalize_quota_window(
                sd.get("used_percentage"), parse_iso_ts(sd.get("resets_at")), now
            )
            if five_h is not None or weekly is not None:
                quota = {
                    "source": "statusline",
                    "five_hour": five_h,
                    "weekly": weekly,
                    "updated_at": qdata.get("updated_at"),
                    "note": None,
                }
        except (OSError, ValueError):
            pass

    present = bool(
        windows["7d"]["requests"] > 0
        or quota["five_hour"] is not None
        or find_cli("claude")
        or projects_dir.exists()
    )

    return {
        "id": "claude",
        "name": "Claude Code",
        "short": "Claude",
        "icon": "icons/claude.svg",
        "present": present,
        "quota": quota,
        "windows": windows,
        "models_7d": models_7d,
    }


def classify_codex_model(raw: str) -> Tuple[str, Optional[Tuple[float, float, float]]]:
    low = (raw or "").lower()
    for needles, rate in CODEX_RATE_RULES:
        if any(n in low for n in needles):
            return low or needles[0], rate
    return low or "unknown", None


def collect_codex(now: float, _force_refresh: bool = False) -> Dict[str, Any]:
    cutoff = now - 7 * 86400 - 3600
    events: List[Dict[str, Any]] = []
    latest_rl: Optional[Tuple[float, Dict[str, Any]]] = None
    sessions_dir = Path.home() / ".codex" / "sessions"

    if sessions_dir.exists():
        for path in glob.glob(str(sessions_dir / "**" / "*.jsonl"), recursive=True):
            try:
                if os.path.getmtime(path) < cutoff:
                    continue
            except OSError:
                continue
            current_model = "gpt-6.2-sol"
            prev_total = 0
            prev_in = 0
            prev_cached = 0
            prev_out = 0
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as f:
                    for line in f:
                        if '"token_count"' not in line and '"turn_context"' not in line:
                            continue
                        try:
                            d = json.loads(line)
                        except ValueError:
                            continue
                        t = d.get("type")
                        pl = d.get("payload")
                        if not isinstance(pl, dict):
                            continue
                        if t == "turn_context" and pl.get("model"):
                            current_model = str(pl["model"])
                            continue
                        if t != "event_msg" or pl.get("type") != "token_count":
                            continue
                        ts = parse_iso_ts(d.get("timestamp"))
                        if ts is None:
                            continue

                        rl = pl.get("rate_limits")
                        if isinstance(rl, dict) and (rl.get("primary") or rl.get("secondary")):
                            if latest_rl is None or ts >= latest_rl[0]:
                                latest_rl = (ts, rl)

                        info = pl.get("info") or {}
                        tot = info.get("total_token_usage") or {}
                        t_all = int(tot.get("total_tokens") or 0)
                        if t_all <= prev_total:
                            continue
                        t_in = int(tot.get("input_tokens") or 0)
                        t_cached = int(tot.get("cached_input_tokens") or 0)
                        t_out = int(tot.get("output_tokens") or 0)

                        if ts < cutoff:
                            prev_total = t_all
                            prev_in = t_in
                            prev_cached = t_cached
                            prev_out = t_out
                            continue

                        d_in = max(0, t_in - prev_in)
                        d_cached = max(0, min(d_in, t_cached - prev_cached))
                        d_fresh = max(0, d_in - d_cached)
                        d_out = max(0, t_out - prev_out)

                        prev_total = t_all
                        prev_in = t_in
                        prev_cached = t_cached
                        prev_out = t_out

                        if d_in == 0 and d_out == 0:
                            continue

                        label, rates = classify_codex_model(current_model)
                        if rates is not None:
                            p_in, p_cr, p_out = rates
                            usd = (d_fresh * p_in + d_cached * p_cr + d_out * p_out) / 1e6
                            no_cache_usd = (d_in * p_in + d_out * p_out) / 1e6
                        else:
                            usd = 0.0
                            no_cache_usd = 0.0
                        events.append(
                            {
                                "ts": ts,
                                "model": label,
                                "fresh": d_fresh,
                                "write": 0,
                                "cached": d_cached,
                                "out": d_out,
                                "usd": usd,
                                "no_cache_usd": no_cache_usd,
                            }
                        )
            except OSError:
                continue

    windows, models_7d = aggregate_events(events, now)

    quota: Dict[str, Any] = {
        "source": "none",
        "five_hour": None,
        "weekly": None,
        "updated_at": None,
        "plan": None,
        "note": "Run Codex once to populate local rate limits",
    }
    if latest_rl is not None:
        rl_ts, rl = latest_rl
        pri = rl.get("primary") or {}
        sec = rl.get("secondary") or {}
        five_h = normalize_quota_window(
            pri.get("used_percent"), parse_iso_ts(pri.get("resets_at")), now
        )
        weekly = normalize_quota_window(
            sec.get("used_percent"), parse_iso_ts(sec.get("resets_at")), now
        )
        quota = {
            "source": "session_log",
            "five_hour": five_h,
            "weekly": weekly,
            "updated_at": int(rl_ts),
            "plan": rl.get("plan_type"),
            "note": None,
        }

    present = bool(
        windows["7d"]["requests"] > 0
        or quota["five_hour"] is not None
        or find_cli("codex")
        or sessions_dir.exists()
    )

    return {
        "id": "codex",
        "name": "Codex",
        "short": "Codex",
        "icon": "icons/codex.svg",
        "present": present,
        "quota": quota,
        "windows": windows,
        "models_7d": models_7d,
    }


def parse_agy_quota_payload(
    raw: Dict[str, Any], now: float, stale: bool = False
) -> Dict[str, Any]:
    groups = ((raw.get("command") or {}).get("data") or {}).get("groups") or []
    five_h = None
    weekly = None
    pool_3p = None

    for g in groups:
        gname = (g.get("name") or "").lower()
        buckets = g.get("buckets") or []
        g_5h = None
        g_wk = None
        for b in buckets:
            rem = b.get("remaining_fraction")
            used = (1.0 - float(rem)) * 100.0 if rem is not None else None
            rt = parse_iso_ts(b.get("reset_time"))
            win = b.get("window")
            if win == "5h":
                g_5h = normalize_quota_window(used, rt, now)
            elif win == "weekly":
                g_wk = normalize_quota_window(used, rt, now)
        if "gemini" in gname:
            five_h, weekly = g_5h, g_wk
        else:
            pool_3p = {"name": g.get("name") or "3P Models", "five_hour": g_5h, "weekly": g_wk}

    return {
        "source": "agy_cli",
        "five_hour": five_h,
        "weekly": weekly,
        "secondary_pool": pool_3p,
        "updated_at": raw.get("fetched_at"),
        "stale": stale,
        "note": "cached (offline)" if stale else None,
    }


def fetch_agy_quota(now: float, force_refresh: bool = False) -> Dict[str, Any]:
    cached_payload: Optional[Dict[str, Any]] = None
    if AGY_USAGE_CACHE.exists():
        try:
            cached_payload = json.loads(AGY_USAGE_CACHE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cached_payload = None

    if (
        not force_refresh
        and cached_payload
        and isinstance(cached_payload.get("fetched_at"), (int, float))
        and (now - cached_payload["fetched_at"]) < AGY_CACHE_TTL_SECONDS
    ):
        return parse_agy_quota_payload(cached_payload, now)

    agy_bin = find_cli("agy")
    if agy_bin:
        try:
            proc = subprocess.run(
                [agy_bin, "usage", "--json"],
                capture_output=True,
                text=True,
                timeout=12,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                raw = json.loads(proc.stdout.strip())
                raw["fetched_at"] = int(now)
                CACHE_DIR.mkdir(parents=True, exist_ok=True)
                tmp = AGY_USAGE_CACHE.with_suffix(".tmp")
                tmp.write_text(json.dumps(raw), encoding="utf-8")
                tmp.replace(AGY_USAGE_CACHE)
                return parse_agy_quota_payload(raw, now)
        except (OSError, ValueError, subprocess.SubprocessError):
            pass

    if cached_payload:
        return parse_agy_quota_payload(cached_payload, now, stale=True)

    return {
        "source": "none",
        "five_hour": None,
        "weekly": None,
        "secondary_pool": None,
        "updated_at": None,
        "note": "agy CLI not installed or offline",
    }


def classify_agy_model(raw: str) -> Tuple[str, Optional[Tuple[float, float, float]]]:
    low = (raw or "").lower()
    clean = low.replace("gemini-4-", "").replace("gemini-", "") or "unknown"
    for needles, rate in AGY_RATE_RULES:
        if any(n in low for n in needles):
            return clean, rate
    return clean, None


def collect_antigravity(now: float, force_refresh: bool = False) -> Dict[str, Any]:
    cutoff = now - 7 * 86400 - 3600
    events: List[Dict[str, Any]] = []
    brain_dir = Path.home() / ".gemini" / "antigravity-cli" / "brain"

    if brain_dir.exists():
        pattern = str(brain_dir / "*" / ".system_generated" / "logs" / "transcript.jsonl")
        for path in glob.glob(pattern):
            try:
                if os.path.getmtime(path) < cutoff:
                    continue
            except OSError:
                continue
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as f:
                    for line in f:
                        if '"PLANNER_RESPONSE"' not in line:
                            continue
                        try:
                            d = json.loads(line)
                        except ValueError:
                            continue
                        if d.get("type") != "PLANNER_RESPONSE":
                            continue
                        if not any(
                            k in d for k in ("input_tokens", "cache_read_tokens", "output_tokens")
                        ):
                            continue
                        label, rates = classify_agy_model(d.get("model") or "")
                        ts = parse_iso_ts(d.get("created_at"))
                        if ts is None or ts < cutoff:
                            continue
                        fresh = int(d.get("input_tokens") or 0)
                        cached = int(d.get("cache_read_tokens") or 0)
                        out = int(d.get("output_tokens") or 0)
                        if rates is not None:
                            p_in, p_cr, p_out = rates
                            usd = (fresh * p_in + cached * p_cr + out * p_out) / 1e6
                            no_cache_usd = ((fresh + cached) * p_in + out * p_out) / 1e6
                        else:
                            usd = 0.0
                            no_cache_usd = 0.0
                        events.append(
                            {
                                "ts": ts,
                                "model": label,
                                "fresh": fresh,
                                "write": 0,
                                "cached": cached,
                                "out": out,
                                "usd": usd,
                                "no_cache_usd": no_cache_usd,
                            }
                        )
            except OSError:
                continue

    windows, models_7d = aggregate_events(events, now)
    agy_installed = bool(find_cli("agy"))
    quota = (
        fetch_agy_quota(now, force_refresh=force_refresh)
        if (agy_installed or AGY_USAGE_CACHE.exists())
        else {
            "source": "none",
            "five_hour": None,
            "weekly": None,
            "secondary_pool": None,
            "updated_at": None,
            "note": "agy CLI not installed",
        }
    )

    present = bool(
        windows["7d"]["requests"] > 0
        or quota["five_hour"] is not None
        or agy_installed
        or brain_dir.exists()
    )

    return {
        "id": "antigravity",
        "name": "Antigravity",
        "short": "AGY",
        "icon": "icons/antigravity.svg",
        "present": present,
        "quota": quota,
        "windows": windows,
        "models_7d": models_7d,
    }


# Pluggable provider registry — add new harnesses here returning the same shape.
PROVIDERS: Dict[str, Callable[[float, bool], Dict[str, Any]]] = {
    "claude": collect_claude,
    "codex": collect_codex,
    "antigravity": collect_antigravity,
}


def main() -> None:
    parser = argparse.ArgumentParser(description="Collect multi-harness usage telemetry.")
    parser.add_argument("--refresh", action="store_true", help="Bypass CLI quota cache")
    parser.add_argument("--pretty", action="store_true", help="Pretty-print JSON output")
    parser.add_argument(
        "--harnesses",
        help="Comma-separated subset of providers (default: all registered)",
    )
    args = parser.parse_args()

    selected = (
        [h.strip() for h in args.harnesses.split(",") if h.strip() in PROVIDERS]
        if args.harnesses
        else list(PROVIDERS.keys())
    )

    now = time.time()
    harnesses: Dict[str, Dict[str, Any]] = {}
    for key in selected:
        harnesses[key] = PROVIDERS[key](now, args.refresh)

    all_h = list(harnesses.values())
    totals = {
        "5h_usd": round(sum(h["windows"]["5h"]["usd"] for h in all_h), 2),
        "24h_usd": round(sum(h["windows"]["24h"]["usd"] for h in all_h), 2),
        "7d_usd": round(sum(h["windows"]["7d"]["usd"] for h in all_h), 2),
        "7d_no_cache_usd": round(sum(h["windows"]["7d"]["no_cache_usd"] for h in all_h), 2),
        "7d_cache_saved_usd": round(sum(h["windows"]["7d"]["cache_saved_usd"] for h in all_h), 2),
        "7d_requests": sum(h["windows"]["7d"]["requests"] for h in all_h),
    }

    payload = {
        "generated_at": int(now),
        "order": selected,
        "harnesses": harnesses,
        "totals": totals,
    }
    json.dump(payload, sys.stdout, indent=2 if args.pretty else None)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
