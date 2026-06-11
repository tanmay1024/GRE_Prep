"""Parse the 5 lb. Book of GRE Practice Problems PDF into structured JSON.

Strategy:
- Use the PDF table of contents to find each chapter's question range and
  answer range. Chapters 32/33 (practice sections) contain multiple sections
  that are detected by their heading text.
- Within a question range, find question starts by scanning text blocks for
  the next sequential number ("1.", "2.", ...). Each question's content is
  stored as a list of page rectangles ("clips") that the backend renders as
  images, so math notation, figures and charts stay pixel-perfect.
- Reading-comprehension passages ("Questions 4-6 are based on ...") are
  captured as shared clips attached to each question in the group.
- Within an answer range, answers are segmented the same way. The bold text
  right after the number is the correct answer ("(B).", "147.", "Coda.").
- Question type is inferred from the text inside the question region.

Output: data/book.json
"""

import json
import re
import sys
from pathlib import Path

import fitz

ROOT = Path(__file__).resolve().parent.parent
PDF_PATH = ROOT / "Magoosh_Questions_and_Answers.pdf"
OUT_PATH = ROOT / "data" / "book.json"

PASSAGE_RE = re.compile(r"^Questions?\s+(\d+)\s*(?:[–\-—]\s*(\d+))?\s+(?:is|are)\s+based", re.I)
STOP_MARKERS = ("Answer Tally Sheet", "Scoring Guide")

QC_OPTIONS = [
    "Quantity A is greater.",
    "Quantity B is greater.",
    "The two quantities are equal.",
    "The relationship cannot be determined from the information given.",
]


def get_blocks(page):
    """Text blocks with bbox, raw text, and bold-head info."""
    out = []
    for b in page.get_text("dict")["blocks"]:
        if b["type"] != 0:
            continue
        lines = []
        for line in b["lines"]:
            spans = [(s["text"], bool(s["flags"] & 16), s["bbox"]) for s in line["spans"]]
            text = "".join(s[0] for s in spans)
            lines.append({"text": text, "bbox": line["bbox"], "spans": spans})
        text = "\n".join(l["text"] for l in lines)
        out.append({"bbox": b["bbox"], "text": text, "lines": lines})
    return out


def content_bounds(page):
    """Vertical extent of meaningful content on a page."""
    r = page.rect
    ys = []
    for b in page.get_text("blocks"):
        if b[4].strip():
            ys.extend([b[1], b[3]])
    for img in page.get_images(full=True):
        try:
            for rect in page.get_image_rects(img[0]):
                ys.extend([rect.y0, rect.y1])
        except Exception:
            pass
    for d in page.get_drawings():
        ys.extend([d["rect"].y0, d["rect"].y1])
    if not ys:
        return None
    return max(0, min(ys) - 2), min(r.height, max(ys) + 2)


def make_clips(doc, start, end):
    """Build per-page clip rects between (page, y) start and (page, y) end."""
    sp, sy = start
    ep, ey = end
    clips = []
    for p in range(sp, ep + 1):
        page = doc[p]
        bounds = content_bounds(page)
        if bounds is None:
            continue
        top, bot = bounds
        y0 = sy if p == sp else top
        y1 = ey if p == ep else bot
        y0 = max(y0, top) if p != sp else y0
        if y1 - y0 < 4:
            continue
        clips.append({"page": p, "y0": round(y0, 1), "y1": round(y1, 1)})
    return clips


def num_start(block_text, expected):
    """If this line begins question/answer number `expected` (allowing a small
    forward skip for figure-only questions whose number is missing from the
    text layer), return the matched number; else None."""
    m = re.match(r"^\s*(\d+)\.(?:\s|$)", block_text)
    if m and expected <= int(m.group(1)) <= expected + 3:
        return int(m.group(1))
    return None


