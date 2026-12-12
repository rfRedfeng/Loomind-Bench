#!/usr/bin/env bash
# Loomind-Bench installer
# Usage:
#   ./install.sh              # install into ./.venv and initialise ./instance
#   ./install.sh --demo       # same, seeded with sample data
#   ./install.sh --port 8123  # install and start the server
#
# Requires: Python >= 3.11
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV="$REPO_DIR/.venv"
INSTANCE="$REPO_DIR/instance"
DEMO=0
START=0
PORT=""

info()  { printf '\033[36m▸\033[0m %s\n' "$*"; }
ok()    { printf '\033[32m✓\033[0m %s\n' "$*"; }
warn()  { printf '\033[33m!\033[0m %s\n' "$*"; }
fail()  { printf '\033[31m✗\033[0m %s\n' "$*" >&2; exit 1; }

while [ $# -gt 0 ]; do
  case "$1" in
    --demo)   DEMO=1 ;;
    --start)  START=1 ;;
    --port)   shift; PORT="${1:-}" ;;
    -h|--help)
      sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'
      exit 0 ;;
    *) fail "unknown option: $1" ;;
  esac
  shift
done

# ---------------------------------------------------------------- 1. Python
info "Checking Python"
PY=""
for cand in python3.13 python3.12 python3.11 python3; do
  if command -v "$cand" >/dev/null 2>&1; then
    v=$("$cand" -c 'import sys;print("%d.%d"%sys.version_info[:2])' 2>/dev/null || echo "0.0")
    major=${v%%.*}; minor=${v##*.}
    if [ "$major" -eq 3 ] && [ "$minor" -ge 11 ]; then PY="$cand"; break; fi
  fi
done
[ -n "$PY" ] || fail "Python >= 3.11 not found. Install it first: https://www.python.org/downloads/"
ok "Using $PY ($("$PY" -c 'import sys;print(sys.version.split()[0])'))"

# ---------------------------------------------------------------- 2. venv
if [ ! -x "$VENV/bin/python" ]; then
  info "Creating virtualenv at .venv"
  "$PY" -m venv "$VENV"
fi
VPY="$VENV/bin/python"
ok "Virtualenv ready"

# ---------------------------------------------------------------- 3. package
info "Installing loomind_bench (editable)"
"$VPY" -m pip install --quiet --upgrade pip
"$VPY" -m pip install --quiet -e "$REPO_DIR"
ok "Package installed"

# ---------------------------------------------------------------- 4. instance
if [ -f "$INSTANCE/site.json" ]; then
  warn "instance/site.json exists — leaving it untouched (use --force via CLI to overwrite)"
else
  info "Initialising instance directory"
  if [ "$DEMO" -eq 1 ]; then
    "$VPY" -m loomind_bench init --out "$INSTANCE" --demo
  else
    "$VPY" -m loomind_bench init --out "$INSTANCE"
  fi
  ok "Instance initialised at $INSTANCE"
fi

# ---------------------------------------------------------------- 5. doctor
echo
info "Running health check"
"$VPY" -m loomind_bench doctor || fail "doctor reported a problem (see output above)"

# ---------------------------------------------------------------- 6. next steps
echo
ok "Installation complete"
cat <<EOF

Next steps
----------
  1. Start the server:
       $VENV/bin/python -m loomind_bench serve --port ${PORT:-8123}

  2. Open http://127.0.0.1:${PORT:-8123}

  3. Point an MCP client at it:
       endpoint  http://127.0.0.1:${PORT:-8123}/mcp
       header    Authorization: Bearer \<token from instance/site.json → auth.write_token\>

  Full guide: INSTALL.md

EOF

if [ "$START" -eq 1 ]; then
  info "Starting server on port ${PORT:-8123}"
  exec "$VENV/bin/python" -m loomind_bench serve --port "${PORT:-8123}"
fi
