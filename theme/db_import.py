#!/usr/bin/env python3
"""Import configs and daily CSVs into MySQL (legacy one-off migration, overwrite mode).

Requires theme/*.json and theme/data/*.csv, which are not shipped in the public
repo. Normal theme config is stored in MySQL and edited through the admin UI.

Each config version and each trading day is written in a single transaction.
No foreign keys: child rows are deleted before the parent row is rewritten.
"""
import argparse
import csv
import json
import os
import re
import sys
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import pymysql

import strongest_theme as st

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DEFAULT_ENV_FILE = "/etc/stock-theme-db.env"
ENV_CANDIDATES = (
    BASE_DIR.parent / ".env",
    BASE_DIR / ".env",
    Path(DEFAULT_ENV_FILE),
)

DAILY_TABLES = (
    "daily_stock",
    "daily_stock_concept",
    "daily_stock_theme",
    "daily_theme_ranking",
    "daily_theme_history",
    "daily_theme_yesterday",
)


def load_env(path: str | None = None) -> None:
    """显式指定 path 时只读该文件；否则依次读仓库 .env、theme/.env、/etc 旧配置。"""
    paths = [Path(path)] if path else list(ENV_CANDIDATES)
    for env_path in paths:
        if not env_path.is_file():
            continue
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


def connect() -> pymysql.Connection:
    required = ("STOCK_DB_HOST", "STOCK_DB_NAME", "STOCK_DB_USER", "STOCK_DB_PASSWORD")
    missing = [key for key in required if not os.getenv(key)]
    if missing:
        raise SystemExit(f"缺少数据库环境变量：{'、'.join(missing)}")
    return pymysql.connect(
        host=os.environ["STOCK_DB_HOST"],
        port=int(os.environ.get("STOCK_DB_PORT", "3306")),
        user=os.environ["STOCK_DB_USER"],
        password=os.environ["STOCK_DB_PASSWORD"],
        database=os.environ["STOCK_DB_NAME"],
        charset="utf8mb4",
        autocommit=False,
    )


@contextmanager
def transaction(conn: pymysql.Connection):
    cursor = conn.cursor()
    try:
        yield cursor
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        cursor.close()


def read_csv(path: Path) -> list:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return [
            {key: (value or "").strip() for key, value in row.items()}
            for row in csv.DictReader(handle)
        ]


