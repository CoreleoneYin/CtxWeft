"""Immutable Source Store（SQLite）：只追加存储、事件日志、幂等写入。

W1 范围：record / persist / 事件日志 / 查询。写入为单步事务
（内容 + 事件 + unit 原子提交），同 id 同内容重复写入为 no-op。
折叠视图（W2）、Manifest（W3）、Snapshot（W4）的表随阶段以
``CREATE TABLE IF NOT EXISTS`` 追加。
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from ctxweft.units import (
    Authority,
    ContextUnit,
    Source,
    UnitStatus,
    UnitType,
    digest,
    utcnow,
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    event_seq INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS contents (
    content_hash TEXT PRIMARY KEY,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sources (
    id TEXT PRIMARY KEY,
    type TEXT NOT NULL,
    uri TEXT,
    fetched_at TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    authority TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS units (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    type TEXT NOT NULL,
    content_ref TEXT NOT NULL,
    source_ref TEXT,
    authority TEXT NOT NULL,
    valid_from TEXT NOT NULL,
    valid_until TEXT,
    pinned INTEGER NOT NULL DEFAULT 0,
    priority INTEGER NOT NULL DEFAULT 0,
    token_count INTEGER NOT NULL DEFAULT 0,
    content_hash TEXT NOT NULL,
    derived_from TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL,
    event_seq INTEGER NOT NULL,
    FOREIGN KEY (content_hash) REFERENCES contents(content_hash)
);
CREATE INDEX IF NOT EXISTS idx_units_run ON units(run_id, event_seq);
"""


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def _unit_from_row(row: sqlite3.Row) -> ContextUnit:
    return ContextUnit(
        id=row["id"],
        run_id=row["run_id"],
        type=UnitType(row["type"]),
        content_ref=row["content_ref"],
        source_ref=row["source_ref"],
        authority=Authority(row["authority"]),
        valid_from=datetime.fromisoformat(row["valid_from"]),
        valid_until=(
            None if row["valid_until"] is None else datetime.fromisoformat(row["valid_until"])
        ),
        pinned=bool(row["pinned"]),
        priority=row["priority"],
        token_count=row["token_count"],
        content_hash=row["content_hash"],
        derived_from=json.loads(row["derived_from"]),
        status=UnitStatus(row["status"]),
    )


class Store:
    """SQLite 只追加存储（内容 + 事件 + unit 原子写入）。"""

    def __init__(self, path: str | Path = ":memory:") -> None:
        # isolation_level=None：自动提交模式，事务由显式 BEGIN/COMMIT 控制
        self._conn = sqlite3.connect(str(path), isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.executescript(_SCHEMA)

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- 事件日志 ---------------------------------------------------------

    @property
    def last_event_seq(self) -> int:
        row = self._conn.execute(
            "SELECT COALESCE(MAX(event_seq), 0) AS s FROM events"
        ).fetchone()
        return int(row["s"])

    def _append_event(self, kind: str, payload: dict[str, object]) -> int:
        cur = self._conn.execute(
            "INSERT INTO events(kind, payload, created_at) VALUES(?,?,?)",
            (kind, json.dumps(payload, ensure_ascii=False), _iso(utcnow())),
        )
        assert cur.lastrowid is not None
        return cur.lastrowid

    # -- 内容 -------------------------------------------------------------

    def save_content(self, content: str) -> str:
        h = digest(content)
        self._conn.execute(
            "INSERT OR IGNORE INTO contents(content_hash, content, created_at) VALUES(?,?,?)",
            (h, content, _iso(utcnow())),
        )
        return h

    def get_content(self, content_hash: str) -> str | None:
        row = self._conn.execute(
            "SELECT content FROM contents WHERE content_hash=?", (content_hash,)
        ).fetchone()
        return None if row is None else row["content"]

    # -- unit -------------------------------------------------------------

    def record(self, unit: ContextUnit, content: str) -> tuple[ContextUnit, bool]:
        """持久化 unit 与其原文（内容 + 事件 + unit 单步事务）。

        幂等：同 id + 同 content_hash 重复写入为 no-op（返回已有 unit，
        created=False）；同 id 不同内容报 ValueError。
        """
        actual = digest(content)
        if actual != unit.content_hash:
            raise ValueError(
                f"content hash mismatch: unit={unit.content_hash} actual={actual}"
            )
        existing = self.get_unit(unit.id)
        if existing is not None:
            if existing.content_hash != unit.content_hash:
                raise ValueError(f"unit {unit.id} already exists with different content")
            return existing, False
        try:
            self._conn.execute("BEGIN")
            self._conn.execute(
                "INSERT OR IGNORE INTO contents(content_hash, content, created_at)"
                " VALUES(?,?,?)",
                (unit.content_hash, content, _iso(utcnow())),
            )
            event_seq = self._append_event(
                "record", {"unit_id": unit.id, "content_hash": unit.content_hash}
            )
            self._conn.execute(
                """INSERT INTO units(id, run_id, type, content_ref, source_ref, authority,
                   valid_from, valid_until, pinned, priority, token_count, content_hash,
                   derived_from, status, event_seq)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    unit.id,
                    unit.run_id,
                    unit.type.value,
                    unit.content_ref,
                    unit.source_ref,
                    unit.authority.value,
                    _iso(unit.valid_from),
                    None if unit.valid_until is None else _iso(unit.valid_until),
                    int(unit.pinned),
                    unit.priority,
                    unit.token_count,
                    unit.content_hash,
                    json.dumps(unit.derived_from, ensure_ascii=False),
                    unit.status.value,
                    event_seq,
                ),
            )
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise
        return unit, True

    def get_unit(self, unit_id: str) -> ContextUnit | None:
        row = self._conn.execute("SELECT * FROM units WHERE id=?", (unit_id,)).fetchone()
        return None if row is None else _unit_from_row(row)

    def list_units(self, run_id: str) -> list[ContextUnit]:
        rows = self._conn.execute(
            "SELECT * FROM units WHERE run_id=? ORDER BY event_seq", (run_id,)
        ).fetchall()
        return [_unit_from_row(r) for r in rows]

    # -- source -----------------------------------------------------------

    def save_source(self, source: Source) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO sources(id, type, uri, fetched_at, content_hash,"
            " authority) VALUES(?,?,?,?,?,?)",
            (
                source.id,
                source.type.value,
                source.uri,
                _iso(source.fetched_at),
                source.content_hash,
                source.authority.value,
            ),
        )
