def module_path(relative_path: str) -> str:
    path = relative_path[:-3] if relative_path.endswith('.py') else relative_path # for example "backend/app/utils.py" becomes "backend/app/utils"
    parts = path.split('/') #for example "backend/app/utils" becomes ["backend", "app", "utils"].
    if parts[-1] == '__init__':
        parts = parts[:-1]
    return '.'.join(parts)

# Repos often keep their import root in a subfolder (e.g. backend/app/...), so
# every unambiguous dotted suffix is indexed too: "app.utils" finds
# "backend/app/utils.py". Full paths always win over suffixes.
def build_module_index(python_file_paths: list[str]) -> dict[str, str]:
    index = {module_path(p): p for p in python_file_paths}
    suffix_owners: dict[str, set[str]] = {}
    for p in python_file_paths:
        parts = module_path(p).split('.')
        for i in range(1, len(parts)):
            suffix_owners.setdefault('.'.join(parts[i:]), set()).add(p)
    for suffix, owners in suffix_owners.items():
        if suffix not in index and len(owners) == 1:
            index[suffix] = next(iter(owners))
    return index