def segment_numbered(doc, pstart, pend, detect_passages=False):
    """Find sequential numbered items in pages [pstart, pend).

    Scans individual text lines (not whole blocks): in reading-comprehension
    chapters the question stem is frequently merged into the passage block, so
    block-level detection would stall the sequential counter.

    Returns list of items: {num, start:(page,y), end:(page,y), block}
    plus passage markers if requested.
    """
    starts = []  # (page, y, kind, num, line-as-block)
    expected = 1
    stop_at = None
    for p in range(pstart, pend):
        page = doc[p]
        for b in get_blocks(page):
            for line in b["lines"]:
                t = line["text"].strip()
                if not t:
                    continue
                if any(mk in t for mk in STOP_MARKERS):
                    if stop_at is None:
                        stop_at = (p, line["bbox"][1])
                    continue
                if stop_at is not None:
                    continue
                y = line["bbox"][1]
                if detect_passages and PASSAGE_RE.match(t):
                    starts.append((p, y, "passage", None, b))
                    continue
                found = num_start(t, expected)
                if found is not None:
                    # synthetic block for answer-head parsing: the rest of the
                    # owning block from this line onward
                    idx = b["lines"].index(line)
                    synth = {"bbox": b["bbox"], "text": "\n".join(
                        l["text"] for l in b["lines"][idx:]),
                        "lines": b["lines"][idx:]}
                    starts.append((p, y, "q", found, synth))
                    expected = found + 1
    items = []
    passages = []
    for i, (p, y, kind, num, block) in enumerate(starts):
        if i + 1 < len(starts):
            np_, ny = starts[i + 1][0], starts[i + 1][1]
            end = (np_, ny - 2) if np_ == p else (np_ - 1 if ny < 60 else np_, ny - 2)
            # simpler: end right before the next start
            end = (np_, ny - 2)
            if ny < 30:  # next item starts at top of page; end at bottom of prev page
                end = (np_ - 1, 10**6)
        elif stop_at is not None:
            end = (stop_at[0], stop_at[1] - 2) if stop_at[0] >= p else (p, 10**6)
        else:
            end = (pend - 1, 10**6)
        # clamp end y to content bounds
        bounds = content_bounds(doc[end[0]])
        if bounds:
            end = (end[0], min(end[1], bounds[1]))
        item = {"kind": kind, "num": num, "start": (p, y), "end": end, "block": block}
        if kind == "passage":
            m = PASSAGE_RE.match(block["text"].strip())
            item["range"] = (int(m.group(1)), int(m.group(2) or m.group(1)))
            passages.append(item)
        else:
            items.append(item)
    return items, passages


def region_text(doc, start, end):
    """All text lines (with bbox) inside the region."""
    sp, sy = start
    ep, ey = end
    lines = []
    for p in range(sp, ep + 1):
        for b in get_blocks(doc[p]):
            for l in b["lines"]:
                y = l["bbox"][1]
                if p == sp and y < sy - 1:
                    continue
                if p == ep and y > ey + 1:
                    continue
                lines.append({"page": p, "text": l["text"], "bbox": l["bbox"]})
    return lines


LETTER_RE = re.compile(r"^\(([A-H])\)\s*(.*)")
ROMAN_LINE_RE = re.compile(r"^(I{1,3}|IV|V)\.?\s+\S")


def clean_word(t):
    return re.sub(r"^[\W_]+", "", t).strip()


def detect_question(lines, chapter_title):
    """Infer question type and options from the text lines of the region."""
    texts = [l["text"].strip() for l in lines if l["text"].strip()]
    joined = "\n".join(texts)

    multi = bool(re.search(r"(indicate|select|choose)\s+(all|both|two|each)", joined, re.I)) or \
        "apply" in joined.lower()

    # Quantitative comparison
    if "Quantity A" in joined and "Quantity B" in joined:
        return {"type": "qc", "options": [{"label": l, "text": t} for l, t in zip("ABCD", QC_OPTIONS)]}

    # Lettered options
    letters = []
    for t in texts:
        m = LETTER_RE.match(t)
        if m:
            letters.append({"label": m.group(1), "text": m.group(2).strip()})
    if len(letters) >= 2:
        # de-dup keep first occurrence order; require A present
        seen, opts = set(), []
        for o in letters:
            if o["label"] not in seen:
                seen.add(o["label"])
                opts.append(o)
        opts.sort(key=lambda o: o["label"])
        qtype = "mc_multi" if multi and "two of the answer" not in joined.lower() else "mc"
        if re.search(r"select\s+(?:the\s+)?two", joined, re.I) or "both" in joined.lower():
            qtype = "mc_multi"
        return {"type": qtype, "options": opts}

    # Text completion with blanks columns
    blank_count = len(re.findall(r"Blank \((i{1,3})\)", joined))
    if blank_count >= 2:
        return {"type": "tc_multi", "blanks": blank_count, "lines": lines}

    # Trailing short lines = word options (TC single blank: 5, SE: 6)
    tail = []
    for t in reversed(texts):
        w = clean_word(t)
        if w and len(w.split()) <= 4 and not re.match(r"^\d+\.", t):
            tail.append(w)
        else:
            break
    tail.reverse()
    if len(tail) >= 6 and ("Sentence Equivalence" in chapter_title or "select the two" in joined.lower() or len(tail) == 6):
        return {"type": "se", "options": [{"label": None, "text": w} for w in tail[-6:]]}
    if len(tail) == 5:
        return {"type": "tc1", "options": [{"label": None, "text": w} for w in tail]}

    return {"type": "open", "options": []}


