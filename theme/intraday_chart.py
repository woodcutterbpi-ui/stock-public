"""个股日内分时响应的组装：价格、均价、成交量与当日成交量分布。"""
from __future__ import annotations

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import data_source_config
import data_source_provider
import tickflow_client as tc

TZ = ZoneInfo("Asia/Shanghai")
CHIP_BINS = 30
# klines.intraday 单标的限额 30 次/分；短缓存吸收多个页面/同一标的的并发轮询，
# 具体 TTL 由数据源套餐的 intraday_cache_ttl 决定。
DEFAULT_CACHE_TTL = 5.0

_payload_cache = {}
_payload_cache_lock = threading.Lock()


def _payload_ttl() -> float:
    try:
        value = data_source_config.limits().get("intraday_cache_ttl")
        return float(value) if value else DEFAULT_CACHE_TTL
    except Exception:  # noqa: BLE001 - 配置不可读时保持现状
        return DEFAULT_CACHE_TTL


def _cache_get(key):
    with _payload_cache_lock:
        hit = _payload_cache.get(key)
        if hit and hit[0] > time.monotonic():
            return hit[1]
    return None


def _cache_put(key, payload) -> None:
    now = time.monotonic()
    with _payload_cache_lock:
        for stale in [
            item for item, (expires, _) in _payload_cache.items() if expires <= now
        ]:
            _payload_cache.pop(stale, None)
        _payload_cache[key] = (now + _payload_ttl(), payload)


def _session_now(now: datetime) -> str:
    minute = now.hour * 60 + now.minute
    if minute < 9 * 60 + 30:
        return "pre_market"
    if minute <= 11 * 60 + 30:
        return "regular"
    if minute < 13 * 60:
        return "lunch_break"
    if minute <= 15 * 60:
        return "regular"
    return "closed"


def _bar_date(ts: int) -> str:
    return datetime.fromtimestamp(ts / 1000, TZ).strftime("%Y%m%d")


def _bar_time(ts: int) -> str:
    return datetime.fromtimestamp(ts / 1000, TZ).strftime("%H:%M")


def _avg_series(amounts: list, volumes: list, prices: list) -> list:
    result = []
    total_amount = 0.0
    total_volume = 0.0
    last_avg = None
    for amount, volume, price in zip(amounts, volumes, prices):
        total_amount += max(0.0, float(amount or 0))
        total_volume += max(0.0, float(volume or 0))
        # A 股 volume 单位为手（1 手 = 100 股）
        if total_volume > 0:
            last_avg = total_amount / (total_volume * 100)
            result.append(round(last_avg, 3))
        else:
            result.append(round(float(price or 0), 3) if price is not None else last_avg)
    return result


def _volume_profile(
    lows: list, highs: list, volumes: list, last_price: float | None
) -> dict | None:
    total = sum(float(v or 0) for v in volumes)
    if total <= 0 or not lows or not highs:
        return None
    low = min(float(v) for v in lows)
    high = max(float(v) for v in highs)
    if high <= low:
        return {
            "mode": "intraday_volume_profile",
            "bins": [{"low": low, "high": high, "volume": int(total), "share": 1.0}],
            "avg_cost": round(low, 3),
            "profit_share": 1.0 if last_price is not None and last_price >= low else 0.0,
            "price": last_price,
        }

    width = (high - low) / CHIP_BINS
    bins = [0.0] * CHIP_BINS
    for bar_low, bar_high, volume in zip(lows, highs, volumes):
        volume = float(volume or 0)
        if volume <= 0:
            continue
        bar_low = float(bar_low)
        bar_high = float(bar_high)
        if bar_high <= bar_low:
            index = min(CHIP_BINS - 1, max(0, int((bar_low - low) / width)))
            bins[index] += volume
            continue
        start = max(0, int((bar_low - low) / width))
        end = min(CHIP_BINS - 1, int((bar_high - low) / width))
        if start == end:
            bins[start] += volume
            continue
        span = bar_high - bar_low
        for index in range(start, end + 1):
            bin_low = low + index * width
            bin_high = bin_low + width
            overlap = max(0.0, min(bar_high, bin_high) - max(bar_low, bin_low))
            if overlap > 0:
                bins[index] += volume * overlap / span

    payload = []
    weighted = 0.0
    profit = 0.0
    for index, volume in enumerate(bins):
        bin_low = low + index * width
        bin_high = bin_low + width
        center = (bin_low + bin_high) / 2
        weighted += center * volume
        if last_price is not None and center < last_price:
            profit += volume
        payload.append(
            {
                "low": round(bin_low, 3),
                "high": round(bin_high, 3),
                "volume": int(round(volume)),
                "share": round(volume / total, 4) if total else 0.0,
            }
        )
    return {
        "mode": "intraday_volume_profile",
        "bins": payload,
        "avg_cost": round(weighted / total, 3) if total else None,
        "profit_share": round(profit / total, 4) if total else 0.0,
        "price": last_price,
    }


