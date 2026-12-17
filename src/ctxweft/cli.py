"""cw CLI：inspect / expand / fold / compile / manifest / audit。

用法：
  cw inspect RUN --store PATH
  cw expand HANDLE --run RUN --store PATH [--level L2]
  cw fold UNIT --run RUN --store PATH [--level L2]   # 缺省按 Policy 映射
  cw compile RUN --store PATH [--goal G] [--budget N]
  cw manifest RUN --store PATH --last
  cw audit RUN --store PATH
"""

import click

from ctxweft.compiler import Compiler
from ctxweft.folder import Folder
from ctxweft.llm import LLM
from ctxweft.store import Store
from ctxweft.trust import TrustGate
from ctxweft.units import FoldLevel

_LEVELS = [lv.value for lv in FoldLevel]


@click.group()
def main() -> None:
    """CtxWeft CLI."""


@main.command()
@click.argument("run_id")
@click.option("--store", "store_path", default=":memory:", help="SQLite 路径")
def inspect(run_id: str, store_path: str) -> None:
    """列出 run 的 unit、视图与 token 占用。"""
    s = Store(store_path)
    try:
        units = s.list_units(run_id)
        if not units:
            click.echo("(empty)")
            return
        for u in units:
            views = s.list_views(u.id)
            click.echo(
                f"{u.id}  {u.type.value:<16} pinned={int(u.pinned)}  tokens={u.token_count}"
            )
            for v in views:
                click.echo(f"    |- {v.level.value:<6} tokens={v.tokens}  {v.content_ref}")
        click.echo(
            f"---\nunits={len(units)}  "
            f"unit_tokens={sum(u.token_count for u in units)}"
        )
    finally:
        s.close()


@main.command()
@click.argument("handle")
@click.option("--run", "run_id", required=True, help="run id（最小权限校验）")
@click.option("--store", "store_path", default=":memory:", help="SQLite 路径")
@click.option("--level", default="L0", type=click.Choice(_LEVELS), help="默认原文")
def expand(handle: str, run_id: str, store_path: str, level: str) -> None:
    """按 handle 展开内容。"""
    s = Store(store_path)
    try:
        text = Folder(s).expand(handle, run_id, FoldLevel(level))
        click.echo(text)
    finally:
        s.close()


@main.command()
@click.argument("unit_id")
@click.option("--run", "run_id", required=True, help="run id")
@click.option("--store", "store_path", default=":memory:", help="SQLite 路径")
@click.option("--level", default=None, type=click.Choice(_LEVELS), help="默认按 Policy 映射")
def fold(unit_id: str, run_id: str, store_path: str, level: str | None) -> None:
    """为 unit 生成折叠视图（L1/L2/LQ 需要 LLM 配置）。"""
    s = Store(store_path)
    try:
        unit = s.get_unit(unit_id)
        if unit is None or unit.run_id != run_id:
            raise click.ClickException(
                f"unknown unit {unit_id!r} for run {run_id!r}"
            )
        folder = Folder(s, llm=LLM())
        if level is None:
            v = folder.fold_unit_by_policy(unit_id)
        else:
            v = folder.fold(unit_id, FoldLevel(level))
        click.echo(f"{v.level.value} view: {v.content_ref}  tokens={v.tokens}")
    finally:
        s.close()


@main.command()
@click.argument("run_id")
@click.option("--store", "store_path", default=":memory:", help="SQLite 路径")
@click.option("--goal", default="", help="编译目标（写入 Manifest 供审计）")
@click.option("--budget", "budget_tokens", type=int, default=4000, help="token 预算")
def compile(run_id: str, store_path: str, goal: str, budget_tokens: int) -> None:
    """预算编译：输出编译消息块与 Manifest 摘要。"""
    s = Store(store_path)
    try:
        compiler = Compiler(s, Folder(s, llm=LLM()))
        result = compiler.compile(run_id, goal=goal, budget_tokens=budget_tokens)
        click.echo(f"ok={result.ok}  used={result.tokens}/{budget_tokens}")
        for m in result.messages:
            click.echo("----")
            click.echo(m)
        click.echo("==== Manifest ====")
        click.echo(result.manifest.model_dump_json(indent=2))
    finally:
        s.close()


@main.command()
@click.argument("run_id")
@click.option("--store", "store_path", default=":memory:", help="SQLite 路径")
@click.option("--last", is_flag=True, default=True, help="最近一次（v1 仅支持 --last）")
def manifest(run_id: str, store_path: str, last: bool) -> None:
    """查看最近一次编译的 Manifest。"""
    s = Store(store_path)
    try:
        m = s.last_manifest(run_id)
        if m is None:
            click.echo("(no manifest)")
            return
        click.echo(m.model_dump_json(indent=2))
    finally:
        s.close()


@main.command()
@click.argument("run_id")
@click.option("--store", "store_path", default=":memory:", help="SQLite 路径")
def audit(run_id: str, store_path: str) -> None:
    """列出 run 的记忆晋升审计记录。"""
    s = Store(store_path)
    try:
        records = TrustGate(s).audit(run_id)
        if not records:
            click.echo("(no audit records)")
            return
        for r in records:
            click.echo(
                f"#{r['event_seq']} {r['status']:<12} authority={r['authority']:<13} "
                f"instruction_like={r.get('instruction_like', False)}"
            )
    finally:
        s.close()


if __name__ == "__main__":
    main()
