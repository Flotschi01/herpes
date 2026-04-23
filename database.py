"""
SQLite persistence layer.
Stores per-room conversation history so the bot can maintain context across restarts.
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import List, Dict


_SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    room_id     TEXT    NOT NULL,
    role        TEXT    NOT NULL,   -- 'user' | 'assistant' | 'system'
    content     TEXT    NOT NULL,
    sender_mxid TEXT,               -- only set for user messages
    created_at  DATETIME DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_messages_room_id ON messages (room_id, id);

CREATE TABLE IF NOT EXISTS room_config (
    room_id     TEXT PRIMARY KEY,
    model       TEXT,               -- per-room model override
    system_prompt TEXT,             -- per-room system prompt override
    updated_at  DATETIME DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
"""


class Database:
    """Thread-safe SQLite wrapper."""

    def __init__(self, path: str):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(
            path,
            check_same_thread=False,
            detect_types=sqlite3.PARSE_DECLTYPES,
        )
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute("PRAGMA foreign_keys=ON;")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    # ------------------------------------------------------------------
    # Message history
    # ------------------------------------------------------------------

    def add_message(
        self,
        room_id: str,
        role: str,
        content: str,
        sender_mxid: str | None = None,
    ) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO messages (room_id, role, content, sender_mxid) VALUES (?, ?, ?, ?)",
                (room_id, role, content, sender_mxid),
            )
            self._conn.commit()

    def get_history(self, room_id: str, limit: int = 20) -> List[Dict]:
        """
        Return the last `limit` messages for a room in chronological order,
        formatted as {"role": ..., "content": ...} dicts ready for Ollama.
        """
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT role, content FROM (
                    SELECT role, content, id
                    FROM messages
                    WHERE room_id = ?
                    ORDER BY id DESC
                    LIMIT ?
                ) ORDER BY id ASC
                """,
                (room_id, limit),
            ).fetchall()
        return [{"role": r["role"], "content": r["content"]} for r in rows]

    def clear_history(self, room_id: str) -> int:
        """Delete all messages for a room. Returns number of rows deleted."""
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM messages WHERE room_id = ?", (room_id,)
            )
            self._conn.commit()
            return cur.rowcount

    def get_stats(self, room_id: str) -> Dict:
        """Return basic stats for a room."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT
                    COUNT(*)                                            AS total,
                    SUM(CASE WHEN role = 'user'      THEN 1 ELSE 0 END) AS user_turns,
                    SUM(CASE WHEN role = 'assistant' THEN 1 ELSE 0 END) AS bot_turns,
                    MIN(created_at)                                     AS first_at,
                    MAX(created_at)                                     AS last_at
                FROM messages WHERE room_id = ?
                """,
                (room_id,),
            ).fetchone()
        return dict(row) if row else {}

    # ------------------------------------------------------------------
    # Per-room config overrides
    # ------------------------------------------------------------------

    def set_room_model(self, room_id: str, model: str) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO room_config (room_id, model)
                VALUES (?, ?)
                ON CONFLICT(room_id) DO UPDATE SET model = excluded.model,
                    updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                """,
                (room_id, model),
            )
            self._conn.commit()

    def get_room_model(self, room_id: str) -> str | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT model FROM room_config WHERE room_id = ?", (room_id,)
            ).fetchone()
        return row["model"] if row else None

    def set_room_system_prompt(self, room_id: str, prompt: str) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO room_config (room_id, system_prompt)
                VALUES (?, ?)
                ON CONFLICT(room_id) DO UPDATE SET system_prompt = excluded.system_prompt,
                    updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                """,
                (room_id, prompt),
            )
            self._conn.commit()

    def get_room_system_prompt(self, room_id: str) -> str | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT system_prompt FROM room_config WHERE room_id = ?", (room_id,)
            ).fetchone()
        return row["system_prompt"] if row else None

    # ------------------------------------------------------------------

    def close(self):
        self._conn.close()
