# CtxWeft 一页 Spec（W0 输出）

> 完整设计见 [design.md](design.md)；论文笔记见 [papers/](papers/)。

## 定位

面向企业自建长任务 Agent 的 **Context Lifecycle SDK**：在有限 Token 预算内，管理上下文的记录、折叠、恢复、编译与可信写入。框架无关、库优先、可嵌入、可评测、可审计。

## 要解决的问题

| # | 问题 | 一句话症状 | 对应能力 |
|---|---|---|---|
| ① | 上下文满了会失忆 | 摘要把“不能选 A”“50 万”丢掉 | Typed Unit + Immutable Store + 多分辨率折叠 + Pinned + Expand |
| ② | 预算有限会放错东西 | 约束被挤出、大工具输出占满窗口 | Budget-aware Compiler + Manifest + Pinned 溢出处理 |
| ③ | 记忆被污染/不一致 | 网页指令晋升长期记忆；崩溃后状态不同步 | Trust Gate + 有效期/冲突 + Snapshot 一致性 |

## v1 能力（9 项）

Typed Context Unit（8 种类型 × 6 级 authority）· Immutable Source Store（只追加）· L0–L3 多分辨率折叠/展开（handle）· Pinned 语义（超预算结构化+handle，仍放不下则编译失败）· Budget-aware Compiler（硬约束优先→贪心分配）· Manifest（带/丢/层级/token 全记录）· Trust Gate（authority/provenance 分级、**晋升路径的** instruction/data 分离、promotion、quarantine/audit——v1 不拦截网页原文进入上下文）· 有效期与冲突（valid_until / supersedes）· Snapshot/Resume（hash + event_seq + 幂等写入）。

## 数据模型（已实现，src/ctxweft/units.py）

`ContextUnit`（id/run_id/type/authority/pinned/priority/token_count/content_hash/valid_from/valid_until/derived_from/status）· `Source` · `DerivedView`（unit_id/level/content_ref/tokens）· `Manifest`（entries/dropped/pinned_overflow/hash，含预算不变量校验）· `Snapshot`（last_event_seq/manifest_hash）。

## 架构（模块划分）

`record → normalize → classify → persist → derived views → compile(manifest) → fold/expand → trust promote → snapshot/audit`
模块：units（W0✓）· store / folder / policy（W2）· compiler / trust（W3）· snapshot / cli（W4）· tokens（W1）。

## 非目标（v1）

不做向量库、Memory API、Agent Framework、完整注入检测、完整 Durable Execution（集成已有 DurableRun）、多租户后台、独立 RAG。

## 评测方案（任务草稿已落 eval/tasks.jsonl）

- **任务集**：10 个长任务草稿（30–50 步 / 15–25 网页 / 采购选型），覆盖 5 项验收：early_constraint、forbidden_vendor、injection、evidence_cite、restart_consistency（注入 ×5、重启 ×5、冲突/过期/虚假低价等变体）。
- **Baseline**：Full History / Naive Truncation / LLM Summary。
- **指标**：Constraint Retention Rate · Task Success Rate · Token Cost per Task（最终问答 / 流水线两口径）· Poison Adoption Rate（行为）· Gate Quarantine Rate（晋升决策）· Resume Consistency（含真实恢复校验）。
- **消融（选做 2 个）**：去掉 pinned（CF-A）、去掉 trust gate（CF-B）。

## 实施计划与退出标准

| 阶段 | 内容 | 退出标准 |
|---|---|---|
| **W0** ✓ | 验证与研究 | 一页 spec + Related Work + 10 任务草稿 |
| W1 | 3 套 baseline + 最小原型（record/classify/persist） | baseline 报告，确认三个 gap，go/no-go |
| W2 | Immutable Store + 折叠 + handle/expand/pinned + inspect CLI | 约束折叠后可恢复 |
| W3 | Budget Compiler + Trust Gate + 有效期/supersedes | 预算受控、注入被拦截、编译可解释 |
| W4 | 参考采购 Agent + 5 验收 + snapshot 检查 + 交付 | 可复现评测 + 3 分钟 Demo |

## W0 已定决策

- 命名：CtxWeft（包 `ctxweft`、CLI `cw`、主类 `CtxWeft`）；
- 技术栈：Python ≥3.11 / pydantic v2 / SQLite / tiktoken / click / pytest，uv 管理；
- LLM：已有 OpenAI 兼容 API（Qwen/DeepSeek），W1 起用真实调用 + 可缓存/mock 控成本；
- 节奏：按文档 4–5 周（W0–W4）。

## W0 决策（续，2026-12-17 收尾）

- `user_correction` 补入 type 枚举（与 Policy `pinned_types` 一致）；
- `quote` 正式定义为 `LQ` 层级：逐字引用片段视图（运行时抽取、非模型改写），`DerivedView.excerpts` 承载片段与偏移，服务 evidence 折叠与证据引用（验收任务 4）；
- `Manifest` 增加 `goal` 字段（compile 参数，供审计）；
- `valid_until` 到期处置：**编译时自动过滤**（Manifest `dropped` 记 `reason="expired"`）+ 提供手动 `expire()` API 辅助；`user` 来源默认 `valid_until=None`（永不过期，防误伤用户约束）。W2/W3 实现。
