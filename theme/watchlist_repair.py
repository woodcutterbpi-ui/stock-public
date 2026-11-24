"""修复「默认分组」名称乱码。

旧版 db_schema.sql 未声明 utf8mb4，客户端按 latin1 解析建库种子时会把
「默认分组」写成 ``é»˜è®¤åˆ†ç»„``。本脚本默认 dry-run，``--apply`` 才写库。
"""
from __future__ import annotations

import argparse
import sys

import db_store

TARGET = "默认分组"


def _decode_garbled(name: str) -> str | None:
    try:
        fixed = name.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return None
    return fixed if fixed == TARGET else None


def main() -> int:
    parser = argparse.ArgumentParser(description="检查/修复默认分组名称乱码")
    parser.add_argument(
        "--apply", action="store_true", help="写入修复结果（默认只检查）"
    )
    args = parser.parse_args()
    with db_store.transaction() as cur:
        cur.execute(
            "SELECT id, name FROM watch_group WHERE is_default = 1 ORDER BY id LIMIT 1"
        )
        row = cur.fetchone()
        if not row:
            print("未找到默认分组（is_default=1），请在管理端「我的自选 → 管理分组」创建")
            return 1
        group_id = row["id"]
        name = row["name"]
        if name == TARGET:
            print(f"默认分组名称正常：id={group_id} name={name!r}")
            return 0
        fixed = _decode_garbled(name)
        if not fixed:
            print(f"默认分组名称异常但无法自动修复：id={group_id} name={name!r}")
            print("请在管理端「我的自选 → 管理分组」手动重命名为「默认分组」")
            return 1
        print(f"检测到乱码：id={group_id} {name!r} -> {fixed!r}")
        if not args.apply:
            print("dry-run：未写库；确认无误后加 --apply 执行修复")
            return 0
        cur.execute("UPDATE watch_group SET name = %s WHERE id = %s", (fixed, group_id))
        print(f"已修复：id={group_id} name={fixed!r}")
        return 0


if __name__ == "__main__":
    sys.exit(main())
