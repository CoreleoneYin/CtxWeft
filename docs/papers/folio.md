# Folio 精读笔记

> **Folio: Recoverable Multi-Resolution Context Folding for Long-Horizon Language Agents**
> arXiv:2611.16627 [cs.AI]，2026-11-12 提交。作者 14 人，主体来自 Baidu + 北京邮电大学。
> 13 页、6 图 5 表。第三方评测（cere-bro / 龙虾智能体等）已有转述，无第三方复现。

## TL;DR

运行时同步维护三层互相关联的视图；上下文满时**折叠 = 在已存在的视图之间做选择（程序化、无模型调用、不重写）**；同一组 handle 贯穿记录、折叠与恢复；折叠触发对「落地形态」定价（landing point），而非只决定何时压。

## 核心机制

### 三层视图（执行期记录，非压缩时生成）

| 层 | 内容 | 谁写、何时 |
|---|---|---|
| L1 | 几行轮次笔记（turn note） | 模型在**普通回复中顺带写**，不是单独的摘要请求 |
| L2 | 事件清单（event manifest）：每次调用/回复/轮次 | **运行时写** |
| L3 | 原始记录（source records）：捕获的事件日志原文 | 运行时捕获 |

### Handle 与可恢复契约

- 每个调用有**一个 handle**（如 `t3.12`），跨层、跨折叠始终有效。
- 可恢复契约（recoverability contract）三条性质：
  1. **retention**：折叠不删除源记录；
  2. **resolution**：handle 始终解析到同一记录；
  3. **exact read**：通过 handle 读回原文，或明确报告只有截断副本。

### 折叠（Fold）：视图选择而非重写

- 运行时程序化折叠：较旧轮次选更粗视图；open turn 保留最早的小结果与最新结果**逐字**。
- 「never re-renders an already sent line at a richer level」——已发送过的内容不会以更细粒度重新渲染（保证缓存友好、不重复计费）。
- 折叠打印指向 L2/L3 的 handle，供恢复工具使用。

### 恢复（Recover）：三个共享 handle 的操作

- **scan**：有界页读取源内容片段（bounded read）；
- **ctx**：在文件中对其全文做计算；
- **dossier**：把发现持久化，**跨折叠保留**。

### 触发定价（Landing-Priced Trigger）

- 折叠后落地形态 `S = B + L + D`：稳定前缀（system prompt 等）+ 保留的布局预算 + dossier。
- 触发条件对**保留多少**显式定价，既不需要固定折叠间隔，也不假设线性增长——这是对 cache-aware trigger（把压缩结果大小当既定事实）的直接补缺。
- 成本模型分四类 token（cached / uncached / cache-creation / output）分别计价；折叠会打断 cached prefix。

## 评测与结果

- 75 个 LOCA-bench 任务（5 × 15-task sessions），统一 DeepSeek-V4-Pro 后端：

| 系统 | 解题数 / 75 | 每任务耗时均值 |
|---|---|---|
| **Folio** | **66** | 10.2 min |
| 同 runtime + 模型自写压缩 | 54 | — |
| Claude Code | 59 | 16.3–21.0 |
| Codex | 57 | 同上 |
| SoL-Pi | 49 | 同上 |

- 成本：同 runtime 对比的 1/2.4；折叠中位耗时 **0.6s**（模型写压缩 101s）。
- 消融：去掉折叠里的 outline，折叠次数近翻倍、成本 +63%；landing budget sweep 显示保留量与折叠/恢复次数直接权衡。

## 安全视角（与 CtxWeft Trust Gate 相关）

- 论文明确点出：**模型自写的压缩摘要是对 Agent 自身未来上下文的一个写入通道**（write channel）。
- Folio 的 L2/L3 是**运行时写入**的，折叠后的上下文不是模型撰写的，因此封住了这条通道——这正是 CtxWeft Trust Gate 中 provenance 分离的论据来源。

## 局限

- 论文自述 + 第三方评述：
  - 单一 benchmark（LOCA-bench）+ 单一 backbone（DeepSeek-V4-Pro）；
  - 未测折叠后 prefix-cache 命中率（决定真实账单）；
  - 三层视图 + handle 索引的磁盘/索引开销未给出。

## 对 CtxWeft 的启示

**借鉴点**：

1. handle 贯穿 L0–L3 且跨折叠稳定 → 对应 CtxWeft 的 handle/expand 设计。
2. 折叠 = 选择已存在视图、永不重写 → 与 CtxWeft Immutable Store + Derived View 同构（原文只追加，折叠是派生视图）。
3. landing point 定价（S = B + L + D）→ CtxWeft Budget Compiler 的 pinned 溢出三态可借鉴「保留预算显式定价」思路。
4. 恢复三操作 scan/ctx/dossier → CtxWeft expand 可扩展为「有界读 + 全文计算 + 发现持久化」。
5. 运行时写视图避免模型撰写摘要的安全论据 → Trust Gate 的 provenance 设计依据。

**差异边界**：

- Folio 针对 coding agent 的调用/回复事件日志；CtxWeft 是 typed unit（constraint / decision / evidence / …）的通用 SDK，增加类型化治理。
- Folio 无类型、无优先级、无 pinned 语义、无预算排序（贪心分配）、无信任门 → CtxWeft 补这些。
- Folio 无 manifest 审计（为什么带/为什么丢）；CtxWeft 的 Manifest 是可解释性核心。

## 关联文献（Folio §6 提及，顺带记录）

| 工作 | 机制 | 备注 |
|---|---|---|
| HiAgent (Hu et al. 2025) | 每个完成的子目标写摘要，轨迹按需检索 | 分层可恢复记忆 |
| LCM (Ehrlich & Blackman 2026) | 模型写摘要构成 DAG，叶子指向原始消息 | 可恢复层次 |
| SoL-Pi (Liu et al. 2026) | 大工具输出归档到稳定 handle；Online Context Compact 以缓存成本决定压缩 | cache 经济模型 |
| Context Is Inventory (Cheng 2026) | 会话级 rent-or-buy：携带上下文花缓存读、重启花重建 | restart 成本模型 |
