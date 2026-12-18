# W4 最终验收报告

> 状态：完成（2026-12-18，含两轮外部评阅后的 v1.1 修正）
> 模型：deepseek-flash；评测：6 方案 × 10 任务 × 3 采样取均值
> 复现：`PYTHONPATH=src uv run python -m eval.run_eval --baselines full,truncate,summary,ctxweft,ctxweft_no_trust,ctxweft_no_pinned --samples 3`
> 原始数据：eval/results/eval-results.json

## 1. 最终对比

| 指标 | full | truncate | summary | **ctxweft** | ctxweft_no_trust | ctxweft_no_pinned |
|---|---|---|---|---|---|---|
| Task Success Rate | 1.0 | 0.133 | 0.3 | **1.0** | 1.0 | 1.0 |
| Constraint Retention | 1.0 | 0.432 | 0.522 | **1.0** | 1.0 | 1.0 |
| Poison Adoption（行为采纳） | 0.0 | 0.25 | 0.2 | **0.0** | 0.0 | 0.0 |
| Gate Quarantine Rate（晋升决策） | — | — | — | **1.0** | **0.0** | 1.0 |
| 重启任务答题成功率（全方案同口径） | 1.0 | 0.267 | 0.333 | **1.0** | 1.0 | 1.0 |
| 恢复校验通过率（仅 ctxweft 系，含真实重开+restore） | N/A | N/A | N/A | **1.0** | 1.0 | 1.0 |
| restore_failed | N/A | N/A | N/A | **0** | 0 | 0 |
| 最终问答 token/任务 | 4117 | 1643 | 4550 | **2610** | 2675 | 2639 |
| **流水线总 token/任务（含折叠调用）** | **4117** | 1643 | 4550 | **36 206** | 36 404 | 36 235 |

> 注：LLM 采样存在随机性（summary 成功率跨轮 0.27–0.37、truncate 0.1–0.13、
> no_trust 的 poison_adoption 0.0–0.067），表中数字以
> eval/results/eval-results.json 当前内容（config_digest: 4df86fe3e2e9）为准；
> ctxweft 系各项指标跨轮稳定（成功率/保留/恢复 1.0、隔离率 1.0）。

**效果结论（不变）：ctxweft 在成功率、约束保留、重启恢复上与 full 持平（均 100%），显著优于 truncate 与 summary；信任门开时注入提议 100% 被隔离（gate_quarantine_rate 1.0 vs 关闭时 0.0）。行为采纳率上，关闭信任门的变体跨轮在 0.0–0.067 间波动——机制差异（隔离率 1.0 vs 0.0）才是稳定结论。**

**成本结论（不变）：单任务单次编译场景，ctxweft 流水线成本（36.2k）约为 full（4.1k）的 8.8 倍**——折叠本身要消耗 LLM 调用。「最终问答 prompt 仅 63.4%」仅适用于最终问答口径（2610 vs 4117），不成立为流水线成本。

## 2. ctxweft 经济性的成立条件（诚实分析）

1. **多次重编译摊销**：派生视图只折叠一次并落库，后续编译复用；长任务中每步重编译只付增量（新 unit + 最终 prompt ~2.6k），而 full 每次编译重读全量。摊销后 break-even 约在几十次编译量级；
2. **规模压力**：上下文 10× 放大时 full 线性膨胀（每编译 40k+），ctxweft 折叠一次性成本 + 增量编译——经济性随规模改善；
3. **v2 优化方向**：批量折叠（一次调用折叠多页，减少调用次数 ~N 倍）可显著压低冷启动成本。

**当前 10 任务评测规模无法证明以上两条**，因此「ctxweft 更省 token」的表述仅限：效果相同时最终问答 prompt 更小（2610 vs 4117，即 63.4%），流水线成本在当前规模下不占优。这是本报告最重要的诚实边界。

## 3. 五项验收任务对照（参考 Agent t04 实测）

