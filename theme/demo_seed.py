#!/usr/bin/env python3
"""向 MySQL 写入一个示例交易日，供首次体验或离线演示。

用法：
    python demo_seed.py --date 20261118

示例数据使用虚构的代码/名称，不代表任何真实标的，仅用于验证界面和数据管道。
"""
from __future__ import annotations

import argparse
from datetime import datetime

import db_store

DEMO_VERSION = "20260101"
DEMO_THEMES = {
    "示例题材A": ["示例概念1", "示例概念2"],
    "示例题材B": ["示例概念3"],
}


def _seed_config() -> None:
    with db_store.transaction() as cur:
        cur.execute(
            "INSERT INTO config_version (version_id, note) VALUES (%s, %s) "
            "ON DUPLICATE KEY UPDATE note = VALUES(note)",
            (DEMO_VERSION, "demo seed"),
        )
        cur.execute("DELETE FROM theme_alias WHERE version_id = %s", (DEMO_VERSION,))
        for theme_order, (theme, aliases) in enumerate(DEMO_THEMES.items()):
            for alias_order, alias in enumerate(aliases):
                cur.execute(
                    "INSERT INTO theme_alias "
                    "(version_id, theme, parent, alias, theme_order, alias_order) "
                    "VALUES (%s, %s, NULL, %s, %s, %s)",
                    (DEMO_VERSION, theme, alias, theme_order, alias_order),
                )


def _stock(
    code: str,
    name: str,
    board: int,
    industry: str,
    change_pct: float,
    price: float,
    amount: float,
    float_cap: float,
    total_cap: float,
    turnover: float,
    seal_fund: float,
    first_seal: str,
    limit_stat: str,
    concept: str,
    heat: int,
) -> dict:
    return {
        "代码": code,
        "名称": name,
        "连板数": board,
        "所属行业": industry,
        "涨跌幅": change_pct,
        "最新价": price,
        "成交额": amount,
        "流通市值": float_cap,
        "总市值": total_cap,
        "换手率": turnover,
        "封板资金": seal_fund,
        "首次封板时间": first_seal,
        "最后封板时间": first_seal,
        "炸板次数": 0,
        "涨停统计": limit_stat,
        "概念名称": concept,
        "热度": heat,
    }


def seed(date: str) -> None:
    _seed_config()

    stock_rows = [
        _stock(
            "999001", "示例龙头", 2, "示例行业", 10.0, 12.50, 3.2e8,
            5.0e9, 6.0e9, 8.5, 1.2e8, "09:31:00", "2/2", "示例概念1", 95,
        ),
        _stock(
            "999002", "示例中军", 1, "示例行业", 10.0, 8.20, 2.1e8,
            3.0e9, 3.5e9, 6.0, 8.0e7, "09:45:00", "1/1", "示例概念2", 80,
        ),
        _stock(
            "999003", "示例跟风", 1, "示例行业", 10.0, 5.60, 1.5e8,
            2.0e9, 2.2e9, 4.5, 5.0e7, "10:05:00", "1/1", "示例概念3", 70,
        ),
    ]
    match_rows = [
        {
            "代码": "999001", "名称": "示例龙头", "题材": "示例题材A",
            "角色": "龙头", "匹配概念": "示例概念1", "热度": 95, "来源": "demo",
        },
        {
            "代码": "999002", "名称": "示例中军", "题材": "示例题材A",
            "角色": "中军", "匹配概念": "示例概念2", "热度": 80, "来源": "demo",
        },
        {
            "代码": "999003", "名称": "示例跟风", "题材": "示例题材B",
            "角色": "跟风", "匹配概念": "示例概念3", "热度": 70, "来源": "demo",
        },
    ]
    ranking_rows = [
        {
            "题材": "示例题材A", "排名": 1, "涨停数": 2, "连板高度和": 3,
            "最高板": 2, "合计热度": 175, "评分": 88.5,
            "龙头": "示例龙头", "历史龙头": "", "近三日涨停表现": "",
            "中军": "示例中军", "跟风": "", "成分股": "示例龙头、示例中军",
        },
        {
            "题材": "示例题材B", "排名": 2, "涨停数": 1, "连板高度和": 1,
            "最高板": 1, "合计热度": 70, "评分": 72.0,
            "龙头": "示例跟风", "历史龙头": "", "近三日涨停表现": "",
            "中军": "", "跟风": "", "成分股": "示例跟风",
        },
    ]
    history_rows = [
        {
            "题材": "示例题材A", "代码": "999001", "名称": "示例龙头",
            "龙头日期": "20261117", "连板数": 1, "涨跌幅": 10.0, "收盘价": 11.36,
        },
    ]
    yesterday_rows = [
        {
            "题材": "示例题材A", "代码": "999001", "名称": "示例龙头",
            "涨停日期": "20261117", "连板数": 1, "涨跌幅": 10.0, "收盘价": 11.36,
        },
    ]

    db_store.replace_daily_batch(
        date,
        DEMO_VERSION,
        "demo",
        {"broken_available": False},
        stock_rows,
        match_rows,
        ranking_rows,
        history_rows,
        yesterday_rows,
        broken_rows=[],
        broken_theme_rows=[],
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", default=datetime.now().strftime("%Y%m%d"))
    args = parser.parse_args()
    seed(args.date)
    print(f"demo data seeded for {args.date}")


if __name__ == "__main__":
    main()
