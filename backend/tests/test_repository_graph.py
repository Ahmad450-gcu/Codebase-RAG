from app.chunking.dispatcher import chunk_file
from app.graph.node_id import file_node_id, node_id
from app.graph.repository_graph import SourceFile, build_repository_graph

FILES = [
    ("pkg/utils.py", "code", "python", "def normalize(x):\n    return x.strip()\n"),
    ("pkg/service.py", "code", "python", "from .utils import normalize\n\ndef handle(x):\n    return normalize(x)\n"),
    ("web/api.ts", "code", "typescript", "export function fetchUser(id: number) {\n  return id;\n}\n"),
    ("web/app.ts", "code", "typescript", "import { fetchUser } from './api';\nfunction load() {\n  return fetchUser(1);\n}\n"),
    ("native/math.h", "code", "cpp", "int add(int a, int b);\n"),
    ("native/math.cpp", "code", "cpp", '#include "math.h"\nint add(int a, int b) { return a + b; }\n'),
    ("native/main.cpp", "code", "cpp", '#include "math.h"\nint main() { return add(1, 2); }\n'),
    ("README.md", "markdown", None, "# Overview\nRequests go through `handle` which calls `normalize`.\n"),
    ("config.yaml", "config", None, "port: 8000\n"),
]


def build():
    files = [SourceFile(p, lang, src) for p, _, lang, src in FILES]
    chunks = {p: chunk_file(p, src, cat, lang) for p, cat, lang, src in FILES}
    return build_repository_graph(files, chunks)


def test_cross_file_calls_resolve_in_every_language():
    graph = build()
    assert graph.has_edge(node_id("pkg/service.py", "handle"), node_id("pkg/utils.py", "normalize"))
    assert graph.has_edge(node_id("web/app.ts", "load"), node_id("web/api.ts", "fetchUser"))
    assert graph.has_edge(node_id("native/main.cpp", "main"), node_id("native/math.cpp", "add"))


def test_import_edges_between_files():
    graph = build()
    assert graph.has_edge(file_node_id("pkg/service.py"), file_node_id("pkg/utils.py"))
    assert graph.has_edge(file_node_id("web/app.ts"), file_node_id("web/api.ts"))
    assert graph.has_edge(file_node_id("native/main.cpp"), file_node_id("native/math.h"))


def test_readme_section_documents_code():
    graph = build()
    section = node_id("README.md", "Overview")
    assert graph.has_edge(section, node_id("pkg/service.py", "handle"))
    assert graph.has_edge(section, node_id("pkg/utils.py", "normalize"))


def test_config_chunks_are_graph_nodes():
    assert node_id("config.yaml", "config.yaml") in build()
