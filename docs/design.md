# Design notes

This document explains the decisions behind Codebase RAG: why chunks follow the syntax tree, why retrieval walks a call graph, and why answers are checked by code instead of by another prompt.

## The problem with naive code RAG

The usual recipe — split files into fixed token windows, embed them, return the nearest neighbours — breaks down on code in three predictable ways:

1. **Windows cut through functions.** A window that starts halfway through one function and ends halfway through the next is a poor unit to embed and a worse unit to show a model.
2. **Relevance is structural, not lexical.** "How does login work?" is answered by `login`, but also by the token helper it calls two files away, which shares almost no vocabulary with the question.
3. **Models invent plausible names.** Asked about a codebase, an LLM will happily cite `refresh_token()` in `auth/session.py` because that is what such a function is usually called. Nothing in a standard RAG pipeline notices.

Each part of the system addresses one of these.

## 1. Chunking along the syntax tree

Code files are parsed with tree-sitter (Python, JavaScript, TypeScript, C++). Every function, method, class and type definition becomes its own chunk, with its signature, docstring and body kept together. Classes are split into a *shell* (the class line, docstring and attributes) plus one chunk per method, so a long class does not become one giant vector. Whatever is left at module level (imports, constants) becomes a single module chunk.

Language quirks are handled where they appear instead of being papered over:

- Python decorators stay attached to the function they decorate.
- JavaScript `export` / `export default` wrappers are unwrapped, but the chunk records `is_exported` / `is_default_export`. Cross-file resolution needs this, because unexported declarations are invisible to other modules, and a default import binds to whatever the target file default-exports, whatever its name.
- C++ templates are unwrapped, and out-of-line definitions such as `void Shape::draw()` are attributed to their class.

Markdown is split by heading hierarchy, and each section keeps its breadcrumb (`Getting Started > Installation > Docker`). Headings inside fenced code blocks are ignored. Config files are left whole unless they are large, in which case they are split at top-level keys or sections.

Adding a language means one chunker and one call extractor on top of its tree-sitter grammar. Nothing downstream changes.

## 2. A real code graph

For every language the indexer extracts calls inside functions, then resolves them:

| Language | Intra-file | Cross-file |
|---|---|---|
| Python | plain calls, `self.method()` | `from x import f`, `import x as y; y.f()`, relative imports, module paths rooted in a subfolder |
| JS / TS | plain calls, `this.method()` | default, named, aliased and namespace imports; Node-style resolution of `./utils` to `utils.ts` or `utils/index.ts` |
| C++ | plain calls, `this->m()`, implicit member calls, `Class::method()` | quoted `#include`s; a call is resolved to the definition in the header's companion `.cpp`, not the declaration |

Two more edge types complete the graph: `imports` between files, and `documents` from a Markdown section to every function or class it names in inline code (only names that are distinctive and defined in at most three places, so that a README mentioning `run` does not link to every `run` in the repository).

Resolution is deliberately conservative. Dynamic imports, re-exports and calls through arbitrary objects stay unresolved instead of being guessed. A missing edge costs a little recall; a wrong edge pulls irrelevant code into every answer that touches it.

The graph lives in networkx and is persisted as JSON per repository. Every chunk has one id that is the same in SQLite (source and metadata), Qdrant (vector payload) and the graph (node), so moving between the three is a lookup and never a heuristic.

## 3. Hybrid retrieval

Retrieval runs in three steps:

1. **Semantic search.** The question, plus up to three rewrites from a small model, is embedded with `bge-small-en-v1.5` and searched in Qdrant. Each chunk is embedded with a header line (`python method RepositoryIndexer.index in backend/app/indexing/indexer.py`) in front of its source, because names and signatures carry most of a chunk's meaning.
2. **Symbol lookup.** Identifiers that look like code (`snake_case`, `camelCase`, `Class.method`, anything in backticks) are looked up by exact name. Embeddings are surprisingly bad at "what does `remove_user` do"; a dictionary lookup is not.
3. **Graph expansion.** For the top seeds, the retriever follows `calls` edges in both directions and `documents` edges. A neighbour inherits a decayed share of its seed's score (callees 0.85, callers 0.8). Neighbours that semantic search also surfaced are taken first, and chunks found by more than one route get a small bonus.

