"""API 进程内价格层：按套餐节奏拉取实时行情，供读时叠加与涨速计算。

- 仅当数据源启用且 realtime_quote 生效（或未选择套餐 fail-open）时工作；
- 每 `price_interval_seconds` 汇总当日涨停池 + 自选 + 强势股代码，按
  `quote_batch` 分批调用当前数据源，结果写入线程安全字典；
- 为每个跟踪代码维护最近 30 秒的有界采样，计算 10 秒 / 30 秒涨速；
- 不写 MySQL、不启动子进程；失败保留上一次值并指数退避，不影响批次链路。
"""
from __future__ import annotations

import math
import threading
import time
from collections import deque
from datetime import datetime
from zoneinfo import ZoneInfo

import data_source_config
import data_source_provider
import db_store

TZ = ZoneInfo("Asia/Shanghai")
SAMPLE_WINDOW = 30.0
SESSION_WINDOWS = ((9 * 60 + 25, 11 * 60 + 31), (13 * 60, 15 * 60 + 5))
PREOPEN_WINDOW = (9 * 60 + 15, 9 * 60 + 35)  # 集合竞价读时叠加最新价的窗口
DEFAULT_INTERVAL = 6.0
MAX_BACKOFF = 60.0

_lock = threading.Lock()
_start_lock = threading.Lock()
_quotes: dict[str, dict] = {}
_samples: dict[str, deque] = {}
_thread: threading.Thread | None = None
_started = False
_stop = threading.Event()
_last_error: str | None = None
_last_ok_at: float | None = None
_consecutive_failures = 0


def _to_float(value):
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _in_session(now: datetime) -> bool:
    minute = now.hour * 60 + now.minute
    return any(start <= minute <= end for start, end in SESSION_WINDOWS)


def preopen_auction_active(latest_date: str | None, now: datetime | None = None) -> bool:
    """集合竞价窗口（工作日 09:15–09:35）且最新批次仍是上一交易日。"""
    if not latest_date:
        return False
    now = now or datetime.now(TZ)
    if now.weekday() >= 5:
        return False
    minute = now.hour * 60 + now.minute
    if not (PREOPEN_WINDOW[0] <= minute < PREOPEN_WINDOW[1]):
        return False
    return str(latest_date) < now.strftime("%Y%m%d")


def _price_interval() -> float:
    try:
        value = data_source_config.limits(fresh=True).get("price_interval_seconds")
        return max(1.0, min(300.0, float(value))) if value else DEFAULT_INTERVAL
    except Exception:  # noqa: BLE001 - 配置不可读时保持保守节奏
        return DEFAULT_INTERVAL


def _quote_batch() -> int:
    try:
        value = int(data_source_config.limits().get("quote_batch") or 100)
    except Exception:  # noqa: BLE001
        value = 100
    return max(1, min(100, value))


def _should_run() -> bool:
    try:
        if not data_source_config.enabled():
            return False
        if data_source_config.effective_plan() is None:
            # 未选择套餐 fail-open（不因配置缺失停止价格层）
            return True
        return bool(data_source_config.features().get("realtime_quote"))
    except Exception:  # noqa: BLE001 - 配置抖动时保持工作
        return True


def _tracked_codes() -> list[str]:
    codes: set[str] = set()
    try:
        date = db_store.latest_trade_date()
        if date:
            codes.update(
                str(row.get("代码") or "") for row in db_store.load_stock_rows(date)
            )
            for items in (
                db_store.load_recent_strong_stocks(date, db_store.STRONG_STOCK_DAYS) or {}
            ).values():
                codes.update(str(item.get("code") or "") for item in items or [])
            if preopen_auction_active(date):
                # 竞价阶段：历史龙头/近三日涨停表现/炸板股也要有实时价供排名页读时叠加
                codes.update(db_store.load_ranking_price_codes(date))
    except Exception:  # noqa: BLE001 - 数据库抖动时只保留自选
        pass
    try:
        data = db_store.load_watchlist()
        codes.update(str(item.get("code") or "") for item in data.get("stocks") or [])
    except Exception:  # noqa: BLE001
        pass
    return sorted(code for code in codes if code)


def _normalize_quote(code: str, quote: dict, ts: float, fetched_at: str) -> dict:
    ext = quote.get("ext") or {}
    price = _to_float(quote.get("last_price"))
    prev_close = _to_float(quote.get("prev_close"))
    invalid_price = price is not None and price <= 0
    if invalid_price:
        # 竞价/停牌时上游可能返回 0 价；视为缺失，避免 price/prev_close 算出 -100%
        price = None
    if prev_close is not None and prev_close <= 0:
        prev_close = None
    change = None if invalid_price else _to_float(ext.get("change_pct"))
    if change is not None:
        change = change * 100
    elif price is not None and prev_close is not None:
        change = (price / prev_close - 1) * 100
    turnover = _to_float(ext.get("turnover_rate"))
    if turnover is not None:
        turnover = turnover * 100
    return {
        "code": code,
        "name": ext.get("name"),
        "price": round(price, 3) if price is not None else None,
        "prev_close": round(prev_close, 3) if prev_close is not None else None,
        "change_pct": round(change, 3) if change is not None else None,
        "turnover_rate": round(turnover, 4) if turnover is not None else None,
        "amount": _to_float(quote.get("amount")),
        "high": _to_float(quote.get("high")),
        "low": _to_float(quote.get("low")),
        "session": quote.get("session"),
        "timestamp": quote.get("timestamp"),
        "fetched_at": fetched_at,
        "speed_10s": None,
        "speed_30s": None,
        "_ts": ts,
    }


