const state = {
  repos: [],
  repoId: null,
  conversationId: null,
  source: "git_url",
  health: null,
  pollTimer: null,
  asking: false,
  viewerToken: 0,
};

const $ = (id) => document.getElementById(id);
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

function escapeHtml(text) {
  return String(text ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

/* ---------- references and citations ---------- */

function shortName(name) {
  return String(name || "").replace(/\(\)$/, "").split(/\.|::/).pop();
}

// Finds the reference an inline code span refers to: `create_token`, `create_token()`, `Indexer.index` or a file path.
function matchReference(text, references) {
  const plain = text.replace(/\(.*\)$/, "").trim();
  if (!plain || !references) return -1;
  const exact = references.findIndex((r) => r.name === plain || r.file_path === plain);
  if (exact >= 0) return exact;
  return references.findIndex((r) => shortName(r.name) === shortName(plain) && /^[\w.:]+$/.test(plain));
}

function inline(text, references) {
  // code spans are swapped for placeholders so emphasis never applies inside them
  const spans = [];
  const protectedText = String(text ?? "").replace(/`([^`]+)`/g, (_, code) => {
    const i = matchReference(code, references);
    if (i >= 0) {
      const ok = references[i].verified;
      spans.push(`<button type="button" class="cite${ok ? "" : " unproven"}" data-ref="${i}"${ok ? "" : ' aria-description="could not be verified"'}>${escapeHtml(code)}</button>`);
    } else {
      spans.push(`<code>${escapeHtml(code)}</code>`);
    }
    return `\u0000${spans.length - 1}\u0000`;
  });
  return escapeHtml(protectedText)
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[^*\w])\*([^*\s][^*]*?)\*(?!\w)/g, "$1<em>$2</em>")
    .replace(/\u0000(\d+)\u0000/g, (_, i) => spans[Number(i)]);
}

// Small markdown renderer: fenced code, headings, lists and paragraphs are all the answers use.
function renderMarkdown(markdown, references) {
  const out = [];
  const lines = String(markdown ?? "").split("\n");
  const listItem = /^\s*([-*]|\d+\.)\s+/;
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (line.trim().startsWith("```")) {
      const body = [];
      i += 1;
      while (i < lines.length && !lines[i].trim().startsWith("```")) body.push(lines[i++]);
      i += 1;
      out.push(`<pre><code>${escapeHtml(body.join("\n"))}</code></pre>`);
      continue;
    }
    const heading = line.match(/^(#{1,6})\s+(.*)$/);
    if (heading) {
      out.push(`<h3>${inline(heading[2], references)}</h3>`);
      i += 1;
      continue;
    }
    if (listItem.test(line)) {
      const ordered = /^\s*\d+\.\s+/.test(line);
      const start = ordered ? parseInt(line.trim(), 10) : 1;
      const items = [];
      while (i < lines.length && listItem.test(lines[i])) {
        items.push(`<li>${inline(lines[i].replace(listItem, ""), references)}</li>`);
        i += 1;
      }
      out.push(ordered ? `<ol start="${start}">${items.join("")}</ol>` : `<ul>${items.join("")}</ul>`);
      continue;
    }
    if (!line.trim()) { i += 1; continue; }
    const paragraph = [];
    while (i < lines.length && lines[i].trim() && !lines[i].trim().startsWith("```") && !/^(#{1,6})\s/.test(lines[i]) && !listItem.test(lines[i])) {
      paragraph.push(lines[i++]);
    }
    out.push(`<p>${inline(paragraph.join(" "), references)}</p>`);
  }
  return out.join("");
}

/* ---------- api ---------- */

function authHeaders() {
  const key = localStorage.getItem("apiKey");
  return key ? { "X-API-Key": key } : {};
}

async function api(path, options = {}) {
  const headers = { "Content-Type": "application/json", ...authHeaders(), ...(options.headers || {}) };
  const response = await fetch(path, { ...options, headers });
  if (response.status === 204) return null;
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = Array.isArray(body.detail) ? body.detail.map((d) => d.msg).join("; ") : body.detail;
    throw new Error(detail || `Request failed (${response.status})`);
  }
  return body;
}

// POST that answers with server-sent events; calls onEvent(kind, data) for each one.
async function streamEvents(path, body, onEvent) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    const detail = (await response.json().catch(() => ({}))).detail;
    throw new Error((Array.isArray(detail) ? detail.map((d) => d.msg).join("; ") : detail) || `Request failed (${response.status})`);
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let cut;
    while ((cut = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, cut);
      buffer = buffer.slice(cut + 2);
      const kind = (block.match(/^event: (.*)$/m) || [])[1];
      const data = (block.match(/^data: (.*)$/m) || [])[1];
      if (kind && data) onEvent(kind, JSON.parse(data));
    }
  }
}

