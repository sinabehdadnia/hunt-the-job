#!/usr/bin/env bash
# Hunt the Job — 1-line installer for Linux & macOS (user-space only, no sudo).
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/sinabehdadnia/hunt-the-job/main/install.sh | bash
# Optional env overrides:
#   HTJ_DIR      Install directory (default: ~/.local/share/hunt-the-job)
#   HTJ_BIN_DIR  Launcher directory (default: ~/.local/bin)
#   HTJ_REPO     Git repository URL

set -euo pipefail

REPO_URL="${HTJ_REPO:-https://github.com/sinabehdadnia/hunt-the-job.git}"
INSTALL_DIR="${HTJ_DIR:-$HOME/.local/share/hunt-the-job}"
BIN_DIR="${HTJ_BIN_DIR:-$HOME/.local/bin}"
LAUNCHER="$BIN_DIR/hunt-the-job"

info()  { printf "\033[1;34m==>\033[0m %s\n" "$*"; }
ok()    { printf "\033[1;32m✓\033[0m %s\n" "$*"; }
warn()  { printf "\033[1;33m!\033[0m %s\n" "$*"; }
err()   { printf "\033[1;31m✗\033[0m %s\n" "$*" >&2; exit 1; }

# 1. Preflight checks (git + Python 3.11+)
command -v git >/dev/null 2>&1 || err "git is required. Install git first (e.g. brew install git / sudo apt install git)."

PYTHON_BIN=""
for cand in python3 python3.13 python3.12 python3.11; do
  if command -v "$cand" >/dev/null 2>&1; then
    if "$cand" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
      PYTHON_BIN="$(command -v "$cand")"
      break
    fi
  fi
done
[ -n "$PYTHON_BIN" ] || err "Python 3.11+ is required (install via brew install python@3.12 or your Linux package manager)."

info "Installing Hunt the Job into $INSTALL_DIR"
mkdir -p "$(dirname "$INSTALL_DIR")" "$BIN_DIR"

# 2. Clone or update cleanly (never touches data/ or output/)
if [ -d "$INSTALL_DIR/.git" ]; then
  info "Existing installation found — updating..."
  git -C "$INSTALL_DIR" pull --ff-only
else
  git clone --depth 1 "$REPO_URL" "$INSTALL_DIR"
fi

# 3. Virtual environment & dependencies
if [ ! -d "$INSTALL_DIR/.venv" ]; then
  info "Creating Python virtual environment ($("$PYTHON_BIN" --version))..."
  "$PYTHON_BIN" -m venv "$INSTALL_DIR/.venv"
fi

info "Installing Python dependencies..."
"$INSTALL_DIR/.venv/bin/python" -m pip install --upgrade --quiet pip
"$INSTALL_DIR/.venv/bin/pip" install --quiet -e "$INSTALL_DIR"

info "Installing Chromium for PDF rendering & optional Auto-Apply..."
"$INSTALL_DIR/.venv/bin/playwright" install chromium

# 4. Write ~/.local/bin/hunt-the-job launcher
cat > "$LAUNCHER" <<EOF
#!/usr/bin/env bash
set -euo pipefail
APP_DIR="$INSTALL_DIR"

if [ "\${1:-}" = "--update" ]; then
  git -C "\$APP_DIR" pull --ff-only
  "\$APP_DIR/.venv/bin/pip" install --quiet -e "\$APP_DIR"
  echo "Hunt the Job updated."
  exit 0
fi

if [ "\${1:-}" = "--uninstall" ]; then
  rm -f "$LAUNCHER"
  echo "Removed launcher $LAUNCHER."
  echo "Your personal data in \$APP_DIR/data was preserved; remove \$APP_DIR manually if you want a full wipe."
  exit 0
fi

cd "\$APP_DIR"
if [ "\$#" -eq 0 ]; then
  exec "\$APP_DIR/.venv/bin/python" "\$APP_DIR/main.py" --gui
else
  exec "\$APP_DIR/.venv/bin/python" "\$APP_DIR/main.py" "\$@"
fi
EOF
chmod +x "$LAUNCHER"

ok "Hunt the Job installed successfully!"

case ":$PATH:" in
  *":$BIN_DIR:"*)
    echo ""
    echo "  Run now:   hunt-the-job"
    echo "  Update:    hunt-the-job --update"
    echo "  CLI help:  hunt-the-job --help"
    ;;
  *)
    echo ""
    warn "$BIN_DIR is not in your PATH yet. Add this line to your ~/.bashrc or ~/.zshrc:"
    echo "  export PATH=\"$BIN_DIR:\$PATH\""
    echo ""
    echo "  Or run directly now: $LAUNCHER"
    ;;
esac
