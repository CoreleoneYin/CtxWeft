"""snapshot.py 测试。"""

from ctxweft.compiler import Compiler
from ctxweft.folder import Folder
from ctxweft.snapshot import Snapshotter
from ctxweft.store import Store
from ctxweft.units import Authority, ContextUnit, UnitType, digest


def make_unit(unit_id: str = "u_001", content: str = "预算≤50万", run_id: str = "r") -> ContextUnit:
    return ContextUnit(
        id=unit_id,
        run_id=run_id,
        type=UnitType.CONSTRAINT,
        content_ref=f"ctx://{unit_id}",
        authority=Authority.USER,
        content_hash=digest(content),
        pinned=True,
    )


def test_take_snapshot_captures_seq_and_manifest(tmp_path):
    with Store(tmp_path / "c.db") as s:
        s.record(make_unit(), "预算≤50万")
        snap = Snapshotter(s).take("r")
        assert snap.snapshot_id == f"snap_r_{s.last_event_seq}"
        assert snap.last_event_seq == 1
        assert snap.manifest_hash is None
        assert s.get_snapshot(snap.snapshot_id) == snap


def test_snapshot_ids_do_not_collide_across_runs(tmp_path):
    """同一事件序下，不同 run 的快照不得互相覆盖（回归）。"""
    with Store(tmp_path / "c.db") as s:
        s.record(make_unit(unit_id="a1", run_id="ra", content="内容A"), "内容A")
        s.record(make_unit(unit_id="b1", run_id="rb", content="内容B"), "内容B")
        snap_a = Snapshotter(s).take("ra")
        snap_b = Snapshotter(s).take("rb")
        assert snap_a.snapshot_id != snap_b.snapshot_id
        assert s.get_snapshot(snap_a.snapshot_id) is not None
        assert s.get_snapshot(snap_b.snapshot_id) is not None
        assert s.get_snapshot(snap_a.snapshot_id).run_id == "ra"  # type: ignore[union-attr]
        assert s.get_snapshot(snap_b.snapshot_id).run_id == "rb"  # type: ignore[union-attr]


def test_take_after_compile_captures_manifest_hash(tmp_path):
    with Store(tmp_path / "c.db") as s:
        s.record(make_unit(), "预算≤50万")
        Compiler(s, Folder(s)).compile("r", goal="g", budget_tokens=10000)
        snap = Snapshotter(s).take("r")
        assert snap.manifest_hash is not None
        r = Snapshotter(s).restore("r", snap.snapshot_id)
        assert r.ok and r.manifest_ok is True


def test_restore_ok_after_more_events(tmp_path):
    with Store(tmp_path / "c.db") as s:
        s.record(make_unit(), "预算≤50万")
        snap = Snapshotter(s).take("r")
        s.record(make_unit("u_002", "新约束"), "新约束")
        r = Snapshotter(s).restore("r", snap.snapshot_id)
        assert r.ok
        assert r.current_event_seq == 2


def test_restore_unknown_snapshot(tmp_path):
    with Store(tmp_path / "c.db") as s:
        r = Snapshotter(s).restore("r", "snap_nope")
        assert not r.ok and "unknown" in r.reason


def test_restore_run_mismatch(tmp_path):
    with Store(tmp_path / "c.db") as s:
        snap = Snapshotter(s).take("r1")
        r = Snapshotter(s).restore("r2", snap.snapshot_id)
        assert not r.ok and "belongs to" in r.reason


def test_restore_detects_event_regression(tmp_path):
    """快照在事件序更大的库中拍下，恢复到事件序更小的库 → 校验失败。"""
    with Store(tmp_path / "a.db") as sa, Store(tmp_path / "b.db") as sb:
        sa.record(make_unit(), "预算≤50万")
        sa.record(make_unit("u_002", "第二约束"), "第二约束")
        snap = Snapshotter(sa).take("r")  # seq=2
        sb.record(make_unit(), "预算≤50万")  # seq=1
        sb.save_snapshot(snap)  # 快照随持久化状态存活于目标库
        r = Snapshotter(sb).restore("r", snap.snapshot_id)
        assert not r.ok and "regressed" in r.reason


def test_restore_manifest_hash_mismatch(tmp_path):
    """快照带 manifest_hash，但目标库没有该 manifest → 校验失败。"""
    with Store(tmp_path / "a.db") as sa, Store(tmp_path / "b.db") as sb:
        sa.record(make_unit(), "预算≤50万")
        Compiler(sa, Folder(sa)).compile("r", goal="g", budget_tokens=10000)
        snap = Snapshotter(sa).take("r")
        sb.record(make_unit(), "预算≤50万")
        sb.save_snapshot(snap)
        # sb 的事件序 = 快照事件序 → 通过事件序校验，但 manifest 缺失 → 失败
        r = Snapshotter(sb).restore("r", snap.snapshot_id)
        assert not r.ok and "manifest" in r.reason


def test_reopen_and_recompile_consistent(tmp_path):
    """真实重启恢复：快照 → 关闭库 → 重开 → restore → 重编译 → 产物一致。"""
    path = tmp_path / "c.db"
    with Store(path) as s:
        s.record(make_unit(), "预算≤50万")
        Compiler(s, Folder(s)).compile("r", goal="g", budget_tokens=10000)
        snap = Snapshotter(s).take("r")
    # 模拟进程重启：重新打开数据库文件
    with Store(path) as s2:
        report = Snapshotter(s2).restore("r", snap.snapshot_id)
        assert report.ok and report.current_event_seq >= snap.last_event_seq
        before = s2.last_manifest("r")
        assert before is not None
        # 无 LLM 折叠需求（pinned/短内容 L0），重编译产物应与崩溃前一致
        Compiler(s2, Folder(s2)).compile("r", goal="g", budget_tokens=10000)
        after = s2.last_manifest("r")
        assert after is not None
        assert after.model_dump(exclude={"compiled_at", "hash"}) == before.model_dump(
            exclude={"compiled_at", "hash"}
        )
