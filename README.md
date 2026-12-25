# Herdr Harness Usage (`harness-usage`)

A native **Herdr Desktop** mod that puts a compact 32px multi-harness usage bar at the bottom of your window—plus a clickable detail popover—tracking **Claude Code**, **OpenAI Codex**, and **Google Antigravity** side by side.

![Harness Usage](preview.png)

## Features

- **Always-on 32px status bar:** Live 5-hour quota progress bars (`%` used), rolling 5-hour API-equivalent USD per harness, 7-day total API-equivalent value extracted, and total dollars saved by prompt caching.
- **Clickable detail popover & Command Palette (`Harness Usage`):**
  - Switchable **`5h` / `24h` / `7d`** windows
  - **5-hour & weekly subscription quota bars** with exact reset countdowns
  - **Prompt-cache efficiency (`%` hit + `$` saved)** so you spot cache-busting immediately
  - **7-day model mix breakdown** (catch accidental heavy-tier burn like `opus` / `astra` / `carbon` on routine tasks)
- **Auto-detects what you use:** Automatically hides harnesses that aren't installed on your machine.
- **Zero credential scraping:** Uses only local session logs and official CLI mechanisms—never reads keychains, cookies, or undocumented OAuth endpoints, and never emits prompts or file paths.
- **Battery-friendly:** Polls every 45s and pauses automatically when Herdr is hidden.

## Data Sources

| Harness | Live 5h & Weekly Quota `%` | Local Tokens, Cache `%`, & API-Equiv `$` |
| :--- | :--- | :--- |
| **Claude Code** | Official `statusLine` tap (`claude_statusline_tap.py`) | `~/.claude/projects/**/*.jsonl` |
| **OpenAI Codex** | Built-in `rate_limits` in local session logs | `~/.codex/sessions/**/*.jsonl` |
| **Google Antigravity** | Official `agy usage --json` (cached 90s) | `~/.gemini/antigravity-cli/brain/*/.system_generated/logs/transcript.jsonl` |

*(API-equivalent `$` figures are retail pay-as-you-go benchmarks so you can measure subscription ROI and cache savings—they are not charges on flat-rate plans.)*

## Installation

### Option 1: Ask your agent inside Herdr
> *"Install the Herdr mod from `https://github.com/J4-Prisarium/herdr-harness-usage`"*

### Option 2: Manual install (macOS / Linux)
```bash
git clone https://github.com/J4-Prisarium/herdr-harness-usage
cd herdr-harness-usage
bash install.sh
```

Herdr will automatically dock the 32px bar at the bottom on first load (and register **Harness Usage** in the Command Palette).

### Optional: Seamless `main` layout alignment
If you use Herdr's default `main` layout and want the usage bar aligned strictly under the terminal pane next to `sidebar-footer`:

1. Clone `main`: `herdr-app do layout.clone --name main --as main-usage`
2. In `~/.config/herdr-app/layouts/main-usage.json`, replace `work-bottom` with:
   ```json
   { "id": "work-bottom-pad", "type": "row", "children": [], "size": { "px": 6 } },
   { "id": "work-bottom", "type": "block", "size": { "px": 32 }, "content": { "mod": "harness-usage", "props": { "view": "bar" } } }
   ```

### Optional: Enable Live 5h & Weekly `%` Bars for Claude Code
Claude Code pipes live `rate_limits` (`five_hour` and `seven_day`) natively to its `statusLine` command on every API response. Add this to `~/.claude/settings.json` (using your real home path):

```json
"statusLine": {
  "type": "command",
  "command": "python3 /Users/YOUR_USER/.config/herdr-app/mods/harness-usage/claude_statusline_tap.py"
}
```

Or run `bash install.sh --enable-claude-tap` to add it automatically.

## Adding More Harnesses

`collector.py` exposes a pluggable `PROVIDERS` dictionary—PRs adding verified local collectors for OpenCode, Gemini CLI, Pi, or other harnesses are welcome!

## License

MIT
