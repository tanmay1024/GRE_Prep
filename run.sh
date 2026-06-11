#!/usr/bin/env bash
# Launch the local GRE prep app.
# Uses a project-local virtual environment so it never touches your system
# or Homebrew Python (avoids PEP 668 "externally-managed-environment" errors).
set -e
cd "$(dirname "$0")"

VENV=".venv"
if [ ! -d "$VENV" ]; then
  echo "Creating virtual environment in $VENV ..."
  python3 -m venv "$VENV"
fi
PY="$VENV/bin/python"

# install deps into the venv (quiet, only if missing)
if ! "$PY" -c "import fitz" 2>/dev/null; then
  echo "Installing dependencies ..."
  "$PY" -m pip install --upgrade pip --quiet
  "$PY" -m pip install -r requirements.txt --quiet
fi

if [ ! -f data/book.json ]; then
  echo "Parsing the PDF (first run only, ~1 min)..."
  "$PY" backend/parse_pdf.py
fi

echo "Open http://127.0.0.1:8000 in your browser."
exec "$PY" backend/server.py
