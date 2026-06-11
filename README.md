# GRE Prep — Interactive practice from the 5 lb. Book

Turns `Magoosh_Questions_and_Answers.pdf` (the *5 lb. Book of GRE Practice
Problems*) into a local, interactive quiz app. Browse by topic, answer
questions of every type in the book, get instant grading, and see the book's
own explanation for each question. Progress is saved to disk and survives
restarts.

## Quick start

```bash
./run.sh
```

Then open <http://127.0.0.1:8000>. On first run this creates a project-local
virtual environment (`.venv/`) and installs PyMuPDF into it — so it never
touches your system or Homebrew Python. After that, startup is instant.

Manual equivalent:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python3 backend/parse_pdf.py      # only if data/book.json is missing
python3 backend/server.py         # serves the app on :8000  (PORT=xxxx to change)
```

## What it does

- **All question types** — single-answer multiple choice, "select all that
  apply", Sentence Equivalence (pick two), one-blank and multi-blank Text
  Completions (each blank a separate column of choices), Quantitative
  Comparison, numeric entry, and Reading / Logic passages with several
  questions sharing one passage.
- **Topic-by-topic navigation** — every chapter and the verbal/math practice
  sections appear in the sidebar, grouped, with a per-topic progress bar.
- **Instant feedback** — auto-gradable questions are marked right/wrong and the
  correct choice is highlighted inline. ~87% of questions grade automatically;
  for the rest (and always), the book's verbatim answer + explanation is shown.
- **Faithful rendering** — questions, figures, charts, and answer explanations
  are rendered straight from the PDF as images, so math notation and diagrams
  are exactly as printed.
- **Persistent progress** — every answer is written to `data/progress.json`
  immediately, so stopping and restarting the server loses nothing. Use
  "Reset topic" to clear a topic.
- **Built-in dictionary** — a toggleable right sidebar (📖 button, bottom-right)
  with an offline dictionary. Look up any word to see definitions grouped by
  part of speech, usage examples, synonyms, and antonyms — all from WordNet, no
  internet required. It also lists the book's own ~1,380 vocabulary words
  (Appendix A), filterable and click-to-define. The panel's open/closed state is
  remembered.

## How it works

`backend/parse_pdf.py` walks the PDF's table of contents to find each chapter's
question pages and its answer pages (answers live at the end of each section).
It segments sequentially numbered questions/answers, infers the question type
from the surrounding text, extracts the answer choices, and reads the **bold
answer** that the book prints at the start of each explanation to build an
auto-grading key. Each question stores the page rectangles it occupies; the
backend renders those rectangles to PNG on demand (`/api/clip`) and caches them.

`backend/server.py` is a dependency-light stdlib HTTP server (only PyMuPDF is
required) exposing:

| Endpoint | Purpose |
|---|---|
| `GET /api/topics` | topics + progress summary |
| `GET /api/topic/<id>` | a topic's questions (answer keys withheld) |
| `GET /api/clip?page&y0&y1` | PNG render of a PDF region |
| `POST /api/submit` | grade an answer, save progress, reveal the answer |
| `POST /api/reveal` | reveal the answer without grading |
| `POST /api/reset` | clear progress for a topic |
| `GET /api/vocab` | the book's Appendix A vocabulary words |
| `GET /api/define?word=` | offline WordNet definition + synonyms/antonyms |

The dictionary uses WordNet via NLTK (downloaded once into the venv by
`run.sh`), so lookups are fully offline. If WordNet isn't available, the panel
still works and offers links to Merriam-Webster / Wordnik instead.

`frontend/` is a static HTML/CSS/JS single-page app — no build step.

## Notes / limitations

- Answer keys are withheld from the topic payload until you submit or reveal, so
  they aren't sitting in the page source.
- A handful of figure-only questions print their number inside an image rather
  than as text; their content is preserved but merged into the previous
  question, which can make a chapter's question count differ from its answer
  count by one or two. The book's full answer key for those questions is still
  shown.
- `data/book.json` is committed so the app runs without a parse step; delete it
  and run `python3 backend/parse_pdf.py` to rebuild from the PDF. The rendered
  clip cache (`data/clipcache/`) and your `data/progress.json` are git-ignored.
