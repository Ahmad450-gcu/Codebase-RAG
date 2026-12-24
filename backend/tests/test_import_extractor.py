from app.graph.import_extractor import ImportBinding, extract_imports

def test_plain_import():
    assert extract_imports("import os\n") == [
        ImportBinding(local_name="os", target_module="os", imported_name=None)
    ]

def test_aliased_import():
    assert extract_imports("import numpy as np\n") == [
        ImportBinding(local_name="np", target_module="numpy", imported_name=None)
    ]

def test_from_import():
    assert extract_imports("from app.utils import helper\n") == [
        ImportBinding(local_name="helper", target_module="app.utils", imported_name="helper")
    ]

def test_from_import_with_alias():
    assert extract_imports("from app.utils import helper as h\n") == [
        ImportBinding(local_name="h", target_module="app.utils", imported_name="helper")
    ]

def test_from_import_multiple_names():
    bindings = extract_imports("from app.utils import a, b\n")
    assert {b.local_name for b in bindings} == {"a", "b"}
    assert all(b.target_module == "app.utils" for b in bindings)

def test_relative_import_is_skipped():
    assert extract_imports("from . import foo\n") == []

def test_relative_import_with_module_is_skipped():
    assert extract_imports("from .utils import bar\n") == []

def test_dotted_plain_import_without_alias_is_skipped():
    assert extract_imports("import app.utils\n") == []
def test_relative_import_resolves_when_file_path_is_known():
    bindings = extract_imports("from .utils import bar\n", file_path="pkg/core.py")
    assert bindings == [ImportBinding(local_name="bar", target_module="pkg.utils", imported_name="bar")]

def test_parent_relative_import_resolves_from_package_init():
    bindings = extract_imports("from ..common import Chunk\n", file_path="app/graph/__init__.py")
    assert bindings[0].target_module == "app.common"

def test_bare_dot_relative_import_targets_the_package():
    bindings = extract_imports("from . import foo\n", file_path="pkg/core.py")
    assert bindings[0].target_module == "pkg"

def test_relative_import_beyond_top_level_is_dropped():
    assert extract_imports("from ...x import y\n", file_path="pkg/core.py") == []
