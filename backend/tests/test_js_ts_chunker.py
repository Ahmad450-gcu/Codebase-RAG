from app.chunking.js_ts_chunker import chunk_js_ts_file

def test_function_declaration():
    code = "function add(a, b) {\n  return a + b;\n}\n"
    funcs = [c for c in chunk_js_ts_file("m.js", code, "javascript") if c.chunk_type == "function"]
    assert len(funcs) == 1
    assert funcs[0].name == "add"

def test_arrow_function_const_is_first_class_function():
    code = "const multiply = (a, b) => a * b;\n"
    funcs = [c for c in chunk_js_ts_file("m.js", code, "javascript") if c.chunk_type == "function"]
    assert len(funcs) == 1
    assert funcs[0].name == "multiply"
    assert "=>" in funcs[0].source

def test_class_with_methods_no_duplication():
    code = '''class Greeter {
  constructor(name) {
    this.name = name;
  }
  greet() {
    return `Hello, ${this.name}`;
  }
}
'''
    chunks = chunk_js_ts_file("g.js", code, "javascript")
    methods = [c for c in chunks if c.chunk_type == "method"]
    classes = [c for c in chunks if c.chunk_type == "class"]

    assert {m.name for m in methods} == {"constructor", "greet"}
    assert all(m.parent_class == "Greeter" for m in methods)
    assert len(classes) == 1
    assert "this.name = name" not in classes[0].source  # no duplication

def test_typescript_interface_is_type_definition():
    code = "interface Point {\n  x: number;\n  y: number;\n}\n"
    chunks = chunk_js_ts_file("p.ts", code, "typescript")
    type_defs = [c for c in chunks if c.chunk_type == "type_definition"]
    assert len(type_defs) == 1
    assert type_defs[0].name == "Point"

def test_typescript_type_alias_is_type_definition():
    code = "type ID = string | number;\n"
    chunks = chunk_js_ts_file("id.ts", code, "typescript")
    type_defs = [c for c in chunks if c.chunk_type == "type_definition"]
    assert len(type_defs) == 1
    assert type_defs[0].name == "ID"

def test_typed_arrow_function():
    code = "const double = (n: number): number => n * 2;\n"
    funcs = [c for c in chunk_js_ts_file("d.ts", code, "typescript") if c.chunk_type == "function"]
    assert len(funcs) == 1
    assert funcs[0].name == "double"

def test_module_level_statements_captured():
    code = 'import { readFileSync } from "fs";\n\nfunction main() {\n  return 1;\n}\n'
    module_chunks = [c for c in chunk_js_ts_file("a.ts", code, "typescript") if c.chunk_type == "module_level"]
    assert len(module_chunks) == 1
    assert "import" in module_chunks[0].source
    assert "function main" not in module_chunks[0].source

def test_multi_declarator_const_left_as_module_level():
    code = "const a = 1, b = 2;\n"
    chunks = chunk_js_ts_file("m.ts", code, "typescript")
    assert len([c for c in chunks if c.chunk_type == "function"]) == 0
    assert any(c.chunk_type == "module_level" for c in chunks)

def test_export_default_function_is_marked_default_export():
    code = "export default function foo() {}\n"
    func = next(c for c in chunk_js_ts_file("m.js", code, "javascript") if c.chunk_type == "function")
    assert func.metadata["is_default_export"] is True
    assert func.metadata["is_exported"] is True
    assert func.source.startswith("export default")


def test_export_named_function_is_exported_not_default():
    code = "export function foo() {}\n"
    func = next(c for c in chunk_js_ts_file("m.js", code, "javascript") if c.chunk_type == "function")
    assert func.metadata["is_exported"] is True
    assert func.metadata["is_default_export"] is False


def test_export_named_const_arrow_function():
    code = "export const foo = () => {};\n"
    func = next(c for c in chunk_js_ts_file("m.js", code, "javascript") if c.chunk_type == "function")
    assert func.name == "foo"
    assert func.metadata["is_exported"] is True


def test_export_named_class_is_marked_exported_but_not_its_methods():
    code = "export class Foo {\n  bar() {}\n}\n"
    chunks = chunk_js_ts_file("m.js", code, "javascript")
    cls = next(c for c in chunks if c.chunk_type == "class")
    method = next(c for c in chunks if c.chunk_type == "method")
    assert cls.metadata["is_exported"] is True
    assert method.metadata is None


def test_non_exported_function_has_no_export_metadata():
    code = "function foo() {}\n"
    func = next(c for c in chunk_js_ts_file("m.js", code, "javascript") if c.chunk_type == "function")
    assert func.metadata is None


def test_anonymous_default_export_function():
    code = "export default function() {}\n"
    func = next(c for c in chunk_js_ts_file("m.js", code, "javascript") if c.chunk_type == "function")
    assert func.name == "<anonymous>"
    assert func.metadata["is_default_export"] is True


def test_exported_typescript_interface():
    code = "export interface User {\n  id: number;\n}\n"
    chunk = next(c for c in chunk_js_ts_file("m.ts", code, "typescript") if c.chunk_type == "type_definition")
    assert chunk.name == "User"
    assert chunk.metadata["is_exported"] is True


def test_default_exported_arrow_function_and_anonymous_class():
    funcs = chunk_js_ts_file("m.js", "export default () => 1;\n", "javascript")
    assert any(c.chunk_type == "function" and c.metadata["is_default_export"] for c in funcs)
    classes = chunk_js_ts_file("n.js", "export default class {\n  run() {}\n}\n", "javascript")
    assert any(c.chunk_type == "class" and c.metadata["is_default_export"] for c in classes)


def test_default_exported_single_param_arrow_is_anonymous():
    func = next(c for c in chunk_js_ts_file("m.js", "export default x => x;\n", "javascript") if c.chunk_type == "function")
    assert func.name == "<anonymous>"
