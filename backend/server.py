"""Local GRE prep server. Stdlib http.server + PyMuPDF only.

Endpoints
  GET  /                      -> frontend (index.html)
  GET  /api/topics            -> topics with progress summary
  GET  /api/topic/<id>        -> questions (no answer keys leaked)
  GET  /api/clip?page&y0&y1   -> PNG render of a PDF region (cached on disk)
  POST /api/submit            -> grade an answer, persist progress, reveal answer
  POST /api/reveal            -> reveal answer without grading (open questions)
  POST /api/reset             -> clear progress for a topic
  GET  /api/vocab             -> the book's vocabulary word list
  GET  /api/define?word=       -> offline dictionary lookup (WordNet)

Progress is persisted to data/progress.json after every change, so restarting
the server never loses anything.

Dictionary definitions come from WordNet (via NLTK) — fully offline, no API
calls. The corpus is loaded lazily on first lookup.
"""

import json
import os
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs, quote

import fitz

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
PDF_PATH = ROOT / "Magoosh_Questions_and_Answers.pdf"
BOOK_PATH = DATA / "book.json"
VOCAB_PATH = DATA / "vocab.json"
PROGRESS_PATH = DATA / "progress.json"
CLIP_CACHE = DATA / "clipcache"
FRONTEND = ROOT / "frontend"
CLIP_SCALE = 2.0  # render DPI multiplier

CLIP_CACHE.mkdir(parents=True, exist_ok=True)

_lock = threading.Lock()
_doc = fitz.open(PDF_PATH)
_book = json.loads(BOOK_PATH.read_text())
_vocab = json.loads(VOCAB_PATH.read_text())["words"] if VOCAB_PATH.exists() else []

# WordNet (offline dictionary) — loaded lazily so the server starts instantly.
_wn = None
_wn_lock = threading.Lock()
_WN_POS = {"n": "noun", "v": "verb", "a": "adjective", "s": "adjective", "r": "adverb"}


def get_wordnet():
    global _wn
    if _wn is not None:
        return _wn
    with _wn_lock:
        if _wn is not None:
            return _wn
        import nltk
        try:
            nltk.data.find("corpora/wordnet.zip")
        except LookupError:
            nltk.download("wordnet", quiet=True)
            nltk.download("omw-1.4", quiet=True)
        from nltk.corpus import wordnet as wn
        wn.ensure_loaded()
        _wn = wn
        return _wn

# index questions by id for fast grading/reveal
_qindex = {}
for _t in _book["topics"]:
    for _q in _t["questions"]:
        _qindex[_q["id"]] = _q


def load_progress():
    if PROGRESS_PATH.exists():
        return json.loads(PROGRESS_PATH.read_text())
    return {}


_progress = load_progress()


def save_progress():
    tmp = PROGRESS_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(_progress))
    tmp.replace(PROGRESS_PATH)


def render_clip(page, y0, y1):
    name = f"p{page}_{int(y0*10)}_{int(y1*10)}_{int(CLIP_SCALE*10)}.png"
    fp = CLIP_CACHE / name
    if fp.exists():
        return fp.read_bytes()
    with _lock:
        pg = _doc[page]
        rect = fitz.Rect(0, y0, pg.rect.width, y1)
        pix = pg.get_pixmap(matrix=fitz.Matrix(CLIP_SCALE, CLIP_SCALE), clip=rect, alpha=False)
        data = pix.tobytes("png")
    fp.write_bytes(data)
    return data


def define_word(word):
    """Offline WordNet lookup. `word` may be a book entry like "abet, abettor"
    or "ape (v.)"; we look up the first bare token.

    Returns {word, lookup, meanings:[{partOfSpeech, definitions:[{definition,
    example}]}], synonyms:[...], antonyms:[...]} or {word, lookup, error, links}.
    """
    lookup = re.split(r"[,/(]", word)[0].strip().lower()
    lookup = re.sub(r"[^a-z'\- ]", "", lookup).strip()
    if not lookup:
        return {"word": word, "lookup": word, "error": "empty", "links": []}

    try:
        wn = get_wordnet()
    except Exception as e:
        return {"word": word, "lookup": lookup, "error": "no_corpus",
                "detail": str(e)[:200], "links": dict_links(lookup)}

    key = lookup.replace(" ", "_")
    synsets = wn.synsets(key)
    if not synsets:
        return {"word": word, "lookup": lookup, "error": "not_found",
                "links": dict_links(lookup)}

    # group definitions by part of speech, preserving WordNet's frequency order
    by_pos = {}
    order = []
    synonyms, antonyms = set(), set()
    for s in synsets:
        pos = _WN_POS.get(s.pos(), s.pos())
        if pos not in by_pos:
            by_pos[pos] = []
            order.append(pos)
        ex = s.examples()
        by_pos[pos].append({"definition": s.definition(),
                            "example": ex[0] if ex else ""})
        for lem in s.lemmas():
            nm = lem.name().replace("_", " ")
            if nm.lower() != lookup:
                synonyms.add(nm)
            for ant in lem.antonyms():
                antonyms.add(ant.name().replace("_", " "))

    meanings = [{"partOfSpeech": p, "definitions": by_pos[p][:6]} for p in order]
    return {"word": word, "lookup": lookup, "meanings": meanings,
            "synonyms": sorted(synonyms)[:12], "antonyms": sorted(antonyms)[:12]}


def dict_links(word):
    w = quote(word)
    return [
        {"label": "Merriam-Webster", "url": f"https://www.merriam-webster.com/dictionary/{w}"},
        {"label": "Wordnik", "url": f"https://www.wordnik.com/words/{w}"},
        {"label": "Learner's Dictionary", "url": f"https://www.learnersdictionary.com/definition/{w}"},
    ]


