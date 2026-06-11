"""Extract the Appendix A vocabulary word list into data/vocab.json.

The PDF lists words only (no definitions); definitions are fetched on demand
by the server's /api/define endpoint. Word entries sit at the left margin, one
per line; an entry occasionally wraps across two lines (the first line ends
with a comma), e.g. "anachronism," / "anachronistic".
"""

import json
import re
from pathlib import Path

import fitz

ROOT = Path(__file__).resolve().parent.parent
PDF_PATH = ROOT / "Magoosh_Questions_and_Answers.pdf"
OUT = ROOT / "data" / "vocab.json"

START_MARKER = "Basic Vocab List"


def find_appendix_range(doc):
    toc = doc.get_toc()
    start = end = None
    for lvl, title, page in toc:
        if title.strip().startswith("Appendix A"):
            start = page - 1
        elif start is not None and end is None and (page - 1) > start:
            end = page - 1
    return start, end or doc.page_count


def looks_like_entry(t):
    if not t or len(t) > 45:
        return False
    if t.endswith((".", ":", "?")) and not t.endswith(","):
        return False
    if t[0].isupper():  # entries are lowercase; headings/sentences aren't
        return False
    # allow letters, spaces, hyphens, apostrophes, commas, parentheses (n.)/(v.)
    return bool(re.match(r"^[a-z][a-z .,'()/\-é]+$", t))


def main():
    doc = fitz.open(PDF_PATH)
    start, end = find_appendix_range(doc)
    words = []
    started = False
    pending = None  # a wrapped entry awaiting its continuation
    for p in range(start, end):
        for b in doc[p].get_text("dict")["blocks"]:
            if b["type"] != 0:
                continue
            for line in b["lines"]:
                t = "".join(s["text"] for s in line["spans"]).strip()
                x0 = line["bbox"][0]
                if not started:
                    if START_MARKER in t:
                        started = True
                    continue
                if x0 > 30 or not t:
                    continue
                if pending is not None:
                    words.append((pending + ", " + t).strip())
                    pending = None
                    continue
                if not looks_like_entry(t):
                    continue
                if t.endswith(",") and "," not in t[:-1]:
                    pending = t.rstrip(",").strip()
                else:
                    words.append(t)
    # de-dup, keep order, sort
    seen, clean = set(), []
    for w in words:
        k = w.lower()
        if k not in seen:
            seen.add(k)
            clean.append(w)
    clean.sort(key=str.lower)
    OUT.write_text(json.dumps({"words": clean}, ensure_ascii=False))
    print(f"Extracted {len(clean)} vocabulary entries -> {OUT}")
    print("sample:", clean[:8], "...", clean[-4:])


if __name__ == "__main__":
    main()
