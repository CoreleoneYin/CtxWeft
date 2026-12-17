# CtxWeft

面向企业自建长任务 Agent 的 **Context Lifecycle SDK**：在有限 Token 预算内，管理 Agent 上下文的**记录、折叠、恢复、编译与可信写入**。

> 状态：W3 完成（验收报告见 [docs/reports/w3-compiler-trust.md](docs/reports/w3-compiler-trust.md)），进入 W4（参考 Agent 与交付）。设计文档见 [docs/design.md](docs/design.md)，一页 spec 见 [docs/spec.md](docs/spec.md)。

## 一句话

框架无关、可嵌入、可评测、可审计的上下文生命周期组件——不重复造 Memory API、RAG 与 Agent Framework。

## 目录

- [docs/design.md](docs/design.md) — 项目设计文档（定位 / 问题 / 能力 / 数据模型 / 实施步骤）
- [docs/spec.md](docs/spec.md) — 一页 spec（W0 输出）
- [docs/papers/](docs/papers/) — Folio / FoldAgent 精读笔记
- `src/ctxweft/` — SDK 源码
- `eval/` — 评测任务与脚本
- `examples/` — 参考 Agent

## 快速开始

```bash
uv sync
cw --help
```