def public_question(q):
    """Question payload with answer keys/text stripped out."""
    return {
        "id": q["id"],
        "number": q["number"],
        "type": q["type"],
        "options": q.get("options"),
        "blanks": q.get("blanks"),
        "blank_options": q.get("blank_options"),
        "clips": q["clips"],
        "passage_clips": q["passage_clips"],
        "auto_gradable": q.get("key") is not None,
        "has_answer": bool(q.get("answer_text") or q.get("answer_clips")),
    }


def reveal_payload(q):
    return {
        "answer_head": q.get("answer_head", ""),
        "answer_text": q.get("answer_text", ""),
        "answer_clips": q.get("answer_clips", []),
        "key": q.get("key"),
    }


def grade(q, answer):
    """Return True/False, or None if not auto-gradable."""
    key = q.get("key")
    if not key:
        return None
    mode, value = key["mode"], key["value"]
    if mode == "letters":
        if isinstance(answer, str):
            answer = [answer]
        return sorted(set(answer)) == sorted(set(value))
    if mode == "words":
        if isinstance(answer, str):
            answer = [answer]
        return [str(a).strip().lower() for a in answer] == [str(v).strip().lower() for v in value]
    if mode == "text":
        def norm(s):
            return str(s).strip().lower().replace(",", "").replace(" ", "")
        return norm(answer) == norm(value)
    return None


def topic_summary():
    out = {"Diagnostics": [], "Verbal": [], "Math": [],
           "Verbal Practice Sections": [], "Math Practice Sections": []}
    for t in _book["topics"]:
        answered = correct = 0
        for q in t["questions"]:
            pr = _progress.get(q["id"])
            if pr and (pr.get("answer") is not None or pr.get("revealed")):
                answered += 1
                if pr.get("correct"):
                    correct += 1
        row = {"id": t["id"], "title": t["title"], "group": t["group"],
               "q_count": t["q_count"], "answered": answered, "correct": correct}
        out.setdefault(t["group"], []).append(row)
    # preserve a sensible group order
    order = ["Diagnostics", "Verbal", "Math",
             "Verbal Practice Sections", "Math Practice Sections"]
    return [{"group": g, "topics": out[g]} for g in order if out.get(g)]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):
        u = urlparse(self.path)
        path, qs = u.path, parse_qs(u.query)
        if path == "/api/topics":
            return self._send(200, topic_summary())
        if path == "/api/vocab":
            return self._send(200, {"words": _vocab})
        if path == "/api/define":
            word = (qs.get("word") or [""])[0].strip()
            if not word:
                return self._send(400, {"error": "missing word"})
            return self._send(200, define_word(word))
        if path.startswith("/api/topic/"):
            tid = path.rsplit("/", 1)[-1]
            t = next((t for t in _book["topics"] if t["id"] == tid), None)
            if not t:
                return self._send(404, {"error": "no such topic"})
            qs_out = []
            for q in t["questions"]:
                pq = public_question(q)
                pr = _progress.get(q["id"])
                if pr:
                    pq["progress"] = pr
                    if pr.get("revealed") or pr.get("answer") is not None:
                        pq["reveal"] = reveal_payload(q)
                qs_out.append(pq)
            return self._send(200, {"id": t["id"], "title": t["title"],
                                    "group": t["group"], "questions": qs_out})
        if path == "/api/clip":
            try:
                page = int(qs["page"][0]); y0 = float(qs["y0"][0]); y1 = float(qs["y1"][0])
            except (KeyError, ValueError):
                return self._send(400, {"error": "bad clip params"})
            try:
                return self._send(200, render_clip(page, y0, y1), "image/png")
            except Exception as e:
                return self._send(500, {"error": str(e)})
        # static frontend
        return self._static(path)

    def _static(self, path):
        if path == "/" or path == "":
            path = "/index.html"
        fp = (FRONTEND / path.lstrip("/")).resolve()
        if not str(fp).startswith(str(FRONTEND.resolve())) or not fp.is_file():
            return self._send(404, "not found", "text/plain")
        ctype = {"html": "text/html", "js": "text/javascript",
                 "css": "text/css"}.get(fp.suffix.lstrip("."), "application/octet-stream")
        self._send(200, fp.read_bytes(), ctype + "; charset=utf-8")

    def do_POST(self):
        u = urlparse(self.path)
        try:
            body = self._body()
        except Exception:
            return self._send(400, {"error": "bad json"})
        if u.path == "/api/submit":
            qid = body.get("qid")
            q = _qindex.get(qid)
            if not q:
                return self._send(404, {"error": "no such question"})
            answer = body.get("answer")
            correct = grade(q, answer)
            _progress[qid] = {"answer": answer, "correct": correct, "revealed": True}
            save_progress()
            return self._send(200, {"correct": correct, "reveal": reveal_payload(q)})
        if u.path == "/api/reveal":
            qid = body.get("qid")
            q = _qindex.get(qid)
            if not q:
                return self._send(404, {"error": "no such question"})
            pr = _progress.get(qid, {})
            pr["revealed"] = True
            _progress[qid] = pr
            save_progress()
            return self._send(200, {"reveal": reveal_payload(q)})
        if u.path == "/api/reset":
            tid = body.get("topic")
            t = next((t for t in _book["topics"] if t["id"] == tid), None)
            if t:
                for q in t["questions"]:
                    _progress.pop(q["id"], None)
                save_progress()
            return self._send(200, {"ok": True})
        return self._send(404, {"error": "unknown endpoint"})


def main():
    port = int(os.environ.get("PORT", "8000"))
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"GRE Prep running at http://127.0.0.1:{port}  (Ctrl+C to stop)")
    print(f"Loaded {len(_qindex)} questions across {len(_book['topics'])} topics.")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")


if __name__ == "__main__":
    main()
