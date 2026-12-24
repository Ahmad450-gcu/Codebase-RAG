import posixpath

_CANDIDATE_EXTENSIONS = (".ts", ".tsx", ".js", ".jsx", ".mjs")

# Mirrors Node's resolution for relative specifiers (extension guessing and
# index files), limited to files we know exist. posixpath is deliberate: repo
# paths are always posix-style, os.path would produce backslashes on Windows.
def resolve_relative_import(importing_file: str, import_path: str, existing_files: set[str]):
    if not (import_path.startswith("./") or import_path.startswith("../")):
        return None

    base_dir = posixpath.dirname(importing_file)
    joined = posixpath.normpath(posixpath.join(base_dir, import_path))

    candidates = []
    if posixpath.splitext(joined)[1]:
        candidates.append(joined)
    candidates.extend(joined + ext for ext in _CANDIDATE_EXTENSIONS)
    candidates.extend(posixpath.join(joined, "index" + ext) for ext in _CANDIDATE_EXTENSIONS)
    return next((c for c in candidates if c in existing_files), None)
