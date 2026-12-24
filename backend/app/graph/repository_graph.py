from dataclasses import dataclass
import networkx as nx
from app.chunking.common import Chunk
from app.graph import cpp_call_extractor, js_ts_call_extractor, python_call_extractor
from app.graph.common import CallEdge
from app.graph.cpp_include_resolver import extract_includes, resolve_cpp_cross_file_calls, resolve_include
from app.graph.cross_file_resolver import resolve_python_cross_file_calls
from app.graph.doc_linker import link_docs_to_code
from app.graph.graph_builder import build_graph
from app.graph.import_extractor import extract_imports
from app.graph.js_import_extractor import extract_js_imports
from app.graph.js_module_resolver import resolve_relative_import
from app.graph.js_ts_cross_file_resolver import resolve_js_ts_cross_file_calls
from app.graph.module_index import build_module_index

@dataclass(frozen=True)
class SourceFile:
    relative_path: str
    language: str | None
    source: str

def by_language(files: list[SourceFile], *languages) -> list[SourceFile]:
    return [f for f in files if f.language in languages]

def python_edges(files, chunks_by_file) -> tuple[list[CallEdge], list[tuple[str, str]]]:
    edges, bindings_by_file = [], {}
    for f in files:
        edges.extend(python_call_extractor.extract_intra_file_calls(f.relative_path, chunks_by_file[f.relative_path]))
        bindings_by_file[f.relative_path] = extract_imports(f.source, f.relative_path)
    module_index = build_module_index([f.relative_path for f in files])
    py_chunks = {f.relative_path: chunks_by_file[f.relative_path] for f in files}
    edges = resolve_python_cross_file_calls(edges, py_chunks, bindings_by_file, module_index)
    imports = {
        (path, module_index[b.target_module])
        for path, bindings in bindings_by_file.items() for b in bindings if b.target_module in module_index
    }
    return edges, sorted(imports)

def js_ts_edges(files, chunks_by_file):
    edges, bindings_by_file = [], {}
    for f in files:
        edges.extend(js_ts_call_extractor.extract_intra_file_calls(f.relative_path, chunks_by_file[f.relative_path], f.language))
        bindings_by_file[f.relative_path] = extract_js_imports(f.source, f.language)
    js_chunks = {f.relative_path: chunks_by_file[f.relative_path] for f in files}
    edges = resolve_js_ts_cross_file_calls(edges, js_chunks, bindings_by_file)
    existing = set(js_chunks)
    imports = set()
    for path, bindings in bindings_by_file.items():
        for b in bindings:
            target = resolve_relative_import(path, b.source_path, existing)
            if target:
                imports.add((path, target))
    return edges, sorted(imports)

def cpp_edges(files, chunks_by_file):
    edges, includes_by_file = [], {}
    for f in files:
        edges.extend(cpp_call_extractor.extract_intra_file_calls(f.relative_path, chunks_by_file[f.relative_path]))
        includes_by_file[f.relative_path] = extract_includes(f.source)
    cpp_chunks = {f.relative_path: chunks_by_file[f.relative_path] for f in files}
    edges = resolve_cpp_cross_file_calls(edges, cpp_chunks, includes_by_file)
    existing = set(cpp_chunks)
    imports = {
        (path, target) for path, includes in includes_by_file.items()
        for inc in includes if (target := resolve_include(path, inc, existing))
    }
    return edges, sorted(imports)

def build_repository_graph(files: list[SourceFile], chunks_by_file: dict[str, list[Chunk]]) -> nx.DiGraph:
    call_edges, import_edges = [], []
    for extractor, languages in (
        (python_edges, ("python",)), (js_ts_edges, ("javascript", "typescript")), (cpp_edges, ("cpp",)),
    ):
        group = by_language(files, *languages)
        if group:
            edges, imports = extractor(group, chunks_by_file)
            call_edges.extend(edges)
            import_edges.extend(imports)

    all_chunks = [c for chunks in chunks_by_file.values() for c in chunks]
    return build_graph(all_chunks, call_edges, import_edges, link_docs_to_code(all_chunks))
