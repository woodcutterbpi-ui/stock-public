"""题材洞察：强度/动能/加速度/持续力与大盘情绪（只读计算，不调用 akshare）。

数据来源全部是 MySQL：
- `daily_theme_ranking`：题材评分、强度历史
- `daily_stock_theme`：当日涨停股代码
- `daily_theme_yesterday`：近三日题材成员的今日涨跌；持续力只取前一交易日的行
- `market_sentiment`：`sentiment.py` 抓取并缓存的大盘情绪原始分项
"""
import re
from datetime import datetime
from statistics import mean

import db_store

WINDOW_DAYS = 7

SENTIMENT_WEIGHTS = {
    "breadth": 0.25,
    "limit_down": 0.15,
    "seal_quality": 0.15,
    "premium": 0.25,
    "promotion": 0.20,
}


def clamp(value: float) -> float:
    return max(0.0, min(1.0, value))


def to_float(value, default=None):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def to_int(value, default=0):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def to_int_or_none(value):
    number = to_float(value)
    return None if number is None else int(number)


def latest_data_date() -> str | None:
    return db_store.latest_trade_date()


def resolve_date(raw: str | None) -> str:
    if raw is None or not str(raw).strip() or str(raw).strip().lower() == "latest":
        target = latest_data_date()
        if not target:
            raise FileNotFoundError("数据库中还没有交易日数据")
        return target
    target = str(raw).strip()
    if not re.fullmatch(r"\d{8}", target):
        raise ValueError("date 格式应为 YYYYMMDD 或 latest")
    try:
        datetime.strptime(target, "%Y%m%d")
    except ValueError as exc:
        raise ValueError("date 不是有效日期") from exc
    return target


def sentiment_score(components: dict) -> float | None:
    zt = to_float(components.get("涨停数"))
    dt = to_float(components.get("跌停数"))
    zb = to_float(components.get("炸板数"))
    prev_count = to_float(components.get("昨日涨停数"))
    promoted = to_float(components.get("晋级数"))
    premium = to_float(components.get("昨日涨停溢价"))
    if None in (zt, dt, zb, prev_count, promoted, premium) or prev_count <= 0:
        return None

    total_seal = zt + zb
    zb_rate = zb / total_seal if total_seal > 0 else 0.0
    promo_rate = promoted / prev_count
    score = 100 * (
        SENTIMENT_WEIGHTS["breadth"] * clamp(zt / 100)
        + SENTIMENT_WEIGHTS["limit_down"] * clamp(1 - dt / 100)
        + SENTIMENT_WEIGHTS["seal_quality"] * clamp(1 - zb_rate)
        + SENTIMENT_WEIGHTS["premium"] * clamp((premium + 5) / 10)
        + SENTIMENT_WEIGHTS["promotion"] * clamp(promo_rate / 0.4)
    )
    return round(score, 1)


def sentiment_level(score: float | None) -> str | None:
    if score is None:
        return None
    if score >= 85:
        return "亢奋"
    if score >= 70:
        return "偏强"
    if score >= 50:
        return "中性"
    if score >= 30:
        return "偏弱"
    return "冰点"


def load_sentiment(target: str, days: int = WINDOW_DAYS) -> list:
    rows = []
    for row in db_store.sentiment_rows(target, days):
        date = row.get("日期", "")
        if not re.fullmatch(r"\d{8}", date) or date > target:
            continue
        score = sentiment_score(row)
        if score is None:
            score = to_float(row.get("情绪值"))
        rows.append(
            {
                "date": date,
                "score": score,
                "level": sentiment_level(score),
                "涨停数": to_int_or_none(row.get("涨停数")),
                "跌停数": to_int_or_none(row.get("跌停数")),
                "炸板数": to_int_or_none(row.get("炸板数")),
                "昨日涨停数": to_int_or_none(row.get("昨日涨停数")),
                "晋级数": to_int_or_none(row.get("晋级数")),
                "炸板率": to_float(row.get("炸板率")),
                "昨日涨停溢价": to_float(row.get("昨日涨停溢价")),
                "正收益占比": to_float(row.get("正收益占比")),
                "晋级率": to_float(row.get("晋级率")),
            }
        )
    rows.sort(key=lambda item: item["date"])
    return rows[-days:]


def ranking_dates(target: str, days: int = WINDOW_DAYS) -> list:
    return db_store.ranking_dates(target, days)


def ranking_day(date: str) -> dict:
    """返回 {题材: {breadth, max_board, height, heat, rank, score}}，不含其它。"""
    return db_store.ranking_day(date, db_store.disabled_themes(date))


def previous_performance(target: str) -> dict:
    """{题材: [(代码, 涨跌幅或 None), ...]}，目标日前一交易日的涨停成员（持续力口径）。"""
    return db_store.previous_performance(target)


def today_codes(target: str) -> set:
    return db_store.today_codes(target)


def persistence(rows: list, codes: set) -> float | None:
    if not rows:
        return None
    total = len(rows)
    promoted = sum(1 for code, _ in rows if code in codes)
    changes = [change for _, change in rows if change is not None]
    if not changes:
        return None
    positive = sum(1 for change in changes if change > 0) / len(changes)
    average = mean(changes)
    score = 100 * (
        0.5 * promoted / total
        + 0.3 * positive
        + 0.2 * clamp(average / 10)
    )
    return round(score, 1)


def velocity_at(values: list, index: int) -> float | None:
    if index < 2:
        return None
    window = values[index - 2:index + 1]
    if any(value is None for value in window):
        return None
    return ((window[2] - window[1]) + (window[1] - window[0])) / 2


