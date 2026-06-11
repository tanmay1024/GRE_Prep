"use strict";

const api = {
  topics: () => fetch("/api/topics").then(r => r.json()),
  topic: id => fetch("/api/topic/" + id).then(r => r.json()),
  submit: (qid, answer) => post("/api/submit", { qid, answer }),
  reveal: qid => post("/api/reveal", { qid }),
  reset: topic => post("/api/reset", { topic }),
};
function post(url, body) {
  return fetch(url, { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body) }).then(r => r.json());
}
function clipUrl(c) { return `/api/clip?page=${c.page}&y0=${c.y0}&y1=${c.y1}`; }
const $ = sel => document.querySelector(sel);

let state = { topicList: [], topic: null, idx: 0, sel: null };

const TYPE_LABEL = {
  mc: "Multiple choice — select one", mc_multi: "Multiple choice — select all that apply",
  se: "Sentence Equivalence — select two", tc1: "Text Completion — one blank",
  tc_multi: "Text Completion — multiple blanks", qc: "Quantitative Comparison",
  open: "Numeric / open entry",
};

async function loadTopics() {
  state.topicList = await api.topics();
  const host = $("#topics");
  host.innerHTML = "";
  for (const grp of state.topicList) {
    const gt = document.createElement("div");
    gt.className = "group-title";
    gt.textContent = grp.group;
    host.appendChild(gt);
    for (const t of grp.topics) {
      const el = document.createElement("div");
      el.className = "topic" + (state.topic && state.topic.id === t.id ? " active" : "");
      el.dataset.id = t.id;
      const pct = t.q_count ? Math.round(100 * t.answered / t.q_count) : 0;
      el.innerHTML = `<div class="t-name">${esc(t.title)}</div>
        <div class="t-meta"><span>${t.answered}/${t.q_count} done</span>
        <span>${t.correct} correct</span></div>
        <div class="bar"><i style="width:${pct}%"></i></div>`;
      el.onclick = () => openTopic(t.id);
      host.appendChild(el);
    }
  }
}

async function openTopic(id) {
  state.topic = await api.topic(id);
  state.idx = 0;
  $("#welcome").hidden = true;
  $("#quiz").hidden = false;
  $("#topic-title").textContent = state.topic.title;
  document.querySelectorAll(".topic").forEach(e =>
    e.classList.toggle("active", e.dataset.id === id));
  renderNav();
  renderQuestion();
  updateProgressLine();
}

function updateProgressLine() {
  const qs = state.topic.questions;
  const done = qs.filter(q => q.progress && (q.progress.answer !== undefined && q.progress.answer !== null || q.progress.revealed)).length;
  const correct = qs.filter(q => q.progress && q.progress.correct).length;
  $("#quiz-progress").textContent = `${done}/${qs.length} attempted · ${correct} correct`;
}

function renderNav() {
  const nav = $("#qnav");
  nav.innerHTML = "";
  state.topic.questions.forEach((q, i) => {
    const b = document.createElement("button");
    b.className = "qbtn";
    b.textContent = q.number;
    if (i === state.idx) b.classList.add("cur");
    const pr = q.progress;
    if (pr) {
      if (pr.correct === true) b.classList.add("correct");
      else if (pr.correct === false) b.classList.add("wrong");
      else b.classList.add("seen");
    }
    b.onclick = () => { state.idx = i; renderNav(); renderQuestion(); };
    nav.appendChild(b);
  });
}

function clipsHtml(clips) {
  return clips.map(c => `<img class="clip-img" loading="lazy" src="${clipUrl(c)}">`).join("");
}

function renderQuestion() {
  const q = state.topic.questions[state.idx];
  state.sel = restoreSelection(q);
  const host = $("#question");
  let html = "";
  if (q.passage_clips && q.passage_clips.length)
    html += `<div class="passage"><div class="label">Passage</div>${clipsHtml(q.passage_clips)}</div>`;
  html += `<div class="qtype-tag">${TYPE_LABEL[q.type] || q.type}</div>`;
  html += `<div class="qbody">${clipsHtml(q.clips)}</div>`;
  html += `<div id="answer-area"></div>`;
  html += `<div class="actions">
      <button class="btn" id="check-btn">Submit answer</button>
      <button class="ghost" id="show-btn">Show correct answer</button>
    </div>`;
  html += `<div id="result"></div>`;
  host.innerHTML = html;
  renderInputs(q);
  $("#check-btn").onclick = onSubmit;
  $("#show-btn").onclick = onReveal;
  $("#prev-btn").onclick = () => move(-1);
  $("#next-btn").onclick = () => move(1);
  $("#qcounter").textContent = `Question ${state.idx + 1} of ${state.topic.questions.length}`;
  if (q.reveal) showReveal(q, q.progress && q.progress.correct);
  syncInputs(q);
}

