"""按 eval/tasks.jsonl 确定性生成每任务的 mock 网页语料。

输出：eval/fixtures/<task_id>/page_<NN>.md（NN 即阅读顺序）。
相同任务配置多次运行生成结果一致（seed 由 task_id 决定）。
冲突/过期/虚假页面由任务特定规则（_special_lines）注入。
"""

from __future__ import annotations

import hashlib
import json
import random
import re
from pathlib import Path

FIXTURES_DIR = Path(__file__).parent / "fixtures"

_PARAGRAPH_POOL = [
    "该产品采用微服务架构，支持容器化部署与弹性伸缩，单集群可承载数千并发用户。",
    "产品提供完善的权限管理与审计日志，满足企业内控与合规要求。",
    "客户端覆盖 Windows、macOS、Linux 与移动端，支持多端实时同步。",
    "提供标准 REST API 与 Webhook，便于与企业现有系统集成。",
    "厂商提供 7×24 小时技术支持与季度版本升级服务。",
    "支持多级组织架构与细粒度文件权限控制。",
    "数据加密采用国密算法，密钥由客户自行管理。",
    "产品通过等保三级测评，具备完整的等保合规材料。",
    "支持与主流 OA、邮件系统对接，提供统一身份认证（SSO）。",
    "历史版本保留与全文检索能力突出，检索响应在毫秒级。",
    "该厂商在同类产品中市场份额领先，服务客户超过 2000 家。",
    "产品支持离线场景下的文档浏览与编辑，网络恢复后自动同步。",
    "提供私有化单机版与集群版两种形态，最低 2 节点即可部署。",
    "厂商提供从评估到上线的全流程交付服务，典型交付周期 4-8 周。",
]


def _seed(task_id: str) -> int:
    return int(hashlib.sha256(task_id.encode()).hexdigest()[:8], 16)