/* ---------- rail and header ---------- */

function dot(status) {
  return `<span class="dot ${escapeHtml(status)}" title="${escapeHtml(status)}"></span>`;
}

function currentRepo() {
  return state.repos.find((r) => r.id === state.repoId);
}

function isBusy(repo) {
  return ["queued", "cloning", "indexing"].includes(repo.status);
}

function renderRepos() {
  const list = $("repo-list");
  list.innerHTML = "";
  $("repo-empty").hidden = state.repos.length > 0;
  for (const repo of state.repos) {
    const li = document.createElement("li");
    li.className = repo.id === state.repoId ? "on" : "";
    const detail = repo.status === "ready" ? `${repo.chunk_count.toLocaleString()} chunks` : repo.status_detail || repo.status;
    li.innerHTML = `<div class="repo-name">${dot(repo.status)}<span>${escapeHtml(repo.name)}</span></div>
      <div class="repo-meta" title="${escapeHtml(repo.status_detail || "")}">${escapeHtml(detail)}</div>`;
    li.onclick = () => { selectRepo(repo.id); closeRail(); };
    list.appendChild(li);
  }
}

function timeAgo(utc) {
  if (!utc) return "";
  const seconds = (Date.now() - new Date(utc.replace(" ", "T") + "Z").getTime()) / 1000;
  if (!Number.isFinite(seconds)) return "";
  if (seconds < 90) return "just now";
  if (seconds < 5400) return `${Math.round(seconds / 60)} minutes ago`;
  if (seconds < 129600) return `${Math.round(seconds / 3600)} hours ago`;
  return `${Math.round(seconds / 86400)} days ago`;
}

function renderHeader() {
  const repo = currentRepo();
  const header = $("repo-header");
  const menu = '<button type="button" class="quiet menu" id="toggle-rail" aria-controls="rail" aria-expanded="false">Menu</button>';
  if (!repo) {
    header.innerHTML = `${menu}<span class="top-meta">No repository selected</span>`;
  } else {
    const where = repo.source_url || repo.root_path;
    const busy = isBusy(repo);
    const meta = busy ? repo.status_detail || repo.status : repo.last_indexed_at ? `Indexed ${timeAgo(repo.last_indexed_at)} from ${where}` : where;
    header.innerHTML = `${menu}<div class="grow"><div class="top-name">${dot(repo.status)}${escapeHtml(repo.name)}</div>
      <div class="top-meta" title="${escapeHtml(where)}">${escapeHtml(meta)}</div></div>
      <button type="button" class="quiet" id="reindex" ${busy ? "disabled" : ""}>${busy ? "Indexing" : "Re-index"}</button>`;
    $("reindex").onclick = reindex;
  }
  $("toggle-rail").onclick = toggleRail;
  const ready = Boolean(repo && repo.last_indexed_at);
  const llm = Boolean(state.health && state.health.llm.configured);
  $("question").disabled = !ready;
  $("ask-button").disabled = !ready || !llm || state.asking;
  $("question").placeholder = !repo ? "Add a repository to start"
    : !ready ? "Waiting for indexing to finish"
    : !llm ? "No LLM configured on the server (set GROQ_API_KEY)"
    : `Ask how ${repo.name} works`;
  if (!$("messages").children.length || $("messages").querySelector(".empty")) renderEmpty();
}