4. **Test-aware ranking.** The first evaluation showed that tests were crowding out the code they test: `test_incremental_reindex_skips_unchanged_files` is, to an embedding model, an excellent match for "how does incremental re-indexing work". Test chunks (recognised by path: `tests/`, `test_*.py`, `*.test.ts`, ...) now take a 0.85 score penalty, and a call out of a test is followed as a `tested` edge with the highest decay factor (0.95). A test that matches the question then pulls in the function it exercises instead of displacing it. This raised Recall@5 from 0.633 to 0.720 and MRR@5 from 0.534 to 0.647; the evaluation runner keeps the version without it as an ablation.

Every result carries the reasons it was retrieved ("callee of login", "named in question"), which the UI shows next to the code.

## 4. Verify, then correct

The generation step uses structured output: the model must return its answer *and* a list of every function, class or file it mentions, with file path and line range. That list is what makes verification possible.

Verification is deterministic code, not an LLM judge. For each reference the verifier checks, against the metadata store:

- the cited file exists (a model dropping leading folders is tolerated if the match is unique);
- the symbol exists at all;
- the symbol is defined in the cited file — if not, the issue names where it actually lives;
- the cited line range is roughly right (within five lines).

It also scans the prose for code-like identifiers in backticks that were not declared as references and appear nowhere in the repository's source. Library calls such as `hmac.compare_digest` pass, because they appear in the code that uses them.

The orchestration is a LangGraph state machine:

```
plan_queries → retrieve → generate → verify ─┬─ verified ─────────────→ done
                  ↑                           └─ issues → correct ──┐
                  └──────────────────────────────────────────────────┘
```

On failure, the `correct` node does two things: it adds the failed names to the search queries (so if `refresh_token` does not exist but `verify_token` does, the real one can surface), and it feeds the exact problems back to the model ("`issue_jwt` is not defined anywhere in this repository"). The loop is capped at two corrections. An answer that is still wrong after that is returned with its unverified references marked, instead of looping or failing silently.

## 5. Incremental indexing

Each file's SHA-256 is stored with its chunks. Re-indexing compares hashes and only re-chunks and re-embeds files whose content changed. Deleted files are removed from all three stores. The graph is rebuilt from stored chunks, which takes milliseconds compared with embedding. A file's hash is written only after its vectors are stored, so a crash mid-run simply means that file is picked up again next time. Changing the embedding model (or its dimension) is detected and forces a full rebuild.

## Running on free infrastructure

The whole stack needs no GPU. Embeddings run locally on CPU. `bge-small` was chosen over `bge-base` after measuring both on a laptop CPU (about 3.5× faster for a small loss in retrieval quality), which matters on free CPU hosting. Generation goes to open-weight models on Groq's free tier, where each model has its own per-minute and per-day token quota (for `gpt-oss-120b`, 8,000 tokens a minute and 200,000 a day). That shaped several decisions:

- query rewriting runs on a different, smaller model than generation, so the two use separate quotas;
- context is budgeted (about 14k characters) instead of "as much as fits";
- the provider sits behind a two-method interface, so when the free-tier lineup changes — as it did during this project, when the Llama 3.x models were retired — switching models is a config change.

## What the evaluation found

Retrieval and answer quality are measured on this repository with 44 hand-labelled questions (`backend/eval/questions.json`): each lists the functions or classes a correct answer has to draw on. The questions were written before tuning and are not used for training anything; the only parameters chosen from them are the graph fan-out (4 → 6 neighbours per seed, a small gain at @10) and the test penalty described above.

- Hybrid beats semantic-only on every metric, and most of the gain comes from ranking rather than recall: graph expansion mostly reorders what semantic search already found.
- 21% of first drafts cited something that did not exist where claimed. In the cases seen, the code existed but in a different file (a helper defined in `common.py` cited from the chunker that imports it), or the model cited a file the repository doesn't have (`package.json`). The verifier's feedback names the real location, so a single correction round usually fixes it.
- A first version of the verifier rejected module-level constants such as `_RELATION_DECAY`, because only functions and classes are graph nodes. The verifier now also accepts a name that is assigned at module level (`NAME = ...`, `const NAME`, `#define NAME`) in the cited file.

## Known limitations

- Re-exports (`export { x } from './y'`), CommonJS `require`, and dynamic imports are not followed.
- C++ overloads share a graph node; calls through function pointers or virtual dispatch are not resolved.
- Verification proves that cited code *exists where claimed*. It cannot prove the explanation of that code is correct; the ground-truth citation rate in the evaluation is the proxy for that.
- Rate limiting is in-process, so it is per replica.
