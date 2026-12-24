import posixpath
from dataclasses import replace
from app.chunking.common import Chunk
from app.chunking.cpp_chunker import _PARSER
from app.graph.common import CallEdge

_SOURCE_EXTENSIONS = (".cpp", ".cc", ".cxx")
_HEADER_EXTENSIONS = (".h", ".hpp", ".hxx")

def text(node, source_bytes) -> str:
    return source_bytes[node.start_byte:node.end_byte].decode("utf8")

# Only quoted includes are project-local; <system> includes are skipped.
def extract_includes(source_code: str) -> list[str]:
    source_bytes = source_code.encode("utf8")
    root = _PARSER.parse(source_bytes).root_node
    includes = []
    stack = [root]
    while stack:
        node = stack.pop()
        if node.type == "preproc_include":
            path_node = node.child_by_field_name("path")
            if path_node is not None and path_node.type == "string_literal":
                content = next((c for c in path_node.children if c.type == "string_content"), None)
                if content is not None:
                    includes.append(text(content, source_bytes))
            continue
        stack.extend(reversed(node.children))
    return includes

def resolve_include(including_file: str, include_path: str, existing_files: set[str]):
    local = posixpath.normpath(posixpath.join(posixpath.dirname(including_file), include_path))
    if local in existing_files:
        return local
    # fall back to include-directory style lookups: any repo file ending with the path
    matches = sorted(f for f in existing_files if f == include_path or f.endswith("/" + include_path))
    return matches[0] if len(matches) == 1 else None

def companion_sources(header: str, existing_files: set[str]) -> list[str]:
    stem, ext = posixpath.splitext(header)
    if ext not in _HEADER_EXTENSIONS:
        return []
    return [stem + e for e in _SOURCE_EXTENSIONS if stem + e in existing_files]

def candidate_files(file_path: str, includes: list[str], existing_files: set[str]) -> list[str]:
    candidates = []
    for include in includes:
        header = resolve_include(file_path, include, existing_files)
        if header is None:
            continue
        # definitions usually live in the .cpp next to the header, so prefer those
        for f in companion_sources(header, existing_files) + [header]:
            if f not in candidates and f != file_path:
                candidates.append(f)
    return candidates

def find_target(chunks: list[Chunk], name: str, parent_class):
    matches = [
        c for c in chunks
        if c.name == name and c.chunk_type in ("function", "method") and c.parent_class == parent_class
    ]
    with_body = [c for c in matches if "{" in c.source]
    return (with_body or matches or [None])[0]

def resolve_cpp_cross_file_calls(
        edges: list[CallEdge], file_chunks: dict[str, list[Chunk]], file_includes: dict[str, list[str]],
        ) -> list[CallEdge]:
    existing_files = set(file_chunks.keys())
    resolved_edges = []
    for edge in edges:
        if edge.resolved or edge.call_type not in ("plain", "qualified"):
            resolved_edges.append(edge)
            continue
        parent_class = edge.object_name if edge.call_type == "qualified" else None
        target = None
        for candidate in candidate_files(edge.file_path, file_includes.get(edge.file_path, []), existing_files):
            target = find_target(file_chunks.get(candidate, []), edge.callee_name, parent_class)
            if target is None and parent_class is not None:
                # namespace-qualified free function
                target = find_target(file_chunks.get(candidate, []), edge.callee_name, None)
            if target is not None:
                break
        if target is not None:
            resolved_edges.append(replace(
                edge, resolved=True, target_name=target.name,
                target_parent_class=target.parent_class, target_file=target.file_path,
            ))
        else:
            resolved_edges.append(edge)
    return resolved_edges
