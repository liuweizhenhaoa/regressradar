#!/usr/bin/env bash
# Create the project-local virtual environment for autotest.
#
# Default (offline): create .venv and install requirements.txt from a local
# wheelhouse only. It never enables a package index, so an offline machine
# cannot accidentally reach the network.
#
#   scripts/bootstrap_venv.sh
#   WHEELHOUSE=/opt/autotest-wheelhouse scripts/bootstrap_venv.sh
#
# Explicit preparation (only with --download): fetch wheels into the wheelhouse
# first, then install offline. The index comes from PIP_INDEX_URL or pip's own
# configuration; this script never hardcodes a public mirror.
#
#   PIP_INDEX_URL=<internal mirror> scripts/bootstrap_venv.sh --download
#
# Other options:
#   --venv DIR        virtualenv directory (default: <repo>/.venv)
#   --wheelhouse DIR  wheel directory (default: <repo>/wheelhouse)
#   --python BIN      interpreter used to create the venv (default: first of
#                     python3.12, python3.11, python3.10, python3.9, python3)
#   --download-only   populate the wheelhouse and stop
#   --allow-sdist     with --download, also download source distributions
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV="${VENV:-$ROOT/.venv}"
WHEELHOUSE="${WHEELHOUSE:-$ROOT/wheelhouse}"
PYTHON_BIN="${PYTHON:-}"
DOWNLOAD=0
DOWNLOAD_ONLY=0
ALLOW_SDIST=0

usage() {
  cat <<'EOF'
Create the project-local virtual environment for autotest.

Default (offline): create .venv and install requirements.txt from a local
wheelhouse only. It never enables a package index.

  scripts/bootstrap_venv.sh
  WHEELHOUSE=/opt/autotest-wheelhouse scripts/bootstrap_venv.sh

Explicit preparation (only with --download): fetch wheels into the wheelhouse
first, then install offline. The index comes from PIP_INDEX_URL or pip's own
configuration; this script never hardcodes a public mirror.

  PIP_INDEX_URL=<internal mirror> scripts/bootstrap_venv.sh --download

Options:
  --venv DIR        virtualenv directory (default: <repo>/.venv)
  --wheelhouse DIR  wheel directory (default: <repo>/wheelhouse)
  --python BIN      interpreter used to create the venv
  --download        populate the wheelhouse before installing
  --download-only   populate the wheelhouse and stop
  --allow-sdist     with --download, also download source distributions
EOF
}

need_value() {
  [[ $# -ge 2 && -n "$2" ]] || { echo "missing value for $1" >&2; usage >&2; exit 2; }
}

while (( $# > 0 )); do
  case "$1" in
    --download) DOWNLOAD=1 ;;
    --download-only) DOWNLOAD=1; DOWNLOAD_ONLY=1 ;;
    --allow-sdist) ALLOW_SDIST=1 ;;
    --venv) need_value "$@"; VENV="$2"; shift ;;
    --wheelhouse) need_value "$@"; WHEELHOUSE="$2"; shift ;;
    --python) need_value "$@"; PYTHON_BIN="$2"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
  shift
done

if [[ -z "$PYTHON_BIN" ]]; then
  for candidate in python3.12 python3.11 python3.10 python3.9 python3; do
    if command -v "$candidate" >/dev/null 2>&1; then
      PYTHON_BIN="$candidate"
      break
    fi
  done
fi
[[ -n "$PYTHON_BIN" ]] || { echo "python3.9+ not found; set --python" >&2; exit 2; }
command -v "$PYTHON_BIN" >/dev/null 2>&1 || { echo "interpreter not found: $PYTHON_BIN" >&2; exit 2; }

version="$("$PYTHON_BIN" -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])')"
"$PYTHON_BIN" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)' \
  || { echo "Python 3.9+ required, got $version" >&2; exit 2; }
echo "interpreter: $PYTHON_BIN ($version)"
echo "venv:        $VENV"
echo "wheelhouse:  $WHEELHOUSE"

if (( DOWNLOAD )); then
  mkdir -p "$WHEELHOUSE"
  args=(-m pip download -r "$ROOT/requirements.txt" -d "$WHEELHOUSE")
  if (( ALLOW_SDIST == 0 )); then
    args+=(--only-binary=:all:)
  fi
  echo "downloading wheels; index follows PIP_INDEX_URL / pip configuration"
  "$PYTHON_BIN" "${args[@]}"
fi

if (( DOWNLOAD_ONLY )); then
  echo "wheelhouse ready: $WHEELHOUSE"
  exit 0
fi

shopt -s nullglob
wheels=("$WHEELHOUSE"/*.whl)
shopt -u nullglob
if (( ${#wheels[@]} == 0 )); then
  cat >&2 <<EOF
no wheels found in $WHEELHOUSE
Offline mode never downloads. Prepare the wheelhouse on a connected machine:
  PIP_INDEX_URL=<internal mirror> scripts/bootstrap_venv.sh --download
or copy an existing wheelhouse to this machine and rerun.
EOF
  exit 2
fi

if [[ -x "$VENV/bin/python" ]]; then
  "$VENV/bin/python" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)' \
    || { echo "existing $VENV uses Python <3.9; remove it and rerun" >&2; exit 2; }
else
  "$PYTHON_BIN" -m venv "$VENV"
fi

echo "installing from wheelhouse (no index)"
"$VENV/bin/pip" install --no-index --find-links "$WHEELHOUSE" -r "$ROOT/requirements.txt"
"$VENV/bin/pip" check

echo
echo "ready: $VENV/bin/python"
echo "test:  $VENV/bin/python -m pytest -q"
