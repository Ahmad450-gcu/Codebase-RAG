from app.graph.node_id import node_id
from tests.conftest import write_repo


def test_full_index_populates_all_three_stores(components, sample_repo):
    store, vectors, _, graphs, indexer = components
    repo_id = store.upsert_repository("demo", str(sample_repo))
    report = indexer.index(repo_id, sample_repo)

    assert report.files_seen == 4
    assert report.files_changed == 4
    assert report.chunks_embedded == store.count_chunks(repo_id) == vectors.count(repo_id)
    graph = graphs.load(repo_id)
    assert graph.has_edge(node_id("app/auth.py", "login"), node_id("app/tokens.py", "create_token"))
    assert graph.has_edge(node_id("README.md", "Authentication"), node_id("app/auth.py", "login"))


def test_chunk_ids_resolve_consistently_across_stores(components, sample_repo):
    store, vectors, embedder, graphs, indexer = components
    repo_id = store.upsert_repository("demo", str(sample_repo))
    indexer.index(repo_id, sample_repo)
    hit = vectors.search(repo_id, embedder.embed_query("sign token hmac"), limit=1)[0]
    stored = store.get_chunks(repo_id, [hit.chunk_id])[0]
    assert stored.node_id == hit.payload["node_id"]
    assert stored.node_id in graphs.load(repo_id)


def test_reindex_without_changes_embeds_nothing(components, sample_repo):
    store, _, _, _, indexer = components
    repo_id = store.upsert_repository("demo", str(sample_repo))
    indexer.index(repo_id, sample_repo)
    store.set_repository_status(repo_id, "ready", embedding_model="hashing")
    report = indexer.index(repo_id, sample_repo)
    assert report.files_changed == 0
    assert report.chunks_embedded == 0
    assert report.full_rebuild is False


def test_reindex_only_touches_changed_and_deleted_files(components, sample_repo):
    store, vectors, _, graphs, indexer = components
    repo_id = store.upsert_repository("demo", str(sample_repo))
    indexer.index(repo_id, sample_repo)
    store.set_repository_status(repo_id, "ready", embedding_model="hashing")

    write_repo(sample_repo, {"app/storage.py": "def list_users():\n    return []\n"})
    (sample_repo / "README.md").unlink()
    report = indexer.index(repo_id, sample_repo)

    assert report.files_changed == 1
    assert report.files_deleted == 1
    assert report.chunks_embedded == 1
    assert store.count_chunks(repo_id) == vectors.count(repo_id)
    assert not store.find_symbols(repo_id, "UserStore")
    assert store.find_symbols(repo_id, "list_users")
    assert not any(n.startswith("README.md") for n in graphs.load(repo_id))


def test_changing_embedding_model_forces_full_rebuild(components, sample_repo):
    store, _, _, _, indexer = components
    repo_id = store.upsert_repository("demo", str(sample_repo))
    indexer.index(repo_id, sample_repo)
    store.set_repository_status(repo_id, "ready", embedding_model="some-other-model")
    report = indexer.index(repo_id, sample_repo)
    assert report.full_rebuild is True
    assert report.files_changed == 4
