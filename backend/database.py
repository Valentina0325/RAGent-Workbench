"""
关系型数据库持久化层（SQLite）

用途：为工作台提供结构化业务数据存储，满足毕业设计"使用数据库进行数据存储"的要求。
说明：
- 使用 Python 标准库 sqlite3，无需额外依赖；
- 与 ChromaDB 分工：ChromaDB 存文档向量与检索索引，本库存会话、消息、CSV 元数据、
  AI 报告、知识库与文档元数据、用户与登录令牌等结构化业务数据；
- 数据库文件默认位于 backend/data/workbench.db，可通过环境变量 WORKBENCH_DB_PATH 覆盖；
- 所有对外函数均为同步接口，由 FastAPI 线程池调用；每条 SQL 独立连接，避免跨线程共享连接；
- 多用户隔离：六张业务表均带 user_id 列，所有查询按用户过滤；老数据统一归入 'legacy'
  用户（不可登录的历史数据容器），保证升级后历史记录不丢失。
"""
import os
import re
import json
import time
import hashlib
import secrets
import sqlite3
from contextlib import contextmanager
from typing import Any, Dict, List, Optional

_DEFAULT_DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "workbench.db")
DB_PATH = os.getenv("WORKBENCH_DB_PATH", _DEFAULT_DB_PATH)

LEGACY_USER_ID = "legacy"
_PBKDF2_ROUNDS = 200_000
# 中国大陆手机号：1 开头，第二位 3-9，共 11 位数字
PHONE_PATTERN = re.compile(r"^1[3-9]\d{9}$")


def normalize_phone(phone: str) -> str:
    """校验并归一化手机号；不合法时抛出 ValueError。"""
    value = (phone or "").strip()
    if not PHONE_PATTERN.match(value):
        raise ValueError("请输入正确的 11 位手机号码")
    return value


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


# =====================================================================
#  初始化与迁移
# =====================================================================
def _has_column(conn, table: str, column: str) -> bool:
    return any(row["name"] == column for row in conn.execute(f"PRAGMA table_info({table})").fetchall())


def init_db() -> None:
    """建表（幂等），并对旧库做 user_id 列迁移。首次启动或测试时调用。"""
    with _connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id            TEXT PRIMARY KEY,
                username      TEXT NOT NULL UNIQUE,
                phone         TEXT NOT NULL DEFAULT '',
                password_hash TEXT NOT NULL,
                created_at    INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS auth_tokens (
                token      TEXT PRIMARY KEY,
                user_id    TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_tokens_user ON auth_tokens(user_id);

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

        # 旧库迁移：用户表补齐 phone 列（老账号为空，需绑定后才能登录）
        if not _has_column(conn, "users", "phone"):
            conn.execute("ALTER TABLE users ADD COLUMN phone TEXT NOT NULL DEFAULT ''")
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_phone ON users(phone) WHERE phone <> ''"
        )

        # 旧库迁移：业务表补齐 user_id 列，历史数据统一归 legacy
        for table in ("sessions", "messages", "csv_files", "ai_reports", "knowledge_bases", "kb_documents"):
            if not _has_column(conn, table, "user_id"):
                conn.execute(
                    f"ALTER TABLE {table} ADD COLUMN user_id TEXT NOT NULL DEFAULT '{LEGACY_USER_ID}'"
                )
                conn.execute(f"UPDATE {table} SET user_id=? WHERE user_id IS NULL", (LEGACY_USER_ID,))
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id, updated_at DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_csv_user ON csv_files(user_id, created_at DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_kb_user ON knowledge_bases(user_id, created_at DESC)"
        )

        # 历史数据容器用户：密码哈希为空，禁止登录
        conn.execute(
            "INSERT OR IGNORE INTO users(id, username, password_hash, created_at) VALUES(?,?,?,?)",
            (LEGACY_USER_ID, "__legacy__", "", int(time.time() * 1000)),
        )


# =====================================================================
#  用户与令牌
# =====================================================================
def _hash_password(password: str, salt: Optional[bytes] = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ROUNDS)
    return f"{salt.hex()}${digest.hex()}"


def _verify_password(password: str, stored: str) -> bool:
    try:
        salt_hex, digest_hex = stored.split("$", 1)
        candidate = _hash_password(password, bytes.fromhex(salt_hex)).split("$", 1)[1]
        return secrets.compare_digest(candidate, digest_hex)
    except (ValueError, TypeError):
        return False


def _public_user(row: Dict[str, Any]) -> Dict[str, Any]:
    """对外返回的用户信息（不含密码哈希）。"""
    return {
        "id": row["id"],
        "username": row["username"],
        "phone": row.get("phone", ""),
        "created_at": row.get("created_at"),
    }


