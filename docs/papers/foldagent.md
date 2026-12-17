# FoldAgent 精读笔记

> **Scaling Long-Horizon LLM Agent via Context-Folding**
> arXiv:2510.11967 [cs.CL]，2025-10-13 提交。作者 Weiwei Sun、Miao Lu 等 7 人（ByteDance Seed）。
> 开源：https://github.com/sunnweiwei/FoldAgent（基于 verl 重实现；repo 标注 ICML'26）。

## TL;DR

把上下文折叠做成**两个工具调用**（`branch` / `return`）：进入子任务时开分支，子任务完成时折叠中间步骤、只留简洁结果摘要；并用强化学习（FoldGRPO + 过程奖励）**训练模型学会**何时分支、何时返回。评测上 active context 比 ReAct 小 10x 仍持平/更优。

## 核心机制：Context-Folding

- **branch**：模型调用 `branch` 工具，程序化进入子轨迹处理局部子任务。
- 分支内执行正常工具调用（搜索、读页等），中间步骤留在分支上下文中。
- **return**：子任务完成或无法继续时调用 `return(message)`，折叠该分支的全部中间步骤，只保留返回的简洁摘要；**KV-cache 回滚到分支点**，附上分支结果。
- 主线程（planning state）与分支（execution state）交替的规划-执行框架。
- 折叠只发生在子任务边界（完成/中止），只有一种折叠类型：移除中间步骤、保留摘要。

## 训练：FoldGRPO

- 端到端 RL（RLVR 路线）+ **密集 token 级过程奖励**：
  - **Unfolded Token Penalty**：鼓励把繁重操作放进分支内（未折叠的 token 受罚）；
  - **Out-scope Penalty**：分支必须专注本子任务；
  - **Failure Penalty**：失败惩罚；
- 外加稀疏的最终二元结果奖励（任务成功/失败）。
- 训练数据：基线 agent 轨迹 rollout（如 SWE-Bench 上 8 次回放、保留成功率在特定范围的实例），不需要逐步黄金折叠标签。

## 评测与结果

- 任务：Deep Research（BrowseComp / BrowseComp-Plus，easy/medium/hard 三档）与 SWE-Bench Verified。
- 折叠 agent 与 ReAct 基线**持平或更优**，同时 **active context 小 10x**；显著优于 summarization-based 上下文管理。
- 压缩率 >90%：主轨迹约 47k → 8k tokens。
- 开源评测支持 `workflow=search_branch`（折叠）/ `search`（ReAct）/ `search --enable_summary`（摘要）三模式对比，可用 gpt-5-nano 或本地 vLLM 模型跑。

## 局限

- 折叠行为是**训练进模型**的：需要 FoldGRPO 训练专属模型，无法用于任意现成模型/已有 harness。
- 折叠粒度只有「子任务分支」一种；无分辨率层级、无按类型处理。
- 无约束保留语义（没有 pinned）、无信任边界、无审计/manifest。

## 对 CtxWeft 的启示

**借鉴点**：

1. **子任务边界折叠**：在任务边界折叠而非定时压缩——CtxWeft 的 fold 触发策略可参考 turn/子任务边界。
2. **分支只留结果**：对应 CtxWeft 的 `decision` / `negative_result` unit 语义（中间过程折叠、结论保留）。
3. 过程奖励中「Unfolded Token Penalty」的思路 → CtxWeft 评测任务设计时，可把「重操作是否放进分支」作为行为指标参照。

**差异边界**：

- FoldAgent 改变模型（RL 训练专属折叠行为）；**CtxWeft 是模型无关的 SDK / harness 层**，规则 + Policy 驱动，可嵌入任意 harness。
- FoldAgent 折叠粒度 = 子任务分支；CtxWeft 折叠粒度 = typed unit 的多分辨率视图（L0–L3）。
- FoldAgent 无 pinned 语义、无 trust gate、无 manifest 审计、无预算编译排序。

## 顺带记录：AgentFold（阿里，未开源）

> arXiv:2510.24699，作为对照阅读。

- 每个中间步骤输出显式**折叠指令**，双尺度：**粒度浓缩**（压缩最新单个交互）+ **深度整合**（融合多个先前摘要 + 最新交互，抽象掉整个子任务）。
- 上下文四段式：用户问题 + 工具 + 多尺度状态摘要（长期记忆）+ 最新交互（工作记忆）。
- 训练：SFT + Fold-Generator（LLM 生成轨迹 + 拒绝采样过滤）。
- 效果：100 轮交互后上下文约 7k tokens，亚线性增长，可扩展到 256/500 轮。
- 未开源；SFT 依赖逐步黄金折叠标签，数据构建成本高。