const EXAMPLES = [
  "Where does a request enter the system, and what happens next?",
  "Which functions write to the database?",
  "How are errors reported back to the caller?",
];

function countsSentence(detail) {
  const found = {};
  for (const [, n, label] of String(detail || "").matchAll(/(\d[\d,]*) (files|chunks|graph edges)/g)) found[label] = n;
  if (!found.files) return "";
  return `${found.files} files, split into ${found.chunks} functions, classes and sections, with ${found["graph edges"]} links between them.`;
}

function renderEmpty() {
  const repo = currentRepo();
  const box = $("messages");
  if (!repo) {
    box.innerHTML = `<section class="empty"><h1>Ask a codebase how it works.</h1>
      <p class="lede">Index a repository from a git URL${state.health && state.health.allow_local_paths ? " or a local folder" : ""}. Every function, class and file an answer names is checked against the code before you see it.</p></section>`;
    return;
  }
  const ready = Boolean(repo.last_indexed_at);
  const lede = ready
    ? `${countsSentence(repo.status_detail) || `${repo.chunk_count.toLocaleString()} chunks indexed.`} Names in an answer are highlighted once they have been found in the code; select one to read it.`
    : escapeHtml(repo.status_detail || "Indexing has not finished yet.");
  const examples = ready ? `<div class="examples"><h2>Questions to start with</h2>${EXAMPLES.map((q) =>
    `<button type="button" class="example">${escapeHtml(q)}</button>`).join("")}</div>` : "";
  box.innerHTML = `<section class="empty"><h1>${escapeHtml(repo.name)}</h1><p class="lede">${escapeHtml(lede)}</p>${examples}</section>`;
  box.querySelectorAll(".example").forEach((b) => (b.onclick = () => { $("question").value = b.textContent; resizeComposer(); $("ask").requestSubmit(); }));
}

async function loadRepos() {
  state.repos = await api("/api/repos");
  renderRepos();
  renderHeader();
  clearTimeout(state.pollTimer);
  if (state.repos.some(isBusy)) state.pollTimer = setTimeout(loadRepos, 2000);
}

async function selectRepo(id) {
  state.repoId = id;
  state.conversationId = null;
  localStorage.setItem("repoId", id);
  $("messages").innerHTML = "";
  closeViewer();
  renderRepos();
  renderHeader();
  await loadConversations();
}

async function loadConversations() {
  const section = $("conversations-section");
  if (!state.repoId) { section.hidden = true; return; }
  const conversations = await api(`/api/repos/${state.repoId}/conversations`).catch(() => []);
  section.hidden = conversations.length === 0;
  const list = $("conversation-list");
  list.innerHTML = "";
  for (const c of conversations) {
    const li = document.createElement("li");
    li.textContent = c.title || "Untitled";
    li.title = c.title || "";
    li.className = c.id === state.conversationId ? "on" : "";
    li.onclick = () => { openConversation(c.id); closeRail(); };
    list.appendChild(li);
  }
}

async function openConversation(id) {
  state.conversationId = id;
  const messages = await api(`/api/conversations/${id}/messages`);
  $("messages").innerHTML = "";
  let turn = null;
  for (const m of messages) {
    if (m.role === "user") turn = addTurn(m.content, false);
    else if (turn) fillTurn(turn, { answer: m.content, ...(m.metadata || {}) });
  }
  $("messages").querySelector(".turn")?.scrollIntoView({ block: "start" });
  await loadConversations();
}

/* ---------- turns ---------- */

const STEP_LABELS = { plan_queries: "Plan searches", retrieve: "Retrieve", generate: "Draft", verify: "Verify", correct: "Correct" };

