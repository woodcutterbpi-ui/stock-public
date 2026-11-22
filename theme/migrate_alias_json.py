#!/usr/bin/env python3
"""把题材别名表从「一行一个别名」迁移为「一行一个题材 + aliases JSON」。

旧结构：theme_alias(version_id, theme, parent, alias, theme_order, alias_order)
新结构：theme_alias(version_id, theme, parent, aliases JSON, theme_order)

幂等：检测到 aliases 列已存在即退出。迁移前把旧表改名为 *_bak_<时间戳>，
验证通过后再手动 DROP。

用法：
    python3 migrate_alias_json.py            # 执行迁移
    python3 migrate_alias_json.py --dry-run  # 只统计，不改库
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime

import pymysql

import db_store

THEME_ALIAS_DDL = """
CREATE TABLE {name} (
  {version_column}theme VARCHAR(64) NOT NULL,
  parent VARCHAR(64) NULL DEFAULT NULL,
  aliases JSON NOT NULL,
  theme_order INT NOT NULL DEFAULT 0,
  {primary_key},
  {indexes}
) ENGINE=InnoDB
"""


def _column_exists(cur, table: str, column: str) -> bool:
    cur.execute(
        "SELECT COUNT(*) AS n FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s AND COLUMN_NAME = %s",
        (table, column),
    )
    return int(cur.fetchone()["n"]) > 0


def _table_exists(cur, table: str) -> bool:
    cur.execute(
        "SELECT COUNT(*) AS n FROM information_schema.TABLES "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s",
        (table,),
    )
    return int(cur.fetchone()["n"]) > 0


def _create_v2(cur, name: str, versioned: bool) -> None:
    if versioned:
        sql = THEME_ALIAS_DDL.format(
            name=name,
            version_column="version_id CHAR(8) NOT NULL,\n  ",
            primary_key="PRIMARY KEY (version_id, theme)",
            indexes="KEY idx_version (version_id),\n  KEY idx_version_parent (version_id, parent)",
        )
    else:
        sql = THEME_ALIAS_DDL.format(
            name=name,
            version_column="",
            primary_key="PRIMARY KEY (theme)",
            indexes="KEY idx_parent (parent)",
        )
    cur.execute(sql)


def _load_groups(cur, table: str, versioned: bool) -> dict:
    """读旧表并按 (version_id, theme) 聚合成 {key: {parent, theme_order, aliases}}。"""
    if versioned:
        cur.execute(
            f"SELECT version_id, theme, parent, alias, theme_order, alias_order "
            f"FROM {table} ORDER BY version_id, theme_order, theme, alias_order, alias"
        )
        key_fields = ("version_id", "theme")
    else:
        cur.execute(
            f"SELECT theme, parent, alias, theme_order, alias_order "
            f"FROM {table} ORDER BY theme_order, theme, alias_order, alias"
        )
        key_fields = ("theme",)

    groups: dict = {}
    for row in cur.fetchall():
        key = tuple(row[field] for field in key_fields)
        group = groups.get(key)
        if group is None:
            group = {
                "parent": row["parent"],
                "theme_order": int(row["theme_order"]),
                "aliases": [],
            }
            groups[key] = group
        if row["alias"] not in group["aliases"]:
            group["aliases"].append(row["alias"])
    return groups


def _insert_v2(cur, table: str, groups: dict, versioned: bool) -> None:
    if versioned:
        rows = [
            (
                *key,
                group["parent"],
                json.dumps(group["aliases"], ensure_ascii=False),
                group["theme_order"],
            )
            for key, group in groups.items()
        ]
        cur.executemany(
            f"INSERT INTO {table} (version_id, theme, parent, aliases, theme_order) "
            "VALUES (%s, %s, %s, %s, %s)",
            rows,
        )
    else:
        rows = [
            (
                *key,
                group["parent"],
                json.dumps(group["aliases"], ensure_ascii=False),
                group["theme_order"],
            )
            for key, group in groups.items()
        ]
        cur.executemany(
            f"INSERT INTO {table} (theme, parent, aliases, theme_order) "
            "VALUES (%s, %s, %s, %s)",
            rows,
        )


def _migrate_one(cur, old: str, versioned: bool, stamp: str, dry_run: bool) -> tuple:
    groups = _load_groups(cur, old, versioned)
    theme_count = len(groups)
    alias_count = sum(len(group["aliases"]) for group in groups.values())
    if dry_run:
        return theme_count, alias_count

    new = f"{old}_v2"
    cur.execute(f"DROP TABLE IF EXISTS {new}")
    _create_v2(cur, new, versioned)
    _insert_v2(cur, new, groups, versioned)
    cur.execute(f"RENAME TABLE {old} TO {old}_bak_{stamp}, {new} TO {old}")
    return theme_count, alias_count


def main() -> None:
    parser = argparse.ArgumentParser(description="题材别名表 JSON 化迁移")
    parser.add_argument("--dry-run", action="store_true", help="只统计，不改库")
    args = parser.parse_args()

    conn = db_store.connection(autocommit=True)
    cur = conn.cursor(pymysql.cursors.DictCursor)
    try:
        if not _table_exists(cur, "theme_alias"):
            print("未找到 theme_alias 表，无需迁移")
            return
        if _column_exists(cur, "theme_alias", "aliases") and _column_exists(
            cur, "root_theme_alias", "aliases"
        ):
            print("已是 JSON 结构，无需迁移")
            return

        stamp = datetime.now().strftime("%Y%m%d%H%M%S")
        targets = []
        if not _column_exists(cur, "theme_alias", "aliases"):
            targets.append(("theme_alias", True))
        if not _column_exists(cur, "root_theme_alias", "aliases"):
            targets.append(("root_theme_alias", False))

        for old, versioned in targets:
            themes, aliases = _migrate_one(cur, old, versioned, stamp, args.dry_run)
            action = "将迁移" if args.dry_run else "已迁移"
            print(f"{action} {old}：{themes} 个题材｜{aliases} 个别名")
        if not args.dry_run:
            print(f"旧表已保留为 *_bak_{stamp}，验证无误后可手动 DROP")
    finally:
        cur.close()
        conn.close()


if __name__ == "__main__":
    main()
