from app.retrieval.hybrid import HybridRetriever, symbol_candidates


def make_retriever(components, **kwargs):
    store, vectors, embedder, graphs, _ = components
    return HybridRetriever(store, vectors, embedder, graphs, **kwargs)


def test_symbol_candidates_only_keep_code_like_tokens():
    found = symbol_candidates("How does `login` call create_token and UserStore.add_user work?")
    assert (None, "login") in found
    assert (None, "create_token") in found
    assert ("UserStore", "add_user") in found
    assert all(name not in ("How", "does", "work") for _, name in found)


def test_semantic_mode_returns_only_vector_hits(components, indexed_repo):
    results = make_retriever(components, top_k=3).retrieve(indexed_repo, "sign token hmac", mode="semantic")
    assert 0 < len(results) <= 3
    assert all(r.sources == {"semantic"} for r in results)


def test_hybrid_pulls_in_callees_through_the_graph(components, indexed_repo):
    retriever = make_retriever(components, top_k=1, neighbors_per_seed=5, max_chunks=10)
    results = retriever.retrieve(indexed_repo, "`login`")
    names = [r.chunk.name for r in results]
    assert names[0] == "login"
    assert "create_token" in names
    assert "check_password" in names
    graph_hit = next(r for r in results if r.chunk.name == "create_token")
    assert "graph" in graph_hit.sources
    assert any("callee of login" in reason for reason in graph_hit.reasons)


def test_named_symbol_is_found_even_when_semantics_miss(components, indexed_repo):
    results = make_retriever(components, top_k=2).retrieve(indexed_repo, "what does remove_user do")
    assert any(r.chunk.name == "remove_user" and "symbol" in r.sources for r in results)


def test_results_carry_citations(components, indexed_repo):
    result = make_retriever(components).retrieve(indexed_repo, "`verify_token`")[0]
    assert result.citation.startswith("app/tokens.py:")


def test_unknown_repository_returns_nothing(components, indexed_repo):
    assert make_retriever(components).retrieve(999, "anything") == []


def test_test_paths_are_recognised():
    from app.retrieval.hybrid import is_test_path

    for path in ("tests/test_api.py", "backend/tests/conftest.py", "src/__tests__/app.js",
                 "pkg/test_utils.py", "src/app.test.ts", "web/button.spec.jsx", "lib/math_test.cpp"):
        assert is_test_path(path), path
    for path in ("app/testing_tools.py", "src/contest.py", "latest/app.py"):
        assert not is_test_path(path), path


def test_code_exercised_by_a_test_outranks_the_test(components, tmp_path):
    from tests.conftest import write_repo

    store, vectors, embedder, graphs, indexer = components
    repo = write_repo(tmp_path / "r", {
        "lib/parse.py": "def parse_header_line(line):\n    return line.split(':')\n",
        "tests/test_parse.py": "from lib.parse import parse_header_line\n\n"
                               "def test_parse_header_line_splits_on_colon():\n    assert parse_header_line('a:b')\n",
    })
    repo_id = store.upsert_repository("r", str(repo))
    indexer.index(repo_id, repo)
    results = HybridRetriever(store, vectors, embedder, graphs).retrieve(repo_id, "how is a header line split on colon")
    names = [r.chunk.name for r in results]
    assert names.index("parse_header_line") < names.index("test_parse_header_line_splits_on_colon")
