import json
import sqlite3
import threading
import uuid
from dataclasses import dataclass
from typing import Optional
from app.chunking.common import Chunk

SCHEMA = """
CREATE TABLE IF NOT EXISTS repositories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    root_path TEXT NOT NULL UNIQUE,
    source_url TEXT,
    status TEXT NOT NULL DEFAULT 'new',
    status_detail TEXT,
    embedding_model TEXT,
    last_indexed_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    repo_id INTEGER NOT NULL REFERENCES repositories(id) ON DELETE CASCADE,
    relative_path TEXT NOT NULL,
    category TEXT NOT NULL,
    language TEXT,
    size_bytes INTEGER NOT NULL,
    content_hash TEXT NOT NULL,
    UNIQUE(repo_id, relative_path)
);

CREATE TABLE IF NOT EXISTS chunks (
    id TEXT NOT NULL,
    repo_id INTEGER NOT NULL REFERENCES repositories(id) ON DELETE CASCADE,
    file_path TEXT NOT NULL,
    node_id TEXT NOT NULL,
    chunk_type TEXT NOT NULL,
    name TEXT NOT NULL,
    parent_class TEXT,
    language TEXT NOT NULL,
    start_line INTEGER NOT NULL,
    end_line INTEGER NOT NULL,
    source TEXT NOT NULL,
    metadata TEXT,
    PRIMARY KEY (repo_id, id)
);
CREATE INDEX IF NOT EXISTS idx_chunks_file ON chunks(repo_id, file_path);
CREATE INDEX IF NOT EXISTS idx_chunks_node ON chunks(repo_id, node_id);
CREATE INDEX IF NOT EXISTS idx_chunks_name ON chunks(repo_id, name);

CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    repo_id INTEGER NOT NULL REFERENCES repositories(id) ON DELETE CASCADE,
    title TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    metadata TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id, id);
"""

_REPOSITORY_COLUMNS = "id, name, root_path, source_url, status, status_detail, embedding_model, last_indexed_at, created_at"

@dataclass(frozen=True)
class Repository:
    id: int
    name: str
    root_path: str
    source_url: Optional[str]
    status: str
    status_detail: Optional[str]
    embedding_model: Optional[str]
    last_indexed_at: Optional[str]
    created_at: str

@dataclass(frozen=True)
class StoredChunk:
    id: str
    node_id: str
    chunk: Chunk

def chunk_from_row(row) -> StoredChunk:
    (chunk_id, file_path, nid, chunk_type, name, parent_class, language,
     start_line, end_line, source, metadata) = row
    return StoredChunk(chunk_id, nid, Chunk(
        file_path=file_path, chunk_type=chunk_type, name=name, parent_class=parent_class,
        language=language, start_line=start_line, end_line=end_line, source=source,
        metadata=json.loads(metadata) if metadata else None,
    ))

_CHUNK_COLUMNS = "id, file_path, node_id, chunk_type, name, parent_class, language, start_line, end_line, source, metadata"

