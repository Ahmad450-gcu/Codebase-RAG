import logging
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from collections.abc import Callable
from app.chunking.dispatcher import chunk_file
from app.db.metadata_store import MetadataStore, StoredChunk
from app.graph.node_id import node_id
from app.graph.repository_graph import SourceFile, build_repository_graph
from app.indexing.embedder import Embedder
from app.indexing.embedding_text import embedding_text
from app.indexing.graph_store import GraphStore
from app.indexing.vector_store import VectorRecord, VectorStore
from app.ingestion.classifier import ClassifiedFile, classify_repository
from app.ingestion.hashing import compute_content_hash

logger = logging.getLogger(__name__)

_FILES_PER_BATCH = 32

@dataclass
class IndexReport:
    repo_id: int
    files_seen: int
    files_changed: int
    files_deleted: int
    chunks_embedded: int
    total_chunks: int
    graph_nodes: int
    graph_edges: int
    full_rebuild: bool
    seconds: float

    def to_dict(self) -> dict:
        return asdict(self)

def read_source(path: Path) -> str:
    return path.read_text(encoding="utf8", errors="replace")

def chunk_id(chunk) -> str:
    return f"{node_id(chunk.file_path, chunk.name, chunk.parent_class)}@L{chunk.start_line}"

def vector_payload(stored: StoredChunk) -> dict:
    c = stored.chunk
    return {
        "file_path": c.file_path, "node_id": stored.node_id, "chunk_type": c.chunk_type, "name": c.name,
        "parent_class": c.parent_class, "language": c.language, "start_line": c.start_line, "end_line": c.end_line,
    }

class RepositoryIndexer:
    def __init__(self, store: MetadataStore, vectors: VectorStore, embedder: Embedder,
                 graphs: GraphStore, embedding_model: str):
        self.store = store
        self.vectors = vectors
        self.embedder = embedder
        self.graphs = graphs
        self.embedding_model = embedding_model

    def index(self, repo_id: int, root: str | Path, progress: Callable[[str], None] | None = None) -> IndexReport:
        started = time.perf_counter()
        notify = progress or (lambda message: None)
        root = Path(root)
        repo = self.store.get_repository(repo_id)

        full_rebuild = repo.embedding_model not in (None, self.embedding_model)
        if full_rebuild:
            self.vectors.drop(repo_id)
        if self.vectors.ensure_collection(repo_id, self.embedder.dimension):
            full_rebuild = True

        notify("Scanning files")
        current: dict[str, tuple[ClassifiedFile, str]] = {}
        for f in classify_repository(root):
            if f.category != "other":
                current[f.relative_path] = (f, compute_content_hash(f.absolute_path))

        stored_hashes = {} if full_rebuild else self.store.file_hashes(repo_id)
        changed = [f for path, (f, h) in current.items() if stored_hashes.get(path) != h]
        deleted = sorted(set(self.store.file_hashes(repo_id)) - set(current))

        self.vectors.delete_files(repo_id, deleted + [f.relative_path for f in changed])
        self.store.delete_files(repo_id, deleted)

        embedded = 0
        for i in range(0, len(changed), _FILES_PER_BATCH):
            batch = changed[i:i + _FILES_PER_BATCH]
            notify(f"Embedding files {i + 1}-{i + len(batch)} of {len(changed)}")
            embedded += self._index_files(repo_id, batch, {f.relative_path: current[f.relative_path][1] for f in batch})

        notify("Building code graph")
        graph = self._rebuild_graph(repo_id, current)
        self.graphs.save(repo_id, graph)

        report = IndexReport(
            repo_id=repo_id, files_seen=len(current), files_changed=len(changed), files_deleted=len(deleted),
            chunks_embedded=embedded, total_chunks=self.store.count_chunks(repo_id),
            graph_nodes=graph.number_of_nodes(), graph_edges=graph.number_of_edges(),
            full_rebuild=full_rebuild, seconds=round(time.perf_counter() - started, 2),
        )
        logger.info("indexed repository", extra={"report": report.to_dict()})
        return report

    def _index_files(self, repo_id: int, files: list[ClassifiedFile], hashes: dict[str, str]) -> int:
        stored_by_file: dict[str, list[StoredChunk]] = {}
        for f in files:
            try:
                chunks = chunk_file(f.relative_path, read_source(f.absolute_path), f.category, f.language)
            except Exception:
                logger.exception("failed to chunk %s", f.relative_path)
                chunks = []
            stored_by_file[f.relative_path] = [
                StoredChunk(chunk_id(c), node_id(c.file_path, c.name, c.parent_class), c) for c in chunks
            ]

        all_stored = [s for chunks in stored_by_file.values() for s in chunks]
        vectors = self.embedder.embed_documents([embedding_text(s.chunk) for s in all_stored])
        self.vectors.upsert(repo_id, [
            VectorRecord(s.id, v, vector_payload(s)) for s, v in zip(all_stored, vectors, strict=True)
        ])
        # the file hash is recorded last, so a crash mid-batch means a retry next run
        for f in files:
            self.store.replace_chunks(repo_id, f.relative_path, stored_by_file[f.relative_path])
            self.store.upsert_file(repo_id, f, hashes[f.relative_path])
        return len(all_stored)

    def _rebuild_graph(self, repo_id: int, current: dict[str, tuple[ClassifiedFile, str]]):
        chunks_by_file: dict[str, list] = {}
        for stored in self.store.all_chunks(repo_id):
            chunks_by_file.setdefault(stored.chunk.file_path, []).append(stored.chunk)
        sources = [
            SourceFile(path, f.language, read_source(f.absolute_path))
            for path, (f, _) in current.items() if f.category == "code" and path in chunks_by_file
        ]
        return build_repository_graph(sources, chunks_by_file)