def acceleration_at(values: list, index: int) -> float | None:
    current = velocity_at(values, index)
    previous = velocity_at(values, index - 1)
    if current is None or previous is None:
        return None
    return current - previous


def theme_metrics(target: str, dates: list) -> list:
    day_rows = {date: ranking_day(date) for date in dates}
    strength_by_day = {}
    for date, rows in day_rows.items():
        max_score = max((item["score"] for item in rows.values()), default=0)
        for theme, item in rows.items():
            strength = 100 * item["score"] / max_score if max_score > 0 else 0.0
            strength_by_day.setdefault(theme, {})[date] = strength

    target_rows = day_rows.get(target, {})
    previous = previous_performance(target)
    codes = today_codes(target)
    ordered = sorted(
        target_rows.items(),
        key=lambda item: (-item[1]["score"], -item[1]["breadth"], item[0]),
    )
    visible_rank = {
        theme: index for index, (theme, _) in enumerate(ordered, 1)
    }

    result = []
    for theme, item in target_rows.items():
        values = [strength_by_day.get(theme, {}).get(date) for date in dates]
        last = len(values) - 1
        strength = values[last] if values else None
        result.append(
            {
                "题材": theme,
                "排名": visible_rank[theme],
                "涨停数": item["breadth"],
                "最高板": item["max_board"],
                "连板高度和": item["height"],
                "评分": _round2(item["score"]),
                "强度": None if strength is None else round(strength, 1),
                "动能": _round(velocity_at(values, last)),
                "加速度": _round(acceleration_at(values, last)),
                "持续力": persistence(previous.get(theme, []), codes),
                "样本天数": sum(1 for value in values if value is not None),
                "history": [
                    {
                        "date": date,
                        "强度": None if value is None else round(value, 1),
                        "评分": _round2(
                            day_rows.get(date, {}).get(theme, {}).get("score")
                        ),
                    }
                    for date, value in zip(dates, values)
                ],
            }
        )
    result.sort(
        key=lambda row: (
            -(row["强度"] if row["强度"] is not None else -1),
            row["排名"] if row["排名"] else 9999,
        )
    )
    return result


def _round(value):
    return None if value is None else round(value, 1)


def _round2(value):
    return None if value is None else round(value, 2)


def config_version(target: str) -> str:
    return db_store.resolve_version(target)


def other_count(target: str) -> int:
    return db_store.other_count(target, db_store.disabled_themes(target))


def other_theme_entry(target: str, dates: list) -> dict | None:
    """没有任何可见题材时，只给出一条「其它」行。"""
    if other_count(target) <= 0:
        return None
    stats = db_store.other_board_stats(target, db_store.disabled_themes(target))
    if stats["breadth"] <= 0:
        return None
    return {
        "题材": "其它",
        "排名": 1,
        "涨停数": stats["breadth"],
        "最高板": stats["max_board"],
        "连板高度和": stats["height"],
        "评分": None,
        "强度": None,
        "动能": None,
        "加速度": None,
        "持续力": None,
        "样本天数": 0,
        "history": [{"date": date, "强度": None, "评分": None} for date in dates],
        "其它": True,
    }


def board_ladder(target: str) -> dict:
    """当日连板梯队：只返回分档计数，不输出个股明细。"""
    data = db_store.board_ladder(target)
    return {
        "total": data.get("total", 0),
        "max_board": data.get("max_board", 0),
        "max_count": data.get("max_count", 0),
        "levels": [
            {"board": level.get("board", 0), "count": level.get("count", 0)}
            for level in data.get("levels") or []
        ],
    }


def build_calendar_safe(target: str) -> tuple:
    try:
        from almanac.core import build_calendar

        return build_calendar(datetime.strptime(target, "%Y%m%d").date()), None
    except ModuleNotFoundError:
        return None, "缺少 lunar_python，请在后端安装"
    except Exception as exc:  # noqa: BLE001 - 日历失败不应影响情绪/题材
        return None, str(exc)


def build_insight(raw_date: str | None = None) -> dict:
    target = resolve_date(raw_date)
    if not db_store.date_exists(target):
        raise FileNotFoundError(
            f"未找到 {target} 的涨停数据，请先运行 strongest_theme.py --date {target}"
        )

    series = load_sentiment(target)
    dates = [item["date"] for item in series]
    if not dates:
        dates = ranking_dates(target)
    if target not in dates:
        dates.append(target)
    dates = sorted(set(dates))[-WINDOW_DAYS:]

    themes = theme_metrics(target, dates)
    if not themes:
        other_entry = other_theme_entry(target, dates)
        if other_entry:
            themes = [other_entry]
    calendar, calendar_error = build_calendar_safe(target)

    current = next((item for item in series if item["date"] == target), None)
    if current is None and series:
        current = series[-1]

    market = None
    if current is not None:
        market = {
            "date": current["date"],
            "score": current["score"],
            "level": current["level"],
            "components": {
                "涨停数": current["涨停数"],
                "跌停数": current["跌停数"],
                "炸板数": current["炸板数"],
                "炸板率": current["炸板率"],
                "昨日涨停数": current["昨日涨停数"],
                "晋级数": current["晋级数"],
                "晋级率": current["晋级率"],
                "昨日涨停溢价": current["昨日涨停溢价"],
                "正收益占比": current["正收益占比"],
            },
            "series": series,
        }

    return {
        "date": target,
        "config_version": config_version(target),
        "dates": dates,
        "calendar": calendar,
        "calendar_error": calendar_error,
        "market": market,
        "boards": board_ladder(target),
        "themes": themes,
        "other_count": other_count(target),
    }
