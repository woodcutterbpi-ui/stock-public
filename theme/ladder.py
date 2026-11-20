"""连板天梯：按连板高度汇总涨停股并统计逐级晋级率（只读 MySQL，不调用 akshare）。"""
import re

import db_store
import insight

_STAT_RE = re.compile(r"^\s*(\d+)\s*/\s*(\d+)\s*$")


def _stat(days, boards, raw) -> tuple:
    days = int(days or 0)
    boards = int(boards or 0)
    if days <= 0 or boards <= 0:
        match = _STAT_RE.fullmatch(str(raw or ""))
        if match:
            days, boards = int(match.group(1)), int(match.group(2))
    return days, boards


def _stock(row: dict, tags: dict) -> dict:
    days, boards = _stat(
        row.get("stat_days", 0), row.get("stat_boards", 0), row.get("limit_stat")
    )
    return {
        "code": row["code"],
        "name": row["name"],
        "board": int(row["board"]),
        "limit_stat": row.get("limit_stat") or "",
        "stat_days": days,
        "stat_boards": boards,
        "first_seal": row.get("first_seal") or "",
        "last_seal": row.get("last_seal") or "",
        "break_count": int(row.get("break_count") or 0),
        "change_pct": row.get("change_pct"),
        "turnover": row.get("turnover"),
        "amount": row.get("amount"),
        "seal_fund": row.get("seal_fund"),
        "themes": tags.get(str(row["code"]), []),
    }


def _is_multi(stock: dict) -> bool:
    return stock["board"] == 1 and stock["stat_boards"] >= 2


def _board_sort(stock: dict) -> tuple:
    return (stock["first_seal"] == "", stock["first_seal"], stock["name"])


def _multi_sort(stock: dict) -> tuple:
    return (-stock["stat_boards"], stock["stat_days"], stock["name"])


def _pct(value):
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return None


def _promotion(pairs: list, change_map: dict) -> dict:
    if not pairs:
        return {
            "levels": [],
            "overall": {"prev_total": 0, "promoted": 0, "rate": None},
        }
    base = {}
    promoted = {}
    overall_total = 0
    overall_promoted = 0
    seen = set()
    details = {}
    for row in pairs:
        code = str(row["code"])
        if code in seen:
            continue
        seen.add(code)
        prev_board = max(1, int(row["prev_board"] or 1))
        base[prev_board] = base.get(prev_board, 0) + 1
        overall_total += 1
        bucket = details.setdefault(prev_board, {"promoted": [], "failed": []})
        today_board = row["today_board"]
        item = {
            "code": code,
            "name": row.get("name") or code,
            "prev_board": prev_board,
            "prev_first_seal": str(row.get("prev_first_seal") or ""),
        }
        if today_board is None:
            item["change_pct"] = _pct(change_map.get(code))
            bucket["failed"].append(item)
            continue
        overall_promoted += 1
        item["today_board"] = int(today_board)
        item["change_pct"] = _pct(row.get("today_change_pct"))
        if int(today_board) >= prev_board + 1:
            promoted[prev_board] = promoted.get(prev_board, 0) + 1
            bucket["promoted"].append(item)
        else:
            bucket["failed"].append(item)

    levels = []
    for from_board in sorted(base, reverse=True):
        prev_count = base[from_board]
        hit = promoted.get(from_board, 0)
        bucket = details.get(from_board, {"promoted": [], "failed": []})
        promoted_stocks = sorted(
            bucket["promoted"],
            key=lambda stock: (-stock["today_board"], stock["name"]),
        )
        failed_stocks = sorted(
            bucket["failed"],
            key=lambda stock: (
                stock.get("prev_first_seal") == "",
                stock.get("prev_first_seal", ""),
                stock["name"],
            ),
        )
        for stock in promoted_stocks + failed_stocks:
            stock.pop("prev_first_seal", None)
        levels.append(
            {
                "from_board": from_board,
                "to_board": from_board + 1,
                "prev_count": prev_count,
                "promoted": hit,
                "rate": round(hit * 100.0 / prev_count, 2) if prev_count else None,
                "promoted_stocks": promoted_stocks,
                "failed_stocks": failed_stocks,
            }
        )
    return {
        "levels": levels,
        "overall": {
            "prev_total": overall_total,
            "promoted": overall_promoted,
            "rate": round(overall_promoted * 100.0 / overall_total, 2)
            if overall_total
            else None,
        },
    }


def _payload(target, stocks, prev_date, pairs, change_map, base) -> dict:
    multi = [stock for stock in stocks if _is_multi(stock)]
    consecutive = [stock for stock in stocks if not _is_multi(stock)]
    grouped = {}
    for stock in consecutive:
        grouped.setdefault(stock["board"], []).append(stock)
    levels = [
        {
            "board": board,
            "count": len(items),
            "stocks": sorted(items, key=_board_sort),
        }
        for board, items in sorted(grouped.items(), reverse=True)
    ]
    multi.sort(key=_multi_sort)
    max_board = max(grouped, default=0)
    payload = dict(base)
    payload.update(
        {
            "date": target,
            "prev_date": prev_date,
            "total": len(stocks),
            "max_board": max_board,
            "max_count": len(grouped.get(max_board, [])),
            "consecutive_count": len(consecutive),
            "first_board_count": len(grouped.get(1, [])),
            "multi_count": len(multi),
            "levels": levels,
            "multi_group": multi,
            "promotion": _promotion(pairs, change_map),
        }
    )
    return payload


def _build_daily(raw_date: str | None) -> dict:
    target = insight.resolve_date(raw_date)
    batch = db_store.get_batch(target)
    if batch is None:
        raise FileNotFoundError(
            f"未找到 {target} 的涨停数据，请先运行 strongest_theme.py --date {target}"
        )
    rows = db_store.load_ladder_stocks(target)
    if not rows:
        raise FileNotFoundError(f"{target} 没有可用的涨停数据")

    tags = db_store.load_theme_tags(target)
    stocks_by_code = {}
    for row in rows:
        stocks_by_code.setdefault(row["code"], _stock(row, tags))
    prev_date = db_store.previous_trade_date(target)
    pairs = db_store.load_promotion_pairs(target, prev_date) if prev_date else []
    change_map = db_store.load_yesterday_change_map(target) if pairs else {}
    return _payload(
        target,
        list(stocks_by_code.values()),
        prev_date,
        pairs,
        change_map,
        {
            "config_version": batch.get("config_version"),
            "source": "daily",
        },
    )


def build_ladder(raw_date: str | None = None) -> dict:
    return _build_daily(raw_date)
