from app.graph.module_index import build_module_index, module_path

def test_simple_file():
    assert module_path("app/chunking/common.py") == "app.chunking.common"

def test_init_file_maps_to_package():
    assert module_path("app/__init__.py") == "app"

def test_nested_init_file():
    assert module_path("app/chunking/__init__.py") == "app.chunking"

def test_build_module_index():
    index = build_module_index(["app/chunking/common.py", "app/__init__.py"])
    assert index["app.chunking.common"] == "app/chunking/common.py"
    assert index["app"] == "app/__init__.py"
def test_unambiguous_suffix_is_indexed():
    index = build_module_index(["backend/app/utils.py"])
    assert index["app.utils"] == "backend/app/utils.py"
    assert index["utils"] == "backend/app/utils.py"

def test_ambiguous_suffix_is_not_indexed():
    index = build_module_index(["a/utils.py", "b/utils.py"])
    assert "utils" not in index

def test_full_module_path_wins_over_suffix():
    index = build_module_index(["utils.py", "pkg/utils.py"])
    assert index["utils"] == "utils.py"
