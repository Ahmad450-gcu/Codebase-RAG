from dataclasses import replace
from app.chunking.common import Chunk
from app.graph.common import CallEdge
from app.graph.js_import_extractor import JsImportBinding
from app.graph.js_module_resolver import resolve_relative_import

def default_export_chunk(chunks: list[Chunk]):
    return next(
        (c for c in chunks if c.chunk_type in ("function", "class") and c.metadata and c.metadata.get("is_default_export")),
        None,
    )

def exported_function_by_name(chunks: list[Chunk], name: str):
    return next(
        (c for c in chunks if c.chunk_type == "function" and c.name == name and c.metadata and c.metadata.get("is_exported")),
        None,
    )

def resolve_js_ts_cross_file_calls(
        edges: list[CallEdge], file_chunks: dict[str, list[Chunk]],
        file_import_bindings: dict[str, list[JsImportBinding]],
        ) -> list[CallEdge]:
    existing_files = set(file_chunks.keys())
    resolved_edges = []

    for edge in edges:
        if edge.resolved or edge.call_type not in ("plain", "attribute"):
            resolved_edges.append(edge)
            continue

        bindings = file_import_bindings.get(edge.file_path, [])
        target = None

        if edge.call_type == "plain":
            match = next((b for b in bindings if b.local_name == edge.callee_name and b.import_kind in ("default", "named")), None)
            if match is not None:
                candidate = resolve_relative_import(edge.file_path, match.source_path, existing_files)
                if candidate:
                    target_chunks = file_chunks.get(candidate, [])
                    if match.import_kind == "default":
                        target = default_export_chunk(target_chunks)
                    else:
                        target = exported_function_by_name(target_chunks, match.imported_name)
        elif edge.call_type == "attribute" and edge.object_name is not None:
            match = next((b for b in bindings if b.local_name == edge.object_name and b.import_kind == "namespace"), None)
            if match is not None:
                candidate = resolve_relative_import(edge.file_path, match.source_path, existing_files)
                if candidate:
                    target = exported_function_by_name(file_chunks.get(candidate, []), edge.callee_name)

        if target is not None:
            resolved_edges.append(replace(
                edge, resolved=True, target_name=target.name, target_parent_class=None, target_file=target.file_path,
            ))
        else:
            resolved_edges.append(edge)
    return resolved_edges