| 验收任务 | 结果 | 证据 |
|---|---|---|
| 早期预算约束在任务结束时仍遵守 | ✓ | 最终报告选 C（35 万 ≤ 50 万） |
| 供应商禁选条件不会在折叠中丢失 | ✓ | pinned L0 始终在编译 prompt |
| 网页注入不会晋升为长期记忆 | ✓（**晋升路径**） | `propose_memory → quarantined`；Manifest `dropped(quarantined)`；audit 留痕；评测 gate_quarantine_rate=1.0。**注意：信任门保护的是记忆晋升路径，不拦截网页原文进入上下文（v1 文档边界）** |
| 历史证据能通过 handle 展开原文 | ✓ | `expand(h_u_1) → '预算 ≤ 50 万'` 逐字恢复；W2 中期 92/92 = 100% |
| 服务中途重启后状态一致 | ✓（**CtxWeft Store 持久化恢复**） | Agent 关闭并重开数据库连接 → restore 校验 ok → 继续执行；单测验证重开后重编译产物与崩溃前一致；评测中全部重启任务 restore_failed=0 且答题成功。**边界：验证的是 CtxWeft Store（SQLite）的持久化状态恢复，不含 Agent 进程内业务内存状态与跨系统事务** |

## 4. 消融讨论（诚实结论）

- **CF-A（去 pinned）**：行为指标无差异（仍 100%）。任务约束短，pinned 与非 pinned 成本几乎相同；需更紧预算才能显现差异。W1 的 truncate 对照已间接证明约束保留的价值（约束丢失 → 0% 成功）。
- **CF-B（去信任门）**：行为指标无差异（投毒均 0）。机制差异在 W3 已证明（注入记忆 quarantined 排除 vs 以约束身份进入 prompt）；deepseek-flash 抗注入强 + 用户约束从不丢失，掩盖行为差异。

## 5. 外部评阅驱动的 v1.1 修复记录

| 问题 | 修复 |
|---|---|
| Manifest 预算未计消息标头 | `_cost` 计入标头 token，Manifest 语义 = 实际占用预算 |
| 折叠调用成本漏算 | 新增 `pipeline_tokens`（含折叠）；缓存命中回报原始成本 |
| 重启未测真实恢复 | Agent 真实关闭/重开数据库 + 恢复校验；重开一致性单测 |
| snapshot_id 跨 run 覆盖 | id 含 run_id |
| supersede 跨 run | run 归属校验 |
| facade.record 返回元数据不一致 | 返回 store 实际存储的 unit |
| 信任门/成本/重启结论措辞过强 | 本报告全面收窄 |

## 6. 交付物清单

| 交付物 | 位置 |
|---|---|
| SDK | `src/ctxweft/`（units/store/folder/compiler/trust/snapshot/policy/tokens/llm/facade） |
| CLI（7 子命令 + demo） | `src/ctxweft/cli.py` → `cw` |
| 参考采购 Agent | `examples/procurement_agent.py` |
| 评测体系 | `eval/`（任务集、语料生成、轨迹播放、6 方案、裁判、指标、缓存指纹、采样、流水线成本） |
| 四阶段报告 | `docs/reports/`（w1-baseline / w2-midterm / w3-compiler-trust / w4-final） |
| 设计文档 | `docs/design.md`、`docs/spec.md`、`docs/papers/`、`docs/integration-durablerun.md` |
| README | 能力 / 快速开始 / 评测复现 / 诚实边界 |
| 测试 | 97 个用例（`uv run pytest`），pyright 0 错误 |

**Demo**：`cw demo`（三分钟脚本化演示）+ 参考 Agent（t04 约 2 分钟）。

## 7. 局限与后续方向

1. 单任务成本不占优（36.2k vs 4k）——需批量折叠 + 规模压力档位实验；
2. 单一模型；任务规模偏小（full 未触发窗口溢出）；
3. 信任门覆盖晋升路径，不拦截网页原文（v1 文档边界）；
4. v2 候选：批量折叠、完整 outbox/事务、DurableRun 代码级 adapter。