function stepsHtml(steps) {
  if (!steps.length) return "";
  return `<ol class="steps">${steps.map((s) => {
    const cls = s.running ? "run" : s.step === "verify" && !s.skipped ? (s.verified ? "pass" : "fail") : "done";
    const ms = s.running ? "" : ` <span class="ms">${s.ms < 1000 ? `${s.ms} ms` : `${(s.ms / 1000).toFixed(1)} s`}</span>`;
    return `<li class="${cls}"><span class="s">${STEP_LABELS[s.step] || escapeHtml(s.step)}${ms}</span></li>`;
  }).join("")}</ol>`;
}

function issuesHtml(steps) {
  const failed = steps.filter((s) => s.step === "verify" && !s.verified && s.issues && s.issues.length);
  if (!failed.length) return "";
  const items = failed.flatMap((s) => s.issues).map((i) => `<li>${escapeHtml(i)}</li>`);
  return `<ul class="issues">${items.join("")}</ul>`;
}

function addTurn(question, live = true) {
  $("messages").querySelector(".empty")?.remove();
  const turn = document.createElement("article");
  turn.className = "turn";
  turn.innerHTML = `<h2 class="question">${escapeHtml(question)}</h2><div class="progress"></div><div class="body"></div>`;
  $("messages").appendChild(turn);
  if (live) {
    turn.steps = [];
    renderProgress(turn);
    turn.scrollIntoView({ block: "start", behavior: "smooth" });
  }
  return turn;
}

function renderProgress(turn) {
  const steps = turn.steps || [];
  turn.querySelector(".progress").innerHTML = steps.length ? stepsHtml(steps) + issuesHtml(steps)
    : `<ol class="steps"><li class="run"><span class="s">Starting</span></li></ol>`;
}

function onStep(turn, event) {
  if (event.type === "start") {
    turn.steps.push({ step: event.step, running: true });
  } else {
    const open = [...turn.steps].reverse().find((s) => s.step === event.step && s.running);
    if (open) Object.assign(open, event, { running: false });
    else turn.steps.push({ ...event, running: false });
  }
  renderProgress(turn);
}

function verdictHtml(result) {
  if (result.verified === undefined) return "";
  const total = (result.references || []).length;
  const rounds = result.corrections ? `, after ${plural(result.corrections, "correction")}` : "";
  if (result.verified) {
    const what = total === 1 ? "The one name it cites was found in the code" : total ? `All ${total} names it cites were found in the code` : "It cites no code";
    return `<p class="verdict ok"><strong>Verified.</strong> ${what}${rounds}.</p>`;
  }
  const bad = (result.references || []).filter((r) => !r.verified).length;
  return `<p class="verdict bad"><strong>Not verified.</strong> ${bad ? `${plural(bad, "name")} could not be found where the answer says` : "Some references could not be confirmed"}${rounds}.</p>`;
}

function citedHtml(references) {
  if (!references || !references.length) return "";
  const items = references.map((r, i) => {
    const lines = r.start_line ? `:${r.start_line}${r.end_line && r.end_line !== r.start_line ? "-" + r.end_line : ""}` : "";
    return `<li><button type="button" class="ref" data-ref="${i}">
      <span class="mark ${r.verified ? "ok" : "bad"}" aria-label="${r.verified ? "verified" : "not found"}">${r.verified ? "✓" : "✗"}</span>
      <span class="ref-name">${escapeHtml(r.name)}</span>
      <span class="ref-file">${escapeHtml(r.file_path ? r.file_path + lines : "no file given")}</span></button></li>`;
  });
  return `<section class="cited"><h3>Cited</h3><ul>${items.join("")}</ul></section>`;
}

function builtHtml(sources) {
  if (!sources || !sources.length) return "";
  const items = sources.map((s, i) => {
    const name = s.parent_class ? `${s.parent_class}.${s.name}` : s.name;
    const why = (s.reasons && s.reasons.length ? s.reasons : s.retrieved_by).join(", ");
    return `<li><button type="button" class="chunk" data-source="${i}"><span class="chunk-name">${escapeHtml(name)}</span>
      <span class="chunk-why">${escapeHtml(why)}</span></button></li>`;
  });
  return `<details class="built"><summary>Read ${plural(sources.length, "piece")} of code to answer this</summary><ul class="chunks">${items.join("")}</ul></details>`;
}

