import uuid
from dataclasses import dataclass
from qdrant_client import QdrantClient
from qdrant_client.http import models as qm

_UPSERT_BATCH = 256

@dataclass(frozen=True)
class VectorRecord:
    chunk_id: str
    vector: list[float]
    payload: dict

@dataclass(frozen=True)
class VectorHit:
    chunk_id: str
    score: float
    payload: dict

def point_id(chunk_id: str) -> str:
    # Qdrant ids must be ints or UUIDs; derive a stable UUID from our chunk id
    return str(uuid.uuid5(uuid.NAMESPACE_URL, chunk_id))

class VectorStore:
    def __init__(self, client: QdrantClient):
        self.client = client

    @classmethod
    def from_settings(cls, settings) -> "VectorStore":
        if settings.qdrant_url:
            return cls(QdrantClient(url=settings.qdrant_url, api_key=settings.qdrant_api_key))
        settings.qdrant_path.mkdir(parents=True, exist_ok=True)
        return cls(QdrantClient(path=str(settings.qdrant_path)))

    @staticmethod
    def collection(repo_id: int) -> str:
        return f"repo_{repo_id}"

    def ensure_collection(self, repo_id: int, dimension: int) -> bool:
        """Returns True when the collection was (re)created empty."""
        name = self.collection(repo_id)
        if self.client.collection_exists(name):
            info = self.client.get_collection(name)
            if info.config.params.vectors.size == dimension:
                return False
            self.client.delete_collection(name)
        self.client.create_collection(
            name, vectors_config=qm.VectorParams(size=dimension, distance=qm.Distance.COSINE),
        )
        return True

    def upsert(self, repo_id: int, records: list[VectorRecord]) -> None:
        name = self.collection(repo_id)
        for i in range(0, len(records), _UPSERT_BATCH):
            batch = records[i:i + _UPSERT_BATCH]
            self.client.upsert(name, points=[
                qm.PointStruct(id=point_id(r.chunk_id), vector=r.vector, payload={**r.payload, "chunk_id": r.chunk_id})
                for r in batch
            ])

    def delete_files(self, repo_id: int, file_paths: list[str]) -> None:
        if not file_paths or not self.client.collection_exists(self.collection(repo_id)):
            return
        self.client.delete(self.collection(repo_id), points_selector=qm.FilterSelector(filter=qm.Filter(
            must=[qm.FieldCondition(key="file_path", match=qm.MatchAny(any=file_paths))],
        )))

    def search(self, repo_id: int, vector: list[float], limit: int, languages: list[str] | None = None) -> list[VectorHit]:
        name = self.collection(repo_id)
        if not self.client.collection_exists(name):
            return []
        query_filter = None
        if languages:
            query_filter = qm.Filter(must=[qm.FieldCondition(key="language", match=qm.MatchAny(any=languages))])
        response = self.client.query_points(name, query=vector, limit=limit, query_filter=query_filter, with_payload=True)
        return [VectorHit(p.payload["chunk_id"], p.score, p.payload) for p in response.points]

    def count(self, repo_id: int) -> int:
        name = self.collection(repo_id)
        return self.client.count(name).count if self.client.collection_exists(name) else 0

    def drop(self, repo_id: int) -> None:
        if self.client.collection_exists(self.collection(repo_id)):
            self.client.delete_collection(self.collection(repo_id))

    def close(self) -> None:
        self.client.close()
