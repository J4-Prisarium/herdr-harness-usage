#!/usr/bin/env bash
set -euo pipefail

SRC_DIR="$(cd "$(dirname "$0")" && pwd)"
HERDR_HOME="${HERDR_APP_HOME:-$HOME/.config/herdr-app}"
MOD_DEST="$HERDR_HOME/mods/harness-usage"
ENABLE_CLAUDE_TAP=0

for arg in "$@"; do
  case "$arg" in
    --enable-claude-tap) ENABLE_CLAUDE_TAP=1 ;;
    *) echo "Unknown option: $arg" >&2; exit 2 ;;
  esac
done

mkdir -p "$MOD_DEST"
cp "$SRC_DIR/mods/harness-usage/mod.json" "$MOD_DEST/mod.json"
cp "$SRC_DIR/mods/harness-usage/main.js" "$MOD_DEST/main.js"
cp "$SRC_DIR/mods/harness-usage/collector.py" "$MOD_DEST/collector.py"
cp "$SRC_DIR/mods/harness-usage/claude_statusline_tap.py" "$MOD_DEST/claude_statusline_tap.py"
chmod +x "$MOD_DEST/collector.py" "$MOD_DEST/claude_statusline_tap.py"

echo "Installed harness-usage mod to $MOD_DEST"

if command -v herdr-app >/dev/null 2>&1; then
  herdr-app check "$MOD_DEST"
fi

if [ "$ENABLE_CLAUDE_TAP" -eq 1 ]; then
  python3 - "$MOD_DEST/claude_statusline_tap.py" <<'PY'
import json, pathlib, sys
tap = sys.argv[1]
p = pathlib.Path.home() / ".claude" / "settings.json"
p.parent.mkdir(parents=True, exist_ok=True)
data = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
if data.get("statusLine"):
    print("Note: ~/.claude/settings.json already has statusLine configured; leaving untouched.")
else:
    data["statusLine"] = {"type": "command", "command": f"python3 {tap}"}
    p.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"Enabled Claude Code statusLine tap in {p}")
PY
fi
