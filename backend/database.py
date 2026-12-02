"""
关系型数据库持久化层（SQLite）

用途：为工作台提供结构化业务数据存储，满足毕业设计"使用数据库进行数据存储"的要求。
说明：
- 使用 Python 标准库 sqlite3，无需额外依赖；
- 与 ChromaDB 分工：ChromaDB 存文档向量与检索索引，本库存会话、消息、CSV 元数据、
  AI 报告、知识库与文档元数据等结构化业务数据；
- 数据库文件默认位于 backend/data/workbench.db，可通过环境变量 WORKBENCH_DB_PATH 覆盖；
- 所有对外函数均为同步接口，由 FastAPI 线程池调用；每条 SQL 独立连接，避免跨线程共享连接。
"""
import os
import json
import sqlite3
import time
from contextlib import contextmanager
from typing import Any, Dict, List, Optional

_DEFAULT_DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "workbench.db")
DB_PATH = os.getenv("WORKBENCH_DB_PATH", _DEFAULT_DB_PATH)


@contextmanager
def _connect():
    """按需建立连接，用完成后关闭；打开外键约束与行字典模式。"""
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _loads(value: Optional[str], default: Any):
    if value is None:
        return default
    try:
        return json.loads(value)
    except (ValueError, TypeError):
        return default


