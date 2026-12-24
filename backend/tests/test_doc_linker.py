from app.chunking.common import Chunk
from app.chunking.markdown_chunker import chunk_markdown_file
from app.graph.doc_linker import link_docs_to_code, mentioned_references
from app.graph.node_id import node_id


def code(file_path, name, parent_class=None, chunk_type="function"):
    return Chunk(file_path=file_path, chunk_type=chunk_type, name=name, parent_class=parent_class,
                 language="python", start_line=1, end_line=2, source="pass")


def test_inline_code_and_fenced_calls_are_extracted():
    refs = mentioned_references("Use `build_graph()` or `Parser.parse`.\n```python\nresult = chunk_file(p)\n```\n")
    assert (None, "build_graph") in refs
    assert ("Parser", "parse") in refs
    assert (None, "chunk_file") in refs


def test_inline_code_that_is_not_an_identifier_is_ignored():
    assert mentioned_references("Run `pip install -r requirements.txt`") == set()


def test_section_links_to_mentioned_function():
    md = chunk_markdown_file("README.md", "# Usage\nCall `build_graph` to construct the graph.\n")
    chunks = md + [code("app/graph.py", "build_graph")]
    assert link_docs_to_code(chunks) == [(node_id("README.md", "Usage"), node_id("app/graph.py", "build_graph"))]


def test_qualified_reference_links_to_the_right_method():
    md = chunk_markdown_file("README.md", "# API\nSee `Store.save`.\n")
    chunks = md + [code("a.py", "save", "Store", "method"), code("b.py", "save", "Cache", "method")]
    assert link_docs_to_code(chunks) == [(node_id("README.md", "API"), node_id("a.py", "save", "Store"))]


def test_short_generic_names_are_not_linked():
    md = chunk_markdown_file("README.md", "# Notes\nThe `run` step.\n")
    assert link_docs_to_code(md + [code("a.py", "run")]) == []


def test_names_defined_too_often_are_not_linked():
    md = chunk_markdown_file("README.md", "# Notes\nCall `process_item`.\n")
    chunks = md + [code(f"m{i}.py", "process_item") for i in range(5)]
    assert link_docs_to_code(chunks) == []
