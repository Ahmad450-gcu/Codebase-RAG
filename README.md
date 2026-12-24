# Codebase RAG

Ask questions about a codebase and get answers whose every function, class and file reference has been checked against the actual code.

Codebase RAG combines **structure-aware chunking** (tree-sitter, not token windows), **hybrid retrieval** over a real call/import graph, and a **self-verification loop** that catches hallucinated references and makes the model correct them before the answer is returned. It supports Python, JavaScript/TypeScript and C++, plus Markdown and config files, and runs entirely without a GPU.

![An answer with highlighted citations, and the code viewer showing the cited lines and their call graph](docs/screenshot.jpg)

In the web UI, every name an answer cites is highlighted once it has been found in the code. Selecting it opens the exact lines beside the answer, with a map of what calls that function and what it calls; each node in the map opens in turn. While an answer is being worked out, the pipeline's steps (plan, retrieve, draft, verify, correct) appear as they happen.

## What makes it different

1. **AST-level chunks.** Functions, methods and classes are chunked whole, with their signature and docstring, across four languages.
2. **A real code graph.** Calls are resolved within and across files (Python imports, JS/TS default/named/namespace imports, C++ `#include`s), and README sections are linked to the code they mention.
3. **Hybrid retrieval.** Vector search, exact symbol lookup and call-graph expansion are merged and re-ranked, and each result says why it was retrieved.
4. **Answers are verified by code, not by another prompt.** The model must list every reference it makes. Each one is checked against the index; failures are fed back for a corrected answer (CRAG-style re-retrieval, capped at two rounds).
5. **Incremental re-indexing.** Only files whose content hash changed are re-chunked and re-embedded.
6. **Measured.** A labelled evaluation set compares hybrid with semantic-only retrieval and measures hallucination rates with and without verification. CI fails if retrieval quality regresses.

## Results

Measured on this repository (96 files, 637 chunks, 787 graph edges) with 44 hand-labelled questions, CPU embeddings (`bge-small-en-v1.5`) and `gpt-oss-120b` on Groq.

| Retrieval | Recall@5 | MRR@5 | Recall@10 | Hit@10 |
|---|---|---|---|---|
| Semantic only | 0.598 | 0.481 | 0.674 | 0.750 |
| Hybrid (symbols + graph) | 0.633 | 0.534 | 0.697 | 0.773 |
| Hybrid + test-aware ranking | **0.720** | **0.647** | **0.739** | **0.795** |

| Answers citing code that doesn't exist | |
|---|---|
| First draft (no verification) | 21.4% |
| After verify-and-correct loop | **0%** |

The answer evaluation covers 14 questions, which is as far as one day of Groq's free-tier quota reaches, so read it as an indication rather than a benchmark. 3 of 14 drafts cited code that wasn't where they said it was, and each was fixed within one or two correction rounds. 86% of answers cite at least one function from the labelled ground truth.

Full numbers are in [`backend/eval/results/results.md`](backend/eval/results/results.md). Reproduce them with `python eval/run_eval.py` (retrieval) and `python eval/run_eval.py --llm` (answers).

## Architecture

```mermaid
flowchart LR
    subgraph Indexing
        A[Repository<br/>local path or git URL] --> B[Walker + classifier<br/>.gitignore / .ragignore aware]
        B --> C[tree-sitter chunkers<br/>Python · JS/TS · C++ · Markdown · config]
        C --> D[Call, import and docs<br/>extractors + resolvers]
        C --> E[bge-small embeddings<br/>CPU]
        D --> G[(Code graph<br/>networkx)]
        E --> V[(Qdrant)]
        C --> M[(SQLite<br/>chunks · hashes · conversations)]
    end

    subgraph "Question answering (LangGraph)"
        Q[Question + history] --> P[plan_queries]
        P --> R[retrieve<br/>vector + symbol + graph]
        R --> GEN[generate<br/>structured answer + references]
        GEN --> VER{verify<br/>against index}
        VER -- verified --> OUT[Answer with citations]
        VER -- issues --> COR[correct<br/>feedback + re-query]
        COR --> R
    end

    V --> R
    G --> R
    M --> R
    M --> VER
```

The design decisions are explained in [docs/design.md](docs/design.md).

## Quick start

