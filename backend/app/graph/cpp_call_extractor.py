from tree_sitter import Parser
from app.chunking.common import Chunk
from app.chunking.cpp_chunker import CPP_LANGUAGE
from app.graph.common import CallEdge

PARSER = Parser(CPP_LANGUAGE)

def text(node, source_bytes) -> str:
    return source_bytes[node.start_byte:node.end_byte].decode("utf8")

def iter_call_nodes(node):
    if node.type == "call_expression":
        yield node
    for child in node.children:
        yield from iter_call_nodes(child)

def classify_call(call_node, source_bytes):
    func_node = call_node.child_by_field_name("function")
    if func_node is None:
        return None

    if func_node.type == "identifier":
        return "plain", text(func_node, source_bytes), None

    # Foo::bar() - a static/out-of-class method call or a namespaced function
    if func_node.type == "qualified_identifier":
        scope_node = func_node.child_by_field_name("scope")
        name_node = func_node.child_by_field_name("name")
        if name_node is None or name_node.type != "identifier":
            return None
        scope = text(scope_node, source_bytes) if scope_node is not None else None
        return "qualified", text(name_node, source_bytes), scope

    if func_node.type == "field_expression":
        obj_node = func_node.child_by_field_name("argument")
        field_node = func_node.child_by_field_name("field")
        if field_node is None:
            return None
        method_name = text(field_node, source_bytes)

        if obj_node is not None and obj_node.type == "this":
            return "instance_method", method_name, None

        object_name = text(obj_node, source_bytes) if obj_node is not None and obj_node.type == "identifier" else None
        return "attribute", method_name, object_name

    return None

def extract_intra_file_calls(file_path: str, chunks: list[Chunk]) -> list[CallEdge]:
    function_names = {c.name for c in chunks if c.chunk_type == "function"}
    method_keys = {(c.parent_class, c.name) for c in chunks if c.chunk_type == "method"}

    edges: list[CallEdge] = []

    for chunk in chunks:
        if chunk.chunk_type not in ("function", "method"):
            continue

        source_bytes = chunk.source.encode("utf8")
        root = PARSER.parse(source_bytes).root_node

        for call_node in iter_call_nodes(root):
            classification = classify_call(call_node, source_bytes)
            if classification is None:
                continue
            call_type, callee_name, object_name = classification

            resolved, target_name, target_parent_class = False, None, None

            if call_type == "plain" and chunk.parent_class and (chunk.parent_class, callee_name) in method_keys:
                # inside a method, an unqualified call can be an implicit this->call()
                resolved, target_name, target_parent_class = True, callee_name, chunk.parent_class
            elif call_type == "plain" and callee_name in function_names:
                resolved, target_name = True, callee_name
            elif call_type == "instance_method" and (chunk.parent_class, callee_name) in method_keys:
                resolved, target_name, target_parent_class = True, callee_name, chunk.parent_class
            elif call_type == "qualified" and (object_name, callee_name) in method_keys:
                resolved, target_name, target_parent_class = True, callee_name, object_name
            elif call_type == "qualified" and callee_name in function_names:
                resolved, target_name = True, callee_name

            edges.append(CallEdge(
                file_path=file_path,
                caller_name=chunk.name,
                caller_parent_class=chunk.parent_class,
                callee_name=callee_name,
                call_type=call_type,
                resolved=resolved,
                target_name=target_name,
                target_parent_class=target_parent_class,
                object_name=object_name,
            ))
    return edges
