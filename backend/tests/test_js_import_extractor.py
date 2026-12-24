from app.graph.js_import_extractor import JsImportBinding, extract_js_imports


def test_default_import():
    assert extract_js_imports("import foo from './utils';\n", "javascript") == [
        JsImportBinding(local_name="foo", source_path="./utils", import_kind="default")
    ]


def test_named_import():
    assert extract_js_imports("import { helper } from './utils';\n", "javascript") == [
        JsImportBinding(local_name="helper", source_path="./utils", import_kind="named", imported_name="helper")
    ]


def test_named_import_with_alias():
    assert extract_js_imports("import { helper as h } from './utils';\n", "javascript") == [
        JsImportBinding(local_name="h", source_path="./utils", import_kind="named", imported_name="helper")
    ]


def test_multiple_named_imports():
    bindings = extract_js_imports("import { a, b } from './utils';\n", "javascript")
    assert {b.local_name for b in bindings} == {"a", "b"}


def test_namespace_import():
    assert extract_js_imports("import * as utils from './utils';\n", "javascript") == [
        JsImportBinding(local_name="utils", source_path="./utils", import_kind="namespace")
    ]


def test_default_and_named_combined():
    bindings = extract_js_imports("import foo, { helper } from './utils';\n", "javascript")
    kinds = {(b.local_name, b.import_kind) for b in bindings}
    assert ("foo", "default") in kinds
    assert ("helper", "named") in kinds


def test_bare_package_import_keeps_its_source_path():
    bindings = extract_js_imports("import React from 'react';\n", "javascript")
    assert bindings[0].source_path == "react"


def test_typescript_imports():
    bindings = extract_js_imports("import { api } from \"../client\";\n", "typescript")
    assert bindings == [JsImportBinding(local_name="api", source_path="../client", import_kind="named", imported_name="api")]


def test_side_effect_import_produces_no_binding():
    assert extract_js_imports("import './styles.css';\n", "javascript") == []