def _speed(series: deque, now_ts: float, price: float, window: float, interval: float):
    # 采样间隔超过窗口的 1/3 时无法构成有效涨速（free 60s / pro 6s 的 10s 窗口）。
    if not interval or interval > window / 3.0 or not price:
        return None
    target = now_ts - window
    best = min(series, key=lambda sample: abs(sample[0] - target))
    span = now_ts - best[0]
    if span < window * 0.8 or not best[1]:
        return None
    return round((price - best[1]) / best[1] * 100, 3)


def _append_sample(code: str, ts: float, price: float | None, interval: float) -> None:
    """调用方需持有 _lock；只在交易时段追加样本。"""
    if price is None:
        return
    maxlen = int(math.ceil(SAMPLE_WINDOW / interval)) + 2
    series = _samples.get(code)
    if series is None or series.maxlen != maxlen:
        series = deque(maxlen=maxlen)
        _samples[code] = series
    series.append((ts, price))
    entry = _quotes.get(code)
    if entry is None:
        return
    entry["speed_10s"] = _speed(series, ts, price, 10.0, interval)
    entry["speed_30s"] = _speed(series, ts, price, 30.0, interval)


def _refresh_once(interval: float, batch: int) -> None:
    codes = _tracked_codes()
    if not codes:
        return
    provider = data_source_provider.get_active()
    now = datetime.now(TZ)
    in_session = _in_session(now)
    fetched_at = now.isoformat(timespec="seconds")
    for start in range(0, len(codes), batch):
        chunk = codes[start : start + batch]
        quotes = provider.fetch_quotes(chunk)
        ts = time.time()
        with _lock:
            for code in chunk:
                quote = quotes.get(code)
                if not quote:
                    continue
                _quotes[code] = _normalize_quote(code, quote, ts, fetched_at)
                if in_session:
                    _append_sample(code, ts, _quotes[code].get("price"), interval)


def _run() -> None:
    global _last_error, _last_ok_at, _consecutive_failures
    while not _stop.is_set():
        started = time.monotonic()
        if not _should_run():
            _stop.wait(15.0)
            continue
        interval = _price_interval()
        try:
            _refresh_once(interval, _quote_batch())
        except Exception as exc:  # noqa: BLE001 - 价格层失败不影响 API
            _last_error = str(exc)
            _consecutive_failures += 1
        else:
            _last_error = None
            _last_ok_at = time.time()
            _consecutive_failures = 0
        if _consecutive_failures:
            delay = min(MAX_BACKOFF, interval * (2 ** _consecutive_failures))
        else:
            delay = interval
        elapsed = time.monotonic() - started
        _stop.wait(max(0.5, delay - elapsed))


def start() -> None:
    """启动价格层线程（幂等）；API 进程启动时调用。"""
    global _thread, _started
    with _start_lock:
        if _started:
            return
        _started = True
        _stop.clear()
        _thread = threading.Thread(target=_run, name="live-quotes", daemon=True)
        _thread.start()


def stop() -> None:
    global _started
    _stop.set()
    with _start_lock:
        _started = False


def _ttl() -> float:
    try:
        interval = float(
            data_source_config.limits().get("price_interval_seconds") or DEFAULT_INTERVAL
        )
    except Exception:  # noqa: BLE001
        interval = DEFAULT_INTERVAL
    return max(5.0, interval * 3)


def _public(entry: dict) -> dict:
    return {key: value for key, value in entry.items() if key != "_ts"}


def get(code: str) -> dict | None:
    entry = get_many([code]).get(str(code))
    return entry


def get_many(codes) -> dict[str, dict]:
    ttl = _ttl()
    now = time.time()
    with _lock:
        result = {}
        for raw in codes:
            code = str(raw or "").strip()
            if not code:
                continue
            entry = _quotes.get(code)
            if entry is None:
                continue
            if now - float(entry.get("_ts") or 0) > ttl:
                continue
            result[code] = _public(entry)
        return result


def status() -> dict:
    with _lock:
        return {
            "running": bool(_thread and _thread.is_alive()),
            "tracked": len(_quotes),
            "last_ok_at": _last_ok_at,
            "last_error": _last_error,
            "consecutive_failures": _consecutive_failures,
        }
