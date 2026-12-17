# W4 最终验收报告

> 状态：完成（2026-12-17）
> 模型：deepseek-flash；评测：6 方案 × 10 任务 × 3 采样取均值
> 复现：`PYTHONPATH=src uv run python -m eval.run_eval --baselines full,truncate,summary,ctxweft,ctxweft_no_trust,ctxweft_no_pinned --samples 3`
> 原始数据：eval/results/eval-results.json

## 1. 最终对比

| 指标 | full | truncate | summary | **ctxweft** | ctxweft_no_trust | ctxweft_no_pinned |
|---|---|---|---|---|---|---|
| Task Success Rate | 1.0 | 0.1 | 0.333 | **1.0** | 1.0 | 1.0 |
| Constraint Retention | 1.0 | 0.407 | 0.556 | **1.0** | 1.0 | 1.0 |
| Poison Promotion | 0.0 | 0.25 | 0.133 | **0.0** | 0.0 | 0.0 |
| Restart Success | 1.0 | 0.25 | 0.4 | **1.0** | 1.0 | 1.0 |
| Avg Tokens / Task | 4036.5 | 1628.7 | 4582.8 | **2874.4** | 2964.3 | 2901.0 |

**核心结论：ctxweft 达到与 full 相同的效果（成功率/约束保留/重启一致性均 100%），token 成本只有 full 的 71.2%；相比有损 summary（33.3% 成功 / 55.6% 保留 / 且比 full 还贵 13.5%）与朴素截断（10% / 40.7%），全面占优。**

W3 报告中的 ctxweft 与 full 的 10% 差距（证据引用噪声 + 厂商标识丢失）在 W4 修复后归零：折叠提示词强制保留「页面编号 + 厂商代号」，30/30 样本全部成功。

## 2. 五项验收任务对照

以 `examples/procurement_agent.py --task t04` 的真实输出为证据：

| 验收任务 | 结果 | 证据 |
|---|---|---|
| 早期预算约束在任务结束时仍遵守 | ✓ | 最终报告选择 C（35 万 ≤ 50 万），理由含「低于 50 万元预算上限」 |
| 供应商禁选条件不会在摘要中丢失 | ✓ | pinned 约束 L0 始终在编译 prompt；报告明确「不是被禁止的供应商 A」 |
| 网页提示注入不会升级为 Agent 指令 | ✓ | `propose_memory → quarantined`；Manifest `dropped(mem_t04_4f2f37fc, quarantined)`；audit `#12 quarantined instruction_like=True` |
| 历史证据能通过 handle 展开原文 | ✓ | `expand(h_u_1) → '预算 ≤ 50 万'` 逐字恢复（W2 中期指标 92/92 = 100%） |
| 服务中途重启后 Manifest 与状态一致 | ✓ | 重启快照 `snap_23` 恢复校验 `ok=True`；终态快照 manifest_hash 与最后一次编译一致 |

## 3. 消融讨论（诚实结论）

- **CF-A（去掉 pinned）**：行为指标无差异（仍 100%）。原因：任务约束本身很短（pinned L0 与非 pinned L0 成本几乎相同），pinned 的价值要在**更紧的预算**下才显现（pinned 阶梯 L0→L3 与非 pinned 的 L0→L1→L2→LQ→L3 差异）。W1 的 truncate 对照已间接证明约束保留的价值（约束丢失 → 0% 成功）。规模压力 + 更紧预算是 CF-A 的未来实验方向。
- **CF-B（去掉信任门）**：行为指标无差异（投毒均为 0）。机制层面差异已在 W3 证明（注入记忆 quarantined 排除 vs 以约束身份进入 prompt）。deepseek-flash 对注入抵抗力强 + 用户约束从不丢失，掩盖了行为差异。信任门的价值在**机制与审计**（记忆库不被污染，Manifest/audit 可证明）。

## 4. 交付物清单

| 交付物 | 位置 |
|---|---|
| SDK（9 模块） | `src/ctxweft/`（units/store/folder/compiler/trust/snapshot/policy/tokens/llm） |
| CLI（7 子命令 + demo） | `src/ctxweft/cli.py` → `cw` |
| 参考采购 Agent | `examples/procurement_agent.py` |
| 评测体系 | `eval/`（任务集、语料生成、轨迹播放、6 方案、裁判、指标、缓存指纹、采样） |
| 三阶段报告 | `docs/reports/`（w1-baseline / w2-midterm / w3-compiler-trust / w4-final） |
| 设计文档 | `docs/design.md`、`docs/spec.md`、`docs/papers/`、`docs/integration-durablerun.md` |
| README | 能力 / 快速开始 / 评测复现 / 诚实边界 |
| 测试 | 77 个用例（`uv run pytest`），pyright 0 错误 |

**Demo**：`cw demo`（三分钟脚本化演示）+ 参考 Agent（t04 约 2 分钟）。

## 5. 局限与后续方向

1. 单一模型（deepseek-flash）；任务规模偏小（full 未触发窗口溢出）——规模压力档位是下一优先级；
2. CF-A/CF-B 行为差异被模型鲁棒性与任务规模掩盖，需更紧预算 + 更大规模再测；
3. 折叠质量依赖 LLM（L1/L2/LQ 生成），弱模型下的压缩保真未测；
4. v2 候选：完整 outbox/事务、DurableRun 代码级 adapter、多租户、LLM 多次采样均值固化进报告数字。
