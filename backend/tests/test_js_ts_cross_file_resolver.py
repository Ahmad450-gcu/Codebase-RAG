from app.chunking.common import Chunk
from app.graph.common import CallEdge
from app.graph.js_import_extractor import JsImportBinding
from app.graph.js_ts_cross_file_resolver import resolve_js_ts_cross_file_calls


def _chunk(file_path, name, chunk_type="function", metadata=None):
    return Chunk(file_path=file_path, chunk_type=chunk_type, name=name, parent_class=None,
                 language="javascript", start_line=1, end_line=2, source="", metadata=metadata)


def _edge(callee_name, call_type="plain", object_name=None, resolved=False):
    return CallEdge(file_path="src/app.js", caller_name="caller", caller_parent_class=None,
                    callee_name=callee_name, call_type=call_type, resolved=resolved,
                    target_name=callee_name if resolved else None, target_parent_class=None,
                    object_name=object_name)


EXPORTED = {"is_exported": True, "is_default_export": False}
DEFAULT = {"is_exported": True, "is_default_export": True}


def test_default_import_resolves_to_default_export_whatever_its_name():
    chunks = {"src/utils.js": [_chunk("src/utils.js", "helper", metadata=DEFAULT)]}
    bindings = {"src/app.js": [JsImportBinding("foo", "./utils", "default")]}
    resolved = resolve_js_ts_cross_file_calls([_edge("foo")], chunks, bindings)
    assert resolved[0].resolved is True
    assert resolved[0].target_file == "src/utils.js"
    assert resolved[0].target_name == "helper"


def test_named_import_resolves_cross_file():
    chunks = {"src/utils.js": [_chunk("src/utils.js", "helper", metadata=EXPORTED)]}
    bindings = {"src/app.js": [JsImportBinding("helper", "./utils", "named", "helper")]}
    resolved = resolve_js_ts_cross_file_calls([_edge("helper")], chunks, bindings)
    assert resolved[0].resolved is True
    assert resolved[0].target_file == "src/utils.js"


def test_aliased_named_import_resolves_to_original_name():
    chunks = {"src/utils.js": [_chunk("src/utils.js", "helper", metadata=EXPORTED)]}
    bindings = {"src/app.js": [JsImportBinding("h", "./utils", "named", "helper")]}
    resolved = resolve_js_ts_cross_file_calls([_edge("h")], chunks, bindings)
    assert resolved[0].target_name == "helper"


def test_namespace_import_attribute_call_resolves_cross_file():
    chunks = {"src/utils.js": [_chunk("src/utils.js", "helper", metadata=EXPORTED)]}
    bindings = {"src/app.js": [JsImportBinding("utils", "./utils", "namespace")]}
    resolved = resolve_js_ts_cross_file_calls([_edge("helper", "attribute", "utils")], chunks, bindings)
    assert resolved[0].resolved is True
    assert resolved[0].target_file == "src/utils.js"


def test_non_exported_function_is_not_matched():
    chunks = {"src/utils.js": [_chunk("src/utils.js", "helper")]}
    bindings = {"src/app.js": [JsImportBinding("helper", "./utils", "named", "helper")]}
    assert resolve_js_ts_cross_file_calls([_edge("helper")], chunks, bindings)[0].resolved is False


def test_bare_package_import_stays_unresolved():
    bindings = {"src/app.js": [JsImportBinding("React", "react", "default")]}
    assert resolve_js_ts_cross_file_calls([_edge("React")], {}, bindings)[0].resolved is False


def test_already_resolved_edge_is_left_untouched():
    edge = _edge("b", resolved=True)
    assert resolve_js_ts_cross_file_calls([edge], {}, {})[0] is edge