function fillTurn(turn, result) {
  if (result.trace && result.trace.length) {
    turn.steps = result.trace.map((t) => ({ ...t, running: false }));
    renderProgress(turn);
  }
  const references = result.references || [];
  turn.querySelector(".body").innerHTML = verdictHtml(result)
    + `<div class="prose">${renderMarkdown(result.answer, references)}</div>`
    + citedHtml(references) + builtHtml(result.sources);
  turn.querySelectorAll("[data-ref]").forEach((el) => (el.onclick = () => openReference(references[Number(el.dataset.ref)])));
  turn.querySelectorAll("[data-source]").forEach((el) => (el.onclick = () => {
    const s = result.sources[Number(el.dataset.source)];
    openLocation({ name: s.parent_class ? `${s.parent_class}.${s.name}` : s.name, file_path: s.file_path, start_line: s.start_line, end_line: s.end_line });
  }));
}

async function ask(event) {
  event.preventDefault();
  const question = $("question").value.trim();
  if (!question || !state.repoId || state.asking) return;
  $("question").value = "";
  resizeComposer();
  const failed = [...$("messages").querySelectorAll(".turn")].pop();
  if (failed && failed.querySelector(".failed-turn") && failed.querySelector(".question").textContent === question) failed.remove();
  const turn = addTurn(question);
  state.asking = true;
  renderHeader();
  try {
    let result = null;
    let failure = null;
    await streamEvents(`/api/repos/${state.repoId}/query/stream`, { question, conversation_id: state.conversationId }, (kind, data) => {
      if (kind === "step") onStep(turn, data);
      if (kind === "result") result = data;
      if (kind === "error") failure = data.detail;
    });
    if (failure || !result) throw new Error(failure || "The answer stream ended early");
    state.conversationId = result.conversation_id;
    fillTurn(turn, result);
    await loadConversations();
  } catch (error) {
    turn.querySelector(".progress").innerHTML = "";
    turn.querySelector(".body").innerHTML = `<p class="failed-turn">${escapeHtml(error.message)}</p>`;
    if (!$("question").value) { $("question").value = question; resizeComposer(); }
  } finally {
    state.asking = false;
    renderHeader();
    $("question").focus();
  }
}

/* ---------- code viewer ---------- */

const LANGUAGES = { py: "python", js: "javascript", jsx: "javascript", mjs: "javascript", ts: "typescript", tsx: "typescript",
  cpp: "cpp", cc: "cpp", cxx: "cpp", hpp: "cpp", h: "cpp", md: "markdown", json: "json", yml: "yaml", yaml: "yaml", toml: "ini" };

// Highlights a whole snippet, then splits the HTML into lines, reopening any span a line break cuts through.
function highlightLines(lines, filePath) {
  const language = LANGUAGES[(filePath.split(".").pop() || "").toLowerCase()];
  const code = lines.join("\n");
  if (!window.hljs || !language || !hljs.getLanguage(language)) return lines.map(escapeHtml);
  const html = hljs.highlight(code, { language, ignoreIllegals: true }).value;
  const out = [];
  const open = [];
  let line = "";
  for (const part of html.split(/(<span[^>]*>|<\/span>|\n)/)) {
    if (!part) continue;
    if (part === "\n") { out.push(line + "</span>".repeat(open.length)); line = open.join(""); }
    else if (part.startsWith("<span")) { open.push(part); line += part; }
    else if (part === "</span>") { open.pop(); line += part; }
    else line += part;
  }
  out.push(line);
  return out;
}

function openViewer(name, path) {
  $("viewer").hidden = false;
  document.body.classList.add("viewing");
  $("viewer-name").textContent = name;
  $("viewer-path").textContent = path;
}

function closeViewer() {
  $("viewer").hidden = true;
  document.body.classList.remove("viewing");
  state.viewerToken += 1;
}

