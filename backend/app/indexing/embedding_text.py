from app.chunking.common import Chunk

MAX_BODY_CHARS = 2000

def qualified_name(chunk: Chunk) -> str:
    return f"{chunk.parent_class}.{chunk.name}" if chunk.parent_class else chunk.name

# The header line (kind, qualified name, location) and the first lines of the
# chunk, where signatures and docstrings live, carry most of the meaning, so
# they lead the text and long bodies are truncated.
def embedding_text(chunk: Chunk) -> str:
    if chunk.language == "markdown":
        header_path = (chunk.metadata or {}).get("header_path") or [chunk.name]
        header = f"Documentation: {' > '.join(header_path)} ({chunk.file_path})"
    else:
        header = f"{chunk.language} {chunk.chunk_type} {qualified_name(chunk)} in {chunk.file_path}"
    return f"{header}\n{chunk.source[:MAX_BODY_CHARS]}"
