"""大盘情绪数据抓取与滚动缓存（akshare）。

只负责抓数、算原始分项、写入 MySQL 的 `market_sentiment` 表；分数口径与读取
逻辑在 `insight.py`，API 运行时不调用本模块。
"""
import argparse
import time
from datetime import datetime, timedelta

import akshare as ak
import pandas as pd

import db_store
from insight import sentiment_score

WINDOW_DAYS = 7


def _fetch(function, date: str, attempts: int = 3):
    last_error = None
    for index in range(attempts):
        try:
            return function(date=date)
        except Exception as exc:  # noqa: BLE001 - akshare 网络波动
            last_error = exc
            if index + 1 < attempts:
                time.sleep(1.5 * (index + 1))
    raise last_error


def trade_window(target: str, days: int = WINDOW_DAYS) -> list:
    try:
        calendar = ak.tool_trade_date_hist_sina()
        all_days = sorted(pd.to_datetime(calendar["trade_date"]).dt.strftime("%Y%m%d"))
        prior = [day for day in all_days if day < target][-(days - 1):]
        if len(prior) == days - 1:
            return prior + [target]
    except Exception:
        pass

    found = []
    probe = datetime.strptime(target, "%Y%m%d")
    for _ in range(days * 4):
        probe -= timedelta(days=1)
        candidate = probe.strftime("%Y%m%d")
        try:
            if not ak.stock_zt_pool_em(date=candidate).empty:
                found.append(candidate)
                if len(found) == days - 1:
                    break
        except Exception:
            continue
    return list(reversed(found)) + [target]


def market_components(target: str, pools: dict | None = None) -> dict:
    """pools 可复用本轮已抓取的 {"zt": DataFrame, "zb": DataFrame}，减少东财请求。"""
    pools = pools or {}
    zt = pools.get("zt")
    if zt is None:
        zt = _fetch(ak.stock_zt_pool_em, target)
    if zt is None or zt.empty:
        raise ValueError(f"{target} 涨停池为空（可能非交易日或数据未发布）")

    dt = _fetch(ak.stock_zt_pool_dtgc_em, target)
    zb = pools.get("zb")
    if zb is None:
        zb = _fetch(ak.stock_zt_pool_zbgc_em, target)
    prev = _fetch(ak.stock_zt_pool_previous_em, target)

    boards = pd.to_numeric(zt["连板数"], errors="coerce")
    zt_count = len(zt)
    dt_count = 0 if dt is None else len(dt)
    zb_count = 0 if zb is None else len(zb)
    prev_count = 0 if prev is None else len(prev)

    promoted = int((boards >= 2).sum())
    changes = (
        pd.to_numeric(prev["涨跌幅"], errors="coerce").dropna()
        if prev is not None and "涨跌幅" in prev
        else pd.Series(dtype=float)
    )
    premium = float(changes.mean()) if len(changes) else None
    positive_ratio = float((changes > 0).mean() * 100) if len(changes) else None
    zb_rate = zb_count / (zt_count + zb_count) * 100 if zt_count + zb_count else None
    promo_rate = promoted / prev_count * 100 if prev_count else None

    components = {
        "日期": target,
        "涨停数": zt_count,
        "跌停数": dt_count,
        "炸板数": zb_count,
        "昨日涨停数": prev_count,
        "晋级数": promoted,
        "昨日涨停溢价": None if premium is None else round(premium, 2),
        "正收益占比": None if positive_ratio is None else round(positive_ratio, 1),
        "炸板率": None if zb_rate is None else round(zb_rate, 1),
        "晋级率": None if promo_rate is None else round(promo_rate, 1),
    }
    components["情绪值"] = sentiment_score(components)
    return components


def update_cache(target: str, days: int = WINDOW_DAYS, force: bool = False,
                 force_dates=None, pools: dict | None = None) -> list:
    existing = db_store.all_sentiment_rows()

    forced = set(force_dates or ())
    window = trade_window(target, days)
    fetched = []
    for date in window:
        if date in existing and not force and date not in forced:
            continue
        try:
            row = market_components(date, pools if date == target else None)
        except Exception as exc:  # noqa: BLE001 - 单日失败不阻塞其它日
            print(f"  情绪 {date} 获取失败：{exc}")
            continue
        existing[date] = row
        fetched.append(row)
        print(f"  情绪 {date}：涨停 {row['涨停数']}｜跌停 {row['跌停数']}｜"
              f"炸板率 {row['炸板率']}%｜情绪 {row['情绪值']}")

    db_store.upsert_sentiment(fetched)
    available = [existing[date] for date in window if date in existing]
    return available


def main() -> None:
    parser = argparse.ArgumentParser(description="抓取并缓存大盘情绪分项")
    parser.add_argument("--date", default=datetime.now().strftime("%Y%m%d"))
    parser.add_argument("--days", type=int, default=WINDOW_DAYS)
    parser.add_argument("--force", action="store_true", help="覆盖已缓存日期")
    parser.add_argument("--force-date", action="append", default=[],
                        help="强制刷新指定日期（可重复；即使已缓存）")
    args = parser.parse_args()

    print(f"目标交易日 {args.date}｜窗口 {args.days} 日｜缓存 MySQL")
    rows = update_cache(args.date, args.days, args.force, args.force_date)
    print(f"\n{'日期':<10}{'涨停':>5}{'跌停':>5}{'炸板率':>8}{'昨涨停溢价':>10}{'晋级率':>8}{'情绪值':>8}")
    for row in rows:
        print(
            f"{row['日期']:<10}{row['涨停数']:>6}{row['跌停数']:>6}"
            f"{_fmt(row.get('炸板率')):>9}{_fmt(row.get('昨日涨停溢价')):>11}"
            f"{_fmt(row.get('晋级率')):>9}{_fmt(row.get('情绪值')):>9}"
        )


def _fmt(value) -> str:
    if value in (None, ""):
        return "—"
    try:
        return f"{float(value):.1f}"
    except (TypeError, ValueError):
        return str(value)


if __name__ == "__main__":
    main()
