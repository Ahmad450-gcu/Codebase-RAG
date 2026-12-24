import threading
from dataclasses import dataclass
from app.db.metadata_store import MetadataStore
from app.indexing.embedder import Embedder, create_embedder
from app.indexing.graph_store import GraphStore
from app.indexing.indexer import RepositoryIndexer
from app.indexing.vector_store import VectorStore
from app.llm.provider import LLMProvider, create_provider
from app.retrieval.hybrid import HybridRetriever
from app.settings import Settings

@dataclass
class Services:
    settings: Settings
    store: MetadataStore
    vectors: VectorStore
    embedder: Embedder
    graphs: GraphStore
    indexer: RepositoryIndexer
    retriever: HybridRetriever
    llm: LLMProvider | None
    # embedded Qdrant and the embedding model are not safe for concurrent indexing
    index_lock: threading.Lock

    @property
    def embedding_model_name(self) -> str:
        if self.settings.embedding_backend == "hashing":
            return "hashing"
        return self.settings.embedding_model

    def close(self) -> None:
        self.vectors.close()
        self.store.close()

def build_services(settings: Settings, embedder: Embedder | None = None, llm: LLMProvider | None = None,
                   vectors: VectorStore | None = None) -> Services:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    store = MetadataStore(str(settings.metadata_db_path))
    vectors = vectors or VectorStore.from_settings(settings)
    embedder = embedder or create_embedder(settings.embedding_backend, settings.embedding_model, settings.embedding_batch_size)
    graphs = GraphStore(settings.graphs_dir)
    model_name = "hashing" if settings.embedding_backend == "hashing" else settings.embedding_model
    indexer = RepositoryIndexer(store, vectors, embedder, graphs, model_name)
    retriever = HybridRetriever(
        store, vectors, embedder, graphs, top_k=settings.retrieval_top_k, graph_hops=settings.graph_hops,
        neighbors_per_seed=settings.graph_neighbors_per_seed, max_chunks=settings.max_context_chunks,
    )
    return Services(
        settings, store, vectors, embedder, graphs, indexer, retriever,
        llm if llm is not None else create_provider(settings), threading.Lock(),
    )
