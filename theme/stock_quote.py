"""个股实时行情快照：供走势弹层秒级刷新现价与涨幅。

只调用 TickFlow 批量行情（realtime_quote，120 次/分），不拉 K 线；进程内缓存
2 秒，合并多个页面同时查看同一标的的重复请求。前端 3 秒轮询时单标的约
20 次/分，缓存只用于吸收并发窗口内的重复请求。
"""
from __future__ import annotations

import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import data_source_config
import data_source_provider
import live_quotes
import tickflow_client as tc

TZ = ZoneInfo("Asia/Shanghai")
MAX_CODES = 100
DEFAULT_CACHE_TTL = 2.0

_cache = {}
_cache_lock = threading.Lock()


def _quote_ttl() -> float:
    try:
        value = data_source_config.limits().get("quote_cache_ttl")
        return float(value) if value else DEFAULT_CACHE_TTL
    except Exception:  # noqa: BLE001 - 配置不可读时保持现状
        return DEFAULT_CACHE_TTL


def _cache_get(key):
    with _cache_lock:
        hit = _cache.get(key)
        if hit and hit[0] > time.monotonic():
            return hit[1]
    return None


def _cache_put(key, payload) -> None:
    now = time.monotonic()
    with _cache_lock:
        for stale in [
            item for item, (expires, _) in _cache.items() if expires <= now
        ]:
            _cache.pop(stale, None)
        _cache[key] = (now + _quote_ttl(), payload)


def _normalize(raw_symbols) -> list:
    result = []
    seen = set()
    for raw in raw_symbols:
        text = str(raw or "").strip()
        if not text:
            continue
        symbol = tc.normalize_symbol(text)
        if symbol in seen:
            continue
        seen.add(symbol)
        result.append(symbol)
    if len(result) > MAX_CODES:
        raise ValueError(f"一次最多查询 {MAX_CODES} 只标的")
    return result


def _row(symbol: str, quote: dict) -> dict:
    ext = quote.get("ext") or {}
    price = quote.get("last_price")
    prev_close = quote.get("prev_close")
    try:
        price_value = float(price) if price is not None else None
    except (TypeError, ValueError):
        price_value = None
    invalid_price = price_value is not None and price_value <= 0
    if invalid_price:
        # 竞价/停牌时上游可能返回 0 价；视为缺失，避免显示 -100%
        price = None
        price_value = None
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
    turnover = ext.get("turnover_rate")
    if turnover is not None:
        turnover = float(turnover) * 100
    return {
        "symbol": symbol,
        "code": symbol.split(".")[0],
        "name": ext.get("name") or symbol,
        "price": round(float(price), 3) if price is not None else None,
        "prev_close": round(float(prev_close), 3) if prev_close is not None else None,
        "change_pct": round(float(change_pct), 3) if change_pct is not None else None,
        "turnover_rate": round(float(turnover), 4) if turnover is not None else None,
        "session": quote.get("session"),
    }


def _live_row(symbol: str, entry: dict) -> dict:
    return {
        "symbol": symbol,
        "code": symbol.split(".")[0],
        "name": entry.get("name") or symbol,
        "price": entry.get("price"),
        "prev_close": entry.get("prev_close"),
        "change_pct": entry.get("change_pct"),
        "turnover_rate": entry.get("turnover_rate"),
        "session": entry.get("session"),
    }


def build_quote_payload(raw_symbols) -> dict:
    symbols = _normalize(raw_symbols)
    now = datetime.now(TZ)
    payload = {
        "source": "tickflow",
        "fetched_at": now.isoformat(timespec="seconds"),
        "quotes": [],
    }
    if not symbols:
        return payload

    # 价格层缓存覆盖全部标的时直接读缓存，省一次上游请求。
    live = live_quotes.get_many([symbol.split(".")[0] for symbol in symbols])
    if len(live) == len(symbols):
        payload["source"] = "live"
        payload["quotes"] = [
            _live_row(symbol, live[symbol.split(".")[0]]) for symbol in symbols
        ]
        return payload

    cache_key = tuple(sorted(symbols))
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    quotes = data_source_provider.get_active().fetch_quotes(symbols)
    payload["quotes"] = [_row(symbol, quotes.get(symbol) or {}) for symbol in symbols]
    _cache_put(cache_key, payload)
    return payload