def init_db() -> None:
    """建表（幂等）。首次启动或测试时调用。"""
    with _connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                id          TEXT PRIMARY KEY,
                title       TEXT NOT NULL DEFAULT '新对话',
                created_at  INTEGER NOT NULL,
                updated_at  INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_sessions_updated ON sessions(updated_at DESC);

            CREATE TABLE IF NOT EXISTS messages (
                id          TEXT PRIMARY KEY,
                session_id  TEXT NOT NULL,
                role        TEXT NOT NULL,
                content     TEXT NOT NULL,
                type        TEXT NOT NULL DEFAULT 'text',
                meta_json   TEXT NOT NULL DEFAULT '{}',
                created_at  INTEGER NOT NULL,
                FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, created_at);

            CREATE TABLE IF NOT EXISTS csv_files (
                id          TEXT PRIMARY KEY,
                name        TEXT NOT NULL,
                headers_json TEXT NOT NULL DEFAULT '[]',
                rows_json   TEXT NOT NULL DEFAULT '[]',
                created_at  INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS ai_reports (
                file_id     TEXT PRIMARY KEY,
                content     TEXT NOT NULL,
                updated_at  INTEGER NOT NULL,
                FOREIGN KEY (file_id) REFERENCES csv_files(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS knowledge_bases (
                name         TEXT PRIMARY KEY,
                display_name TEXT NOT NULL,
                chunk_count  INTEGER NOT NULL DEFAULT 0,
                created_at   INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS kb_documents (
                id          TEXT PRIMARY KEY,
                kb_name     TEXT NOT NULL,
                source      TEXT NOT NULL,
                chunk_count INTEGER NOT NULL DEFAULT 0,
                created_at  INTEGER NOT NULL,
                FOREIGN KEY (kb_name) REFERENCES knowledge_bases(name) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_kb_docs_kb ON kb_documents(kb_name);
            """
        )


# ---------------- 会话与消息 ----------------
def list_sessions() -> List[Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id, title, created_at, updated_at FROM sessions ORDER BY updated_at DESC"
        ).fetchall()
    return [dict(r) for r in rows]


def get_session(session_id: str) -> Optional[Dict[str, Any]]:
    with _connect() as conn:
        r = conn.execute(
            "SELECT id, title, created_at, updated_at FROM sessions WHERE id=?", (session_id,)
        ).fetchone()
    return dict(r) if r else None


def create_session(session_id: str, title: str = "新对话",
                   created_at: Optional[int] = None) -> Dict[str, Any]:
    now = int(time.time() * 1000)
    created_at = created_at if created_at is not None else now
    with _connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO sessions(id,title,created_at,updated_at) VALUES(?,?,?,?)",
            (session_id, title, created_at, now),
        )
    return {"id": session_id, "title": title, "created_at": created_at, "updated_at": now}


def rename_session(session_id: str, title: str, updated_at: Optional[int] = None) -> None:
    now = int(time.time() * 1000)
    with _connect() as conn:
        conn.execute(
            "UPDATE sessions SET title=?, updated_at=? WHERE id=?",
            (title, updated_at if updated_at is not None else now, session_id),
        )


def touch_session(session_id: str, updated_at: Optional[int] = None) -> None:
    now = int(time.time() * 1000)
    with _connect() as conn:
        conn.execute(
            "UPDATE sessions SET updated_at=? WHERE id=?",
            (updated_at if updated_at is not None else now, session_id),
        )


def delete_session(session_id: str) -> None:
    with _connect() as conn:
        conn.execute("DELETE FROM sessions WHERE id=?", (session_id,))


def list_messages(session_id: str) -> List[Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id, role, content, type, meta_json, created_at AS timestamp "
            "FROM messages WHERE session_id=? ORDER BY created_at ASC, rowid ASC",
            (session_id,),
        ).fetchall()
    out = []
    for r in rows:
        item = dict(r)
        item["meta"] = _loads(item.pop("meta_json"), {})
        out.append(item)
    return out


def insert_message(session_id: str, message: Dict[str, Any]) -> None:
    """插入单条消息。message 兼容前端 Message 结构，额外字段统一存入 meta_json。"""
    known = {"id", "role", "content", "type", "timestamp"}
    meta = {k: v for k, v in message.items() if k not in known}
    ts = message.get("timestamp") or int(time.time() * 1000)
    with _connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO messages(id,session_id,role,content,type,meta_json,created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (
                message.get("id") or f"m-{ts}-{int(time.time()*1000)%10000}",
                session_id,
                message.get("role", "user"),
                message.get("content", ""),
                message.get("type", "text"),
                _dumps(meta),
                int(ts),
            ),
        )


def replace_messages(session_id: str, messages: List[Dict[str, Any]]) -> None:
    """整会话覆盖写入（用于从 localStorage 一次性迁移）。"""
    with _connect() as conn:
        conn.execute("DELETE FROM messages WHERE session_id=?", (session_id,))
        for message in messages:
            known = {"id", "role", "content", "type", "timestamp"}
            meta = {k: v for k, v in message.items() if k not in known}
            ts = message.get("timestamp") or int(time.time() * 1000)
            conn.execute(
                "INSERT OR REPLACE INTO messages(id,session_id,role,content,type,meta_json,created_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (
                    message.get("id") or f"m-{ts}-{int(time.time()*1000)%10000}",
                    session_id, message.get("role", "user"),
                    message.get("content", ""), message.get("type", "text"),
                    _dumps(meta), int(ts),
                ),
            )


# ---------------- CSV 文件 ----------------
def list_csv_files() -> List[Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id, name, headers_json, rows_json, created_at FROM csv_files ORDER BY created_at DESC"
        ).fetchall()
    return [
        {
            "id": r["id"], "name": r["name"],
            "headers": _loads(r["headers_json"], []),
            "rows": _loads(r["rows_json"], []),
            "createdAt": r["created_at"],
        }
        for r in rows
    ]


def upsert_csv_file(file_id: str, name: str, headers: List[str], rows: List[Dict[str, Any]],
                    created_at: Optional[int] = None) -> None:
    now = int(time.time() * 1000)
    with _connect() as conn:
        conn.execute(
            "INSERT INTO csv_files(id,name,headers_json,rows_json,created_at) VALUES(?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET name=excluded.name, headers_json=excluded.headers_json, "
            "rows_json=excluded.rows_json",
            (file_id, name, _dumps(headers), _dumps(rows), created_at if created_at is not None else now),
        )


def delete_csv_file(file_id: str) -> None:
    with _connect() as conn:
        conn.execute("DELETE FROM csv_files WHERE id=?", (file_id,))


# ---------------- AI 报告 ----------------
def get_report(file_id: str) -> Optional[str]:
    with _connect() as conn:
        r = conn.execute("SELECT content FROM ai_reports WHERE file_id=?", (file_id,)).fetchone()
    return r["content"] if r else None


def save_report(file_id: str, content: str) -> None:
    now = int(time.time() * 1000)
    with _connect() as conn:
        conn.execute(
            "INSERT INTO ai_reports(file_id,content,updated_at) VALUES(?,?,?) "
            "ON CONFLICT(file_id) DO UPDATE SET content=excluded.content, updated_at=excluded.updated_at",
            (file_id, content, now),
        )


def delete_report(file_id: str) -> None:
    with _connect() as conn:
        conn.execute("DELETE FROM ai_reports WHERE file_id=?", (file_id,))


def list_reports() -> List[Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT file_id, content, updated_at FROM ai_reports ORDER BY updated_at DESC"
        ).fetchall()
    return [{"file_id": r["file_id"], "content": r["content"], "updated_at": r["updated_at"]} for r in rows]


# ---------------- 知识库元数据 ----------------
def upsert_kb(name: str, display_name: str, chunk_count: int) -> None:
    now = int(time.time() * 1000)
    with _connect() as conn:
        conn.execute(
            "INSERT INTO knowledge_bases(name,display_name,chunk_count,created_at) VALUES(?,?,?,?) "
            "ON CONFLICT(name) DO UPDATE SET display_name=excluded.display_name, "
            "chunk_count=excluded.chunk_count",
            (name, display_name, chunk_count, now),
        )


def delete_kb(name: str) -> None:
    with _connect() as conn:
        conn.execute("DELETE FROM knowledge_bases WHERE name=?", (name,))


def list_kb_meta() -> List[Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT name, display_name, chunk_count, created_at FROM knowledge_bases ORDER BY created_at DESC"
        ).fetchall()
    return [dict(r) for r in rows]


def upsert_kb_document(doc_id: str, kb_name: str, source: str, chunk_count: int) -> None:
    now = int(time.time() * 1000)
    with _connect() as conn:
        conn.execute(
            "INSERT INTO kb_documents(id,kb_name,source,chunk_count,created_at) VALUES(?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET source=excluded.source, chunk_count=excluded.chunk_count",
            (doc_id, kb_name, source, chunk_count, now),
        )


def list_kb_documents(kb_name: str) -> List[Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id, kb_name, source, chunk_count, created_at FROM kb_documents "
            "WHERE kb_name=? ORDER BY created_at DESC", (kb_name,)
        ).fetchall()
    return [dict(r) for r in rows]


def delete_kb_document(doc_id: str) -> None:
    with _connect() as conn:
        conn.execute("DELETE FROM kb_documents WHERE id=?", (doc_id,))
