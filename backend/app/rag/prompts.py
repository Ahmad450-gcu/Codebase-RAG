from app.retrieval.hybrid import RetrievedChunk

# Groq's free tier caps tokens per minute, so the context is budgeted in characters
MAX_CONTEXT_CHARS = 14000
MAX_CHUNK_CHARS = 3000
HISTORY_TURNS = 3

ANSWER_SYSTEM = """You are a senior engineer answering questions about the {repo} codebase.

Rules:
- Use only the code and documentation in the context below. If it is not enough to answer, say what is missing instead of guessing.
- Refer to code by its exact name in backticks, e.g. `build_graph` or `Parser.parse`, and explain how the pieces connect.
- List every function, method, class or file your answer mentions in `references`, using the exact file path and line numbers from the context headers.
- Never mention a function, class or file that does not appear in the context."""

QUERY_SYSTEM = """You turn a developer's question about a codebase into search queries for a code search engine.
Return one to three short, standalone queries. Keep identifiers exactly as written. If the question is a follow-up, use the conversation to make it standalone."""

def chunk_header(index: int, r: RetrievedChunk) -> str:
    c = r.chunk
    name = f"{c.parent_class}.{c.name}" if c.parent_class else c.name
    return f"[{index}] {c.file_path}:{c.start_line}-{c.end_line} ({c.language} {c.chunk_type} {name})"

def format_context(retrieved: list[RetrievedChunk], budget: int = MAX_CONTEXT_CHARS) -> str:
    blocks, used = [], 0
    for i, r in enumerate(retrieved, start=1):
        source = r.chunk.source
        if len(source) > MAX_CHUNK_CHARS:
            source = source[:MAX_CHUNK_CHARS] + "\n... (truncated)"
        block = f"{chunk_header(i, r)}\n```{r.chunk.language}\n{source}\n```"
        if used + len(block) > budget and blocks:
            break
        blocks.append(block)
        used += len(block)
    return "\n\n".join(blocks)

def history_messages(history: list[dict]) -> list[dict]:
    recent = history[-HISTORY_TURNS * 2:]
    return [{"role": m["role"], "content": m["content"]} for m in recent if m["role"] in ("user", "assistant")]

def answer_messages(repo: str, question: str, context: str, history: list[dict], feedback: str | None) -> list[dict]:
    messages = [{"role": "system", "content": ANSWER_SYSTEM.format(repo=repo)}]
    messages.extend(history_messages(history))
    content = f"Context:\n{context}\n\nQuestion: {question}"
    if feedback:
        content += f"\n\n{feedback}"
    messages.append({"role": "user", "content": content})
    return messages

def query_messages(question: str, history: list[dict]) -> list[dict]:
    conversation = "\n".join(f"{m['role']}: {m['content'][:500]}" for m in history_messages(history))
    content = f"Conversation so far:\n{conversation}\n\nQuestion: {question}" if conversation else f"Question: {question}"
    return [{"role": "system", "content": QUERY_SYSTEM}, {"role": "user", "content": content}]

def correction_feedback(issues) -> str:
    lines = "\n".join(f"- {issue.message}" for issue in issues)
    return (
        "Your previous answer was checked against the repository and these references are wrong:\n"
        f"{lines}\n"
        "Revise the answer. Only mention code that appears in the context, and fix or remove the references above."
    )
