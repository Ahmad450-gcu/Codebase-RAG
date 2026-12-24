import sys
from collections import Counter
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.chunking.dispatcher import chunk_file
from app.graph.repository_graph import SourceFile, build_repository_graph
from app.ingestion.classifier import classify_repository

def main(repo_path: str):
    files, chunks_by_file = [], {}
    for f in classify_repository(repo_path):
        if f.category == "other":
            continue
        source = f.absolute_path.read_text(encoding="utf8", errors="replace")
        files.append(SourceFile(f.relative_path, f.language, source))
        chunks_by_file[f.relative_path] = chunk_file(f.relative_path, source, f.category, f.language)

    graph = build_repository_graph(files, chunks_by_file)
    relations = Counter(data["relation"] for _, _, data in graph.edges(data=True))
    print(f"Files: {len(files)}  Chunks: {sum(len(c) for c in chunks_by_file.values())}")
    print(f"Nodes: {graph.number_of_nodes()}  Edges: {graph.number_of_edges()}  {dict(relations)}")
    cross_file = [(u, v) for u, v, d in graph.edges(data=True)
                  if d["relation"] == "calls" and graph.nodes[u]["file_path"] != graph.nodes[v]["file_path"]]
    print(f"Cross-file call edges: {len(cross_file)}")
    for u, v in cross_file[:10]:
        print(f"  {u}  -->  {v}")

if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("Usage: python scripts/repository_graph_demo.py <repo_path>")
        sys.exit(1)
    main(sys.argv[1])
