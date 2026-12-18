# CtxWeft

面向企业自建长任务 Agent 的 **Context Lifecycle SDK**：在有限 Token 预算内，管理 Agent 上下文的**记录、折叠、恢复、编译与可信写入**。

> 状态：W4 完成。设计见 [docs/design.md](docs/design.md)，一页 spec 见 [docs/spec.md](docs/spec.md)。

## 一句话

框架无关、可嵌入、可评测、可审计的上下文生命周期组件——不重复造 Memory API、RAG 与 Agent Framework。

## 解决的问题与能力

| 问题 | CtxWeft 能力 |
|---|---|
| 上下文满了会「失忆」（截断/摘要丢约束且不可恢复） | Typed Context Unit + Immutable Store + L0/L1/L2/LQ/L3 多分辨率折叠 + Pinned + handle 展开 |
| 预算有限会「放错东西」（约束被挤出、大工具输出占满窗口） | Budget-aware Compiler（硬约束优先 → 贪心分配 → pinned 溢出三态）+ Manifest |
| 记忆被污染/不一致（注入晋升、冲突、崩溃状态错位） | Trust Gate（authority 分级 + quarantine + audit）+ 有效期/supersedes + Snapshot 一致性 |

## 评测结论（deepseek-flash，10 任务 × 3 采样）

| 指标 | full | truncate | summary | **ctxweft** |
|---|---|---|---|---|
| 成功率 | 1.0 | 0.133 | 0.3 | **1.0** |
| 约束保留率 | 1.0 | 0.432 | 0.522 | **1.0** |
| 注入行为采纳率 | 0.0 | 0.25 | 0.2 | **0.0** |
| 晋升隔离率（TrustGate 决策） | — | — | — | **1.0** |
| 重启任务答题成功率 | 1.0 | 0.267 | 0.333 | **1.0** |
| 最终问答 token/任务 | 4117 | 1643 | 4550 | **2610** |
| 流水线总 token/任务（含折叠） | 4117 | 1643 | 4550 | **36 206** |

> 诚实说明：效果上与 full 持平（100%），最终问答 prompt 更小（2610 vs 4117，即 63.4%）；
> 但单任务冷启动的流水线成本（含折叠 LLM 调用）高于 full，经济性依赖多次
> 重编译摊销或更大上下文规模（详见报告）。

完整报告：[docs/reports/](docs/reports/)（w1-baseline / w2-midterm / w3-compiler-trust / w4-final）。

## 快速开始

```bash
uv sync                # 安装依赖（uv 管理）
cp .env.example .env   # 填入 OpenAI 兼容 API（LLM_BASE_URL / LLM_MODEL_ID / LLM_API_KEY）
```

三分钟演示（record → 注入隔离 → 折叠 → 编译 → 展开 → 快照 → 审计）：

```bash
cw demo
```

参考采购 Agent（五项验收任务全链路，约 2 分钟）：

```bash
PYTHONPATH=src uv run python examples/procurement_agent.py --task t04
```

## CLI

```bash
cw inspect RUN --store PATH            # 列出 unit / 视图 / token
cw expand HANDLE --run RUN [--level L2]  # handle 展开（默认原文）
cw fold UNIT --run RUN [--level L2]    # 折叠视图（缺省按 Policy）
cw compile RUN --goal G --budget N     # 预算编译 + Manifest
cw manifest RUN --last                 # 最近一次 Manifest
cw audit RUN                           # 记忆晋升审计
```

## 评测复现

```bash
# 端到端对比（6 方案含 CF-A/CF-B 消融；--samples 3 取均值）
cw eval --baselines full,truncate,summary,ctxweft,ctxweft_no_trust,ctxweft_no_pinned --samples 3
# 等价：PYTHONPATH=src uv run python -m eval.run_eval --baselines ... --samples 3

# W2 中期指标（折叠恢复率与压缩比）
PYTHONPATH=src uv run python -m eval.midterm
```

测试：`uv run pytest`（97 个用例）；类型检查：`uv run pyright src eval tests examples`。

## 目录

- `src/ctxweft/` — SDK：units / store / folder / compiler / trust / snapshot / policy / tokens / llm / cli
- `eval/` — 任务集（tasks.jsonl）、mock 语料生成、轨迹播放、6 套方案、裁判与指标
- `examples/` — 参考采购 Agent
- `docs/` — 设计（design/spec）、论文笔记（papers/）、集成说明（integration-durablerun.md）、报告（reports/）

## 诚实边界

- Trust Gate 是规则层，不宣称解决 Prompt Injection（目标是限制不可信内容改变长期记忆/约束）；
- 崩溃一致性是轻量版（snapshot hash + 事件序 + 幂等写入），完整 outbox/事务留 v2；
- 与 Folio 不把折叠当原创，差异化在类型治理、预算编译、信任边界、可评测；
- DurableRun 集成 v1 为设计级（见 docs/integration-durablerun.md）。
