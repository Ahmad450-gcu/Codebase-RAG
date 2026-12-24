from app.chunking.cpp_chunker import chunk_cpp_file
from app.graph.cpp_call_extractor import extract_intra_file_calls
from app.graph.cpp_include_resolver import (
    extract_includes, resolve_cpp_cross_file_calls, resolve_include,
)


def test_extracts_only_quoted_includes():
    code = '#include "utils/math.h"\n#include <vector>\n#include "local.hpp"\n'
    assert extract_includes(code) == ["utils/math.h", "local.hpp"]


def test_includes_inside_preprocessor_guards_are_found():
    code = '#ifndef A_H\n#define A_H\n#include "b.h"\n#endif\n'
    assert extract_includes(code) == ["b.h"]


def test_resolves_include_relative_to_including_file():
    existing = {"src/main.cpp", "src/math.h"}
    assert resolve_include("src/main.cpp", "math.h", existing) == "src/math.h"


def test_resolves_include_directory_style_path():
    existing = {"src/main.cpp", "include/utils/math.h"}
    assert resolve_include("src/main.cpp", "utils/math.h", existing) == "include/utils/math.h"


def test_ambiguous_include_is_not_resolved():
    existing = {"a/math.h", "b/math.h", "src/main.cpp"}
    assert resolve_include("src/main.cpp", "math.h", existing) is None


def _index(files: dict[str, str]):
    chunks = {path: chunk_cpp_file(path, src) for path, src in files.items()}
    edges = [e for path, cs in chunks.items() for e in extract_intra_file_calls(path, cs)]
    includes = {path: extract_includes(src) for path, src in files.items()}
    return chunks, edges, includes


def test_call_resolves_to_definition_in_companion_source_not_header():
    files = {
        "math.h": "int add(int a, int b);\n",
        "math.cpp": '#include "math.h"\nint add(int a, int b) { return a + b; }\n',
        "main.cpp": '#include "math.h"\nint main() { return add(1, 2); }\n',
    }
    chunks, edges, includes = _index(files)
    resolved = resolve_cpp_cross_file_calls(edges, chunks, includes)
    call = next(e for e in resolved if e.file_path == "main.cpp" and e.callee_name == "add")
    assert call.resolved is True
    assert call.target_file == "math.cpp"


def test_qualified_static_method_call_resolves_cross_file():
    files = {
        "shape.h": "class Shape {\npublic:\n  static int count();\n};\n",
        "shape.cpp": '#include "shape.h"\nint Shape::count() { return 3; }\n',
        "main.cpp": '#include "shape.h"\nint main() { return Shape::count(); }\n',
    }
    chunks, edges, includes = _index(files)
    resolved = resolve_cpp_cross_file_calls(edges, chunks, includes)
    call = next(e for e in resolved if e.file_path == "main.cpp")
    assert call.resolved is True
    assert (call.target_file, call.target_parent_class, call.target_name) == ("shape.cpp", "Shape", "count")


def test_implicit_member_call_resolves_within_class():
    code = "class A {\n  void a() { b(); }\n  void b() {}\n};\n"
    edges = extract_intra_file_calls("a.cpp", chunk_cpp_file("a.cpp", code))
    assert edges[0].resolved is True
    assert edges[0].target_parent_class == "A"


def test_call_without_matching_include_stays_unresolved():
    files = {
        "math.cpp": "int add(int a, int b) { return a + b; }\n",
        "main.cpp": "int main() { return add(1, 2); }\n",
    }
    chunks, edges, includes = _index(files)
    assert resolve_cpp_cross_file_calls(edges, chunks, includes)[0].resolved is False
