from app.graph.js_module_resolver import resolve_relative_import


def test_resolves_to_ts_file_with_added_extension():
    existing = {"src/utils.ts", "src/app.ts"}
    assert resolve_relative_import("src/app.ts", "./utils", existing) == "src/utils.ts"


def test_resolves_to_index_file_in_directory():
    existing = {"src/utils/index.ts", "src/app.ts"}
    assert resolve_relative_import("src/app.ts", "./utils", existing) == "src/utils/index.ts"


def test_resolves_parent_directory_import():
    existing = {"utils.ts", "src/app.ts"}
    assert resolve_relative_import("src/app.ts", "../utils", existing) == "utils.ts"


def test_bare_package_specifier_is_not_resolved():
    existing = {"node_modules/react/index.js"}
    assert resolve_relative_import("src/app.ts", "react", existing) is None


def test_no_matching_file_returns_none():
    assert resolve_relative_import("src/app.ts", "./utils", {"src/other.ts"}) is None


def test_explicit_extension_in_import_path_is_respected():
    assert resolve_relative_import("src/app.ts", "./utils.js", {"src/utils.js"}) == "src/utils.js"