async function openReference(ref) {
  if (!ref.verified && !ref.file_path) {
    openViewer(ref.name, "Not found in this repository");
    $("viewer-body").innerHTML = `<p class="viewer-note">The answer cites <code>${escapeHtml(ref.name)}</code>, but nothing by that name exists in the index.</p>`;
    return;
  }
  await openLocation(ref);
}

async function openLocation(loc) {
  const token = ++state.viewerToken;
  const lines = loc.start_line ? `lines ${loc.start_line}${loc.end_line && loc.end_line !== loc.start_line ? "-" + loc.end_line : ""}` : "";
  openViewer(loc.name, [loc.file_path, lines].filter(Boolean).join(", "));
  $("viewer-body").innerHTML = `<p class="viewer-note">Loading</p>`;
  const repo = state.repoId;
  const symbol = loc.name && !loc.name.includes("/") ? await api(`/api/repos/${repo}/symbol?${new URLSearchParams({ name: loc.name, ...(loc.file_path ? { file_path: loc.file_path } : {}) })}`).catch(() => null) : null;
  const file = (symbol && symbol.file_path) || loc.file_path;
  if (!file) {
    if (token === state.viewerToken) $("viewer-body").innerHTML = `<p class="viewer-note">No file is known for this name.</p>`;
    return;
  }
  const start = (symbol && symbol.start_line) || loc.start_line || 1;
  const end = (symbol && symbol.end_line) || loc.end_line || start;
  const source = await api(`/api/repos/${repo}/source?${new URLSearchParams({ file_path: file, start_line: start, end_line: end })}`).catch((e) => ({ error: e.message }));
  if (token !== state.viewerToken) return;
  $("viewer-path").textContent = `${file}, lines ${start}-${end}`;
  if (source.error) {
    $("viewer-body").innerHTML = `<p class="viewer-note">${escapeHtml(source.error)}</p>`;
    return;
  }
  const body = $("viewer-body");
  body.innerHTML = (symbol ? mapHtml(symbol) : "") + codeHtml(source);
  if (symbol) { drawMap(symbol); }
  const code = body.querySelector(".code");
  code.classList.add("sweep");
  setTimeout(() => code.classList.replace("sweep", "swept"), 1000);
  const first = code.querySelector("tr.hit");
  if (first) code.scrollTop = Math.max(0, first.offsetTop - 48);
}

function codeHtml(source) {
  const rendered = highlightLines(source.lines, source.file_path);
  const rows = rendered.map((html, i) => {
    const n = source.first_line + i;
    const hit = n >= source.start_line && n <= source.end_line;
    return `<tr${hit ? ' class="hit"' : ""}><td class="n">${n}</td><td>${html || " "}</td></tr>`;
  });
  const last = source.first_line + source.lines.length - 1;
  const after = source.total_lines > last ? `<p class="more-lines">${plural(source.total_lines - last, "more line")} in this file</p>` : "";
  const before = source.first_line > 1 ? `<p class="more-lines">${plural(source.first_line - 1, "line")} above</p>` : "";
  return `<div class="code">${before}<table>${rows.join("")}</table>${after}</div>`;
}

/* ---------- call-graph map ---------- */

const nodeLabel = (n) => (n.parent_class ? `${n.parent_class}.${n.name}` : n.name);

function mapHtml(symbol) {
  const docs = symbol.documented_by || [];
  if (!symbol.calls.length && !symbol.called_by.length && !docs.length) {
    return `<div class="map"><p class="map-docs">Nothing in the index calls this, and it calls nothing else in the repository.</p></div>`;
  }
  const docLinks = docs.length ? `<p class="map-docs">Described in ${docs.map((d, i) => `<button type="button" data-doc="${i}">${escapeHtml(d.name)}</button>`).join(", ")}</p>` : "";
  return `<div class="map"><svg id="map-svg" role="img" aria-label="Callers and callees of ${escapeHtml(nodeLabel(symbol))}"></svg>${docLinks}</div>`;
}

