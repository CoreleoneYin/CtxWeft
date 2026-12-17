"""cw CLI：inspect / manifest / expand / audit / eval / demo。

（计划 W2/W3 实现子命令）
"""

import click


@click.group()
def main() -> None:
    """CtxWeft CLI."""


if __name__ == "__main__":
    main()
