import re
from dataclasses import dataclass, field
from app.db.metadata_store import MetadataStore, StoredChunk
from app.indexing.embedder import Embedder
from app.indexing.graph_store import GraphStore
from app.indexing.vector_store import VectorStore

# how much of a seed's score a graph neighbour inherits, per relation
_RELATION_DECAY = {"tested": 0.95, "callee": 0.85, "caller": 0.8, "documents": 0.8, "documented_by": 0.8}
# Test names describe behaviour in plain words, so they outrank the code they
# test. They are demoted as answers but kept as seeds: the code a test calls
# is very likely what the question is about.
TEST_PENALTY = 0.85
_TEST_PATH_RE = re.compile(
    r"(^|/)(tests?|__tests__|spec)/|(^|/)test_[^/]*\.py$|_test\.(py|cpp|cc)$|\.(test|spec)\.[jt]sx?$"
)
_MULTI_SOURCE_BONUS = 0.05
_SYMBOL_MATCH_SCORE = 0.9
_IDENTIFIER_RE = re.compile(r"`([^`]+)`|\b([A-Za-z_][A-Za-z0-9_]*(?:(?:\.|::)[A-Za-z_][A-Za-z0-9_]*)*)\b")
_STOPWORDS = {
    "the", "and", "for", "with", "this", "that", "what", "does", "how", "where", "which", "when", "why",
    "function", "method", "class", "file", "code", "work", "works", "used", "use", "call", "calls",
    "called", "return", "returns", "from", "into", "about", "there", "their", "they", "have", "will",
}

def is_test_path(file_path: str) -> bool:
    return bool(_TEST_PATH_RE.search(file_path))

@dataclass
class RetrievedChunk:
    id: str
    node_id: str
    chunk: object
    score: float
    sources: set[str] = field(default_factory=set)
    reasons: list[str] = field(default_factory=list)

    @property
    def citation(self) -> str:
        return f"{self.chunk.file_path}:{self.chunk.start_line}-{self.chunk.end_line}"

def symbol_candidates(query: str) -> list[tuple[str | None, str]]:
    """Identifiers that look like code (snake_case, camelCase, dotted, backticked)."""
    found = []
    for quoted, bare in _IDENTIFIER_RE.findall(query):
        token = (quoted or bare).strip().removesuffix("()")
        if not token:
            continue
        looks_like_code = bool(quoted) or "_" in token or "." in token or "::" in token or any(
            ch.isupper() for ch in token[1:]
        )
        if not looks_like_code or token.lower() in _STOPWORDS:
            continue
        parts = re.split(r"\.|::", token)
        found.append((parts[-2] if len(parts) > 1 else None, parts[-1]))
    return list(dict.fromkeys(found))

class HybridRetriever:
    def __init__(self, store: MetadataStore, vectors: VectorStore, embedder: Embedder, graphs: GraphStore,
                 top_k: int = 8, graph_hops: int = 1, neighbors_per_seed: int = 4, max_chunks: int = 12,
                 demote_tests: bool = True):
        self.store = store
        self.vectors = vectors
        self.embedder = embedder
        self.graphs = graphs
        self.top_k = top_k
        self.graph_hops = graph_hops
        self.neighbors_per_seed = neighbors_per_seed
        self.max_chunks = max_chunks
        self.demote_tests = demote_tests

    def retrieve(self, repo_id: int, query: str, extra_queries: list[str] | None = None,
                 mode: str = "hybrid", top_k: int | None = None, max_chunks: int | None = None) -> list[RetrievedChunk]:
        top_k = top_k or self.top_k
        max_chunks = max_chunks or self.max_chunks
        results: dict[str, RetrievedChunk] = {}

        for q in [query, *(extra_queries or [])]:
            for hit in self.vectors.search(repo_id, self.embedder.embed_query(q), limit=top_k):
                self._add(results, hit.chunk_id, hit.payload["node_id"], hit.score, "semantic", None)

        if mode == "semantic":
            ranked = sorted(results.values(), key=lambda r: r.score, reverse=True)[:top_k]
            return self._hydrate(repo_id, ranked)

        for stored in self._symbol_matches(repo_id, query):
            self._add(results, stored.id, stored.node_id, _SYMBOL_MATCH_SCORE, "symbol", f"named in question: {stored.chunk.name}")

        seeds = sorted(results.values(), key=lambda r: r.score, reverse=True)[:top_k]
        self._expand_graph(repo_id, results, seeds)

        for r in results.values():
            if len(r.sources) > 1:
                r.score += _MULTI_SOURCE_BONUS * (len(r.sources) - 1)
            if self.demote_tests and is_test_path(r.node_id.split("::", 1)[0]):
                r.score *= TEST_PENALTY
        ranked = sorted(results.values(), key=lambda r: r.score, reverse=True)[:max_chunks]
        return self._hydrate(repo_id, ranked)

    def _add(self, results, chunk_id, nid, score, source, reason):
        existing = results.get(chunk_id)
        if existing is None:
            existing = results[chunk_id] = RetrievedChunk(chunk_id, nid, None, score)
        existing.score = max(existing.score, score)
        existing.sources.add(source)
        if reason and reason not in existing.reasons:
            existing.reasons.append(reason)

    def _symbol_matches(self, repo_id: int, query: str) -> list[StoredChunk]:
        matches = []
        for owner, name in symbol_candidates(query):
            found = self.store.find_symbols(repo_id, name)
            if owner is not None:
                found = [s for s in found if s.chunk.parent_class == owner] or found
            if len(found) <= 3:
                matches.extend(found)
        return matches

    def _neighbors(self, graph, nid):
        if nid not in graph:
            return []
        out = []
        from_test = is_test_path(graph.nodes[nid].get("file_path", ""))
        for _, target, data in graph.out_edges(nid, data=True):
            if data.get("relation") == "calls":
                out.append((target, "tested" if from_test else "callee"))
            elif data.get("relation") == "documents":
                out.append((target, "documents"))
        for source, _, data in graph.in_edges(nid, data=True):
            if data.get("relation") == "calls":
                out.append((source, "caller"))
            elif data.get("relation") == "documents":
                out.append((source, "documented_by"))
        return out

    def _expand_graph(self, repo_id: int, results: dict[str, RetrievedChunk], seeds: list[RetrievedChunk]) -> None:
        graph = self.graphs.load(repo_id)
        known_nodes = {r.node_id for r in results.values()}
        frontier = [(s.node_id, s.score) for s in seeds]
        for _ in range(self.graph_hops):
            next_frontier = []
            for nid, score in frontier:
                neighbors = self._neighbors(graph, nid)
                # neighbours that semantic search also surfaced are the strongest signal
                neighbors.sort(key=lambda n: (n[0] not in known_nodes, list(_RELATION_DECAY).index(n[1])))
                for neighbor, relation in neighbors[:self.neighbors_per_seed]:
                    neighbor_score = score * _RELATION_DECAY[relation]
                    label = graph.nodes[nid].get("name", nid)
                    for stored in self.store.chunks_for_nodes(repo_id, [neighbor]):
                        self._add(results, stored.id, stored.node_id, neighbor_score, "graph", f"{relation} of {label}")
                    next_frontier.append((neighbor, neighbor_score))
            frontier = next_frontier

    def _hydrate(self, repo_id: int, ranked: list[RetrievedChunk]) -> list[RetrievedChunk]:
        stored = {s.id: s for s in self.store.get_chunks(repo_id, [r.id for r in ranked])}
        hydrated = []
        for r in ranked:
            if r.id in stored:
                r.chunk = stored[r.id].chunk
                hydrated.append(r)
        return hydrated