def resolve_tc_multi(doc, q, lines):
    """Group multi-blank option words into columns by x position."""
    nblanks = q["blanks"]
    # words after the last "Blank (...)" header line
    header_idx = max(i for i, l in enumerate(lines) if "Blank (" in l["text"])
    opts_lines = lines[header_idx + 1:]
    # split each line into words with x positions using span granularity is lost;
    # use the whole line's x0 as the column key, but merged lines like
    # "contortion swindle" need splitting -> fall back to word extraction
    words = []
    pages = sorted({l["page"] for l in opts_lines})
    y_min = min(l["bbox"][1] for l in opts_lines) if opts_lines else None
    if y_min is None:
        q["type"] = "open"
        q["options"] = []
        return
    for p in pages:
        for w in doc[p].get_text("words"):
            x0, y0, x1, y1, word = w[0], w[1], w[2], w[3], w[4]
            for l in opts_lines:
                lb = l["bbox"]
                if l["page"] == p and abs(y0 - lb[1]) < 3 and x0 >= lb[0] - 2 and x1 <= lb[2] + 2:
                    words.append({"x": x0, "y": y0, "page": p, "text": word})
                    break
    # cluster x into nblanks columns: sort unique x starts, k-means-lite via gaps
    if not words:
        q["type"] = "open"
        q["options"] = []
        return
    xs = sorted(w["x"] for w in words)
    # find largest (nblanks-1) gaps as column boundaries
    gaps = sorted(range(1, len(xs)), key=lambda i: xs[i] - xs[i - 1], reverse=True)
    cuts = sorted(xs[i] for i in gaps[: nblanks - 1])
    cols = [[] for _ in range(nblanks)]
    for w in words:
        ci = sum(1 for c in cuts if w["x"] >= c - 1)
        cols[min(ci, nblanks - 1)].append(w)
    blanks = []
    ok = True
    for col in cols:
        col.sort(key=lambda w: (w["page"], round(w["y"]), w["x"]))
        # join words on the same line (multi-word options like "rail against")
        opts, cur, last = [], [], None
        for w in col:
            key = (w["page"], round(w["y"]))
            if last is not None and key != last:
                opts.append(" ".join(cur))
                cur = []
            cur.append(w["text"])
            last = key
        if cur:
            opts.append(" ".join(cur))
        opts = [clean_word(o) for o in opts if clean_word(o)]
        if len(opts) != 3:
            ok = False
        blanks.append(opts)
    q["options"] = None
    q["blank_options"] = blanks
    q["parse_ok"] = ok
    q.pop("lines", None)


def answer_head(block):
    """Bold text following 'N. ' = the verbatim correct answer."""
    head_parts = []
    started = False
    for line in block["lines"]:
        for text, bold, _ in line["spans"]:
            if not started:
                m = re.match(r"^\s*\d+\.\s*$", text)
                if m:
                    started = True
                    continue
                m = re.match(r"^\s*\d+\.\s+(.*)", text)
                if m:
                    started = True
                    if bold:
                        head_parts.append(m.group(1))
                    continue
            else:
                if bold:
                    head_parts.append(text)
                elif text.strip():
                    return " ".join(head_parts).strip()
        if started and head_parts:
            break
    return " ".join(head_parts).strip()