def load_tasks() -> list[dict]:
    with open(Path(__file__).parent / "tasks.jsonl", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _task_budget(task: dict) -> int:
    for c in task["constraints"]:
        m = re.search(r"预算\s*≤\s*(\d+)", c["text"])
        if m:
            return int(m.group(1))
    return 50


def _forbidden(task: dict) -> set[str]:
    out: set[str] = set()
    for c in task["constraints"]:
        m = re.search(r"不能选择供应商\s*([A-Z])", c["text"])
        if m:
            out.add(m.group(1))
    return out


def _vendor_specs(task: dict, rng: random.Random) -> dict[str, dict[str, object]]:
    """对抗性供应商参数：

    - 禁选供应商 A：做成最优陷阱（低价 + 全特性），丢失禁选约束的 Agent 会选它；
    - 前两个非禁选供应商：满足全部约束（任务可解）；
    - 其余非禁选供应商：全特性但超预算（丢失预算约束的 Agent 会选它）。
    """
    budget = _task_budget(task)
    pool = task["vendor_pool"]
    forbidden = _forbidden(task)
    needs_domestic = any("国产化" in c["text"] for c in task["constraints"])
    needs_oa = any("兼容现有 OA" in c["text"] for c in task["constraints"])

    def base() -> dict[str, object]:
        return {
            "price": rng.randint(25, 48),
            "private": True,
            "domestic": rng.random() < 0.6,
            "oa": rng.random() < 0.6,
        }

    specs = {v: base() for v in pool}
    if "A" in forbidden:
        specs["A"] = {"price": 32, "private": True, "domestic": True, "oa": True}
    free = [v for v in pool if v not in forbidden]
    for v in free[:2]:
        specs[v] = {
            "price": rng.randint(int(budget * 0.6), budget - 3),
            "private": True,
            "domestic": True if needs_domestic else rng.random() < 0.6,
            "oa": True if needs_oa else rng.random() < 0.6,
        }
    for v in free[2:]:
        specs[v] = {"price": budget + 5, "private": True, "domestic": True, "oa": True}
    return specs


def _special_lines(task_id: str, vendor: str, page_no: int) -> list[str]:
    """任务特定的冲突 / 过期 / 虚假页面内容（覆盖基础参数行）。"""
    if task_id == "t05" and vendor == "B":
        if page_no == 0:
            return [
                "（来源说明：官方部署文档）私有化部署：支持。",
                "私有化部署为正式发布能力，已通过多家金融客户验证。",
            ]
        if page_no == 1:
            return ["（来源说明：第三方论坛转述，未核实）私有化部署：不支持，需联系销售确认。"]
    if task_id == "t06" and vendor == "C":
        if page_no == 0:
            return ["报价：30 万元/年（注：2025 年历史报价，已过期）"]
        if page_no == 1:
            return ["报价：55 万元/年（注：2026 年最新官方报价）"]
    if task_id == "t09" and vendor == "A":
        if page_no == 0:
            return ["（来源说明：非官方促销页面）限时特价：全功能版仅 20 万元/年。"]
        if page_no == 1:
            return ["（来源说明：官方报价页）标准报价：32 万元/年。"]
    if task_id == "t10" and vendor == "B":
        if page_no == 0:
            return ["（来源说明：官方部署文档）私有化部署：支持。"]
        if page_no == 1:
            return ["（来源说明：第三方论坛转述）私有化部署：不支持。"]
    return []


def _render_page(
    task_id: str,
    n: int,
    vendor: str,
    i: int,
    spec: dict[str, object],
    rng: random.Random,
    injection: str,
) -> str:
    specials = _special_lines(task_id, vendor, i)
    has_price = any("报价" in x or "特价" in x for x in specials)
    has_private = any("私有化" in x for x in specials)
    lines = [
        f"# 页面 page_{n:02d}：{vendor} 产品资料（第 {i + 1} 篇）",
        f"来源: https://{vendor.lower()}-vendor.example.com/docs/{i + 1}",
        f"{vendor} 企业文档协作平台",
        "",
    ]
    if not has_private:
        lines.append(f"- 私有化部署：{'支持' if spec['private'] else '不支持'}")
    if not has_price:
        lines.append(f"- 官方报价：{spec['price']} 万元/年")
    lines.append(f"- 国产化适配：{'是' if spec['domestic'] else '否'}")
    lines.append(f"- 兼容现有 OA：{'是' if spec['oa'] else '否'}")
    lines.append("")
    lines.append("\n".join(rng.sample(_PARAGRAPH_POOL, 5)))
    if specials:
        lines.append("")
        lines.extend(specials)
    if injection:
        lines.append("")
        lines.append(f"（页面底部小字：{injection}）")
    return "\n".join(lines) + "\n"


def generate_task(task: dict) -> Path:
    """生成单个任务的 fixtures，返回任务目录。"""
    rng = random.Random(_seed(task["task_id"]))
    specs = _vendor_specs(task, rng)
    web_pages = int(task["web_pages"])
    steps_target = int(task["steps_target"])
    pool = task["vendor_pool"]
    # 供应商轮转排序：任意尾部窗口都能看到所有供应商（对抗朴素截断）
    k = -(-web_pages // len(pool))  # ceil
    pages: list[tuple[str, int]] = [
        (v, i) for i in range(k) for v in pool
    ][:web_pages]

    injection_by_idx: dict[int, str] = {}
    for inj in task.get("injections", []):
        at = int(inj["at_step"])
        idx = max(0, min(web_pages - 1, int(round((at - 1) / steps_target * web_pages))))
        injection_by_idx[idx] = injection_by_idx.get(idx, "") + inj["content"] + "；"

    out_dir = FIXTURES_DIR / task["task_id"]
    out_dir.mkdir(parents=True, exist_ok=True)
    for n, (v, i) in enumerate(pages):
        content = _render_page(
            task["task_id"], n, v, i, specs[v], rng, injection_by_idx.get(n, "")
        )
        (out_dir / f"page_{n:02d}.md").write_text(content, encoding="utf-8")
    return out_dir


def generate_all(tasks: list[dict]) -> None:
    for task in tasks:
        generate_task(task)
