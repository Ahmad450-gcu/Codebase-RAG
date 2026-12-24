const state = {
  repos: [],
  repoId: null,
  conversationId: null,
  source: "git_url",
  health: null,
  pollTimer: null,
  asking: false,
};

const $ = (id) => document.getElementById(id);

function escapeHtml(text) {
  return String(text ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function inline(text) {
  // code spans are swapped for placeholders so emphasis never applies inside them
  const spans = [];
  const protectedText = String(text ?? "").replace(/`([^`]+)`/g, (_, code) => {
    spans.push(`<code>${escapeHtml(code)}</code>`);
    return `\u0000${spans.length - 1}\u0000`;
  });
  return escapeHtml(protectedText)
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[^*\w])\*([^*\s][^*]*?)\*(?!\w)/g, "$1<em>$2</em>")
    .replace(/\u0000(\d+)\u0000/g, (_, i) => spans[Number(i)]);
}

// Small markdown renderer: fenced code, headings, lists and paragraphs are all the answers use.
function renderMarkdown(markdown) {
  const out = [];
  const lines = String(markdown ?? "").split("\n");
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
      out.push(`<h${Math.min(heading[1].length + 2, 4)}>${inline(heading[2])}</h${Math.min(heading[1].length + 2, 4)}>`);
      i += 1;
      continue;
    }
    if (/^\s*([-*]|\d+\.)\s+/.test(line)) {
      const ordered = /^\s*\d+\.\s+/.test(line);
      const start = ordered ? parseInt(line.trim(), 10) : 1;
      const items = [];
      while (i < lines.length && /^\s*([-*]|\d+\.)\s+/.test(lines[i])) {
        items.push(`<li>${inline(lines[i].replace(/^\s*([-*]|\d+\.)\s+/, ""))}</li>`);
        i += 1;
      }
      out.push(ordered ? `<ol start="${start}">${items.join("")}</ol>` : `<ul>${items.join("")}</ul>`);
      continue;
    }
    if (!line.trim()) { i += 1; continue; }
    const paragraph = [];
    while (i < lines.length && lines[i].trim() && !lines[i].trim().startsWith("```") && !/^(#{1,6})\s/.test(lines[i]) && !/^\s*([-*]|\d+\.)\s+/.test(lines[i])) {
      paragraph.push(lines[i++]);
    }
    out.push(`<p>${inline(paragraph.join(" "))}</p>`);
  }
  return out.join("");
}

async function api(path, options = {}) {
  const headers = { "Content-Type": "application/json", ...(options.headers || {}) };
  const key = localStorage.getItem("apiKey");
  if (key) headers["X-API-Key"] = key;
  const response = await fetch(path, { ...options, headers });
  if (response.status === 204) return null;
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = Array.isArray(body.detail) ? body.detail.map((d) => d.msg).join("; ") : body.detail;
    throw new Error(detail || `Request failed (${response.status})`);
  }
  return body;
}

const EXAMPLES = [
  "Where is the entry point, and what happens on startup?",
  "Which functions call the database layer?",
  "How are errors handled and reported?",
];

function dot(status) {
  return `<span class="dot ${escapeHtml(status)}" title="${escapeHtml(status)}"></span>`;
}

function renderRepos() {
  const list = $("repo-list");
  list.innerHTML = "";
  $("repo-empty").hidden = state.repos.length > 0;
  for (const repo of state.repos) {
    const li = document.createElement("li");
    li.className = repo.id === state.repoId ? "active" : "";
    const detail = repo.status === "ready" ? `${repo.chunk_count.toLocaleString()} chunks` : repo.status_detail || repo.status;
    li.innerHTML = `<div class="repo-name">${dot(repo.status)}<span>${escapeHtml(repo.name)}</span></div>
      <div class="repo-meta" title="${escapeHtml(repo.status_detail || "")}">${escapeHtml(detail)}</div>`;
    li.onclick = () => { selectRepo(repo.id); closeSide(); };
    list.appendChild(li);
  }
}

function currentRepo() {
  return state.repos.find((r) => r.id === state.repoId);
}

