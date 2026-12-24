const state = {
  repos: [],
  repoId: null,
  conversationId: null,
  source: "git_url",
  health: null,
  pollTimer: null,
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

function statusBadge(status) {
  return `<span class="badge ${escapeHtml(status)}">${escapeHtml(status)}</span>`;
}

function renderRepos() {
  const list = $("repo-list");
  list.innerHTML = "";
  $("repo-empty").hidden = state.repos.length > 0;
  for (const repo of state.repos) {
    const li = document.createElement("li");
    li.className = repo.id === state.repoId ? "active" : "";
    const detail = repo.status === "ready" ? `${repo.chunk_count} chunks` : repo.status_detail || "";
    li.innerHTML = `<div class="name">${escapeHtml(repo.name)}${statusBadge(repo.status)}</div>
      <div class="meta" title="${escapeHtml(repo.status_detail || "")}">${escapeHtml(detail)}</div>`;
    li.onclick = () => selectRepo(repo.id);
    list.appendChild(li);
  }
}

function currentRepo() {
  return state.repos.find((r) => r.id === state.repoId);
}

function renderHeader() {
  const repo = currentRepo();
  const header = $("repo-header");
  if (!repo) {
    header.innerHTML = '<span class="muted">Select or add a repository to start.</span>';
    return;
  }
  const actions = `<button type="button" class="link" id="reindex">Re-index</button>`;
  header.innerHTML = `<div class="row"><div><strong>${escapeHtml(repo.name)}</strong>${statusBadge(repo.status)}
    <div class="muted small">${escapeHtml(repo.source_url || repo.root_path)}${repo.last_indexed_at ? " · indexed " + escapeHtml(repo.last_indexed_at) + " UTC" : ""}</div></div>${actions}</div>`;
  $("reindex").onclick = reindex;
  const ready = Boolean(repo.last_indexed_at);
  $("question").disabled = !ready;
  $("ask-button").disabled = !ready || !(state.health && state.health.llm.configured);
  if (ready && state.health && !state.health.llm.configured) {
    $("question").placeholder = "No LLM configured on the server (set GROQ_API_KEY). Search still works via the API.";
  }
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
  section.hidden = false;
  const list = $("conversation-list");
  list.innerHTML = "";
  for (const c of conversations) {
    const li = document.createElement("li");
    li.textContent = c.title || "Untitled";
    li.title = c.created_at;
    li.className = c.id === state.conversationId ? "active" : "";
    li.onclick = () => openConversation(c.id);
    list.appendChild(li);
  }
}

async function openConversation(id) {
  state.conversationId = id;
  const messages = await api(`/api/conversations/${id}/messages`);
  $("messages").innerHTML = "";
  for (const m of messages) {
    if (m.role === "user") addUserMessage(m.content);
    else addAssistantMessage({ answer: m.content, ...(m.metadata || {}), sources: [], trace: [] });
  }
  await loadConversations();
}

function addUserMessage(text) {
  const div = document.createElement("div");
  div.className = "message user";
  div.innerHTML = `<div class="bubble">${escapeHtml(text)}</div>`;
  $("messages").appendChild(div);
  div.scrollIntoView({ block: "end" });
}

function verdictHtml(result) {
  if (result.verified === undefined) return "";
  const corrections = result.corrections ? ` after ${result.corrections} correction${result.corrections > 1 ? "s" : ""}` : "";
  return result.verified
    ? `<div class="verdict"><span class="badge ok">verified</span> every reference checked against the code${corrections}</div>`
    : `<div class="verdict"><span class="badge bad">unverified</span> some references could not be confirmed${corrections}</div>`;
}

function referencesHtml(references) {
  if (!references || !references.length) return "";
  const rows = references.map((r) => {
    const lines = r.start_line ? `:${r.start_line}${r.end_line && r.end_line !== r.start_line ? "-" + r.end_line : ""}` : "";
    return `<div class="reference"><span class="mark ${r.verified ? "ok" : "bad"}">${r.verified ? "✓" : "✗"}</span>${escapeHtml(r.name)} <span class="muted">${escapeHtml(r.file_path || "")}${lines}</span></div>`;
  });
  return `<details class="panel" open><summary>References (${references.length})</summary><div class="panel-body">${rows.join("")}</div></details>`;
}

function sourcesHtml(sources) {
  if (!sources || !sources.length) return "";
  const items = sources.map((s) => {
    const name = s.parent_class ? `${s.parent_class}.${s.name}` : s.name;
    const by = s.retrieved_by.map((b) => `<span class="badge">${escapeHtml(b)}</span>`).join("");
    const why = s.reasons && s.reasons.length ? `<div class="why">${escapeHtml(s.reasons.join(" · "))}</div>` : "";
    return `<details class="source"><summary><code>${escapeHtml(name)}</code> <span class="muted">${escapeHtml(s.file_path)}:${s.start_line}-${s.end_line}</span> ${by}</summary>${why}<pre><code>${escapeHtml(s.source)}</code></pre></details>`;
  });
  return `<details class="panel"><summary>Retrieved context (${sources.length} chunks)</summary><div class="panel-body">${items.join("")}</div></details>`;
}

function traceHtml(trace) {
  if (!trace || !trace.length) return "";
  const steps = trace.map((t) => {
    let cls = "";
    let detail = [];
    if (t.step === "plan_queries") detail = (t.queries || []).map((q) => `query: ${q}`);
    if (t.step === "retrieve") detail = [`${(t.chunks || []).length} chunks: ` + (t.chunks || []).slice(0, 6).map((c) => c.name).join(", ")];
    if (t.step === "generate") detail = [`references: ${(t.references || []).join(", ") || "none"}`];
    if (t.step === "verify") {
      cls = t.verified ? "verify-ok" : "verify-fail";
      detail = t.skipped ? ["skipped"] : t.verified ? ["all references exist in the codebase"] : t.issues;
    }
    if (t.step === "correct") {
      cls = "correct";
      detail = [`attempt ${t.attempt}`, ...(t.requery || []).map((q) => `re-searching for ${q}`)];
    }
    return `<div class="trace-step ${cls}"><span class="step">${escapeHtml(t.step)}</span> <span class="muted">${t.ms} ms</span><ul>${detail.map((d) => `<li>${escapeHtml(d)}</li>`).join("")}</ul></div>`;
  });
  return `<details class="panel trace-panel" ${$("show-trace").checked ? "open" : ""}><summary>Verification trace</summary><div class="panel-body">${steps.join("")}</div></details>`;
}

function addAssistantMessage(result) {
  const div = document.createElement("div");
  div.className = "message assistant";
  div.innerHTML = `<div class="bubble">${verdictHtml(result)}${renderMarkdown(result.answer)}</div>
    ${referencesHtml(result.references)}${sourcesHtml(result.sources)}${traceHtml(result.trace)}`;
  $("messages").appendChild(div);
  div.scrollIntoView({ block: "start" });
  return div;
}

async function ask(event) {
  event.preventDefault();
  const question = $("question").value.trim();
  if (!question || !state.repoId) return;
  $("question").value = "";
  addUserMessage(question);
  const pending = document.createElement("div");
  pending.className = "message assistant thinking";
  pending.textContent = "Retrieving, answering and verifying…";
  $("messages").appendChild(pending);
  $("ask-button").disabled = true;
  try {
    const result = await api(`/api/repos/${state.repoId}/query`, {
      method: "POST",
      body: JSON.stringify({ question, conversation_id: state.conversationId }),
    });
    pending.remove();
    state.conversationId = result.conversation_id;
    addAssistantMessage(result);
    await loadConversations();
  } catch (error) {
    pending.className = "message assistant error";
    pending.textContent = error.message;
  } finally {
    renderHeader();
    $("question").focus();
  }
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
  $("new-chat").onclick = () => { state.conversationId = null; $("messages").innerHTML = ""; loadConversations(); };
  $("question").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("ask").requestSubmit(); }
  });
  $("show-trace").onchange = () => document.querySelectorAll(".trace-panel").forEach((p) => (p.open = $("show-trace").checked));
  $("api-key").value = localStorage.getItem("apiKey") || "";
  $("api-key").onchange = () => { localStorage.setItem("apiKey", $("api-key").value); loadRepos().catch(showStatus); };

  state.health = await api("/health");
  $("api-key-section").hidden = !state.health.auth_required;
  $("path-tab").hidden = !state.health.allow_local_paths;
  const llm = state.health.llm.configured ? `${state.health.llm.generation_model} + ${state.health.llm.grader_model}` : "no LLM configured";
  $("status-line").textContent = `Embeddings: ${state.health.embedding_model} · LLM: ${llm}`;

  try {
    await loadRepos();
    const saved = Number(localStorage.getItem("repoId"));
    if (state.repos.some((r) => r.id === saved)) await selectRepo(saved);
    else if (state.repos.length) await selectRepo(state.repos[0].id);
  } catch (e) {
    showStatus(e);
  }
}

function showStatus(error) {
  $("status-line").textContent = error.message;
}

init();
