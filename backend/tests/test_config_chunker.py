import json

from app.chunking.config_chunker import WHOLE_FILE_MAX_CHARS, chunk_config_file


def test_small_config_is_one_chunk():
    chunks = chunk_config_file("conf/app.yaml", "name: demo\nport: 8000\n")
    assert len(chunks) == 1
    assert chunks[0].name == "app.yaml"
    assert chunks[0].chunk_type == "config"
    assert (chunks[0].start_line, chunks[0].end_line) == (1, 2)


def test_empty_config_produces_no_chunks():
    assert chunk_config_file("a.json", "   \n") == []


def test_large_json_splits_on_top_level_keys_only():
    data = {f"key{i}": {"nested": "x" * 200, "inner": list(range(20))} for i in range(30)}
    source = json.dumps(data, indent=2)
    assert len(source) > WHOLE_FILE_MAX_CHARS
    chunks = chunk_config_file("big.json", source)
    names = [c.name for c in chunks]
    assert "big.json:key0" in names and "big.json:key29" in names
    assert not any(n.endswith(":nested") for n in names)


def test_large_toml_splits_on_sections():
    source = "\n".join(f"[section{i}]\n" + "\n".join(f"k{j} = '{'v' * 40}'" for j in range(10)) for i in range(15))
    chunks = chunk_config_file("pyproject.toml", source)
    assert [c.name for c in chunks][:2] == ["pyproject.toml:section0", "pyproject.toml:section1"]


def test_large_unstructured_config_falls_back_to_line_windows():
    source = "\n".join("x" * 60 for _ in range(200))
    chunks = chunk_config_file("data.cfg", source)
    assert len(chunks) == 3
    assert chunks[1].start_line == 81
