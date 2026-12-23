"""我的自选批量行情：现价、涨跌幅与当日微缩分时。

一次请求并发拉取 TickFlow 行情快照与 5 分钟分时序列；上游失败时降级为
200（单行 error），只有未配置/鉴权失败才让整个请求 503。

行情快照缓存 2 秒以合并并发请求（前端 3 秒轮询），分钟 K 线批量接口限额
30 次/分，因此分时序列单独缓存 30 秒。
"""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from zoneinfo import ZoneInfo

import data_source_config
import data_source_provider
import db_store
import intraday_chart
import live_quotes
import tickflow_client as tc

TZ = ZoneInfo("Asia/Shanghai")
MAX_CODES = 100
DEFAULT_QUOTE_TTL = 2.0   # 前端轮询；短缓存只用于合并并发请求
DEFAULT_SERIES_TTL = 30.0  # 分钟K线批量限额 30 次/分
SERIES_ERROR_TTL = 10.0
SHARES_TTL = 1800.0
SHARES_MISS_TTL = 300.0

_quote_cache = {}
_series_cache = {}
_cache_lock = threading.Lock()
_shares_cache = {}
_shares_lock = threading.Lock()

_HARD_ERRORS = (
    tc.TickflowNotConfigured,
    tc.TickflowAuthError,
    tc.TickflowPermissionError,
)


def _limits() -> dict:
    try:
        return data_source_config.limits()
    except Exception:  # noqa: BLE001 - 配置不可读时保持现状
        return {}


def _quote_ttl() -> float:
    value = _limits().get("quote_cache_ttl")
    return float(value) if value else DEFAULT_QUOTE_TTL


def _series_ttl() -> float | None:
    """Free 套餐无分钟 K 能力时返回 None（不发批量请求，返回空序列）。"""
    value = _limits().get("series_cache_ttl")
    return float(value) if value else None


def _normalize_codes(codes) -> list:
    result = []
    seen = set()
    for raw in codes:
        text = str(raw or "").strip()
        if not text:
            continue
        symbol = tc.normalize_symbol(text)
        code = symbol.split(".")[0]
        if code in seen:
            continue
        seen.add(code)
        result.append(code)
    if len(result) > MAX_CODES:
        raise ValueError(f"一次最多查询 {MAX_CODES} 只标的")
    return result


def _watchlist_entries() -> list:
    data = db_store.load_watchlist()
    return [
        {"code": str(item["code"]), "name": item.get("name") or str(item["code"])}
        for item in data.get("stocks") or []
    ]


def _prev_closes() -> dict:
    try:
        date = db_store.latest_trade_date()
        return db_store.load_prev_closes(date) if date else {}
    except Exception:  # noqa: BLE001 - 兜底缓存缺失不影响行情
        return {}


def _instrument_float_shares(instrument: dict) -> float | None:
    ext = instrument.get("ext") or {}
    try:
        value = ext.get("float_shares")
        if value is not None and float(value) > 0:
            return float(value)
    except (TypeError, ValueError):
        pass
    return None


def _float_shares(codes) -> dict:
    """按代码取流通股本（股），进程内缓存 30 分钟；缺失时 5 分钟后重试。"""
    result = {}
    missing = []
    now = time.monotonic()
    with _shares_lock:
        for code in codes:
            hit = _shares_cache.get(code)
            if hit and hit[0] > now:
                result[code] = hit[1]
            else:
                missing.append(code)
    if not missing:
        return result

    instruments = data_source_provider.get_active().fetch_instruments(missing)
    fetched_at = time.monotonic()
    for code in missing:
        shares = _instrument_float_shares(instruments.get(code) or {})
        ttl = SHARES_TTL if shares else SHARES_MISS_TTL
        with _shares_lock:
            _shares_cache[code] = (fetched_at + ttl, shares)
        result[code] = shares
    return result


def _call(future, label: str):
    try:
        return future.result(), None
    except _HARD_ERRORS:
        raise
    except Exception as exc:  # noqa: BLE001 - 上游失败降级为空结果
        return {}, f"{label}：{exc}"


def _cache_get(cache, key):
    with _cache_lock:
        hit = cache.get(key)
        if hit and hit[0] > time.monotonic():
            return hit[1], hit[2]
    return None, None


def _cache_put(cache, key, ttl, data, error) -> None:
    with _cache_lock:
        cache[key] = (time.monotonic() + ttl, data, error)


def _live_quote_shape(entry: dict) -> dict:
    """把价格层缓存条目还原成上游行情结构，复用 _build_rows 的兜底逻辑。"""
    change = entry.get("change_pct")
    turnover = entry.get("turnover_rate")
    return {
        "last_price": entry.get("price"),
        "prev_close": entry.get("prev_close"),
        "session": entry.get("session"),
        "ext": {
            "name": entry.get("name"),
            "change_pct": change / 100 if change is not None else None,
            "turnover_rate": turnover / 100 if turnover is not None else None,
        },
    }