function restoreSelection(q) {
  if (q.progress && q.progress.answer !== undefined && q.progress.answer !== null)
    return q.progress.answer;
  if (q.type === "mc_multi" || q.type === "se") return [];
  if (q.type === "tc_multi") return new Array(q.blanks).fill(null);
  return null;
}

function renderInputs(q) {
  const area = $("#answer-area");
  if (q.type === "open") {
    area.innerHTML = `<div class="numeric"><input id="num-in" type="text"
      placeholder="Type your answer (e.g. 147 or 3/4)"></div>`;
    const inp = $("#num-in");
    if (typeof state.sel === "string") inp.value = state.sel;
    inp.oninput = () => { state.sel = inp.value; };
    return;
  }
  if (q.type === "tc_multi") {
    const labels = ["Blank (i)", "Blank (ii)", "Blank (iii)"];
    let h = `<div class="blank-cols">`;
    (q.blank_options || []).forEach((col, bi) => {
      h += `<div class="blank-col blank-group"><h4>${labels[bi] || "Blank " + (bi + 1)}</h4>
        <div class="options">`;
      col.forEach(opt => {
        h += `<label class="opt"><input type="radio" name="blank${bi}" value="${escAttr(opt)}">
          <span>${esc(opt)}</span></label>`;
      });
      h += `</div></div>`;
    });
    h += `</div>`;
    area.innerHTML = h;
    area.querySelectorAll("input").forEach(inp => {
      inp.onchange = () => {
        const bi = +inp.name.replace("blank", "");
        if (!Array.isArray(state.sel)) state.sel = new Array(q.blanks).fill(null);
        state.sel[bi] = inp.value;
        markSelections(q);
      };
    });
    return;
  }
  // mc / mc_multi / se / qc
  const multi = (q.type === "mc_multi" || q.type === "se");
  const inputType = multi ? "checkbox" : "radio";
  let h = `<div class="options">`;
  (q.options || []).forEach(o => {
    const val = o.label || o.text;
    const display = o.label ? `<span class="mark">${o.label}</span> ${esc(o.text)}` : esc(o.text);
    h += `<label class="opt"><input type="${inputType}" name="opt" value="${escAttr(val)}">
      <span>${display}</span></label>`;
  });
  h += `</div>`;
  area.innerHTML = h;
  area.querySelectorAll("input").forEach(inp => {
    inp.onchange = () => {
      if (multi) {
        const checked = [...area.querySelectorAll("input:checked")].map(i => i.value);
        state.sel = checked;
      } else {
        state.sel = inp.value;
      }
      markSelections(q);
    };
  });
}

function syncInputs(q) {
  const area = $("#answer-area");
  if (q.type === "open") return;
  if (q.type === "tc_multi") {
    if (Array.isArray(state.sel))
      state.sel.forEach((v, bi) => {
        if (v != null) {
          const el = area.querySelector(`input[name="blank${bi}"][value="${cssAttr(v)}"]`);
          if (el) el.checked = true;
        }
      });
  } else {
    const vals = Array.isArray(state.sel) ? state.sel : (state.sel != null ? [state.sel] : []);
    vals.forEach(v => {
      const el = area.querySelector(`input[value="${cssAttr(v)}"]`);
      if (el) el.checked = true;
    });
  }
  markSelections(q);
}

function markSelections(q) {
  const area = $("#answer-area");
  area.querySelectorAll(".opt").forEach(l => {
    const inp = l.querySelector("input");
    l.classList.toggle("sel", inp.checked);
  });
}

function selectionEmpty() {
  const s = state.sel;
  if (s == null) return true;
  if (Array.isArray(s)) return s.filter(x => x != null && x !== "").length === 0;
  if (typeof s === "string") return s.trim() === "";
  return false;
}