def to_int(value, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def to_int_or_none(value):
    text = str(value or "").strip()
    if not re.fullmatch(r"-?\d+", text):
        return None
    return int(text)


def to_decimal(value):
    text = str(value or "").strip()
    if not text or text == "—":
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def text_or_none(value):
    text = str(value or "").strip()
    return text or None


def clock(value) -> str:
    text = str(value or "").strip()
    return text[:8]


def _mtime(path: Path) -> datetime:
    return datetime.fromtimestamp(path.stat().st_mtime)


def import_root_config(conn: pymysql.Connection) -> dict:
    aliases = st.load_aliases()
    manual = st.load_manual()
    excludes = st.load_excludes()
    alias_rows = [
        (theme, None, json.dumps(unique, ensure_ascii=False), theme_order)
        for theme_order, (theme, values) in enumerate(aliases.items())
        if (unique := list(dict.fromkeys(values)))
    ]
    alias_count = sum(len(dict.fromkeys(values)) for values in aliases.values())
    map_rows = [
        (
            key,
            json.dumps(manual[key], ensure_ascii=False) if manual.get(key) else None,
            json.dumps(excludes[key], ensure_ascii=False) if excludes.get(key) else None,
        )
        for key in sorted(set(manual) | set(excludes))
    ]
    with transaction(conn) as cur:
        cur.execute("DELETE FROM root_theme_alias")
        if alias_rows:
            cur.executemany(
                "INSERT INTO root_theme_alias "
                "(theme, parent, aliases, theme_order) VALUES (%s, %s, %s, %s)",
                alias_rows,
            )
        cur.execute("DELETE FROM root_stock_mapping")
        if map_rows:
            cur.executemany(
                "INSERT INTO root_stock_mapping (map_key, manual_themes, excludes) "
                "VALUES (%s, %s, %s)",
                map_rows,
            )
    return {"aliases": alias_count, "mappings": len(map_rows)}


def import_config_versions(conn: pymysql.Connection) -> list:
    imported = []
    for directory in st.snapshot_dirs():
        version = directory.name
        aliases, manual, excludes = st.load_config_files(directory)
        alias_rows = [
            (version, theme, None, json.dumps(unique, ensure_ascii=False), theme_order)
            for theme_order, (theme, values) in enumerate(aliases.items())
            if (unique := list(dict.fromkeys(values)))
        ]
        alias_count = sum(len(dict.fromkeys(values)) for values in aliases.values())
        map_rows = [
            (
                version,
                key,
                json.dumps(manual[key], ensure_ascii=False) if manual.get(key) else None,
                json.dumps(excludes[key], ensure_ascii=False) if excludes.get(key) else None,
            )
            for key in sorted(set(manual) | set(excludes))
        ]
        created_at = _mtime(directory)
        with transaction(conn) as cur:
            cur.execute("DELETE FROM theme_alias WHERE version_id = %s", (version,))
            if alias_rows:
                cur.executemany(
                    "INSERT INTO theme_alias "
                    "(version_id, theme, parent, aliases, theme_order) "
                    "VALUES (%s, %s, %s, %s, %s)",
                    alias_rows,
                )
            cur.execute("DELETE FROM stock_mapping WHERE version_id = %s", (version,))
            if map_rows:
                cur.executemany(
                    "INSERT INTO stock_mapping "
                    "(version_id, map_key, manual_themes, excludes) "
                    "VALUES (%s, %s, %s, %s)",
                    map_rows,
                )
            cur.execute(
                "INSERT INTO config_version (version_id, created_at, note) "
                "VALUES (%s, %s, %s) ON DUPLICATE KEY UPDATE "
                "created_at = VALUES(created_at), note = VALUES(note)",
                (version, created_at, "imported from config_versions"),
            )
        imported.append(
            {
                "version": version,
                "aliases": alias_count,
                "mappings": len(map_rows),
            }
        )
    return imported


def resolve_version(cur, date: str) -> str:
    cur.execute(
        "SELECT version_id FROM config_version WHERE version_id <= %s "
        "ORDER BY version_id DESC LIMIT 1",
        (date,),
    )
    row = cur.fetchone()
    if row:
        return row[0]
    cur.execute("SELECT version_id FROM config_version ORDER BY version_id ASC LIMIT 1")
    row = cur.fetchone()
    return row[0] if row else "root"


def import_day(conn: pymysql.Connection, date: str) -> dict:
    raw_path = DATA_DIR / f"{date}_个股题材.csv"
    match_path = DATA_DIR / f"{date}_指定题材归入.csv"
    ranking_path = DATA_DIR / f"{date}_指定题材排名.csv"
    history_path = DATA_DIR / f"{date}_历史龙头.csv"
    yesterday_path = DATA_DIR / f"{date}_昨日涨停表现.csv"

    raw_rows = read_csv(raw_path)
    stocks = {}
    concepts = {}
    for row in raw_rows:
        code = row.get("代码", "").strip()
        if not code:
            continue
        stocks.setdefault(code, row)
        concept = row.get("概念名称", "").strip()
        if concept and (code, concept) not in concepts:
            concepts[(code, concept)] = (to_int(row.get("热度")), len(concepts))

    match_source = read_csv(match_path) if match_path.is_file() else []
    # 无概念数据的涨停股只出现在归入 CSV 中，仍需保留在当日个股表
    for row in match_source:
        code = row.get("代码", "").strip()
        if code:
            stocks.setdefault(code, row)

    stock_rows = []
    for code, row in stocks.items():
        limit_stat = row.get("涨停统计", "").strip()
        stat_days, stat_boards = st.parse_limit_stat(limit_stat)
        stock_rows.append(
            (
                date,
                code,
                row.get("名称", "").strip(),
                to_int(row.get("连板数"), 1),
                row.get("所属行业", "").strip(),
                to_decimal(row.get("涨跌幅")),
                to_decimal(row.get("最新价")),
                to_decimal(row.get("成交额")),
                to_decimal(row.get("流通市值")),
                to_decimal(row.get("总市值")),
                to_decimal(row.get("换手率")),
                to_decimal(row.get("封板资金")),
                clock(row.get("首次封板时间")),
                clock(row.get("最后封板时间")),
                to_int(row.get("炸板次数")),
                limit_stat,
                stat_days,
                stat_boards,
            )
        )
    concept_rows = [
        (date, code, concept, heat, order)
        for (code, concept), (heat, order) in concepts.items()
    ]

    match_rows = []
    for row in match_source:
        code = row.get("代码", "").strip()
        theme = row.get("题材", "").strip()
        if not code or not theme:
            continue
        match_rows.append(
            (
                date,
                code,
                row.get("名称", "").strip(),
                theme,
                row.get("角色", "").strip(),
                text_or_none(row.get("匹配概念")),
                to_int(row.get("热度")),
                row.get("来源", "").strip(),
            )
        )

    ranking_rows = []
    other_count = 0
    if ranking_path.is_file():
        for row in read_csv(ranking_path):
            theme = row.get("题材", "").strip()
            if not theme:
                continue
            board_count = to_int(row.get("涨停数"))
            if theme == "其它":
                other_count = board_count
            ranking_rows.append(
                (
                    date,
                    theme,
                    to_int_or_none(row.get("排名")),
                    board_count,
                    to_int(row.get("连板高度和")),
                    to_int(row.get("最高板")),
                    to_int(row.get("合计热度")),
                    to_decimal(row.get("评分")),
                    text_or_none(row.get("龙头")),
                    text_or_none(row.get("历史龙头")),
                    text_or_none(row.get("昨日涨停表现")),
                    text_or_none(row.get("中军")),
                    text_or_none(row.get("跟风")),
                    text_or_none(row.get("成分股")),
                )
            )

    history_rows = []
    if history_path.is_file():
        for order, row in enumerate(read_csv(history_path)):
            theme = row.get("题材", "").strip()
            code = row.get("代码", "").strip()
            leader_date = row.get("龙头日期", "").strip()
            if not theme or not code or not leader_date:
                continue
            history_rows.append(
                (
                    date,
                    theme,
                    code,
                    row.get("名称", "").strip(),
                    leader_date,
                    to_int(row.get("连板数")),
                    to_decimal(row.get("涨跌幅")),
                    to_decimal(row.get("收盘价")),
                    order,
                )
            )

    yesterday_rows = []
    if yesterday_path.is_file():
        for order, row in enumerate(read_csv(yesterday_path)):
            theme = row.get("题材", "").strip()
            code = row.get("代码", "").strip()
            limit_date = row.get("涨停日期", "").strip()
            if not theme or not code or not limit_date:
                continue
            yesterday_rows.append(
                (
                    date,
                    theme,
                    code,
                    row.get("名称", "").strip(),
                    limit_date,
                    to_int(row.get("连板数")),
                    to_decimal(row.get("涨跌幅")),
                    to_decimal(row.get("收盘价")),
                    order,
                )
            )

    files = [
        path
        for path in (
            raw_path,
            match_path,
            ranking_path,
            history_path,
            yesterday_path,
        )
        if path.is_file()
    ]
    generated_at = max(_mtime(path) for path in files)
    stats = {
        "themes": sum(1 for row in ranking_rows if row[1] != "其它"),
        "limit_up_count": len(stock_rows),
        "other_count": other_count,
    }

    with transaction(conn) as cur:
        version = resolve_version(cur, date)
        for table in DAILY_TABLES:
            cur.execute(f"DELETE FROM {table} WHERE trade_date = %s", (date,))
        if stock_rows:
            cur.executemany(
                "INSERT INTO daily_stock (trade_date, code, name, board, industry, "
                "change_pct, price, amount, float_cap, total_cap, turnover, seal_fund, "
                "first_seal, last_seal, break_count, limit_stat, stat_days, stat_boards) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                stock_rows,
            )
        if concept_rows:
            cur.executemany(
                "INSERT INTO daily_stock_concept "
                "(trade_date, code, concept, heat, item_order) "
                "VALUES (%s, %s, %s, %s, %s)",
                concept_rows,
            )
        if match_rows:
            cur.executemany(
                "INSERT INTO daily_stock_theme "
                "(trade_date, code, name, theme, role_name, matched_concepts, heat, source_name) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                match_rows,
            )
        if ranking_rows:
            cur.executemany(
                "INSERT INTO daily_theme_ranking (trade_date, theme, rank_no, board_count, "
                "height_sum, max_board, heat_sum, score, leaders, history_leaders, "
                "yesterday_perf, mids, followers, members) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                ranking_rows,
            )
        if history_rows:
            cur.executemany(
                "INSERT INTO daily_theme_history (trade_date, theme, code, name, "
                "leader_date, board, change_pct, close_price, item_order) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                history_rows,
            )
        if yesterday_rows:
            cur.executemany(
                "INSERT INTO daily_theme_yesterday (trade_date, theme, code, name, "
                "limit_date, board, change_pct, close_price, item_order) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                yesterday_rows,
            )
        cur.execute(
            "INSERT INTO data_batch "
            "(trade_date, status, source, config_version, generated_at, stats) "
            "VALUES (%s, %s, %s, %s, %s, %s) ON DUPLICATE KEY UPDATE "
            "status = VALUES(status), source = VALUES(source), "
            "config_version = VALUES(config_version), "
            "generated_at = VALUES(generated_at), stats = VALUES(stats)",
            (
                date,
                "imported",
                "legacy_csv",
                version,
                generated_at,
                json.dumps(stats, ensure_ascii=False),
            ),
        )
    return {
        "date": date,
        "version": version,
        "stocks": len(stock_rows),
        "concepts": len(concept_rows),
        "matched": len(match_rows),
        "ranking": len(ranking_rows),
        "history": len(history_rows),
        "yesterday": len(yesterday_rows),
    }


def import_sentiment(conn: pymysql.Connection) -> int:
    path = DATA_DIR / "market_sentiment.csv"
    if not path.is_file():
        return 0
    rows = []
    for row in read_csv(path):
        date = row.get("日期", "").strip()
        if not re.fullmatch(r"\d{8}", date):
            continue
        rows.append(
            (
                date,
                to_int(row.get("涨停数")),
                to_int(row.get("跌停数")),
                to_int(row.get("炸板数")),
                to_int(row.get("昨日涨停数")),
                to_int(row.get("晋级数")),
                to_decimal(row.get("昨日涨停溢价")),
                to_decimal(row.get("正收益占比")),
                to_decimal(row.get("炸板率")),
                to_decimal(row.get("晋级率")),
                to_decimal(row.get("情绪值")),
            )
        )
    with transaction(conn) as cur:
        cur.execute("DELETE FROM market_sentiment")
        if rows:
            cur.executemany(
                "INSERT INTO market_sentiment (trade_date, limit_up_count, "
                "limit_down_count, break_count, prev_limit_up_count, promotion_count, "
                "prev_premium, positive_ratio, break_rate, promotion_rate, sentiment) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                rows,
            )
    return len(rows)


def import_display_mode(conn: pymysql.Connection) -> str | None:
    path = BASE_DIR / "almanac" / "display_mode.json"
    if not path.is_file():
        return None
    value = json.dumps(json.loads(path.read_text(encoding="utf-8")), ensure_ascii=False)
    with transaction(conn) as cur:
        cur.execute(
            "INSERT INTO app_setting (key_name, value) VALUES (%s, %s) "
            "ON DUPLICATE KEY UPDATE value = VALUES(value)",
            ("display_mode", value),
        )
    return value


def discover_dates() -> list:
    dates = []
    for path in DATA_DIR.glob("*_个股题材.csv"):
        match = re.fullmatch(r"(\d{8})_个股题材\.csv", path.name)
        if match:
            dates.append(match.group(1))
    return sorted(dates)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--env-file",
        help="指定 env 文件；默认依次读取 .env、theme/.env、/etc/stock-theme-db.env",
    )
    parser.add_argument("--date", help="只导入指定交易日 YYYYMMDD")
    args = parser.parse_args()

    load_env(args.env_file)
    conn = connect()
    try:
        root = import_root_config(conn)
        print(f"root 配置：别名 {root['aliases']} 条，映射 {root['mappings']} 条")

        versions = import_config_versions(conn)
        for item in versions:
            print(
                f"版本 {item['version']}：别名 {item['aliases']} 条，"
                f"映射 {item['mappings']} 条"
            )

        dates = [args.date] if args.date else discover_dates()
        for date in dates:
            if not re.fullmatch(r"\d{8}", date or ""):
                print(f"跳过非法日期：{date}", file=sys.stderr)
                continue
            info = import_day(conn, date)
            print(
                f"{date}：个股 {info['stocks']}，概念 {info['concepts']}，"
                f"归入 {info['matched']}，排名 {info['ranking']}，"
                f"历史龙头 {info['history']}，昨日涨停 {info['yesterday']}，"
                f"配置版本 {info['version']}"
            )

        sentiment = import_sentiment(conn)
        print(f"市场情绪：{sentiment} 天")
        display_mode = import_display_mode(conn)
        if display_mode:
            print(f"display_mode：{display_mode}")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