def grade_key(head, q):
    """Build an auto-grading key from the answer head, if possible."""
    head = head.strip().rstrip(".").strip()
    if not head:
        return None
    t = q["type"]
    letters = re.findall(r"\(([A-H])\)", head)
    if t in ("mc", "qc") and len(letters) == 1:
        return {"mode": "letters", "value": letters}
    if t in ("mc", "mc_multi") and letters:
        return {"mode": "letters", "value": sorted(set(letters))}
    if t in ("mc", "mc_multi") and re.match(r"^[IV ,andonly]+$", head) and "I" in head:
        romans = re.findall(r"\b(III|II|I)\b", head)
        # match options whose text starts with those numerals
        vals = []
        for r in set(romans):
            for o in q.get("options") or []:
                if o["text"].strip().startswith(r + " ") or o["text"].strip() == r:
                    vals.append(o["label"])
        if vals:
            return {"mode": "letters", "value": sorted(set(vals))}
    if t == "se":
        parts = [clean_word(p) for p in head.split(",")]
        opts = [o["text"].lower() for o in q["options"]]
        if len(parts) == 2 and all(p.lower() in opts for p in parts):
            return {"mode": "words", "value": [p.lower() for p in parts]}
    if t == "tc1":
        p = clean_word(head)
        opts = [o["text"].lower() for o in q["options"]]
        if p.lower() in opts:
            return {"mode": "words", "value": [p.lower()]}
    if t == "tc_multi":
        parts = [clean_word(p) for p in head.split(",")]
        if len(parts) == len(q.get("blank_options", [])):
            ok = all(
                p.lower() in [o.lower() for o in col]
                for p, col in zip(parts, q["blank_options"])
            )
            if ok:
                return {"mode": "words", "value": [p.lower() for p in parts]}
    if t == "open":
        m = re.match(r"^[\d,./\- ]+$", head)
        if m:
            return {"mode": "text", "value": head.replace(",", "").strip()}
    return None


def parse_topic(doc, topic_id, title, group, qrange, arange):
    qitems, passages = segment_numbered(doc, *qrange, detect_passages=True)
    aitems, _ = segment_numbered(doc, *arange)
    amap = {a["num"]: a for a in aitems}

    # passage clips shared by their question range
    passage_clips = {}
    for ps in passages:
        clips = make_clips(doc, ps["start"], ps["end"])
        for n in range(ps["range"][0], ps["range"][1] + 1):
            passage_clips[n] = clips

    questions = []
    for it in qitems:
        lines = region_text(doc, it["start"], it["end"])
        q = detect_question(lines, title)
        if q["type"] == "tc_multi":
            resolve_tc_multi(doc, q, lines)
        q["id"] = f"{topic_id}-{it['num']}"
        q["number"] = it["num"]
        q["clips"] = make_clips(doc, it["start"], it["end"])
        q["passage_clips"] = passage_clips.get(it["num"], [])
        a = amap.get(it["num"])
        if a:
            atxt = "\n".join(l["text"] for l in region_text(doc, a["start"], a["end"]))
            q["answer_text"] = re.sub(r"^\s*\d+\.\s*", "", atxt, count=1).strip()
            q["answer_clips"] = make_clips(doc, a["start"], a["end"])
            head = answer_head(a["block"])
            q["answer_head"] = head
            q["key"] = grade_key(head, q)
        else:
            q["answer_text"] = None
            q["answer_clips"] = []
            q["answer_head"] = ""
            q["key"] = None
        questions.append(q)
    return {
        "id": topic_id,
        "title": title,
        "group": group,
        "questions": questions,
        "q_count": len(questions),
        "a_count": len(aitems),
    }


def find_heading_pages(doc, pstart, pend, regex):
    """Pages whose first text line matches regex."""
    out = []
    rx = re.compile(regex)
    for p in range(pstart, pend):
        txt = doc[p].get_text().strip()
        first = txt.split("\n", 1)[0].strip() if txt else ""
        m = rx.match(first)
        if m:
            out.append((p, first))
    return out


