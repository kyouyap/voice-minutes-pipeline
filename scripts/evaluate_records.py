#!/usr/bin/env python3
"""廃止された独自生成の評価入口。新方式は精度評価の対象外。"""


def main() -> None:
    """旧生成の実行を拒否し、評価未実施を明示する。"""
    raise SystemExit("独自生成の評価経路は廃止済みです。Minutesの精度評価は未実施です。")


if __name__ == "__main__":
    main()
