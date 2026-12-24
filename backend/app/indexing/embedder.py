import hashlib
import math
import re
from typing import Protocol

class Embedder(Protocol):
    dimension: int

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...

class SentenceTransformerEmbedder:
    # bge models expect this instruction in front of queries, not documents
    QUERY_PREFIXES = {"bge": "Represent this sentence for searching relevant passages: "}

    def __init__(self, model_name: str, batch_size: int = 32):
        from sentence_transformers import SentenceTransformer

        self.model = SentenceTransformer(model_name, device="cpu")
        self.batch_size = batch_size
        get_dimension = getattr(self.model, "get_embedding_dimension", None) or self.model.get_sentence_embedding_dimension
        self.dimension = get_dimension()
        self.query_prefix = next((p for key, p in self.QUERY_PREFIXES.items() if key in model_name.lower()), "")

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        vectors = self.model.encode(texts, batch_size=self.batch_size, normalize_embeddings=True, show_progress_bar=False)
        return vectors.tolist()

    def embed_query(self, text: str) -> list[float]:
        return self.model.encode(self.query_prefix + text, normalize_embeddings=True).tolist()

_TOKEN_RE = re.compile(r"[A-Za-z][a-z0-9]*|[0-9]+")

def tokenize(text: str) -> list[str]:
    # splits snake_case and camelCase so "buildGraph" matches "build graph"
    return [t.lower() for t in _TOKEN_RE.findall(text)]

class HashingEmbedder:
    """Deterministic bag-of-words embedder: no model download, used in tests and CI."""

    def __init__(self, dimension: int = 384):
        self.dimension = dimension

    def _embed(self, text: str) -> list[float]:
        vector = [0.0] * self.dimension
        for token in tokenize(text):
            digest = hashlib.md5(token.encode("utf8")).digest()
            index = int.from_bytes(digest[:4], "little") % self.dimension
            vector[index] += 1.0 if digest[4] % 2 else -1.0
        norm = math.sqrt(sum(v * v for v in vector)) or 1.0
        return [v / norm for v in vector]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._embed(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._embed(text)

def create_embedder(backend: str, model_name: str, batch_size: int = 32) -> Embedder:
    if backend == "hashing":
        return HashingEmbedder()
    if backend == "sentence-transformers":
        return SentenceTransformerEmbedder(model_name, batch_size)
    raise ValueError(f"Unknown embedding backend: {backend}")