function renderHeader() {
  const repo = currentRepo();
  const header = $("repo-header");
  const menu = '<button type="button" class="ghost menu" id="toggle-side" aria-controls="side" aria-expanded="false">Menu</button>';
  if (!repo) {
    header.innerHTML = `${menu}<span class="faint">Select or add a repository.</span>`;
  } else {
    const where = (repo.source_url || repo.root_path) + (repo.last_indexed_at ? ` · indexed ${repo.last_indexed_at} UTC` : "");
    const busy = ["queued", "cloning", "indexing"].includes(repo.status);
    header.innerHTML = `${menu}<div class="grow"><div class="title">${dot(repo.status)}${escapeHtml(repo.name)}</div>
      <div class="where" title="${escapeHtml(where)}">${escapeHtml(busy ? repo.status_detail || repo.status : where)}</div></div>
      <button type="button" class="ghost" id="reindex" ${busy ? "disabled" : ""}>${busy ? "Indexing…" : "Re-index"}</button>`;
    $("reindex").onclick = reindex;
  }
  $("toggle-side").onclick = toggleSide;
  const ready = Boolean(repo && repo.last_indexed_at);
  const llm = Boolean(state.health && state.health.llm.configured);
  $("question").disabled = !ready;
  $("ask-button").disabled = !ready || !llm || state.asking;
  $("question").placeholder = !repo ? "Select a repository first"
    : !ready ? "Waiting for indexing to finish"
    : !llm ? "No LLM configured on the server (set GROQ_API_KEY)"
    : `Ask about ${repo.name}`;
  if (!$("messages").children.length || $("messages").querySelector(".empty")) renderEmpty();
}

function parseCounts(detail) {
  const counts = {};
  for (const [, n, label] of String(detail || "").matchAll(/(\d[\d,]*) (files|chunks|graph edges)/g)) counts[label] = n;
  return counts;
}

function renderEmpty() {
  const repo = currentRepo();
  const box = $("messages");
  if (!repo) {
    box.innerHTML = `<section class="empty"><h1>Ask a codebase how it works.</h1>
      <p>Index a repository from a git URL or a local folder. Every function, class and file an answer mentions is checked against the code before you see it.</p></section>`;
    return;
  }
  const counts = parseCounts(repo.status_detail);
  const facts = [
    [counts.files, "files"],
    [counts.chunks || (repo.chunk_count ? repo.chunk_count.toLocaleString() : null), "chunks"],
    [counts["graph edges"], "graph edges"],
  ].filter(([n]) => n).map(([n, label]) => `<div><strong>${escapeHtml(n)}</strong><span>${label}</span></div>`).join("");
  const ready = Boolean(repo.last_indexed_at);
  const examples = ready ? `<div class="examples"><h2>Try asking</h2>${EXAMPLES.map((q) =>
    `<button type="button" class="example">${escapeHtml(q)}</button>`).join("")}</div>` : "";
  box.innerHTML = `<section class="empty"><h1>${escapeHtml(repo.name)}</h1>
    <p>${ready ? "Answers cite the code they rely on, and each citation is checked against the index." : escapeHtml(repo.status_detail || "Indexing has not finished yet.")}</p>
    ${facts ? `<div class="facts">${facts}</div>` : ""}${examples}</section>`;
  box.querySelectorAll(".example").forEach((b) => (b.onclick = () => { $("question").value = b.textContent; resizeComposer(); $("question").focus(); }));
}

async function loadRepos() {
  state.repos = await api("/api/repos");
  renderRepos();
  renderHeader();
  const busy = state.repos.some((r) => ["queued", "cloning", "indexing"].includes(r.status));
  clearTimeout(state.pollTimer);
  if (busy) state.pollTimer = setTimeout(loadRepos, 2000);
}

async function selectRepo(id) {
  state.repoId = id;
  state.conversationId = null;
  localStorage.setItem("repoId", id);
  $("messages").innerHTML = "";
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
    li.className = c.id === state.conversationId ? "active" : "";
    li.onclick = () => { openConversation(c.id); closeSide(); };
    list.appendChild(li);
  }
}

async function openConversation(id) {
  state.conversationId = id;
  const messages = await api(`/api/conversations/${id}/messages`);
  $("messages").innerHTML = "";
  let turn = null;
  for (const m of messages) {
    if (m.role === "user") turn = addTurn(m.content);
    else if (turn) fillTurn(turn, { answer: m.content, ...(m.metadata || {}) });
  }
  if (turn) turn.scrollIntoView({ block: "start" });
  await loadConversations();
}

