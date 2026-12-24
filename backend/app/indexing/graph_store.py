import json
import threading
from pathlib import Path
import networkx as nx

class GraphStore:
    def __init__(self, directory: Path):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self._cache: dict[int, nx.DiGraph] = {}
        self._lock = threading.Lock()

    def _path(self, repo_id: int) -> Path:
        return self.directory / f"repo_{repo_id}.json"

    def save(self, repo_id: int, graph: nx.DiGraph) -> None:
        data = {
            "nodes": [[n, attrs] for n, attrs in graph.nodes(data=True)],
            "edges": [[u, v, attrs] for u, v, attrs in graph.edges(data=True)],
        }
        tmp = self._path(repo_id).with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf8")
        tmp.replace(self._path(repo_id))
        with self._lock:
            self._cache[repo_id] = graph

    def load(self, repo_id: int) -> nx.DiGraph:
        with self._lock:
            if repo_id in self._cache:
                return self._cache[repo_id]
        graph = nx.DiGraph()
        path = self._path(repo_id)
        if path.exists():
            data = json.loads(path.read_text(encoding="utf8"))
            graph.add_nodes_from((n, attrs) for n, attrs in data["nodes"])
            graph.add_edges_from((u, v, attrs) for u, v, attrs in data["edges"])
        with self._lock:
            self._cache[repo_id] = graph
        return graph

    def delete(self, repo_id: int) -> None:
        with self._lock:
            self._cache.pop(repo_id, None)
        self._path(repo_id).unlink(missing_ok=True)
