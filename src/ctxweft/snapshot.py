"""Snapshot / Resume 一致性：snapshot hash + event_seq + 恢复校验。

轻量版（docs/design.md §14 诚实边界）：快照携带 last_event_seq 与
manifest_hash；恢复时校验三条：快照存在、事件序只前进（当前 event_seq ≥
快照 event_seq）、manifest 存在且 hash 匹配。完整 outbox/事务留 v2。
"""

from __future__ import annotations

from dataclasses import dataclass

from ctxweft.store import Store
from ctxweft.units import Snapshot


@dataclass
class RestoreReport:
    """恢复校验报告。"""

    ok: bool
    reason: str
    snapshot: Snapshot | None = None
    current_event_seq: int = 0
    manifest_ok: bool | None = None


class Snapshotter:
    """快照生成与恢复校验。"""

    def __init__(self, store: Store) -> None:
        self.store = store

    def take(self, run_id: str) -> Snapshot:
        """为 run 拍快照（含事件序与最新 Manifest 哈希）。

        快照 id = snap_<run_id>_<last_event_seq>：事件序是全局自增的，
        id 带上 run 前缀避免不同 run 在同一事件序拍快照时互相覆盖。
        同一 run 同一事件序重复 take 覆盖旧快照（快照是「该事件序处的最新状态引用」）。
        """
        manifest = self.store.last_manifest(run_id)
        snapshot = Snapshot(
            run_id=run_id,
            snapshot_id=f"snap_{run_id}_{self.store.last_event_seq}",
            last_event_seq=self.store.last_event_seq,
            manifest_hash=manifest.hash if manifest else None,
        )
        self.store.save_snapshot(snapshot)
        return snapshot

    def restore(self, run_id: str, snapshot_id: str) -> RestoreReport:
        """校验快照是否可用于恢复。

        三条校验：
        1) 快照存在且属于该 run；
        2) 事件序只前进：当前 last_event_seq ≥ 快照 last_event_seq
           （否则说明事件丢失，状态可能回退）；
        3) 若快照带 manifest_hash：该 manifest 存在且内容哈希一致。
        """
        snapshot = self.store.get_snapshot(snapshot_id)
        if snapshot is None:
            return RestoreReport(ok=False, reason=f"unknown snapshot: {snapshot_id}")
        if snapshot.run_id != run_id:
            return RestoreReport(
                ok=False,
                reason=f"snapshot {snapshot_id} belongs to {snapshot.run_id}, not {run_id}",
                snapshot=snapshot,
            )
        current_seq = self.store.last_event_seq
        if current_seq < snapshot.last_event_seq:
            return RestoreReport(
                ok=False,
                reason=(
                    f"event log regressed: current seq {current_seq} < "
                    f"snapshot seq {snapshot.last_event_seq}"
                ),
                snapshot=snapshot,
                current_event_seq=current_seq,
            )
        manifest_ok: bool | None = None
        if snapshot.manifest_hash is not None:
            manifest = self.store.get_manifest(snapshot.manifest_hash)
            manifest_ok = manifest is not None and manifest.content_digest() == snapshot.manifest_hash
            if not manifest_ok:
                return RestoreReport(
                    ok=False,
                    reason=f"manifest hash mismatch: {snapshot.manifest_hash}",
                    snapshot=snapshot,
                    current_event_seq=current_seq,
                    manifest_ok=False,
                )
        return RestoreReport(
            ok=True,
            reason="restore validated",
            snapshot=snapshot,
            current_event_seq=current_seq,
            manifest_ok=manifest_ok,
        )