Requirements: Python 3.11+ and a free [Groq API key](https://console.groq.com/keys) for answering questions. Indexing and search work without a key.

```bash
cd backend
python -m venv myenv
source myenv/bin/activate          # Windows: myenv\Scripts\activate
pip install torch --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements-dev.txt
cp .env.example .env               # then set GROQ_API_KEY
uvicorn app.main:app --port 8000
```

Open http://localhost:8000, add a repository by git URL or local path, and ask away. The first start downloads the embedding model (~130 MB).

### With Docker

```bash
docker compose up --build
```

This runs the API with a Qdrant server and persistent volumes. Without `QDRANT_URL`, the app uses embedded Qdrant on disk, which is what the single-container and Hugging Face Spaces setups use.

### Command line

```bash
python -m app.cli index ../some-repo --name some-repo
python -m app.cli search 1 "how are tokens signed?"
python -m app.cli ask 1 "How does login issue a session token?"
python -m app.cli reindex 1        # only re-embeds changed files
```

## API

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/health` | Status, models in use, whether auth is required |
| `POST` | `/api/repos` | Register and index a repository: `{"git_url": "..."}` or `{"path": "..."}` |
| `GET` | `/api/repos`, `/api/repos/{id}` | List repositories and their indexing status |
| `POST` | `/api/repos/{id}/reindex` | Incremental re-index (pulls first for git repositories) |
| `DELETE` | `/api/repos/{id}` | Remove a repository from every store |
| `POST` | `/api/repos/{id}/search` | Retrieval only: `{"query": "...", "mode": "hybrid" \| "semantic"}` |
| `POST` | `/api/repos/{id}/query` | Verified answer: `{"question": "...", "conversation_id": "..."}` |
| `POST` | `/api/repos/{id}/query/stream` | The same, as server-sent events: one per pipeline step as it starts and finishes, then the result |
| `GET` | `/api/repos/{id}/symbol?name=` | Where a symbol (`func` or `Class.method`) is defined, with its callers and callees |
| `GET` | `/api/repos/{id}/source?file_path=&start_line=&end_line=` | Lines around a range of an indexed file (files outside the index are refused) |
| `GET` | `/api/repos/{id}/conversations` | Conversation history for a repository |
| `GET` | `/api/conversations/{id}/messages` | Messages in a conversation |
| `GET` | `/api/repos/{id}/graph/neighbors` | Callers, callees and documenting sections of a symbol |

Interactive docs are at `/docs`. Set `API_KEY` to require an `X-API-Key` header on every `/api` call. Requests are rate-limited per client (`RATE_LIMIT_PER_MINUTE`), and `ALLOW_LOCAL_PATHS=false` restricts a public deployment to cloning public git URLs.

A `/query` response contains the answer, each reference with a `verified` flag and resolved location, the retrieved chunks with the reasons they were picked, any remaining issues, and the step-by-step trace:

```json
{
  "answer": "`RepositoryIndexer.index` compares each file's content hash ...",
  "verified": true,
  "corrections": 0,
  "references": [{"name": "RepositoryIndexer.index", "file_path": "backend/app/indexing/indexer.py", "start_line": 59, "end_line": 101, "verified": true}],
  "sources": [{"name": "index", "retrieved_by": ["semantic", "symbol"], "reasons": ["named in question: index"], "...": "..."}],
  "trace": [{"step": "plan_queries", "ms": 575}, {"step": "retrieve", "ms": 404}, {"step": "generate", "ms": 1673}, {"step": "verify", "ms": 1, "verified": true}]
}
```

## Configuration

All settings are environment variables (or `backend/.env`); see [`.env.example`](backend/.env.example).

| Variable | Default | |
|---|---|---|
| `GROQ_API_KEY` | – | Enables question answering |
| `GENERATION_MODEL` | `openai/gpt-oss-120b` | Answer generation |
| `GRADER_MODEL` | `openai/gpt-oss-20b` | Query rewriting |
| `EMBEDDING_MODEL` | `BAAI/bge-small-en-v1.5` | Any sentence-transformers model; changing it triggers a full re-index |
| `QDRANT_URL` | – | Use a Qdrant server instead of embedded storage |
| `MAX_CORRECTIONS` | `2` | Cap on verify-and-correct rounds |
| `RETRIEVAL_TOP_K` / `MAX_CONTEXT_CHUNKS` | `8` / `12` | Seeds and final context size |
| `DATA_DIR` | `data` | Where SQLite, embedded Qdrant, graphs and clones live |

## Project layout

```
backend/
  app/
    ingestion/   walker, classifier, hashing, git cloning
    chunking/    tree-sitter chunkers per language, Markdown and config
    graph/       call/import extractors, cross-file resolvers, docs linker, graph builder
    indexing/    embeddings, Qdrant store, graph store, incremental indexer
    retrieval/   hybrid retriever
    rag/         prompts, schemas, verifier, LangGraph pipeline
    llm/         provider interface (Groq)
    api/         FastAPI routes, auth, rate limiting
    web/         single-page UI
  eval/          labelled questions and the evaluation runner
  tests/         unit and integration tests
  scripts/       grammar inspection and demo scripts
docs/design.md   design writeup
```

## Development

```bash
cd backend
ruff check .
pytest
python eval/run_eval.py --min-recall 0.65
```

CI runs lint and tests, the retrieval regression check and a Docker build on every push. With a `GROQ_API_KEY` repository secret, pushes to `main` also run a small hallucination-rate check.

## Limitations and future work

- Follow JS re-exports and CommonJS `require`, and resolve C++ overloads and virtual calls.
- More languages: each needs one chunker and one call extractor on top of its tree-sitter grammar.
- A cross-encoder re-ranker over the merged candidates.
- A browser extension that answers questions on GitHub pages, as a thin client of the same API.