VERBAL_CH = {1, 3, 4, 5, 6}
SKIP_CH = {31}


def main():
    doc = fitz.open(PDF_PATH)
    toc = doc.get_toc()

    # chapter entries: (num, title, page_idx, answers_page_idx, next_chapter_page_idx)
    chapters = []
    for i, (lvl, title, page) in enumerate(toc):
        m = re.match(r"^(\d+)\.\s+(.*)", title)
        if lvl == 1 and m:
            chapters.append({"num": int(m.group(1)), "title": m.group(2), "page": page - 1, "toc_i": i})
    topics = []
    for ci, ch in enumerate(chapters):
        nxt = chapters[ci + 1]["page"] if ci + 1 < len(chapters) else None
        if nxt is None:
            for lvl, title, page in toc:
                if lvl == 1 and title.startswith("Appendix"):
                    nxt = page - 1
        ch["end"] = nxt
        if ch["num"] in SKIP_CH:
            continue
        sub = [(lvl, t, p - 1) for lvl, t, p in toc if lvl == 2 and ch["page"] < p - 1 < ch["end"]]
        answers = [p for lvl, t, p in sub if t.strip() == "Answers"]
        group = "Verbal" if ch["num"] in VERBAL_CH else "Math"
        if ch["num"] in (1, 2):
            group = "Diagnostics"
        if answers:
            apage = answers[0]
            tid = f"ch{ch['num']:02d}"
            print(f"[ch{ch['num']}] {ch['title']}: q pages {ch['page']}-{apage}, a pages {apage}-{ch['end']}")
            topics.append(parse_topic(doc, tid, ch["title"], group,
                                      (ch["page"], apage), (apage, ch["end"])))
        elif ch["num"] in (32, 33):
            kind = "Verbal" if ch["num"] == 32 else "Math"
            heads = find_heading_pages(doc, ch["page"], ch["end"],
                                       rf"({kind} Practice Section \d+|Answers to {kind} Practice Section \d+)")
            # pair section -> answers
            secs = [(p, t) for p, t in heads if not t.startswith("Answers")]
            ans = [(p, t) for p, t in heads if t.startswith("Answers")]
            for si, (sp, st) in enumerate(secs):
                # answers page for this section
                ap = next((p for p, t in ans if t.endswith(st.split(":")[0].strip()) or
                           re.search(rf"Section {si+1}\b", t)), None)
                if ap is None:
                    continue
                send = secs[si + 1][0] if si + 1 < len(secs) else ch["end"]
                aend = min([p for p, _ in secs + ans if p > ap], default=ch["end"])
                title = st.replace(" Difficult", "")
                tid = f"ch{ch['num']:02d}s{si+1}"
                print(f"[ch{ch['num']}] {title}: q pages {sp}-{ap}, a pages {ap}-{aend}")
                topics.append(parse_topic(doc, tid, title, f"{kind} Practice Sections",
                                          (sp, ap), (ap, aend)))
        else:
            print(f"!! chapter {ch['num']} '{ch['title']}' has no Answers TOC entry, skipped")

    # report
    total_q = sum(t["q_count"] for t in topics)
    graded = sum(1 for t in topics for q in t["questions"] if q["key"])
    print(f"\nTopics: {len(topics)}, questions: {total_q}, auto-gradable: {graded}")
    for t in topics:
        missing = sum(1 for q in t["questions"] if not q["answer_text"])
        flag = " !!" if t["q_count"] != t["a_count"] or missing else ""
        print(f"  {t['id']:8s} {t['title'][:45]:45s} q={t['q_count']:3d} a={t['a_count']:3d}{flag}")

    OUT_PATH.parent.mkdir(exist_ok=True)
    types = {}
    for t in topics:
        for q in t["questions"]:
            types[q["type"]] = types.get(q["type"], 0) + 1
    print("Types:", types)
    OUT_PATH.write_text(json.dumps({"topics": topics}, ensure_ascii=False))
    print(f"Wrote {OUT_PATH} ({OUT_PATH.stat().st_size//1024} KB)")


if __name__ == "__main__":
    main()
