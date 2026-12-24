import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.chunking.js_ts_chunker import chunk_js_ts_file
from app.graph.graph_builder import build_graph
from app.graph.js_import_extractor import extract_js_imports
from app.graph.js_ts_call_extractor import extract_intra_file_calls
from app.graph.js_ts_cross_file_resolver import resolve_js_ts_cross_file_calls
from app.ingestion.classifier import classify_repository

def main(repo_path: str):
    js_ts_files = [
        c for c in classify_repository(repo_path)
        if c.category == "code" and c.language in ("javascript", "typescript")
    ]
    chunks_by_file, edges, bindings_by_file = {}, [], {}
    for f in js_ts_files:
        source = f.absolute_path.read_text(encoding="utf8")
        chunks = chunk_js_ts_file(f.relative_path, source, f.language)
        chunks_by_file[f.relative_path] = chunks
        edges.extend(extract_intra_file_calls(f.relative_path, chunks, f.language))
        bindings_by_file[f.relative_path] = extract_js_imports(source, f.language)

    before_resolved = sum(1 for e in edges if e.resolved)
    edges = resolve_js_ts_cross_file_calls(edges, chunks_by_file, bindings_by_file)
    after_resolved = sum(1 for e in edges if e.resolved)
    graph = build_graph([c for cs in chunks_by_file.values() for c in cs], edges)

    print(f"JS/TS files found: {len(js_ts_files)}")
    print(f"Resolved before cross-file: {before_resolved}")
    print(f"Resolved after cross-file:  {after_resolved}")
    print(f"Graph edges: {graph.number_of_edges()}")
    print()
    print("Cross-file edges specifically:")
    for e in edges:
        if e.resolved and e.target_file and e.target_file != e.file_path:
            print(f"  {e.file_path}::{e.caller_name}  -->  {e.target_file}::{e.target_name}")

if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("Usage: python scripts/js_ts_cross_file_resolution_demo.py <repo_path>")
        sys.exit(1)
    main(sys.argv[1])