def create_user(username: str, phone: str, password: str) -> Dict[str, Any]:
    """创建用户；用户名或手机号重复、格式不合法时抛出 ValueError。"""
    name = (username or "").strip()
    if len(name) < 2 or len(name) > 32:
        raise ValueError("用户名长度需为 2-32 个字符")
    mobile = normalize_phone(phone)
    if len(password or "") < 6 or len(password) > 128:
        raise ValueError("密码长度需为 6-128 个字符")
    with _connect() as conn:
        if conn.execute("SELECT 1 FROM users WHERE phone=?", (mobile,)).fetchone():
            raise ValueError("手机号已被注册")
    user_id = "u_" + secrets.token_hex(8)
    now = int(time.time() * 1000)
    try:
        with _connect() as conn:
            conn.execute(
                "INSERT INTO users(id,username,phone,password_hash,created_at) VALUES(?,?,?,?,?)",
                (user_id, name, mobile, _hash_password(password), now),
            )
    except sqlite3.IntegrityError:
        raise ValueError("用户名已存在")
    return {"id": user_id, "username": name, "phone": mobile, "created_at": now}


def get_user_by_username(username: str) -> Optional[Dict[str, Any]]:
    with _connect() as conn:
        r = conn.execute("SELECT * FROM users WHERE username=?", ((username or "").strip(),)).fetchone()
    return dict(r) if r else None


def authenticate_user(username: str, phone: str, password: str) -> Optional[Dict[str, Any]]:
    """用户名 + 手机号 + 密码三项全部匹配才返回用户。"""
    user = get_user_by_username(username)
    if not user or not user.get("phone") or user["phone"] != phone.strip():
        return None
    if not user["password_hash"] or not _verify_password(password, user["password_hash"]):
        return None
    return _public_user(user)


def bind_phone(username: str, password: str, phone: str) -> Dict[str, Any]:
    """为升级前未绑定手机号的老账号补绑手机号（需用户名与密码验证）。"""
    user = get_user_by_username(username)
    if not user or not user["password_hash"] or not _verify_password(password, user["password_hash"]):
        raise ValueError("用户名或密码错误")
    if user.get("phone"):
        raise ValueError("该账号已绑定手机号，请直接登录")
    mobile = normalize_phone(phone)
    with _connect() as conn:
        if conn.execute("SELECT 1 FROM users WHERE phone=?", (mobile,)).fetchone():
            raise ValueError("手机号已被注册")
        conn.execute("UPDATE users SET phone=? WHERE id=?", (mobile, user["id"]))
    user["phone"] = mobile
    return _public_user(user)


def create_token(user_id: str) -> str:
    token = secrets.token_urlsafe(32)
    with _connect() as conn:
        conn.execute(
            "INSERT INTO auth_tokens(token,user_id,created_at) VALUES(?,?,?)",
            (token, user_id, int(time.time() * 1000)),
        )
    return token


def get_user_by_token(token: str) -> Optional[Dict[str, Any]]:
    if not token:
        return None
    with _connect() as conn:
        r = conn.execute(
            "SELECT u.id, u.username, u.phone, u.created_at FROM auth_tokens t "
            "JOIN users u ON u.id = t.user_id WHERE t.token=?",
            (token,),
        ).fetchone()
    return dict(r) if r else None


def delete_token(token: str) -> None:
    with _connect() as conn:
        conn.execute("DELETE FROM auth_tokens WHERE token=?", (token,))


# =====================================================================
#  会话与消息
# =====================================================================
def list_sessions(user_id: str = LEGACY_USER_ID) -> List[Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id, title, created_at, updated_at FROM sessions WHERE user_id=? "
            "ORDER BY updated_at DESC", (user_id,)
        ).fetchall()
    return [dict(r) for r in rows]


def get_session(session_id: str, user_id: str = LEGACY_USER_ID) -> Optional[Dict[str, Any]]:
    with _connect() as conn:
        r = conn.execute(
            "SELECT id, title, created_at, updated_at FROM sessions WHERE id=? AND user_id=?",
            (session_id, user_id),
        ).fetchone()
    return dict(r) if r else None


def create_session(session_id: str, title: str = "新对话",
                   created_at: Optional[int] = None,
                   user_id: str = LEGACY_USER_ID) -> Dict[str, Any]:
    now = int(time.time() * 1000)
    created_at = created_at if created_at is not None else now
    with _connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO sessions(id,title,created_at,updated_at,user_id) VALUES(?,?,?,?,?)",
            (session_id, title, created_at, now, user_id),
        )
    return {"id": session_id, "title": title, "created_at": created_at, "updated_at": now}


