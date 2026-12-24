from dataclasses import dataclass
from typing import Optional
from app.chunking.js_ts_chunker import _PARSER

@dataclass(frozen=True)
class JsImportBinding:
    local_name: str
    source_path: str                     # as written, e.g. "./utils" or "react"
    import_kind: str                     # default, named or namespace
    imported_name: Optional[str] = None  # original exported name, only for named imports

def text(node, source_bytes) -> str:
    return source_bytes[node.start_byte:node.end_byte].decode("utf8")

def source_path_of(node, source_bytes):
    string_node = next((c for c in node.children if c.type == "string"), None)
    if string_node is None:
        return None
    fragment = next((c for c in string_node.children if c.type == "string_fragment"), None)
    return text(fragment, source_bytes) if fragment else None

def named_import_bindings(named_imports_node, source_path, source_bytes) -> list[JsImportBinding]:
    bindings = []
    for spec in named_imports_node.children:
        if spec.type != "import_specifier":
            continue
        idents = [c for c in spec.children if c.type == "identifier"]
        if len(idents) == 1:
            name = text(idents[0], source_bytes)
            bindings.append(JsImportBinding(name, source_path, "named", name))
        elif len(idents) == 2:
            original, alias = idents
            bindings.append(JsImportBinding(text(alias, source_bytes), source_path, "named", text(original, source_bytes)))
    return bindings

def extract_js_imports(source_code: str, language: str) -> list[JsImportBinding]:
    if language not in _PARSER:
        raise ValueError(f"Unsupported language: {language}")
    source_bytes = source_code.encode("utf8")
    root = _PARSER[language].parse(source_bytes).root_node

    bindings: list[JsImportBinding] = []
    for node in root.children:
        if node.type != "import_statement":
            continue
        source_path = source_path_of(node, source_bytes)
        clause = next((c for c in node.children if c.type == "import_clause"), None)
        if source_path is None or clause is None:
            continue
        for child in clause.children:
            if child.type == "identifier":
                bindings.append(JsImportBinding(text(child, source_bytes), source_path, "default"))
            elif child.type == "namespace_import":
                ident = next((c for c in child.children if c.type == "identifier"), None)
                if ident is not None:
                    bindings.append(JsImportBinding(text(ident, source_bytes), source_path, "namespace"))
            elif child.type == "named_imports":
                bindings.extend(named_import_bindings(child, source_path, source_bytes))
    return bindings