async function onSubmit() {
  const q = state.topic.questions[state.idx];
  if (selectionEmpty()) { flashResult("Select or type an answer first.", "neutral"); return; }
  const res = await api.submit(q.id, state.sel);
  q.reveal = res.reveal;
  q.progress = { answer: state.sel, correct: res.correct, revealed: true };
  showReveal(q, res.correct);
  renderNav();
  updateProgressLine();
  refreshSidebarCounts();
}

async function onReveal() {
  const q = state.topic.questions[state.idx];
  const res = await api.reveal(q.id);
  q.reveal = res.reveal;
  if (!q.progress) q.progress = { answer: null, correct: null, revealed: true };
  else q.progress.revealed = true;
  showReveal(q, q.progress.correct);
  renderNav();
  updateProgressLine();
  refreshSidebarCounts();
}

function showReveal(q, correct) {
  const r = $("#result");
  let v = "";
  if (correct === true) v = `<div class="verdict ok">✓ Correct!</div>`;
  else if (correct === false) v = `<div class="verdict bad">✗ Not quite — see the explanation below.</div>`;
  else v = `<div class="verdict neutral">Answer revealed below (this type isn't auto-graded).</div>`;

  const rev = q.reveal || {};
  let box = `<div class="answer-box"><div class="ans-head">Correct answer & explanation</div><div class="ans-body">`;
  if (rev.answer_clips && rev.answer_clips.length) {
    box += clipsHtml(rev.answer_clips);
  } else if (rev.answer_text) {
    box += `<div class="answer-text">${esc(rev.answer_text)}</div>`;
  } else {
    box += `<div class="muted">No explanation text found for this question.</div>`;
  }
  box += `</div></div>`;
  r.innerHTML = v + box;

  // highlight the correct options inline if we have a key
  highlightKey(q);
}

function highlightKey(q) {
  const key = q.reveal && q.reveal.key;
  const area = $("#answer-area");
  if (!key) return;
  if (key.mode === "letters") {
    area.querySelectorAll(".opt").forEach(l => {
      const v = l.querySelector("input").value;
      if (key.value.includes(v)) l.classList.add("key");
      else if (l.classList.contains("sel")) l.classList.add("misfire");
    });
  } else if (key.mode === "words") {
    const wants = key.value.map(s => s.toLowerCase());
    area.querySelectorAll(".opt").forEach(l => {
      const v = l.querySelector("input").value.toLowerCase();
      if (wants.includes(v)) l.classList.add("key");
      else if (l.classList.contains("sel")) l.classList.add("misfire");
    });
  }
}

function flashResult(msg, kind) {
  $("#result").innerHTML = `<div class="verdict ${kind}">${esc(msg)}</div>`;
}

function move(d) {
  const n = state.topic.questions.length;
  state.idx = (state.idx + d + n) % n;
  renderNav();
  renderQuestion();
}

async function refreshSidebarCounts() {
  // cheap: reload summary so the sidebar bars stay in sync
  const list = await api.topics();
  state.topicList = list;
  const cur = state.topic && state.topic.id;
  for (const grp of list) for (const t of grp.topics) {
    const el = document.querySelector(`.topic[data-id="${t.id}"]`);
    if (!el) continue;
    const pct = t.q_count ? Math.round(100 * t.answered / t.q_count) : 0;
    el.querySelector(".t-meta").innerHTML =
      `<span>${t.answered}/${t.q_count} done</span><span>${t.correct} correct</span>`;
    el.querySelector(".bar > i").style.width = pct + "%";
  }
}

$("#reset-btn").onclick = async () => {
  if (!state.topic) return;
  if (!confirm("Reset all progress for this topic?")) return;
  await api.reset(state.topic.id);
  await openTopic(state.topic.id);
  refreshSidebarCounts();
};

