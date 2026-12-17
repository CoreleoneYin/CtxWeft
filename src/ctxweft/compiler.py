"""Budget-aware Compiler：预算编译与 Manifest。

职责：硬约束优先 → 剩余预算贪心分配 → 输出 Prompt + Manifest；
pinned 溢出三态处理（结构化 + handle / 编译失败）。
（计划 W3 实现）
"""