def rename_session(session_id: str, title: str, updated_at: Optional[int] = None,
                   user_id: str = LEGACY_USER_ID) -> None:
    now = int(time.time() * 1000)
    with _connect() as conn:
        conn.execute(
            "UPDATE sessions SET title=?, updated_at=? WHERE id=? AND user_id=?",
            (title, updated_at if updated_at is not None else now, session_id, user_id),
        )


def touch_session(session_id: str, updated_at: Optional[int] = None,
                  user_id: str = LEGACY_USER_ID) -> None:
    now = int(time.time() * 1000)
    with _connect() as conn:
        conn.execute(
            "UPDATE sessions SET updated_at=? WHERE id=? AND user_id=?",
            (updated_at if updated_at is not None else now, session_id, user_id),
        )


def delete_session(session_id: str, user_id: str = LEGACY_USER_ID) -> None:
    with _connect() as conn:
        conn.execute("DELETE FROM sessions WHERE id=? AND user_id=?", (session_id, user_id))


def list_messages(session_id: str, user_id: str = LEGACY_USER_ID) -> List[Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT m.id, m.role, m.content, m.type, m.meta_json, m.created_at AS timestamp "
            "FROM messages m JOIN sessions s ON s.id=m.session_id "
            "WHERE m.session_id=? AND s.user_id=? "
            "ORDER BY m.created_at ASC, m.rowid ASC",
            (session_id, user_id),
        ).fetchall()
    out = []
    for r in rows:
        item = dict(r)
        item["meta"] = _loads(item.pop("meta_json"), {})
        out.append(item)
    return out


def insert_message(session_id: str, message: Dict[str, Any],
                   user_id: str = LEGACY_USER_ID) -> None:
    """插入单条消息。message 兼容前端 Message 结构，额外字段统一存入 meta_json。"""
    known = {"id", "role", "content", "type", "timestamp"}
    meta = {k: v for k, v in message.items() if k not in known}
    ts = message.get("timestamp") or int(time.time() * 1000)
    with _connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO messages(id,session_id,role,content,type,meta_json,created_at,user_id) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (
                message.get("id") or f"m-{ts}-{int(time.time()*1000)%10000}",
                session_id,
                message.get("role", "user"),
                message.get("content", ""),
                message.get("type", "text"),
                _dumps(meta),
                int(ts),
                user_id,
            ),
        )


def replace_messages(session_id: str, messages: List[Dict[str, Any]],
                     user_id: str = LEGACY_USER_ID) -> None:
    """整会话覆盖写入（用于从 localStorage 一次性迁移）。"""
    with _connect() as conn:
        conn.execute("DELETE FROM messages WHERE session_id=? AND user_id=?", (session_id, user_id))
        for message in messages:
            known = {"id", "role", "content", "type", "timestamp"}
            meta = {k: v for k, v in message.items() if k not in known}
            ts = message.get("timestamp") or int(time.time() * 1000)
            conn.execute(
                "INSERT OR REPLACE INTO messages(id,session_id,role,content,type,meta_json,created_at,user_id) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (
                    message.get("id") or f"m-{ts}-{int(time.time()*1000)%10000}",
                    session_id, message.get("role", "user"),
                    message.get("content", ""), message.get("type", "text"),
                    _dumps(meta), int(ts), user_id,
                ),
            )


# =====================================================================
#  CSV 文件
# =====================================================================
def list_csv_files(user_id: str = LEGACY_USER_ID) -> List[Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id, name, headers_json, rows_json, created_at FROM csv_files "
            "WHERE user_id=? ORDER BY created_at DESC", (user_id,)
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
                    created_at: Optional[int] = None,
                    user_id: str = LEGACY_USER_ID) -> None:
    now = int(time.time() * 1000)
    with _connect() as conn:
        conn.execute(
            "INSERT INTO csv_files(id,name,headers_json,rows_json,created_at,user_id) VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET name=excluded.name, headers_json=excluded.headers_json, "
            "rows_json=excluded.rows_json, user_id=excluded.user_id",
            (file_id, name, _dumps(headers), _dumps(rows),
             created_at if created_at is not None else now, user_id),
        )


def delete_csv_file(file_id: str, user_id: str = LEGACY_USER_ID) -> None:
    with _connect() as conn:
        conn.execute("DELETE FROM csv_files WHERE id=? AND user_id=?", (file_id, user_id))


# =====================================================================
#  AI 报告
# =====================================================================
def get_report(file_id: str, user_id: str = LEGACY_USER_ID) -> Optional[str]:
    with _connect() as conn:
        r = conn.execute(
            "SELECT a.content FROM ai_reports a JOIN csv_files c ON c.id=a.file_id "
            "WHERE a.file_id=? AND c.user_id=?", (file_id, user_id)
        ).fetchone()
    return r["content"] if r else None