class MetadataStore:
    def __init__(self, db_path: str):
        # FastAPI runs sync handlers in a thread pool; a lock serialises access
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.lock = threading.RLock()
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def _query(self, sql: str, params=()):
        with self.lock:
            return self.conn.execute(sql, params).fetchall()

    # repositories

    def upsert_repository(self, name: str, root_path: str, source_url: str | None = None) -> int:
        with self.lock:
            self.conn.execute(
                "INSERT INTO repositories (name, root_path, source_url) VALUES (?, ?, ?) "
                "ON CONFLICT(root_path) DO UPDATE SET name=excluded.name, "
                "source_url=COALESCE(excluded.source_url, repositories.source_url)",
                (name, root_path, source_url),
            )
            self.conn.commit()
            row = self.conn.execute(
                "SELECT id FROM repositories WHERE root_path = ?", (root_path,)
            ).fetchone()
        return row[0]

    def get_repository(self, repo_id: int) -> Optional[Repository]:
        rows = self._query(f"SELECT {_REPOSITORY_COLUMNS} FROM repositories WHERE id = ?", (repo_id,))
        return Repository(*rows[0]) if rows else None

    def list_repositories(self) -> list[Repository]:
        return [Repository(*r) for r in self._query(f"SELECT {_REPOSITORY_COLUMNS} FROM repositories ORDER BY id")]

    def set_repository_status(self, repo_id: int, status: str, detail: str | None = None,
                              embedding_model: str | None = None, indexed: bool = False) -> None:
        with self.lock:
            self.conn.execute(
                "UPDATE repositories SET status = ?, status_detail = ?, "
                "embedding_model = COALESCE(?, embedding_model), "
                "last_indexed_at = CASE WHEN ? THEN datetime('now') ELSE last_indexed_at END "
                "WHERE id = ?",
                (status, detail, embedding_model, indexed, repo_id),
            )
            self.conn.commit()

    def delete_repository(self, repo_id: int) -> None:
        with self.lock:
            self.conn.execute("DELETE FROM repositories WHERE id = ?", (repo_id,))
            self.conn.commit()

    # files

    def upsert_file(self, repo_id: int, classified_file, content_hash: str) -> bool:
        with self.lock:
            existing = self.conn.execute(
                "SELECT content_hash FROM files WHERE repo_id = ? AND relative_path = ?",
                (repo_id, classified_file.relative_path),
            ).fetchone()

            changed = existing is None or existing[0] != content_hash

            self.conn.execute(
                """
                INSERT INTO files (repo_id, relative_path, category, language, size_bytes, content_hash)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(repo_id, relative_path) DO UPDATE SET
                    category=excluded.category,
                    language=excluded.language,
                    size_bytes=excluded.size_bytes,
                    content_hash=excluded.content_hash
                """,
                (repo_id, classified_file.relative_path, classified_file.category,
                 classified_file.language, classified_file.size_bytes, content_hash),
            )
            self.conn.commit()
        return changed

    def list_files(self, repo_id: int):
        return self._query(
            "SELECT relative_path, category, language, size_bytes, content_hash FROM files WHERE repo_id = ?",
            (repo_id,),
        )

    def file_hashes(self, repo_id: int) -> dict[str, str]:
        return dict(self._query("SELECT relative_path, content_hash FROM files WHERE repo_id = ?", (repo_id,)))

    def file_exists(self, repo_id: int, relative_path: str) -> bool:
        return bool(self._query(
            "SELECT 1 FROM files WHERE repo_id = ? AND relative_path = ?", (repo_id, relative_path),
        ))

    def delete_files(self, repo_id: int, paths: list[str]) -> None:
        with self.lock:
            for path in paths:
                self.conn.execute("DELETE FROM files WHERE repo_id = ? AND relative_path = ?", (repo_id, path))
                self.conn.execute("DELETE FROM chunks WHERE repo_id = ? AND file_path = ?", (repo_id, path))
            self.conn.commit()

    # chunks

    def replace_chunks(self, repo_id: int, file_path: str, chunks: list[StoredChunk]) -> None:
        with self.lock:
            self.conn.execute("DELETE FROM chunks WHERE repo_id = ? AND file_path = ?", (repo_id, file_path))
            self.conn.executemany(
                f"INSERT OR REPLACE INTO chunks (repo_id, {_CHUNK_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (repo_id, s.id, s.chunk.file_path, s.node_id, s.chunk.chunk_type, s.chunk.name,
                     s.chunk.parent_class, s.chunk.language, s.chunk.start_line, s.chunk.end_line,
                     s.chunk.source, json.dumps(s.chunk.metadata) if s.chunk.metadata else None)
                    for s in chunks
                ],
            )
            self.conn.commit()

    def all_chunks(self, repo_id: int) -> list[StoredChunk]:
        rows = self._query(f"SELECT {_CHUNK_COLUMNS} FROM chunks WHERE repo_id = ? ORDER BY file_path, start_line", (repo_id,))
        return [chunk_from_row(r) for r in rows]

    def get_chunks(self, repo_id: int, chunk_ids: list[str]) -> list[StoredChunk]:
        if not chunk_ids:
            return []
        placeholders = ",".join("?" * len(chunk_ids))
        rows = self._query(
            f"SELECT {_CHUNK_COLUMNS} FROM chunks WHERE repo_id = ? AND id IN ({placeholders})",
            (repo_id, *chunk_ids),
        )
        by_id = {r[0]: chunk_from_row(r) for r in rows}
        return [by_id[i] for i in chunk_ids if i in by_id]

    def chunks_for_nodes(self, repo_id: int, node_ids: list[str]) -> list[StoredChunk]:
        if not node_ids:
            return []
        placeholders = ",".join("?" * len(node_ids))
        rows = self._query(
            f"SELECT {_CHUNK_COLUMNS} FROM chunks WHERE repo_id = ? AND node_id IN ({placeholders}) ORDER BY start_line",
            (repo_id, *node_ids),
        )
        return [chunk_from_row(r) for r in rows]

    def find_symbols(self, repo_id: int, name: str) -> list[StoredChunk]:
        rows = self._query(
            f"SELECT {_CHUNK_COLUMNS} FROM chunks WHERE repo_id = ? AND name = ? "
            "AND chunk_type IN ('function', 'method', 'class', 'type_definition', 'namespace')",
            (repo_id, name),
        )
        return [chunk_from_row(r) for r in rows]

    def module_chunks_mentioning(self, repo_id: int, name: str) -> list[StoredChunk]:
        rows = self._query(
            f"SELECT {_CHUNK_COLUMNS} FROM chunks WHERE repo_id = ? AND chunk_type IN ('module_level', 'class') "
            "AND instr(source, ?) > 0",
            (repo_id, name),
        )
        return [chunk_from_row(r) for r in rows]

    def mentions_text(self, repo_id: int, text: str) -> bool:
        return bool(self._query(
            "SELECT 1 FROM chunks WHERE repo_id = ? AND instr(source, ?) > 0 LIMIT 1", (repo_id, text),
        ))

    def count_chunks(self, repo_id: int) -> int:
        return self._query("SELECT COUNT(*) FROM chunks WHERE repo_id = ?", (repo_id,))[0][0]

    # conversations

    def create_conversation(self, repo_id: int, title: str | None = None) -> str:
        conversation_id = uuid.uuid4().hex
        with self.lock:
            self.conn.execute(
                "INSERT INTO conversations (id, repo_id, title) VALUES (?, ?, ?)", (conversation_id, repo_id, title),
            )
            self.conn.commit()
        return conversation_id

    def get_conversation(self, conversation_id: str):
        rows = self._query("SELECT id, repo_id, title, created_at FROM conversations WHERE id = ?", (conversation_id,))
        return rows[0] if rows else None

    def list_conversations(self, repo_id: int):
        return self._query(
            "SELECT id, title, created_at FROM conversations WHERE repo_id = ? ORDER BY created_at DESC, rowid DESC",
            (repo_id,),
        )

    def add_message(self, conversation_id: str, role: str, content: str, metadata: dict | None = None) -> None:
        with self.lock:
            self.conn.execute(
                "INSERT INTO messages (conversation_id, role, content, metadata) VALUES (?, ?, ?, ?)",
                (conversation_id, role, content, json.dumps(metadata) if metadata else None),
            )
            self.conn.commit()

    def get_messages(self, conversation_id: str, limit: int | None = None) -> list[dict]:
        rows = self._query(
            "SELECT role, content, metadata, created_at FROM messages WHERE conversation_id = ? ORDER BY id",
            (conversation_id,),
        )
        if limit is not None:
            rows = rows[-limit:]
        return [
            {"role": r[0], "content": r[1], "metadata": json.loads(r[2]) if r[2] else None, "created_at": r[3]}
            for r in rows
        ]

    def close(self):
        self.conn.close()
