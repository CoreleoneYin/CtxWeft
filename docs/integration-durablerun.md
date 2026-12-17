# CtxWeft × DurableRun 集成设计说明

> 状态：**设计级**（v1 不实现代码级 adapter）。CtxWeft 是框架无关 SDK，
> 本文说明它与已有 DurableRun 项目的集成点与一致性边界。

## 1. 两个项目的一致性分层

| 层 | 负责方 | 机制 | 崩溃语义 |
|---|---|---|---|
| 执行一致性 | DurableRun | 每步「业务副作用 + 事件 + checkpoint」原子提交；恰好一次副作用；断点续跑；补偿 | 崩溃后从上一 checkpoint 干净重跑 |
| 上下文一致性 | CtxWeft | 不可变原文 + 派生视图；Manifest（编译决策哈希）；event_seq 事件序 | 崩溃后快照校验 + 幂等写入，编译产物可重建 |

两层正交：DurableRun 不关心上下文里有什么；CtxWeft 不重做执行事务（docs/design.md §5 非目标）。

## 2. 集成点

### 2.1 Agent 步骤作为 Activity

CtxWeft 的 Agent Loop 每步映射为 DurableRun 的 `Activity`（`runtime/activity.py`）：

```python
from durable_run.runtime.activity import Activity, Effect

step_record = Activity(name="record_constraint", effect=Effect.WRITE,
                       fn=lambda ctx: ctxweft.record(type="constraint", ...))
step_read   = Activity(name="read_page", effect=Effect.READ,
                       fn=lambda ctx: ctxweft.record(type="tool_result", ...))
step_compile = Activity(name="compile", effect=Effect.READ,
                       fn=lambda ctx: ctxweft.compile(goal=..., budget_tokens=...))
```

- `record` / `propose_memory` 是 **WRITE**（写 CtxWeft store，幂等写入保证可安全重放）；
- `compile` / `expand` 是 **READ**（派生产物，可重建）。

### 2.2 checkpoint 载荷携带 CtxWeft 快照引用

DurableRun 的 `runs.checkpoint`（JSON state）中携带：

```json
{
  "ctxweft": {
    "snapshot_id": "snap_52",
    "manifest_hash": "sha256:13aef94e...",
    "last_event_seq": 52
  }
}
```

写入时机：CtxWeft 侧 `snapshot()` 后，由 DurableRun 的下一步 `_record_step`
把引用并入 checkpoint，与其业务 state 同事务原子提交（`runtime/workflow.py`
「单步事务：业务副作用 + 事件 + checkpoint 原子提交」）。

### 2.3 恢复校验流程

```
DurableRun._load_or_create（从 checkpoint 恢复业务 state）
  → 读取 checkpoint["ctxweft"] 引用
  → CtxWeft.restore(snapshot_id) 校验三条：
      1) 快照存在且属于该 run；
      2) 事件序只前进：last_event_seq ≥ 快照 seq（否则事件丢失 → 拒绝续跑）；
      3) manifest 存在且 hash 匹配（编译产物未被篡改/丢失）。
  → 校验通过：重编译 Manifest（派生视图可重建，原文不可变）
  → 校验失败：报错终止，人工介入（宁可停，不可带病续跑）
```

## 3. 诚实边界（v1）

1. CtxWeft v1 的崩溃一致性是**轻量版**（snapshot hash + 事件序 + 幂等写入）；
   完整 outbox/事务留 v2。本文的集成点因此是「引用传递 + 校验」，
   而非把 CtxWeft 写入纳入 DurableRun 的单步事务（那需要 store 级事务共享）。
2. 代码级 adapter（把上述 Activity 示例跑通）留作 stretch；
   当前两项目各自独立可跑、接口对齐可合。
3. 面试表述建议：「两层一致性正交——DurableRun 保证副作用恰好一次，
   CtxWeft 保证上下文视图/编译/记忆的可恢复与可审计；集成点是把上下文快照
   引用并入执行 checkpoint，恢复时先校验再续跑。」