def build_spark_series(bars: dict) -> dict | None:
    """把 columnar 分时 bars 压成微缩图所需的时间/价格/均价序列。"""
    bars = bars or {}
    timestamps = list(bars.get("timestamp") or [])
    if not timestamps:
        return None
    latest_date = _bar_date(timestamps[-1])
    keep = [
        index for index, ts in enumerate(timestamps) if _bar_date(ts) == latest_date
    ]
    if not keep:
        return None

    def pick(key):
        values = list(bars.get(key) or [])
        return [values[index] if index < len(values) else None for index in keep]

    closes = pick("close")
    volumes = pick("volume")
    amounts = pick("amount")
    return {
        "date": latest_date,
        "times": [_bar_time(timestamps[index]) for index in keep],
        "price": [
            round(float(value), 3) if value is not None else None for value in closes
        ],
        "avg": _avg_series(amounts, volumes, closes),
    }


def _parse_trade_date(value) -> str:
    text = str(value or "").strip()
    if not re.fullmatch(r"\d{8}", text):
        raise ValueError("date 需为 YYYYMMDD")
    try:
        datetime.strptime(text, "%Y%m%d")
    except ValueError as exc:
        raise ValueError("date 需为合法日期") from exc
    return text


def _build_history_payload(
    raw_symbol: str,
    date: str,
    period: str,
    count: int,
    include_chips: bool,
) -> dict:
    """历史交易日分时：按日区间写回同一份 payload，session 固定为已收盘。"""
    symbol = tc.normalize_symbol(raw_symbol)
    period = tc.validate_period(period)
    include_chips = bool(include_chips)

    cache_key = ("history", symbol, period, date, count, include_chips)
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    day_start = datetime.strptime(date, "%Y%m%d").replace(tzinfo=TZ)
    start_ms = int(day_start.timestamp() * 1000)
    end_ms = int((day_start + timedelta(days=1)).timestamp() * 1000) - 1
    daily_start_ms = start_ms - 30 * 24 * 60 * 60 * 1000

    with ThreadPoolExecutor(max_workers=3) as pool:
        provider = data_source_provider.get_active()
        bars_future = pool.submit(
            provider.fetch_klines_range, symbol, period, start_ms, end_ms, 1000, "none"
        )
        daily_future = pool.submit(
            provider.fetch_klines_range, symbol, "1d", daily_start_ms, start_ms - 1, 60, "none"
        )
        instrument_future = pool.submit(provider.fetch_instrument, symbol)
        bars = bars_future.result()
        try:
            daily = daily_future.result() or {}
        except Exception:  # noqa: BLE001 - 昨收缺失只影响涨跌幅
            daily = {}
        try:
            instrument = instrument_future.result() or {}
        except Exception:  # noqa: BLE001 - 基础资料缺失不阻断分时
            instrument = {}

    timestamps = list(bars.get("timestamp") or [])
    keep = [index for index, ts in enumerate(timestamps) if _bar_date(ts) == date]
    if not keep:
        raise tc.TickflowNotFound(f"{symbol} 在 {date} 无分时数据")
    timestamps = [timestamps[index] for index in keep]

    def pick(key):
        values = list(bars.get(key) or [])
        return [values[index] if index < len(values) else None for index in keep]

    opens = pick("open")
    highs = pick("high")
    lows = pick("low")
    closes = pick("close")
    volumes = pick("volume")
    amounts = pick("amount")

    daily_closes = [float(value) for value in (daily.get("close") or []) if value is not None]
    prev_close = daily_closes[-1] if daily_closes else None
    last_price = float(closes[-1]) if closes and closes[-1] is not None else None
    change_pct = None
    if last_price is not None and prev_close:
        change_pct = (last_price / prev_close - 1) * 100

    ext = instrument.get("ext") or {}
    float_shares = None
    try:
        raw_shares = ext.get("float_shares")
        if raw_shares is not None and float(raw_shares) > 0:
            float_shares = float(raw_shares)
    except (TypeError, ValueError):
        float_shares = None
    turnover_rate = None
    if float_shares:
        day_volume = sum(float(value or 0) for value in volumes)
        turnover_rate = round(day_volume * 100 / float_shares * 100, 4)

    now = datetime.now(TZ)
    payload = {
        "symbol": symbol,
        "code": symbol.split(".")[0],
        "name": instrument.get("name") or symbol,
        "date": date,
        "period": period,
        "session": "closed",
        "source": "tickflow",
        "degraded": False,
        "fallback_reason": None,
        "historical": True,
        "fetched_at": now.isoformat(timespec="seconds"),
        "prev_close": prev_close,
        "last_price": last_price,
        "change_pct": round(change_pct, 3) if change_pct is not None else None,
        "turnover_rate": turnover_rate,
        "times": [_bar_time(ts) for ts in timestamps],
        "price": [round(float(value), 3) if value is not None else None for value in closes],
        "avg": _avg_series(amounts, volumes, closes),
        "open": [round(float(value), 3) if value is not None else None for value in opens],
        "high": [round(float(value), 3) if value is not None else None for value in highs],
        "low": [round(float(value), 3) if value is not None else None for value in lows],
        "volume": [int(value or 0) for value in volumes],
        "amount": [round(float(value or 0), 2) for value in amounts],
        "chips": _volume_profile(lows, highs, volumes, last_price)
        if include_chips
        else None,
    }
    _cache_put(cache_key, payload)
    return payload


