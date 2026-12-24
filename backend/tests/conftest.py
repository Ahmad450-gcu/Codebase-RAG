import textwrap
from pathlib import Path

import pytest
from qdrant_client import QdrantClient

from app.db.metadata_store import MetadataStore
from app.indexing.embedder import HashingEmbedder
from app.indexing.graph_store import GraphStore
from app.indexing.indexer import RepositoryIndexer
from app.indexing.vector_store import VectorStore

SAMPLE_REPO = {
    "app/auth.py": '''
        from app.tokens import create_token, verify_token

        def login(username, password):
            """Check credentials and issue a session token."""
            if not check_password(username, password):
                raise PermissionError("bad credentials")
            return create_token(username)

        def check_password(username, password):
            return len(password) > 8

        def current_user(token):
            return verify_token(token)
    ''',
    "app/tokens.py": '''
        import hmac

        SECRET = "dev-secret"

        def create_token(username):
            """Sign the username with HMAC to build a session token."""
            return username + "." + sign(username)

        def verify_token(token):
            username, signature = token.split(".")
            return username if hmac.compare_digest(signature, sign(username)) else None

        def sign(value):
            return hmac.new(SECRET.encode(), value.encode(), "sha256").hexdigest()
    ''',
    "app/storage.py": '''
        class UserStore:
            def __init__(self):
                self.users = {}

            def add_user(self, name):
                self.users[name] = {"name": name}
                return self.users[name]

            def remove_user(self, name):
                self.users.pop(name, None)
    ''',
    "README.md": '''
        # Demo service

        ## Authentication
        Users log in through `login`, which issues a token via `create_token`.
    ''',
}


def write_repo(root: Path, files: dict[str, str]) -> Path:
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(content).lstrip(), encoding="utf8")
    return root


@pytest.fixture
def sample_repo(tmp_path):
    return write_repo(tmp_path / "repo", SAMPLE_REPO)


@pytest.fixture
def components(tmp_path):
    store = MetadataStore(str(tmp_path / "meta.db"))
    vectors = VectorStore(QdrantClient(":memory:"))
    embedder = HashingEmbedder()
    graphs = GraphStore(tmp_path / "graphs")
    indexer = RepositoryIndexer(store, vectors, embedder, graphs, "hashing")
    yield store, vectors, embedder, graphs, indexer
    vectors.close()
    store.close()


@pytest.fixture
def indexed_repo(components, sample_repo):
    store, vectors, embedder, graphs, indexer = components
    repo_id = store.upsert_repository("demo", str(sample_repo))
    indexer.index(repo_id, sample_repo)
    store.set_repository_status(repo_id, "ready", embedding_model="hashing", indexed=True)
    return repo_id
