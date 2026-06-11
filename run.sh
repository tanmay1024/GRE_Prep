#!/usr/bin/env bash
# Launch the local GRE prep app.
set -e
cd "$(dirname "$0")"
python3 -m pip install -r requirements.txt --quiet
if [ ! -f data/book.json ]; then
  echo "Parsing the PDF (first run only, ~1 min)..."
  python3 backend/parse_pdf.py
fi
echo "Open http://127.0.0.1:8000 in your browser."
python3 backend/server.py
