#!/usr/bin/env bash
# Local Review Sage — self-heal installer.
#
# Runs at the INSTALLED app path ($HOME/.kiro/crew/apps/local-review-sage) via the
# manifest setup.onInstall / onUpdate hook. Idempotent: safe to run repeatedly.
#
# What it does:
#   - resolves the installed app directory (this script's own location)
#   - verifies the git dependency is present (declared in app.json too)
#   - seeds data/config.json with ABSOLUTE paths (the installer knows $HOME; the
#     browser cannot), without clobbering an existing user config
#   - strips any stray __pycache__ from the vendored engine
#
# No venv is created: the app's backend runs IN the gateway process (in-gateway
# hook routes), so it uses the gateway's own Python. There is nothing to pip.
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="$APP_DIR/data"
CONFIG="$DATA_DIR/config.json"

echo "[local-review-sage] installing at: $APP_DIR"

# 1) dependency check — git is required (local git is the whole app).
if ! command -v git >/dev/null 2>&1; then
  echo "[local-review-sage] ERROR: git is not on PATH — this app reviews local git repos." >&2
  exit 1
fi
echo "[local-review-sage] git: $(git --version)"

# 2) data dir + seeded config (do not overwrite an existing one).
mkdir -p "$DATA_DIR"
if [ ! -f "$CONFIG" ]; then
  # A sensible default parent folder if it exists, else empty (set in the page).
  DEFAULT_PARENT=""
  for cand in "$HOME/repos/personal" "$HOME/repos" "$HOME/workspace" "$HOME/projects"; do
    if [ -d "$cand" ]; then DEFAULT_PARENT="$cand"; break; fi
  done
  cat > "$CONFIG" <<JSON
{
  "parent_folder": "$DEFAULT_PARENT",
  "sensitive_globs": [
    "**/auth/**", "**/*secret*", "**/*credential*", "**/*.pem", "**/*.key",
    "**/migrations/**", "**/Dockerfile", "**/*.tf", "**/security/**",
    "**/payment*/**", "**/.github/workflows/**"
  ],
  "theme": "auto"
}
JSON
  echo "[local-review-sage] seeded config.json (parent_folder='${DEFAULT_PARENT:-unset}')"
else
  echo "[local-review-sage] config.json already present — leaving it untouched"
fi

# 3) tidy the vendored engine.
find "$APP_DIR" -type d -name __pycache__ -exec rm -r {} + 2>/dev/null || true

echo "[local-review-sage] install complete."