def _build_rows(entries, quotes, series, prev_closes, float_shares, live) -> tuple:
    rows = []
    dates = []
    for entry in entries:
        code = entry["code"]
        quote = quotes.get(code) or {}
        spark = intraday_chart.build_spark_series(series.get(code))
        ext = quote.get("ext") or {}
        fallback = prev_closes.get(code) or {}

        name = entry.get("name") or ext.get("name") or code
        price = quote.get("last_price")
        try:
            price_value = float(price) if price is not None else None
        except (TypeError, ValueError):
            price_value = None
        invalid_price = price_value is not None and price_value <= 0
        if invalid_price:
            # 竞价/停牌时上游可能返回 0 价；视为缺失，不计算 -100%
            price = None
            price_value = None
        if price is None and not invalid_price and spark:
            closes = [value for value in spark["price"] if value is not None]
            price = closes[-1] if closes else None

        prev_close = quote.get("prev_close")
        if prev_close is None:
            prev_close = fallback.get("prev_close")
        try:
            prev_value = float(prev_close) if prev_close is not None else None
        except (TypeError, ValueError):
            prev_value = None
        if prev_value is not None and prev_value <= 0:
            prev_close = None
            prev_value = None

        change_pct = None if invalid_price else ext.get("change_pct")
        if change_pct is not None:
            change_pct = float(change_pct) * 100
        elif price_value is not None and prev_value is not None:
            change_pct = (price_value / prev_value - 1) * 100
        elif not invalid_price and fallback.get("change_pct") is not None:
            change_pct = float(fallback["change_pct"])

        turnover = ext.get("turnover_rate")
        if turnover is not None:
            turnover = float(turnover) * 100

        shares = float_shares.get(code)
        float_cap = (
            round(float(price) * float(shares), 2)
            if shares and price is not None
            else None
        )

        if spark and spark.get("date"):
            dates.append(spark["date"])

        rows.append(
            {
                "code": code,
                "name": name,
                "price": round(float(price), 3) if price is not None else None,
                "prev_close": (
                    round(float(prev_close), 3) if prev_close is not None else None
                ),
                "change_pct": (
                    round(float(change_pct), 3) if change_pct is not None else None
                ),
                "turnover_rate": (
                    round(float(turnover), 4) if turnover is not None else None
                ),
                "float_market_cap": float_cap,
                "session": quote.get("session"),
                "times": spark["times"] if spark else [],
                "price_series": spark["price"] if spark else [],
                "avg_series": spark["avg"] if spark else [],
                "speed_10s": None,
                "speed_30s": None,
                "error": None if (quote or spark) else "暂无行情",
            }
        )
    if live:
        for row in rows:
            entry = live.get(row["code"])
            if entry:
                row["speed_10s"] = entry.get("speed_10s")
                row["speed_30s"] = entry.get("speed_30s")
    return rows, (max(dates) if dates else None)


def build_watchlist_quotes(
    codes=None, period: str = "5m", count: int = 60
) -> dict:
    period = tc.validate_period(period)
    count = max(10, min(300, int(count)))

    if codes is None:
        entries = _watchlist_entries()
    else:
        entries = [{"code": code, "name": ""} for code in _normalize_codes(codes)]

    now = datetime.now(TZ)
    if not entries:
        return {
            "date": now.strftime("%Y%m%d"),
            "period": period,
            "count": count,
            "source": "tickflow",
            "fetched_at": now.isoformat(timespec="seconds"),
            "degraded": False,
            "error": None,
            "quotes": [],
        }

    request_codes = [item["code"] for item in entries]
    codes_key = tuple(sorted(request_codes))
    quote_key = codes_key
    series_key = (codes_key, period, count)

    live = live_quotes.get_many(request_codes)
    quotes, quotes_error = _cache_get(_quote_cache, quote_key)
    if len(live) >= len(request_codes):
        # 价格层已覆盖全部标的：行情直接读进程内缓存，不再请求上游。
        quotes = {code: _live_quote_shape(live[code]) for code in request_codes}
        quotes_error = None
    series, series_error = _cache_get(_series_cache, series_key)
    series_ttl = _series_ttl()
    if series_ttl is None:
        # 套餐无分钟 K 能力：不请求批量 K 线，微缩分时留空。
        series, series_error = {}, None

    with ThreadPoolExecutor(max_workers=3) as pool:
        provider = data_source_provider.get_active()
        quotes_future = (
            None
            if quotes is not None
            else pool.submit(provider.fetch_quotes, request_codes)
        )
        series_future = (
            None
            if (series is not None or series_ttl is None)
            else pool.submit(
                provider.fetch_minute_batch, request_codes, period, count
            )
        )
        shares_future = pool.submit(_float_shares, request_codes)
        if quotes_future is not None:
            quotes, quotes_error = _call(quotes_future, "行情")
            _cache_put(_quote_cache, quote_key, _quote_ttl(), quotes, quotes_error)
        if series_future is not None:
            series, series_error = _call(series_future, "分时")
            _cache_put(
                _series_cache,
                series_key,
                series_ttl if series_error is None else min(10.0, series_ttl),
                series,
                series_error,
            )
        # 流通股本只用于流通市值，失败时该列留空，不影响行情降级状态
        float_shares, _ = _call(shares_future, "基础资料")

    prev_closes = _prev_closes()
    rows, date = _build_rows(entries, quotes, series, prev_closes, float_shares, live)
    errors = [message for message in (quotes_error, series_error) if message]
    payload = {
        "date": date or now.strftime("%Y%m%d"),
        "period": period,
        "count": count,
        "source": "tickflow",
        "fetched_at": now.isoformat(timespec="seconds"),
        "degraded": bool(errors),
        "error": "；".join(errors) if errors else None,
        "quotes": rows,
    }

    return payload
