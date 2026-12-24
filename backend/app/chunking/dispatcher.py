from app.chunking.common import Chunk
from app.chunking.config_chunker import chunk_config_file
from app.chunking.cpp_chunker import chunk_cpp_file
from app.chunking.js_ts_chunker import chunk_js_ts_file
from app.chunking.markdown_chunker import chunk_markdown_file
from app.chunking.python_chunker import chunk_python_file

def chunk_file(relative_path: str, source: str, category: str, language: str | None) -> list[Chunk]:
    if category == "code":
        if language == "python":
            return chunk_python_file(relative_path, source)
        if language in ("javascript", "typescript"):
            return chunk_js_ts_file(relative_path, source, language)
        if language == "cpp":
            return chunk_cpp_file(relative_path, source)
    elif category == "markdown":
        return chunk_markdown_file(relative_path, source)
    elif category == "config":
        return chunk_config_file(relative_path, source)
    return []
