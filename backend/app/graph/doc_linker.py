import re
from app.chunking.common import Chunk
from app.graph.node_id import node_id

_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_FENCED_BLOCK_RE = re.compile(r"(```|~~~)[^\n]*\n(.*?)\1", re.DOTALL)
_CALL_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(")
_REFERENCE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:(?:\.|::)[A-Za-z_][A-Za-z0-9_]*)*(?:\(\))?$")
_LINKABLE_TYPES = ("function", "method", "class", "type_definition")
# a name defined in more places than this is too generic to link reliably
_MAX_TARGETS_PER_NAME = 3

def is_distinctive(name: str) -> bool:
    return len(name) >= 4 or "_" in name or any(ch.isupper() for ch in name[1:])

def mentioned_references(markdown: str) -> set[tuple[str | None, str]]:
    refs = set()
    for span in _INLINE_CODE_RE.findall(markdown):
        span = span.strip()
        if not _REFERENCE_RE.match(span):
            continue
        parts = re.split(r"\.|::", span.removesuffix("()"))
        refs.add((parts[-2] if len(parts) > 1 else None, parts[-1]))
    for _, block in _FENCED_BLOCK_RE.findall(markdown):
        refs.update((None, name) for name in _CALL_RE.findall(block))
    return refs

def link_docs_to_code(chunks: list[Chunk]) -> list[tuple[str, str]]:
    by_name: dict[str, list[Chunk]] = {}
    for c in chunks:
        if c.chunk_type in _LINKABLE_TYPES:
            by_name.setdefault(c.name, []).append(c)

    links = []
    for section in chunks:
        if section.language != "markdown":
            continue
        section_id = node_id(section.file_path, section.name, section.parent_class)
        targets = set()
        for owner, name in mentioned_references(section.source):
            candidates = by_name.get(name, [])
            if owner is not None:
                qualified = [c for c in candidates if c.parent_class == owner]
                candidates = qualified or [c for c in candidates if c.parent_class is None]
            elif not is_distinctive(name):
                continue
            if 0 < len(candidates) <= _MAX_TARGETS_PER_NAME:
                targets.update(node_id(c.file_path, c.name, c.parent_class) for c in candidates)
        links.extend((section_id, t) for t in sorted(targets))
    return links
