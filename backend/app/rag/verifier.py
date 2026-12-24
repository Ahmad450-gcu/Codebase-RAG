import re
from dataclasses import dataclass, field
from app.config import CONFIG_EXTENSIONS, EXTENSION_LANGUAGE_MAP, MARKDOWN_EXTENSIONS
from app.db.metadata_store import MetadataStore
from app.rag.schemas import CodeReference, GroundedAnswer

LINE_TOLERANCE = 5
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:(?:\.|::)[A-Za-z_][A-Za-z0-9_]*)*(?:\(\))?$")
_KNOWN_EXTENSIONS = tuple(EXTENSION_LANGUAGE_MAP) + tuple(MARKDOWN_EXTENSIONS) + tuple(CONFIG_EXTENSIONS)

@dataclass
class Issue:
    kind: str       # file_not_found, symbol_not_found, wrong_file, wrong_lines, unknown_identifier
    subject: str
    message: str

@dataclass
class ReferenceCheck:
    reference: CodeReference
    verified: bool
    resolved_file: str | None = None
    resolved_lines: tuple[int, int] | None = None
    issue: Issue | None = None

@dataclass
class VerificationResult:
    references: list[ReferenceCheck] = field(default_factory=list)
    mention_issues: list[Issue] = field(default_factory=list)

    @property
    def issues(self) -> list[Issue]:
        return [r.issue for r in self.references if r.issue] + self.mention_issues

    @property
    def verified(self) -> bool:
        return not self.issues

def split_name(name: str) -> tuple[str | None, str]:
    parts = re.split(r"\.|::", name.strip().removesuffix("()"))
    return (parts[-2] if len(parts) > 1 else None), parts[-1]

def assignment_pattern(name: str) -> re.Pattern:
    # NAME = ..., NAME: type = ..., const NAME = ..., #define NAME
    escaped = re.escape(name)
    return re.compile(rf"(^|\n)\s*(export\s+)?((const|let|var|static|constexpr)\s+[\w:<>\s]*?)?{escaped}\s*(:[^=\n]+)?=(?!=)|#define\s+{escaped}\b")

def is_file_name(token: str) -> bool:
    return token.lower().endswith(_KNOWN_EXTENSIONS) and " " not in token

def looks_like_code(token: str) -> bool:
    return token.endswith("()") or "_" in token or "." in token or "::" in token or any(
        ch.isupper() for ch in token[1:]
    )

class AnswerVerifier:
    def __init__(self, store: MetadataStore):
        self.store = store

    def resolve_file(self, repo_id: int, file_path: str) -> str | None:
        path = file_path.strip().lstrip("./").replace("\\", "/")
        if self.store.file_exists(repo_id, path):
            return path
        # tolerate a model dropping leading folders, as long as the match is unique
        matches = [f[0] for f in self.store.list_files(repo_id) if f[0].endswith("/" + path)]
        return matches[0] if len(matches) == 1 else None

    def find_assignment(self, repo_id: int, name: str, preferred_file: str | None):
        pattern = assignment_pattern(name)
        matches = [c for c in self.store.module_chunks_mentioning(repo_id, name) if pattern.search(c.chunk.source)]
        preferred = [c for c in matches if c.chunk.file_path == preferred_file]
        return (preferred or matches or [None])[0]

    def check_reference(self, repo_id: int, ref: CodeReference) -> ReferenceCheck:
        resolved_file = self.resolve_file(repo_id, ref.file_path) if ref.file_path else None
        owner, name = split_name(ref.name)

        if is_file_name(ref.name):
            named_file = self.resolve_file(repo_id, ref.name)
            if named_file is None:
                return ReferenceCheck(ref, False, issue=Issue(
                    "file_not_found", ref.name, f"The file `{ref.name}` does not exist in this repository.",
                ))
            return ReferenceCheck(ref, True, named_file)

        symbols = self.store.find_symbols(repo_id, name)
        if owner is not None:
            symbols = [s for s in symbols if s.chunk.parent_class == owner] or [
                s for s in symbols if s.chunk.parent_class is None
            ]
        missing_file = bool(ref.file_path) and resolved_file is None
        if not symbols and owner is None:
            constant = self.find_assignment(repo_id, name, resolved_file)
            if constant is not None:
                return ReferenceCheck(ref, True, constant.chunk.file_path)
        if not symbols:
            where = f" (and `{ref.file_path}` does not exist either)" if missing_file else ""
            return ReferenceCheck(ref, False, resolved_file, issue=Issue(
                "symbol_not_found", ref.name, f"`{ref.name}` is not defined anywhere in this repository{where}.",
            ))
        if missing_file:
            actual = ", ".join(sorted({s.chunk.file_path for s in symbols}))
            return ReferenceCheck(ref, False, issue=Issue(
                "wrong_file", ref.name, f"`{ref.file_path}` does not exist; `{ref.name}` is defined in {actual}.",
            ))

        in_file = [s for s in symbols if s.chunk.file_path == resolved_file] if resolved_file else symbols
        if not in_file:
            actual = ", ".join(sorted({s.chunk.file_path for s in symbols}))
            return ReferenceCheck(ref, False, resolved_file, issue=Issue(
                "wrong_file", ref.name, f"`{ref.name}` is not in `{ref.file_path}`; it is defined in {actual}.",
            ))

        target = in_file[0]
        lines = (target.chunk.start_line, target.chunk.end_line)
        if ref.start_line is not None and len(in_file) == 1:
            end = ref.end_line or ref.start_line
            if end < lines[0] - LINE_TOLERANCE or ref.start_line > lines[1] + LINE_TOLERANCE:
                return ReferenceCheck(ref, False, target.chunk.file_path, lines, Issue(
                    "wrong_lines", ref.name,
                    f"`{ref.name}` is at lines {lines[0]}-{lines[1]} of {target.chunk.file_path}, not {ref.start_line}-{end}.",
                ))
        return ReferenceCheck(ref, True, target.chunk.file_path, lines)

    def check_mentions(self, repo_id: int, answer: GroundedAnswer, context_text: str) -> list[Issue]:
        referenced = {split_name(r.name)[1] for r in answer.references}
        issues = []
        for token in dict.fromkeys(_INLINE_CODE_RE.findall(answer.answer)):
            token = token.strip()
            if not _IDENTIFIER_RE.match(token) or not looks_like_code(token):
                continue
            if is_file_name(token):
                if self.resolve_file(repo_id, token) is None:
                    issues.append(Issue("file_not_found", token, f"The file `{token}` does not exist in this repository."))
                continue
            owner, name = split_name(token)
            if name in referenced or name in context_text:
                continue
            # an external API used by the code still shows up in its source
            if self.store.find_symbols(repo_id, name) or self.store.mentions_text(repo_id, name):
                continue
            issues.append(Issue("unknown_identifier", token, f"`{token}` does not appear anywhere in this repository."))
        return issues

    def verify(self, repo_id: int, answer: GroundedAnswer, context_text: str = "") -> VerificationResult:
        return VerificationResult(
            references=[self.check_reference(repo_id, r) for r in answer.references],
            mention_issues=self.check_mentions(repo_id, answer, context_text),
        )
