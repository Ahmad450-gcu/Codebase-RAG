import networkx as nx
from app.chunking.common import Chunk
from app.graph.common import CallEdge
from app.graph.node_id import file_node_id, node_id

def build_graph(
        chunks: list[Chunk], call_edges: list[CallEdge],
        import_edges: list[tuple[str, str]] = (), doc_links: list[tuple[str, str]] = (),
        ) -> nx.DiGraph:
    graph = nx.DiGraph()
    for chunk in chunks:
        nid = node_id(chunk.file_path, chunk.name, chunk.parent_class)
        graph.add_node(
            nid,
            file_path=chunk.file_path,
            chunk_type=chunk.chunk_type,
            name=chunk.name,
            parent_class=chunk.parent_class,
            language=chunk.language,
            start_line=chunk.start_line,
            end_line=chunk.end_line,
        )

    for edge in call_edges:
        if not edge.resolved:
            continue
        caller_id = node_id(edge.file_path, edge.caller_name, edge.caller_parent_class)
        callee_file = edge.target_file or edge.file_path
        callee_id = node_id(callee_file, edge.target_name, edge.target_parent_class)
        if caller_id not in graph or callee_id not in graph or caller_id == callee_id:
            continue
        graph.add_edge(caller_id, callee_id, relation="calls")

    for source_file, target_file in import_edges:
        if source_file == target_file:
            continue
        for path in (source_file, target_file):
            fid = file_node_id(path)
            if fid not in graph:
                graph.add_node(fid, file_path=path, chunk_type="file", name=path, parent_class=None)
        graph.add_edge(file_node_id(source_file), file_node_id(target_file), relation="imports")

    for section_id, code_id in doc_links:
        if section_id in graph and code_id in graph:
            graph.add_edge(section_id, code_id, relation="documents")

    return graph
