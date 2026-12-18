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
    DerivedView,
    Excerpt,
    FoldLevel,
    Manifest,
    Snapshot,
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
CREATE TABLE IF NOT EXISTS derived_views (
    unit_id TEXT NOT NULL,
    level TEXT NOT NULL,
    content_ref TEXT NOT NULL,
    tokens INTEGER NOT NULL DEFAULT 0,
    excerpts TEXT,
    content_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (unit_id, level),
    FOREIGN KEY (unit_id) REFERENCES units(id),
    FOREIGN KEY (content_hash) REFERENCES contents(content_hash)
);
CREATE TABLE IF NOT EXISTS manifests (
    manifest_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    payload TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS snapshots (
    snapshot_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL
);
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


def _view_from_row(row: sqlite3.Row) -> DerivedView:
    excerpts: list[Excerpt] | None = None
    if row["excerpts"]:
        excerpts = [Excerpt(**e) for e in json.loads(row["excerpts"])]
    return DerivedView(
        unit_id=row["unit_id"],
        level=FoldLevel(row["level"]),
        content_ref=row["content_ref"],
        tokens=row["tokens"],
        excerpts=excerpts,
        created_at=datetime.fromisoformat(row["created_at"]),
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

    def append_event(self, kind: str, payload: dict[str, object]) -> int:
        """追加任意类型事件（审计等），返回 event_seq。"""
        return self._append_event(kind, payload)

    def list_events(self, kind: str, run_id: str) -> list[dict]:
        """按 kind + payload.run_id 查询事件（payload 为 JSON）。"""
        rows = self._conn.execute(
            "SELECT event_seq, payload, created_at FROM events"
            " WHERE kind=? AND json_extract(payload, '$.run_id')=? ORDER BY event_seq",
            (kind, run_id),
        ).fetchall()
        return [
            {"event_seq": r["event_seq"], **json.loads(r["payload"]), "created_at": r["created_at"]}
            for r in rows
        ]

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

        注意：v1 假定单写入者（单进程/单 Agent Loop）。同 id 的元数据变更
        （如 pinned/priority）不会覆盖已有记录——不可变语义，更新请走
        supersede / expire 路径。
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

    def list_active_units(self, run_id: str, at: datetime | None = None) -> list[ContextUnit]:
        """当前有效且可参与编译的 unit（ACTIVE 且处于有效窗口）。"""
        at = at or utcnow()
        return [
            u
            for u in self.list_units(run_id)
            if u.status is UnitStatus.ACTIVE and u.is_valid_at(at)
        ]

    def expire(self, unit_id: str) -> ContextUnit:
        """手动过期：status=EXPIRED 且 valid_until=now（事件留痕）。"""
        if self.get_unit(unit_id) is None:
            raise KeyError(f"unknown unit: {unit_id}")
        try:
            self._conn.execute("BEGIN")
            self._append_event("expire", {"unit_id": unit_id})
            self._conn.execute(
                "UPDATE units SET status=?, valid_until=? WHERE id=?",
                (UnitStatus.EXPIRED.value, _iso(utcnow()), unit_id),
            )
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise
        unit = self.get_unit(unit_id)
        assert unit is not None
        return unit

    def supersede(
        self, unit_id: str, by_unit_id: str | None = None, run_id: str | None = None
    ) -> ContextUnit:
        """标记被取代（status=SUPERSEDED，事件留痕）。

        校验：unit 存在；若给出 run_id 则必须匹配（跨 run 不允许 supersede）；
        若给出 by_unit_id 则两 unit 必须同 run。

        **调用方责任**：``run_id`` 是可选参数（兼容旧调用），直接使用底层
        API 时应显式传入 ``run_id`` 以保证 run 范围；TrustGate 晋升路径已
        强制传入。
        """
        unit = self.get_unit(unit_id)
        if unit is None:
            raise KeyError(f"unknown unit: {unit_id}")
        if run_id is not None and unit.run_id != run_id:
            raise ValueError(f"unit {unit_id} belongs to {unit.run_id}, not {run_id}")
        if by_unit_id is not None:
            by_unit = self.get_unit(by_unit_id)
            if by_unit is None:
                raise KeyError(f"unknown unit: {by_unit_id}")
            if by_unit.run_id != unit.run_id:
                raise ValueError(
                    f"cannot supersede across runs: {unit_id}({unit.run_id}) <- {by_unit_id}({by_unit.run_id})"
                )
        try:
            self._conn.execute("BEGIN")
            self._append_event(
                "supersede", {"unit_id": unit_id, "by_unit_id": by_unit_id}
            )
            self._conn.execute(
                "UPDATE units SET status=? WHERE id=?", (UnitStatus.SUPERSEDED.value, unit_id)
            )
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise
        new_unit = self.get_unit(unit_id)
        assert new_unit is not None
        return new_unit

    # -- source -----------------------------------------------------------

    def save_source(self, source: Source) -> None:
        """保存抓取源注册信息。

        v1 预留：业务路径尚未接线（无抓取流程），unit 的来源信息由
        source_ref + authority 承载——**两者均为调用方声明的标签，
        未经独立验证**；Source 实体用于 v2 的抓取溯源。
        """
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

    # -- 派生视图 ---------------------------------------------------------

    def save_view(self, view: DerivedView, content: str) -> None:
        """保存派生视图（同 unit 同层级重复保存为覆盖——派生可重新生成，原文不可变）。"""
        content_hash = digest(content)
        try:
            self._conn.execute("BEGIN")
            self._conn.execute(
                "INSERT OR IGNORE INTO contents(content_hash, content, created_at)"
                " VALUES(?,?,?)",
                (content_hash, content, _iso(utcnow())),
            )
            self._append_event(
                "fold_view",
                {"unit_id": view.unit_id, "level": view.level.value, "tokens": view.tokens},
            )
            self._conn.execute(
                """INSERT OR REPLACE INTO derived_views
                   (unit_id, level, content_ref, tokens, excerpts, content_hash, created_at)
                   VALUES(?,?,?,?,?,?,?)""",
                (
                    view.unit_id,
                    view.level.value,
                    view.content_ref,
                    view.tokens,
                    None
                    if view.excerpts is None
                    else json.dumps(
                        [e.model_dump(mode="json") for e in view.excerpts],
                        ensure_ascii=False,
                    ),
                    content_hash,
                    _iso(view.created_at),
                ),
            )
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise

    def get_view(self, unit_id: str, level: FoldLevel) -> DerivedView | None:
        row = self._conn.execute(
            "SELECT * FROM derived_views WHERE unit_id=? AND level=?",
            (unit_id, level.value),
        ).fetchone()
        return None if row is None else _view_from_row(row)

    def list_views(self, unit_id: str) -> list[DerivedView]:
        rows = self._conn.execute(
            "SELECT * FROM derived_views WHERE unit_id=? ORDER BY created_at",
            (unit_id,),
        ).fetchall()
        return [_view_from_row(r) for r in rows]

    def get_view_content(self, unit_id: str, level: FoldLevel) -> str | None:
        row = self._conn.execute(
            """SELECT c.content FROM derived_views v
               JOIN contents c ON c.content_hash = v.content_hash
               WHERE v.unit_id=? AND v.level=?""",
            (unit_id, level.value),
        ).fetchone()
        return None if row is None else row["content"]

    # -- manifest ---------------------------------------------------------

    def save_manifest(self, manifest: Manifest) -> str:
        """保存编译产物（以内容哈希为键，幂等）。返回 manifest 哈希。"""
        if manifest.hash is None:
            manifest.hash = manifest.content_digest()
        self._conn.execute(
            "INSERT OR REPLACE INTO manifests(manifest_id, run_id, payload, content_hash,"
            " created_at) VALUES(?,?,?,?,?)",
            (
                manifest.hash,
                manifest.run_id,
                manifest.model_dump_json(),
                manifest.hash,
                _iso(utcnow()),
            ),
        )
        return manifest.hash

    def get_manifest(self, manifest_hash: str) -> Manifest | None:
        row = self._conn.execute(
            "SELECT payload FROM manifests WHERE manifest_id=?", (manifest_hash,)
        ).fetchone()
        return None if row is None else Manifest.model_validate_json(row["payload"])

    def last_manifest(self, run_id: str) -> Manifest | None:
        row = self._conn.execute(
            "SELECT payload FROM manifests WHERE run_id=? ORDER BY created_at DESC LIMIT 1",
            (run_id,),
        ).fetchone()
        return None if row is None else Manifest.model_validate_json(row["payload"])

    # -- snapshot ---------------------------------------------------------

    def save_snapshot(self, snapshot: Snapshot) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO snapshots(snapshot_id, run_id, payload, created_at)"
            " VALUES(?,?,?,?)",
            (
                snapshot.snapshot_id,
                snapshot.run_id,
                snapshot.model_dump_json(),
                _iso(snapshot.created_at),
            ),
        )

    def get_snapshot(self, snapshot_id: str) -> Snapshot | None:
        row = self._conn.execute(
            "SELECT payload FROM snapshots WHERE snapshot_id=?", (snapshot_id,)
        ).fetchone()
        return None if row is None else Snapshot.model_validate_json(row["payload"])

    def last_snapshot(self, run_id: str) -> Snapshot | None:
        row = self._conn.execute(
            "SELECT payload FROM snapshots WHERE run_id=? ORDER BY created_at DESC LIMIT 1",
            (run_id,),
        ).fetchone()
        return None if row is None else Snapshot.model_validate_json(row["payload"])