def build_minute_payload(
    raw_symbol: str,
    period: str = "1m",
    count: int = 250,
    include_chips: bool = True,
    date=None,
) -> dict:
    if date in (None, ""):
        date = None
    else:
        date = _parse_trade_date(date)

    symbol = tc.normalize_symbol(raw_symbol)
    period = tc.validate_period(period)
    count = max(1, min(300, int(count)))
    include_chips = bool(include_chips)

    if date is not None:
        today = datetime.now(TZ).strftime("%Y%m%d")
        if date >= today:
            # 当日/未来日期走实时链路，历史接口只服务已收盘的交易日
            date = None

    if date is not None:
        return _build_history_payload(symbol, date, period, count, include_chips)

    cache_key = (symbol, period, count, include_chips)
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    with ThreadPoolExecutor(max_workers=2) as pool:
        provider = data_source_provider.get_active()
        bars_future = pool.submit(provider.fetch_intraday, symbol, period, count)
        quote_future = pool.submit(provider.fetch_quote, symbol)
        bars_error = None
        try:
            bars = bars_future.result()
        except Exception as exc:  # noqa: BLE001 - 保留主数据错误
            bars_error = exc
            bars = {}
        try:
            quote = quote_future.result() or {}
        except Exception:  # noqa: BLE001 - 行情缺失不阻断分时图
            quote = {}
    if bars_error is not None:
        raise bars_error

    timestamps = list(bars.get("timestamp") or [])
    if not timestamps:
        raise tc.TickflowNotFound(f"{symbol} 暂无日内数据")
    latest_date = _bar_date(timestamps[-1])
    keep = [
        index for index, ts in enumerate(timestamps) if _bar_date(ts) == latest_date
    ]
    timestamps = [timestamps[index] for index in keep]

    def pick(key):
        values = list(bars.get(key) or [])
        return [values[index] if index < len(values) else None for index in keep]

    opens = pick("open")
    highs = pick("high")
    lows = pick("low")
    closes = pick("close")
    volumes = pick("volume")
    amounts = pick("amount")

    ext = quote.get("ext") or {}
    last_price = quote.get("last_price")
    if last_price is None and closes:
        last_price = closes[-1]
    prev_close = quote.get("prev_close")
    change_pct = ext.get("change_pct")
    if change_pct is not None:
        change_pct = float(change_pct) * 100
    elif prev_close:
        change_pct = (float(last_price) / float(prev_close) - 1) * 100
    turnover_rate = ext.get("turnover_rate")
    if turnover_rate is not None:
        turnover_rate = round(float(turnover_rate) * 100, 4)

    now = datetime.now(TZ)
    payload = {
        "symbol": symbol,
        "code": symbol.split(".")[0],
        "name": ext.get("name") or symbol,
        "date": latest_date,
        "period": period,
        "session": quote.get("session") or _session_now(now),
        "source": "tickflow",
        "degraded": False,
        "fallback_reason": None,
        "fetched_at": now.isoformat(timespec="seconds"),
        "prev_close": prev_close,
        "last_price": last_price,
        "change_pct": round(change_pct, 3) if change_pct is not None else None,
        "turnover_rate": turnover_rate,
        "times": [_bar_time(ts) for ts in timestamps],
        "price": [round(float(value), 3) if value is not None else None for value in closes],
        "avg": _avg_series(amounts, volumes, closes),
        "open": [round(float(value), 3) if value is not None else None for value in opens],
        "high": [round(float(value), 3) if value is not None else None for value in highs],
        "low": [round(float(value), 3) if value is not None else None for value in lows],
        "volume": [int(value or 0) for value in volumes],
        "amount": [round(float(value or 0), 2) for value in amounts],
        "chips": _volume_profile(lows, highs, volumes, last_price)
        if include_chips
        else None,
    }
    _cache_put(cache_key, payload)
    return payload
