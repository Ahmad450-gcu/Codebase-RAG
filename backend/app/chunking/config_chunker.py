import re
from app.chunking.common import Chunk

WHOLE_FILE_MAX_CHARS = 4000
_WINDOW_LINES = 80
_TOP_LEVEL_PATTERNS = {
    ".json": re.compile(r'^\s{0,4}"([^"]+)"\s*:'),
    ".toml": re.compile(r"^\[+([^\]]+)\]+\s*$"),
    ".yaml": re.compile(r"^([A-Za-z0-9_.\-]+)\s*:"),
    ".yml": re.compile(r"^([A-Za-z0-9_.\-]+)\s*:"),
    ".ini": re.compile(r"^\[([^\]]+)\]\s*$"),
    ".cfg": re.compile(r"^\[([^\]]+)\]\s*$"),
}

def config_chunk(file_path, name, lines, start, end) -> Chunk:
    return Chunk(
        file_path=file_path, chunk_type="config", name=name, parent_class=None,
        language="config", start_line=start + 1, end_line=end,
        source="\n".join(lines[start:end]).strip(),
    )

# Config files rarely need semantic chunking: small ones stay whole, large
# ones are split at top-level keys/sections, falling back to line windows.
def chunk_config_file(file_path: str, source_code: str) -> list[Chunk]:
    lines = source_code.splitlines()
    if not source_code.strip():
        return []
    file_name = file_path.rsplit("/", 1)[-1]
    if len(source_code) <= WHOLE_FILE_MAX_CHARS:
        return [config_chunk(file_path, file_name, lines, 0, len(lines))]

    extension = "." + file_name.rsplit(".", 1)[-1].lower() if "." in file_name else ""
    pattern = _TOP_LEVEL_PATTERNS.get(extension)
    boundaries = []
    if pattern is not None:
        boundaries = [(i, m.group(1)) for i, line in enumerate(lines) if (m := pattern.match(line))]
        if boundaries and extension == ".json":
            indent = len(lines[boundaries[0][0]]) - len(lines[boundaries[0][0]].lstrip())
            boundaries = [(i, k) for i, k in boundaries if len(lines[i]) - len(lines[i].lstrip()) == indent]

    if len(boundaries) < 2:
        return [
            config_chunk(file_path, f"{file_name}[{i + 1}-{min(i + _WINDOW_LINES, len(lines))}]", lines, i, min(i + _WINDOW_LINES, len(lines)))
            for i in range(0, len(lines), _WINDOW_LINES)
        ]

    chunks = []
    if boundaries[0][0] > 0 and "\n".join(lines[:boundaries[0][0]]).strip():
        chunks.append(config_chunk(file_path, f"{file_name}:<header>", lines, 0, boundaries[0][0]))
    for idx, (start, key) in enumerate(boundaries):
        end = boundaries[idx + 1][0] if idx + 1 < len(boundaries) else len(lines)
        chunks.append(config_chunk(file_path, f"{file_name}:{key}", lines, start, end))
    return chunks