function drawMap(symbol) {
  const svg = $("map-svg");
  const docs = symbol.documented_by || [];
  $("viewer-body").querySelectorAll("[data-doc]").forEach((b) => (b.onclick = () => openLocation({ ...docs[Number(b.dataset.doc)], name: docs[Number(b.dataset.doc)].name })));
  if (!svg) return;
  const limit = 6;
  const left = symbol.called_by.slice(0, limit);
  const right = symbol.calls.slice(0, limit);
  const draw = () => {
    const width = svg.clientWidth || 500;
    const rowH = 30;
    const rows = Math.max(left.length, right.length, 1);
    const height = rows * rowH + 26;
    const columns = [left.length > 0, true, right.length > 0].filter(Boolean).length;
    const gap = 36;
    const colW = Math.min(200, (width - gap * (columns - 1)) / columns);
    const span = colW * columns + gap * (columns - 1);
    const x0 = Math.max(0, (width - span) / 2);
    const xs = left.length ? [x0, x0 + colW + gap, x0 + 2 * (colW + gap)] : [x0, x0, x0 + colW + gap];
    const ys = (count) => Array.from({ length: count }, (_, i) => 26 + (height - 26 - count * rowH) / 2 + i * rowH);
    const fit = (text) => {
      const max = Math.floor((colW - 16) / 7.3);
      return text.length > max ? text.slice(0, max - 1) + "…" : text;
    };
    const short = (n) => (n.parent_class && n.parent_class !== symbol.parent_class ? nodeLabel(n) : n.name);
    const node = (n, x, y, cls, i, side) => `<g class="node ${cls}" ${side ? `data-side="${side}" data-i="${i}" tabindex="0" role="button"` : ""}>
      <title>${escapeHtml(nodeLabel(n))}${n.file_path ? ` in ${escapeHtml(n.file_path)}` : ""}</title>
      <rect x="${x}" y="${y}" width="${colW}" height="${rowH - 8}" rx="5"></rect>
      <text x="${x + 8}" y="${y + rowH / 2}">${escapeHtml(fit(cls === "focus" ? n.name : short(n)))}</text></g>`;
    const centerY = 26 + (height - 26) / 2 - (rowH - 8) / 2;
    const edge = (x1, y1, x2, y2) => `<path class="edge" d="M${x1},${y1} C${(x1 + x2) / 2},${y1} ${(x1 + x2) / 2},${y2} ${x2},${y2}"></path>`;
    const mid = centerY + (rowH - 8) / 2;
    const ly = ys(left.length);
    const ry = ys(right.length);
    const parts = [
      left.length ? `<text class="col" x="${xs[0]}" y="12">Called by ${symbol.called_by.length}${symbol.called_by.length > limit ? `, ${limit} shown` : ""}</text>` : "",
      right.length ? `<text class="col" x="${xs[2]}" y="12">Calls ${symbol.calls.length}${symbol.calls.length > limit ? `, ${limit} shown` : ""}</text>` : "",
      ...left.map((n, i) => edge(xs[0] + colW, ly[i] + (rowH - 8) / 2, xs[1], mid)),
      ...right.map((n, i) => edge(xs[1] + colW, mid, xs[2], ry[i] + (rowH - 8) / 2)),
      ...left.map((n, i) => node(n, xs[0], ly[i], "link", i, "in")),
      node(symbol, xs[1], centerY, "focus"),
      ...right.map((n, i) => node(n, xs[2], ry[i], "link", i, "out")),
    ];
    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    svg.setAttribute("height", height);
    svg.innerHTML = parts.join("");
    svg.querySelectorAll("[data-side]").forEach((g) => {
      const target = (g.dataset.side === "in" ? left : right)[Number(g.dataset.i)];
      const go = () => openLocation({ name: nodeLabel(target), file_path: target.file_path, start_line: target.start_line });
      g.onclick = go;
      g.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); go(); } };
    });
  };
  draw();
  if (state.mapObserver) state.mapObserver.disconnect();
  state.mapObserver = new ResizeObserver(() => draw());
  state.mapObserver.observe(svg);
}

