#!/usr/bin/env python3
"""题材配置版本管理（legacy）：按生效日期把 theme/*.json 冻结为 MySQL 配置版本。

公开仓不再提供 theme/*.json；正常配置以 MySQL 为准，通过管理端编辑。
"""
import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import db_store

BASE_DIR = Path(__file__).resolve().parent
CONFIG_FILENAMES = ("theme_aliases.json", "stock_theme_manual.json", "stock_theme_exclude.json")


def fail(message: str) -> None:
    print(message, file=sys.stderr)
    raise SystemExit(1)


def validate_date(value: str) -> str:
    try:
        datetime.strptime(value, "%Y%m%d")
    except ValueError:
        fail(f"日期格式应为 YYYYMMDD：{value}")
    return value


def validate_config(name: str, data: object, label: str) -> dict:
    if not isinstance(data, dict):
        fail(f"{label} 顶层必须是 JSON 对象")
    for key, value in data.items():
        if name == CONFIG_FILENAMES[0]:
            if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
                fail(f"{label} 中 {key} 的别名必须是字符串列表")
        elif not isinstance(value, str) and not (
            isinstance(value, list) and all(isinstance(item, str) for item in value)
        ):
            fail(f"{label} 中 {key} 的值必须是字符串或字符串列表")
    return data


def read_config(directory: Path, name: str) -> dict:
    path = directory / name
    if not path.is_file():
        fail(f"缺少配置文件 {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        fail(f"{path} 不是合法 JSON：{exc}")
    return validate_config(name, data, str(path))


def _normalize_map(raw: dict) -> dict:
    result = {}
    for key, value in raw.items():
        values = [value] if isinstance(value, str) else list(value)
        cleaned = [str(item).strip() for item in values if str(item).strip()]
        if cleaned:
            result[str(key).strip()] = cleaned
    return result


def cmd_snapshot(args) -> None:
    date = validate_date(args.date or datetime.now().strftime("%Y%m%d"))
    source = Path(args.source_dir).resolve() if args.source_dir else BASE_DIR
    configs = {name: read_config(source, name) for name in CONFIG_FILENAMES}
    aliases = configs[CONFIG_FILENAMES[0]]
    manual = _normalize_map(configs[CONFIG_FILENAMES[1]])
    excludes = _normalize_map(configs[CONFIG_FILENAMES[2]])
    try:
        with db_store.transaction() as cur:
            source_version = db_store.resolve_version_cur(cur, date)
            root_aliases = db_store.read_version_configs_cur(cur, "root")[0]
            root_parents = db_store.read_version_parents_cur(cur, "root")
            # Hierarchy is API-managed (JSON 不承载父子关系)：子板块及其别名从
            # root 继承，避免快照把 API 新增的子板块降级成一级题材或丢掉。
            for theme, values in root_aliases.items():
                if theme in root_parents:
                    aliases.setdefault(theme, values)
            parents = {
                theme: root_parents[theme]
                for theme in aliases
                if theme in root_parents
            }
            missing_in_json = [
                theme
                for theme in root_aliases
                if theme not in aliases and theme not in root_parents
            ]
            if missing_in_json and not args.force:
                fail(
                    "根配置中存在 JSON 未包含的题材（可能由 API 新增）："
                    + "、".join(missing_in_json)
                    + "。MySQL 是当前配置的权威来源；如确认要用 JSON 重建该版本，请加 --force"
                )
            db_store.replace_version_configs(
                cur,
                date,
                aliases,
                manual,
                excludes,
                note=f"snapshot from {source}",
                parents=parents,
            )
            # Same-day re-runs keep the existing flag rows; a new version
            # inherits the flags effective just before it.
            if source_version != date:
                db_store.copy_version_flags(cur, source_version, date)
    except db_store.ConfigError as exc:
        fail(str(exc))
    print(
        f"已冻结配置版本 {date}：题材 {len(aliases)} 个｜手工 {len(manual)} 只｜排除 {len(excludes)} 只"
    )


def cmd_list(_args) -> None:
    try:
        versions = db_store.list_versions()
    except db_store.ConfigError as exc:
        fail(str(exc))
    if not versions:
        print("尚无配置版本，解析将回退到根配置")
        return
    for index, item in enumerate(versions):
        if index + 1 < len(versions):
            range_text = f"{item['version']} 起，下一版本 {versions[index + 1]['version']}"
        else:
            range_text = f"{item['version']} 起（最新版本）"
        print(
            f"{item['version']}  {range_text}"
            f"｜题材 {item['themes']}｜手工 {item['manual']}｜排除 {item['exclude']}"
            f"｜停用 {item.get('disabled', 0)}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="题材配置版本管理")
    sub = parser.add_subparsers(dest="command", required=True)

    snap = sub.add_parser("snapshot", help="冻结当前配置为指定生效日期；同日重复执行会覆盖为最新")
    snap.add_argument("--date", default="", help="生效日期 YYYYMMDD，默认今天")
    snap.add_argument("--source-dir", default="", help="配置来源目录，默认 theme/ 根目录")
    snap.add_argument(
        "--force",
        action="store_true",
        help="即使 JSON 缺少根配置中的题材（如 API 新增）也强制用 JSON 重建",
    )
    snap.set_defaults(func=cmd_snapshot)

    listing = sub.add_parser("list", help="列出已有配置版本")
    listing.set_defaults(func=cmd_list)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
