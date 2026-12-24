import pytest
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient

from app.indexing.embedder import HashingEmbedder
from app.indexing.vector_store import VectorStore
from app.main import create_app
from app.services import build_services
from app.settings import Settings
from tests.test_rag_pipeline import GOOD, HALLUCINATED, ScriptedLLM


def make_client(tmp_path, llm=None, **overrides):
    settings = Settings(_env_file=None, data_dir=tmp_path / "data", embedding_backend="hashing",
                        groq_api_key=None, **overrides)
    services = build_services(settings, embedder=HashingEmbedder(), llm=llm, vectors=VectorStore(QdrantClient(":memory:")))
    return TestClient(create_app(services))


@pytest.fixture
def client(tmp_path):
    with make_client(tmp_path, llm=ScriptedLLM([GOOD, HALLUCINATED, GOOD])) as c:
        yield c


def ingest(client, path):
    response = client.post("/api/repos", json={"path": str(path), "name": "demo"})
    assert response.status_code == 202
    repo = client.get(f"/api/repos/{response.json()['id']}").json()
    assert repo["status"] == "ready", repo
    return repo


def test_health_reports_configuration(client):
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["llm"]["configured"] is True
    assert body["embedding_model"] == "hashing"


def test_ingest_then_search(client, sample_repo):
    repo = ingest(client, sample_repo)
    assert repo["chunk_count"] > 0
    results = client.post(f"/api/repos/{repo['id']}/search", json={"query": "`login`"}).json()
    assert results[0]["name"] == "login"
    assert any("graph" in r["retrieved_by"] for r in results)


def test_query_persists_conversation(client, sample_repo):
    repo = ingest(client, sample_repo)
    first = client.post(f"/api/repos/{repo['id']}/query", json={"question": "How does login work?"}).json()
    assert first["verified"] is True
    conversation_id = first["conversation_id"]

    second = client.post(f"/api/repos/{repo['id']}/query",
                         json={"question": "And tokens?", "conversation_id": conversation_id}).json()
    assert second["conversation_id"] == conversation_id
    assert second["corrections"] == 1

    messages = client.get(f"/api/conversations/{conversation_id}/messages").json()
    assert [m["role"] for m in messages] == ["user", "assistant", "user", "assistant"]
    assert client.get(f"/api/repos/{repo['id']}/conversations").json()[0]["id"] == conversation_id


def test_graph_neighbors_endpoint(client, sample_repo):
    repo = ingest(client, sample_repo)
    body = client.get(f"/api/repos/{repo['id']}/graph/neighbors",
                      params={"file_path": "app/tokens.py", "name": "create_token"}).json()
    assert [n["name"] for n in body["called_by"]] == ["login"]
    assert [n["name"] for n in body["calls"]] == ["sign"]
    assert [n["name"] for n in body["documented_by"]] == ["Authentication"]


def test_reindex_and_delete(client, sample_repo):
    repo = ingest(client, sample_repo)
    assert client.post(f"/api/repos/{repo['id']}/reindex").status_code == 202
    assert client.get(f"/api/repos/{repo['id']}").json()["status"] == "ready"
    assert client.delete(f"/api/repos/{repo['id']}").status_code == 204
    assert client.get(f"/api/repos/{repo['id']}").status_code == 404
    assert sample_repo.exists()


def test_validation_errors(client, tmp_path):
    assert client.post("/api/repos", json={}).status_code == 422
    assert client.post("/api/repos", json={"path": str(tmp_path / "missing")}).status_code == 422
    assert client.post("/api/repos", json={"git_url": "file:///etc/passwd"}).status_code == 422
    assert client.post("/api/repos/99/search", json={"query": "x"}).status_code == 404


def test_query_without_llm_is_503(tmp_path, sample_repo):
    with make_client(tmp_path) as c:
        repo = ingest(c, sample_repo)
        assert c.post(f"/api/repos/{repo['id']}/query", json={"question": "hi"}).status_code == 503
        assert c.post(f"/api/repos/{repo['id']}/search", json={"query": "login"}).status_code == 200


def test_api_key_is_enforced(tmp_path):
    with make_client(tmp_path, api_key="s3cret") as c:
        assert c.get("/api/repos").status_code == 401
        assert c.get("/api/repos", headers={"X-API-Key": "wrong"}).status_code == 401
        assert c.get("/api/repos", headers={"X-API-Key": "s3cret"}).status_code == 200
        assert c.get("/health").status_code == 200


def test_rate_limit(tmp_path, sample_repo):
    with make_client(tmp_path, rate_limit_per_minute=3) as c:
        repo = ingest(c, sample_repo)
        codes = [c.post(f"/api/repos/{repo['id']}/search", json={"query": "login"}).status_code for _ in range(3)]
        assert codes == [200, 200, 429]


def test_local_paths_can_be_disabled(tmp_path, sample_repo):
    with make_client(tmp_path, allow_local_paths=False) as c:
        assert c.post("/api/repos", json={"path": str(sample_repo)}).status_code == 403


class RateLimitError(Exception):
    pass


class FailingLLM:
    def structured(self, messages, schema, role="generation"):
        raise RateLimitError("429")


def test_failed_query_leaves_no_empty_conversation(tmp_path, sample_repo):
    with make_client(tmp_path, llm=FailingLLM()) as c:
        repo = ingest(c, sample_repo)
        assert c.post(f"/api/repos/{repo['id']}/query", json={"question": "How does login work?"}).status_code == 503
        assert c.get(f"/api/repos/{repo['id']}/conversations").json() == []