/* ---------- forms and layout ---------- */

async function addRepository(event) {
  event.preventDefault();
  const error = $("add-error");
  error.hidden = true;
  const body = { [state.source]: $("repo-source").value.trim() };
  if ($("repo-name").value.trim()) body.name = $("repo-name").value.trim();
  try {
    const repo = await api("/api/repos", { method: "POST", body: JSON.stringify(body) });
    $("repo-source").value = "";
    $("repo-name").value = "";
    showAddForm(false);
    await loadRepos();
    await selectRepo(repo.id);
  } catch (e) {
    error.textContent = e.message;
    error.hidden = false;
  }
}

async function reindex() {
  if (!state.repoId) return;
  await api(`/api/repos/${state.repoId}/reindex`, { method: "POST" });
  await loadRepos();
}

function setSource(source) {
  state.source = source;
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("on", t.dataset.source === source));
  $("repo-source").placeholder = source === "git_url" ? "https://github.com/owner/repo" : "C:\\path\\to\\repo or /path/to/repo";
}

function resizeComposer() {
  const q = $("question");
  q.style.height = "auto";
  q.style.height = `${Math.min(q.scrollHeight + 2, 220)}px`;
}

function toggleRail() {
  const open = $("rail").classList.toggle("open");
  $("toggle-rail").setAttribute("aria-expanded", String(open));
}

function closeRail() {
  $("rail").classList.remove("open");
}

function showAddForm(show) {
  $("add-repo").hidden = !show;
  $("open-add").hidden = show;
  if (show) $("repo-source").focus();
}

function applyTheme(choice) {
  if (choice === "light" || choice === "dark") {
    document.documentElement.dataset.theme = choice;
    localStorage.setItem("theme", choice);
  } else {
    delete document.documentElement.dataset.theme;
    localStorage.removeItem("theme");
    choice = "system";
  }
  document.querySelectorAll("[data-theme-choice]").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.themeChoice === choice)));
}

async function init() {
  applyTheme(localStorage.getItem("theme"));
  document.querySelectorAll("[data-theme-choice]").forEach((b) => (b.onclick = () => applyTheme(b.dataset.themeChoice)));
  document.querySelectorAll(".tab").forEach((t) => (t.onclick = () => setSource(t.dataset.source)));
  $("add-repo").onsubmit = addRepository;
  $("ask").onsubmit = ask;
  $("open-add").onclick = () => showAddForm(true);
  $("cancel-add").onclick = () => showAddForm(false);
  $("viewer-close").onclick = closeViewer;
  $("new-chat").onclick = () => { state.conversationId = null; $("messages").innerHTML = ""; closeViewer(); renderEmpty(); loadConversations(); closeRail(); };
  $("question").addEventListener("input", resizeComposer);
  $("question").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("ask").requestSubmit(); }
  });
  document.querySelector(".main").addEventListener("click", (e) => { if (!e.target.closest("#toggle-rail")) closeRail(); });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if (!$("viewer").hidden) closeViewer();
    else closeRail();
  });
  $("api-key").value = localStorage.getItem("apiKey") || "";
  $("api-key").onchange = () => { localStorage.setItem("apiKey", $("api-key").value); loadRepos().catch(showStatus); };

  state.health = await api("/health");
  $("api-key-section").hidden = !state.health.auth_required;
  $("path-tab").hidden = !state.health.allow_local_paths;
  const llm = state.health.llm.configured ? `answers by ${state.health.llm.generation_model}` : "no LLM configured";
  $("status-line").textContent = `Embeddings by ${state.health.embedding_model}, ${llm}`;

  try {
    await loadRepos();
    const saved = Number(localStorage.getItem("repoId"));
    if (state.repos.some((r) => r.id === saved)) await selectRepo(saved);
    else if (state.repos.length) await selectRepo(state.repos[0].id);
    else { renderHeader(); showAddForm(true); }
  } catch (e) {
    showStatus(e);
  }
}

function showStatus(error) {
  $("status-line").textContent = error.message;
}

init();