// helpers
function esc(s) { return String(s == null ? "" : s)
  .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;"); }
function escAttr(s) { return esc(s).replace(/"/g, "&quot;"); }
function cssAttr(s) { return String(s).replace(/(["\\])/g, "\\$1"); }

/* ---------------- Dictionary sidebar ---------------- */
const DICT_KEY = "gre_dict_open";
let vocabWords = [];

function setDictVisible(show) {
  $("#dict").classList.toggle("hidden", !show);
  localStorage.setItem(DICT_KEY, show ? "1" : "0");
}

async function initDict() {
  $("#dict-toggle").onclick = () => setDictVisible(true);
  $("#dict-close").onclick = () => setDictVisible(false);
  $("#dict-go").onclick = () => lookup($("#dict-input").value);
  $("#dict-input").addEventListener("keydown", e => { if (e.key === "Enter") lookup($("#dict-input").value); });
  $("#vocab-filter").addEventListener("input", e => renderVocab(e.target.value));

  setDictVisible(localStorage.getItem(DICT_KEY) === "1");
  try {
    const data = await fetch("/api/vocab").then(r => r.json());
    vocabWords = data.words || [];
    $("#vocab-count").textContent = vocabWords.length;
    renderVocab("");
  } catch (_) { /* vocab list optional */ }
}

function renderVocab(filter) {
  const f = (filter || "").trim().toLowerCase();
  const list = $("#vocab-list");
  const words = f ? vocabWords.filter(w => w.toLowerCase().includes(f)) : vocabWords;
  const shown = words.slice(0, 400);
  list.innerHTML = shown.map(w =>
    `<div class="vocab-word" data-w="${escAttr(w)}">${esc(w)}</div>`).join("") +
    (words.length > shown.length ? `<div class="muted" style="padding:6px 8px">+${words.length - shown.length} more — keep typing…</div>` : "");
  list.querySelectorAll(".vocab-word").forEach(el =>
    el.onclick = () => { $("#dict-input").value = el.dataset.w; lookup(el.dataset.w); });
}

async function lookup(word) {
  word = (word || "").trim();
  if (!word) return;
  setDictVisible(true);
  const box = $("#dict-result");
  box.innerHTML = `<div class="muted">Looking up “${esc(word)}”…</div>`;
  let res;
  try {
    res = await fetch("/api/define?word=" + encodeURIComponent(word)).then(r => r.json());
  } catch (_) {
    box.innerHTML = `<div class="err">Couldn't reach the dictionary service.</div>`;
    return;
  }
  box.innerHTML = renderDefinition(res);
}

function renderDefinition(res) {
  let h = `<div><span class="word">${esc(res.word)}</span>`;
  if (res.phonetic) h += `<span class="phon">${esc(res.phonetic)}</span>`;
  h += `</div>`;
  if (res.meanings && res.meanings.length) {
    for (const m of res.meanings) {
      if (m.partOfSpeech) h += `<div class="pos">${esc(m.partOfSpeech)}</div>`;
      h += `<ol>`;
      for (const d of m.definitions) {
        h += `<li>${esc(d.definition)}`;
        if (d.example) h += `<span class="ex">“${esc(d.example)}”</span>`;
        h += `</li>`;
      }
      h += `</ol>`;
    }
    if (res.synonyms && res.synonyms.length)
      h += `<div class="rel"><span class="rel-label">Synonyms:</span> ${res.synonyms.map(esc).join(", ")}</div>`;
    if (res.antonyms && res.antonyms.length)
      h += `<div class="rel"><span class="rel-label">Antonyms:</span> ${res.antonyms.map(esc).join(", ")}</div>`;
    h += `<div class="links" style="margin-top:10px">` + dictLinks(res.lookup) + `</div>`;
    return h;
  }
  // error / not found
  const msg = res.error === "not_found"
    ? `Not in WordNet: “${esc(res.lookup || res.word)}”. Try a dictionary site:`
    : res.error === "no_corpus"
      ? `WordNet data isn't installed. Run <code>./run.sh</code> once with internet, or try:`
      : `Couldn't look that up. Try these:`;
  h += `<div class="err">${msg}</div>`;
  h += `<div class="links">` + (res.links && res.links.length
    ? res.links.map(l => `<a href="${escAttr(l.url)}" target="_blank" rel="noopener">${esc(l.label)} ↗</a>`).join("")
    : dictLinks(res.lookup || res.word)) + `</div>`;
  return h;
}

function dictLinks(word) {
  const w = encodeURIComponent(word || "");
  return [
    ["Merriam-Webster", `https://www.merriam-webster.com/dictionary/${w}`],
    ["Wordnik", `https://www.wordnik.com/words/${w}`],
  ].map(([n, u]) => `<a href="${u}" target="_blank" rel="noopener">${n} ↗</a>`).join("");
}

loadTopics();
initDict();