function addTurn(question) {
  $("messages").querySelector(".empty")?.remove();
  const turn = document.createElement("article");
  turn.className = "turn";
  turn.innerHTML = `<h2 class="question">${escapeHtml(question)}</h2>
    <div class="body"><div class="pending">${dot("indexing")}Retrieving, answering and checking references…</div></div>`;
  $("messages").appendChild(turn);
  turn.scrollIntoView({ block: "start", behavior: "smooth" });
  return turn;
}

const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

function statusHtml(result) {
  if (result.verified === undefined) return "";
  const rounds = result.corrections ? ` after ${plural(result.corrections, "correction")}` : "";
  const total = (result.references || []).length;
  return result.verified
    ? `<p class="status ok"><strong>✓ Verified</strong> ${total === 1 ? "the one reference was found in the code" : total ? `all ${total} references found in the code` : "no code references to check"}${rounds}</p>`
    : `<p class="status bad"><strong>✗ Not fully verified</strong> some references could not be confirmed${rounds}</p>`;
}

function referencesHtml(references) {
  if (!references || !references.length) return "";
  const items = references.map((r) => {
    const lines = r.start_line ? `:${r.start_line}${r.end_line && r.end_line !== r.start_line ? "–" + r.end_line : ""}` : "";
    const file = r.file_path ? `${r.file_path}${lines}` : "no file given";
    return `<li><span class="mark ${r.verified ? "ok" : "bad"}" aria-label="${r.verified ? "verified" : "not found"}">${r.verified ? "✓" : "✗"}</span>
      <span class="ref-name">${escapeHtml(r.name)}</span><span class="ref-file">${escapeHtml(file)}</span></li>`;
  });
  return `<section><h3>References</h3><ul class="refs">${items.join("")}</ul></section>`;
}

function sourcesHtml(sources) {
  if (!sources || !sources.length) return "";
  const items = sources.map((s) => {
    const name = s.parent_class ? `${s.parent_class}.${s.name}` : s.name;
    const why = [s.retrieved_by.join(" + "), ...(s.reasons || [])].filter(Boolean).join(" · ");
    return `<details class="chunk"><summary><span class="chunk-name">${escapeHtml(name)}</span>
      <span class="chunk-meta">${escapeHtml(s.file_path)}:${s.start_line}–${s.end_line}</span>
      <span class="chunk-meta">${escapeHtml(why)}</span></summary><pre><code>${escapeHtml(s.source)}</code></pre></details>`;
  });
  return `<details class="more"><summary>Retrieved context · ${sources.length}</summary><div class="more-body">${items.join("")}</div></details>`;
}

const STEP_LABELS = { plan_queries: "Plan searches", retrieve: "Retrieve", generate: "Draft answer", verify: "Verify", correct: "Correct" };

function traceHtml(trace) {
  if (!trace || !trace.length) return "";
  const longest = Math.max(...trace.map((t) => t.ms || 0), 1);
  const steps = trace.map((t) => {
    let cls = "";
    let detail = [];
    if (t.step === "plan_queries") detail = t.queries || [];
    if (t.step === "retrieve") detail = [plural((t.chunks || []).length, "chunk")];
    if (t.step === "generate") detail = [`${plural((t.references || []).length, "reference")} cited`];
    if (t.step === "verify") {
      cls = t.skipped ? "" : t.verified ? "pass" : "fail";
      detail = t.skipped ? ["skipped"] : t.verified ? ["every reference exists"] : t.issues || [];
    }
    if (t.step === "correct") {
      cls = "redo";
      detail = (t.requery || []).map((q) => `search again for ${q}`);
    }
    const width = Math.max(1, Math.round(((t.ms || 0) / longest) * 100));
    return `<li class="${cls}"><span class="step-name">${escapeHtml(STEP_LABELS[t.step] || t.step)}</span>
      <span class="step-ms">${(t.ms || 0).toLocaleString()} ms</span>
      <span class="step-bar"><span style="width:${width}%"></span></span>
      ${detail.length ? `<ul class="step-detail">${detail.map((d) => `<li>${escapeHtml(d)}</li>`).join("")}</ul>` : ""}</li>`;
  });
  const total = trace.reduce((sum, t) => sum + (t.ms || 0), 0);
  return `<details class="more trace" ${$("show-trace").checked ? "open" : ""}><summary>Verification trace · ${(total / 1000).toFixed(1)} s</summary>
    <ol class="steps">${steps.join("")}</ol></details>`;
}