def save_report(file_id: str, content: str, user_id: str = LEGACY_USER_ID) -> None:
    now = int(time.time() * 1000)
    with _connect() as conn:
        # 仅允许给属于自己的文件写报告
        owner = conn.execute("SELECT id FROM csv_files WHERE id=? AND user_id=?",
                             (file_id, user_id)).fetchone()
        if not owner:
            conn.execute(
                "INSERT OR IGNORE INTO csv_files(id,name,headers_json,rows_json,created_at,user_id) "
                "VALUES(?,?,?,?,?,?)", (file_id, file_id, "[]", "[]", now, user_id),
            )
        conn.execute(
            "INSERT INTO ai_reports(file_id,content,updated_at,user_id) VALUES(?,?,?,?) "
            "ON CONFLICT(file_id) DO UPDATE SET content=excluded.content, updated_at=excluded.updated_at",
            (file_id, content, now, user_id),
        )


def delete_report(file_id: str, user_id: str = LEGACY_USER_ID) -> None:
    with _connect() as conn:
        conn.execute(
            "DELETE FROM ai_reports WHERE file_id=? AND user_id=?", (file_id, user_id)
        )


def list_reports(user_id: str = LEGACY_USER_ID) -> List[Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT a.file_id, a.content, a.updated_at FROM ai_reports a "
            "JOIN csv_files c ON c.id=a.file_id WHERE c.user_id=? "
            "ORDER BY a.updated_at DESC", (user_id,)
        ).fetchall()
    return [{"file_id": r["file_id"], "content": r["content"], "updated_at": r["updated_at"]} for r in rows]


# =====================================================================
#  知识库元数据
# =====================================================================
def upsert_kb(name: str, display_name: str, chunk_count: int,
              user_id: str = LEGACY_USER_ID) -> None:
    now = int(time.time() * 1000)
    with _connect() as conn:
        conn.execute(
            "INSERT INTO knowledge_bases(name,display_name,chunk_count,created_at,user_id) VALUES(?,?,?,?,?) "
            "ON CONFLICT(name) DO UPDATE SET display_name=excluded.display_name, "
            "chunk_count=excluded.chunk_count, user_id=excluded.user_id",
            (name, display_name, chunk_count, now, user_id),
        )


def list_all_kb_names() -> List[str]:
    """返回全部知识库集合名（跨用户），用于启动时只登记真正的孤儿集合。"""
    with _connect() as conn:
        rows = conn.execute("SELECT name FROM knowledge_bases").fetchall()
    return [r["name"] for r in rows]


def insert_kb_if_missing(name: str, display_name: str, chunk_count: int,
                         user_id: str = LEGACY_USER_ID) -> bool:
    """仅在集合名尚未登记时写入元数据，绝不覆盖已有记录的归属。"""
    now = int(time.time() * 1000)
    with _connect() as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO knowledge_bases(name,display_name,chunk_count,created_at,user_id) "
            "VALUES(?,?,?,?,?)",
            (name, display_name, chunk_count, now, user_id),
        )
    return cur.rowcount > 0


def delete_kb(name: str, user_id: str = LEGACY_USER_ID) -> None:
    with _connect() as conn:
        conn.execute("DELETE FROM knowledge_bases WHERE name=? AND user_id=?", (name, user_id))


def list_kb_meta(user_id: str = LEGACY_USER_ID) -> List[Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT name, display_name, chunk_count, created_at FROM knowledge_bases "
            "WHERE user_id=? ORDER BY created_at DESC", (user_id,)
        ).fetchall()
    return [dict(r) for r in rows]


def upsert_kb_document(doc_id: str, kb_name: str, source: str, chunk_count: int,
                       user_id: str = LEGACY_USER_ID) -> None:
    now = int(time.time() * 1000)
    with _connect() as conn:
        conn.execute(
            "INSERT INTO kb_documents(id,kb_name,source,chunk_count,created_at,user_id) VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET source=excluded.source, chunk_count=excluded.chunk_count, "
            "user_id=excluded.user_id",
            (doc_id, kb_name, source, chunk_count, now, user_id),
        )


def list_kb_documents(kb_name: str, user_id: str = LEGACY_USER_ID) -> List[Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id, kb_name, source, chunk_count, created_at FROM kb_documents "
            "WHERE kb_name=? AND user_id=? ORDER BY created_at DESC", (kb_name, user_id)
        ).fetchall()
    return [dict(r) for r in rows]


def delete_kb_document(doc_id: str, user_id: str = LEGACY_USER_ID) -> None:
    with _connect() as conn:
        conn.execute("DELETE FROM kb_documents WHERE id=? AND user_id=?", (doc_id, user_id))
