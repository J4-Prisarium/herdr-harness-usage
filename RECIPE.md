# Harness Usage

A 32px bottom status strip and clickable detail popover that tracks live 5-hour and weekly subscription quotas, reset countdowns, prompt-cache hit rates, API-equivalent USD, and 7-day model mix across **Claude Code**, **OpenAI Codex**, and **Google Antigravity** using local session logs and official CLI hooks—with zero credential scraping.

![Harness Usage](preview.png)

## What you see

- **Bottom status bar (32px tall, `chrome` background, 1px top `border`):**
  - Left side: one clickable pill per detected harness (`Claude`, `Codex`, `AGY`), each 22px tall with 6px radius, a 13px brand icon (`icons/claude.svg`, `icons/codex.svg`, `icons/antigravity.svg`), short harness label, a 36×5px rounded progress bar + `%` used when live 5-hour quota is available (colored `done` under 60%, `working` 60–84%, `blocked` ≥85%) plus rolling 5-hour API-equivalent USD (`· $9.82`). When live `%` is not yet populated for a harness, it shows a 6px cache-health dot, 5-hour USD, and cache `%`.
  - Right side: a clickable 7-day summary pill (`7d API eq $29.57` + `saved $144` in `done` color) and a 22×22px manual refresh button (`↻`, or `…` while loading).
- **Detail popover / Command Palette panel (540×710px, `popover` background, 14px padding):**
  - Top header: title `Harness Usage`, `Updated Xs ago`, rolling window pills (`5h`, `24h`, `7d`), refresh button (`↻`), and close button (`×`).
  - Three summary KPI cards (`surface` fill, 1px `border`, 8px radius): `API-equiv (<window>)` with request count, `Cache saved (<window>)` vs raw uncached spend in `done` color, and `Live Herdr agents` count in `accent` color.
  - Scrollable stack of harness cards (`surface` fill, 9px radius, `accent` border on the clicked harness): brand icon, harness name, optional plan badge (`PLUS`), right-aligned USD & request count, responsive 6px `5-hour window` and `Weekly cap` progress bars with `% used`, `% left`, and `resets Xh Ym` countdowns, secondary pool note for Antigravity (`Claude and GPT models`), a telemetry strip (`Cache %`, `Saved $`, `Tokens`, `Out`), and up to 3 `raised` model-mix chips (`opus-5.6 99% · $15.51`, `gpt-6.3-astra 100% · $2.63`, `neon-high 74% · $7.95`).

## How it behaves

- **Auto-detects installed harnesses:** Harnesses with no installed CLI, no log folder, and no 7-day activity are hidden automatically so users with 1 or 2 harnesses see a clean bar.
- **Polling & visibility hygiene:** The bar runs `collector.py` every 45 seconds via `cx.timer.every`, pauses automatically when `window()?.visible === false`, and refreshes when the window becomes visible again. The latest snapshot is stored in `shared("harness-usage.data")` so the detail popover opens immediately with zero blank flash.
- **Clicks & overlays:** Clicking any harness pill or the 7-day total opens a 540×710px `popup` overlay at the pointer focused on that harness (`Esc` or clicking outside closes it). Running **Harness Usage** from the Command Palette (`mod.open`) opens the same panel centered. Clicking `5h` / `24h` / `7d` updates `shared("harness-usage.window")` across copies. Clicking `↻` passes `--refresh` to bypass the 90-second `agy usage` cache.
- **Adaptive layout:** When mounted in a short bar (`props().view === "bar"` or height ≤ 120px) it draws the horizontal strip; when opened in an overlay or mounted in a tall sidebar/pane (height > 120px) it draws the full stacked panel.

## Built from

- **Mod folder:** `mods/harness-usage/`
  - `mod.json`: `{ "place": "bottom", "size": 32, "overlay": { "width": 540, "height": 710 }, "palette": [{ "title": "Harness Usage", "command": "mod.open", "args": { "name": "harness-usage" }, "words": "usage quota tokens cost claude codex antigravity cache limits" }] }`
  - `main.js`: `View` class (`HarnessUsage`) using `gpui-kit` (`View`, `div`, `image`), `gpui-base` (`h_flex`, `v_flex`), and `herdr` (`agents`, `appHome`, `checking`, `closeOverlay`, `exec`, `openOverlay`, `props`, `setShared`, `shared`, `theme`, `window`). Uses Herdr's built-in icons `icons/claude.svg`, `icons/codex.svg`, and `icons/antigravity.svg`.
  - `collector.py`: Python 3 standard-library script (zero external dependencies) with a pluggable `PROVIDERS` registry.
  - `claude_statusline_tap.py`: optional 40-line script wired into `~/.claude/settings.json` `statusLine` to cache official Claude Code `rate_limits` JSON locally.
- **Optional seamless `main` layout placement:** Clone `main` (`herdr-app do layout.clone --name main --as main-usage`) and replace `work-bottom` with a 6px spacer row plus `{ "id": "work-bottom", "type": "block", "size": { "px": 32 }, "content": { "mod": "harness-usage", "props": { "view": "bar" } } }` so the bar lines up pixel-for-pixel with `sidebar-footer`.
- **Programs & files accessed (disclosure):**
  - Runs `python3` (or `python` on Windows) to execute `mods/harness-usage/collector.py`.
  - Runs `agy usage --json` (cached 90 seconds in `~/.cache/herdr-harness-usage/agy-usage.json`) if `agy` is installed.
  - Reads local session JSONL files under `~/.claude/projects/`, `~/.codex/sessions/`, and `~/.gemini/antigravity-cli/brain/`, plus `~/.claude/settings.json` (only to check whether the `statusLine` tap is configured) and `~/.cache/herdr-harness-usage/claude-rate-limits.json`.
  - Never reads keychains/OAuth tokens, never calls undocumented endpoints, and never outputs prompts, file paths, or project names.

## Watch out

- **`herdr-app check` runs `init()` for real:** Guard polling and `exec` behind `if (checking()) return;` so `herdr-app check` passes cleanly with zero side effects.
- **Codex cumulative deltas:** Codex `token_count` events emit cumulative `total_token_usage` and can repeat; compute turn deltas strictly when `total_tokens > prev_total` so tokens are never double-counted.
- **Claude Code live `%` requires the optional `statusLine` tap:** Claude Code does not write `rate_limits` to `~/.claude/projects/*.jsonl`. Until the user adds `claude_statusline_tap.py` to `~/.claude/settings.json` and completes one Claude turn, Claude shows local USD + cache `%` with a clean hint in the panel.
- **Reset-passed windows:** If a cached `resets_at` timestamp is in the past, display `0.0%` (`reset`) rather than stale utilization from the prior window.
- **Requires Python 3** on `PATH` (`python3` on macOS/Linux, `python` on Windows).

## Done when

1. `herdr-app check ~/.config/herdr-app/mods/harness-usage` exits 0 with `check passed`.
2. `python3 ~/.config/herdr-app/mods/harness-usage/collector.py --pretty` exits 0 and prints valid JSON with `harnesses` and `totals`.
3. `herdr-app status` reports `"errors": []` with the 32px bottom bar visible and zero layout overlap.
4. Clicking any bar pill or running **Harness Usage** in the Command Palette opens the 540×710px detail panel, switching `5h` / `24h` / `7d` updates all numbers live, and clicking `↻` refreshes cleanly.