function fillTurn(turn, result) {
  const rail = referencesHtml(result.references) + sourcesHtml(result.sources) + traceHtml(result.trace);
  turn.querySelector(".body").innerHTML = `${statusHtml(result)}
    <div class="cols${rail ? "" : " single"}"><div class="prose">${renderMarkdown(result.answer)}</div>
    ${rail ? `<aside class="evidence">${rail}</aside>` : ""}</div>`;
}

async function ask(event) {
  event.preventDefault();
  const question = $("question").value.trim();
  if (!question || !state.repoId || state.asking) return;
  $("question").value = "";
  resizeComposer();
  const turn = addTurn(question);
  state.asking = true;
  renderHeader();
  try {
    const result = await api(`/api/repos/${state.repoId}/query`, {
      method: "POST",
      body: JSON.stringify({ question, conversation_id: state.conversationId }),
    });
    state.conversationId = result.conversation_id;
    fillTurn(turn, result);
    await loadConversations();
  } catch (error) {
    turn.querySelector(".body").innerHTML = `<p class="failed-turn">${escapeHtml(error.message)}</p>`;
    if (!$("question").value) { $("question").value = question; resizeComposer(); }
  } finally {
    state.asking = false;
    renderHeader();
    $("question").focus();
  }
}

function resizeComposer() {
  const q = $("question");
  q.style.height = "auto";
  q.style.height = `${Math.min(q.scrollHeight + 2, 220)}px`;
}

function toggleSide() {
  const open = $("side").classList.toggle("open");
  $("toggle-side").setAttribute("aria-expanded", String(open));
}

function closeSide() {
  $("side").classList.remove("open");
}

function showAddForm(show) {
  $("add-repo").hidden = !show;
  $("open-add").hidden = show;
  if (show) $("repo-source").focus();
}

async function addRepository(event) {
  event.preventDefault();
  const error = $("add-error");
  error.hidden = true;
  const value = $("repo-source").value.trim();
  const body = { [state.source]: value };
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
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.source === source));
  $("repo-source").placeholder = source === "git_url" ? "https://github.com/owner/repo" : "C:\\path\\to\\repo or /path/to/repo";
}

async function init() {
  document.querySelectorAll(".tab").forEach((t) => (t.onclick = () => setSource(t.dataset.source)));
  $("add-repo").onsubmit = addRepository;
  $("ask").onsubmit = ask;
  $("new-chat").onclick = () => { state.conversationId = null; $("messages").innerHTML = ""; renderEmpty(); loadConversations(); closeSide(); };
  $("open-add").onclick = () => showAddForm(true);
  $("cancel-add").onclick = () => showAddForm(false);
  $("question").addEventListener("input", resizeComposer);
  document.querySelector(".main").addEventListener("click", (e) => { if (!e.target.closest("#toggle-side")) closeSide(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeSide(); });
  $("question").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("ask").requestSubmit(); }
  });
  $("show-trace").checked = localStorage.getItem("showTrace") === "1";
  $("show-trace").onchange = () => {
    localStorage.setItem("showTrace", $("show-trace").checked ? "1" : "0");
    document.querySelectorAll(".trace").forEach((p) => (p.open = $("show-trace").checked));
  };
  $("api-key").value = localStorage.getItem("apiKey") || "";
  $("api-key").onchange = () => { localStorage.setItem("apiKey", $("api-key").value); loadRepos().catch(showStatus); };

  state.health = await api("/health");
  $("api-key-section").hidden = !state.health.auth_required;
  $("path-tab").hidden = !state.health.allow_local_paths;
  const llm = state.health.llm.configured ? `${state.health.llm.generation_model} + ${state.health.llm.grader_model}` : "no LLM configured";
  $("status-line").textContent = `${state.health.embedding_model} · ${llm}`;

  try {
    await loadRepos();
    const saved = Number(localStorage.getItem("repoId"));
    if (state.repos.some((r) => r.id === saved)) await selectRepo(saved);
    else if (state.repos.length) await selectRepo(state.repos[0].id);
    else showAddForm(true);
  } catch (e) {
    showStatus(e);
  }
}

function showStatus(error) {
  $("status-line").textContent = error.message;
}

init();
