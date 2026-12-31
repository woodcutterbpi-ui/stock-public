"""当日涨跌幅数据源：东财 ulist 落库昨收 + TickFlow 实时行情。

当天首次刷新（stock_prev_close 尚无该日数据）用一次东财 ulist 取全量昨收并落库；
之后每轮只调用一次 TickFlow 实时行情批量接口（POST，单批 100 只），
直接取最新价与涨跌幅。TickFlow 失败时用一次 ulist 兜底并标记降级，
降级期间定时刷新收敛到每 15 分钟一次。
"""
from __future__ import annotations

import json
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import data_source_provider
import db_store
import tickflow_client

TZ = ZoneInfo("Asia/Shanghai")
DEGRADE_KEY = "quote_source_degraded_until"
DEGRADE_MINUTES = 15
RETENTION_DAYS = 30
ULIST_CHUNK = 100
ULIST_TIMEOUT = 10
ULIST_URL = "https://push2.eastmoney.com/api/qt/ulist.np/get"
ULIST_FIELDS = "f12,f14,f2,f3,f18"
ULIST_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120 Safari/537.36"
)


def _now() -> datetime:
    return datetime.now(TZ)


def _local_naive(value: datetime) -> datetime:
    return value.replace(tzinfo=None)


def _days_before(date: str, days: int) -> str:
    try:
        base = datetime.strptime(date, "%Y%m%d")
    except ValueError:
        return date
    return (base - timedelta(days=days)).strftime("%Y%m%d")


def _num(value):
    if value in (None, "", "-"):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _secid(code: str) -> str:
    if code.startswith(("4", "8", "92")):
        return "0." + code
    return ("1." if code.startswith(("6", "9")) else "0.") + code


def _chunks(items: list, size: int):
    for start in range(0, len(items), size):
        yield items[start:start + size]


# ------------------------------------------------------------- degraded state
def degraded_until() -> datetime | None:
    raw = db_store.get_setting(DEGRADE_KEY)
    if not raw:
        return None
    try:
        return datetime.strptime(raw.strip(), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def is_degraded(now: datetime | None = None) -> bool:
    now = now or _now()
    until = degraded_until()
    return until is not None and until > _local_naive(now)


def mark_degraded(now: datetime | None = None, minutes: int = DEGRADE_MINUTES) -> None:
    now = now or _now()
    until = _local_naive(now) + timedelta(minutes=minutes)
    db_store.set_setting(DEGRADE_KEY, until.strftime("%Y-%m-%d %H:%M:%S"))


def clear_degraded() -> None:
    if db_store.get_setting(DEGRADE_KEY) is not None:
        db_store.delete_setting(DEGRADE_KEY)


def scheduled_allowed(now: datetime | None = None) -> bool:
    """降级期间只放行每 15 分钟整点槽位（定时器 09:30/09:45… 对齐）。"""
    now = now or _now()
    if not is_degraded(now):
        return True
    return now.minute % 15 == 0


# ------------------------------------------------------------------ Eastmoney
def _ulist_quotes(codes: list) -> dict:
    result = {}
    for chunk in _chunks(list(codes), ULIST_CHUNK):
        params = {
            "fltt": "2",
            "invt": "2",
            "fields": ULIST_FIELDS,
            "secids": ",".join(_secid(code) for code in chunk),
        }
        url = ULIST_URL + "?" + urllib.parse.urlencode(params)
        request = urllib.request.Request(url, headers={"User-Agent": ULIST_UA})
        try:
            with urllib.request.urlopen(request, timeout=ULIST_TIMEOUT) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001 - 兜底失败只降级为空结果
            print(f"WARN 东财 ulist 获取失败（{len(chunk)} 只）：{exc}")
            continue
        data = payload.get("data") or {}
        for row in data.get("diff") or []:
            code = str(row.get("f12") or "").strip()
            if not code:
                continue
            price = _num(row.get("f2"))
            prev_close = _num(row.get("f18"))
            change = _num(row.get("f3"))
            if price is not None and price <= 0:
                # 竞价/停牌时 f2 可能为 0；按缺失处理，连带忽略其涨跌幅
                price = None
                change = None
            if prev_close is not None and prev_close <= 0:
                prev_close = None
            result[code] = {
                "name": str(row.get("f14") or ""),
                "price": price,
                "change_pct": change,
                "prev_close": prev_close,
            }
    return result


def ensure_prev_closes(date: str, codes: list, names: dict | None = None) -> dict:
    """返回该日已落库的昨收（缺的代码用一次 ulist 补齐并落库）。"""
    cached = db_store.load_prev_closes(date)
    missing = [code for code in codes if cached.get(code, {}).get("prev_close") is None]
    if not missing:
        return cached
    quotes = _ulist_quotes(missing)
    entries = {}
    for code in missing:
        quote = quotes.get(code)
        if not quote or quote.get("prev_close") is None:
            continue
        entries[code] = {
            "name": quote.get("name") or (names or {}).get(code, ""),
            "prev_close": quote["prev_close"],
            "price": quote.get("price"),
            "change_pct": quote.get("change_pct"),
        }
        cached[code] = dict(entries[code])
    if entries:
        db_store.save_prev_closes(date, entries)
        db_store.cleanup_prev_close(_days_before(date, RETENTION_DAYS))
    return cached


# -------------------------------------------------------------------- combine
def _quote_changes(codes: list, quotes: dict, prev: dict) -> dict:
    """把实时行情转成 {代码: (涨跌幅%, 最新价)}。"""
    changes = {}
    for code in codes:
        quote = quotes.get(code) or {}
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
        change = None if invalid_price else (quote.get("ext") or {}).get("change_pct")
        if change is not None:
            try:
                change = float(change) * 100
            except (TypeError, ValueError):
                change = None
        if change is None and price_value is not None:
            base = (prev.get(code) or {}).get("prev_close")
            try:
                base_value = float(base) if base is not None else None
            except (TypeError, ValueError):
                base_value = None
            if base_value is not None and base_value > 0:
                change = (price_value / base_value - 1) * 100
        changes[code] = (
            round(change, 4) if change is not None else None,
            price,
        )
    return changes


def _ulist_changes(date: str, codes: list, names: dict | None = None) -> dict:
    """东财 ulist 兜底：直接使用其涨跌幅，并回写价格/涨跌幅到昨收表。"""
    quotes = _ulist_quotes(codes)
    changes = {}
    entries = {}
    for code in codes:
        quote = quotes.get(code)
        if not quote:
            changes[code] = (None, None)
            continue
        changes[code] = (quote.get("change_pct"), quote.get("price"))
        if quote.get("prev_close") is not None:
            entries[code] = {
                "name": quote.get("name") or (names or {}).get(code, ""),
                "prev_close": quote["prev_close"],
                "price": quote.get("price"),
                "change_pct": quote.get("change_pct"),
            }
    if entries:
        db_store.save_prev_closes(date, entries)
    return changes


def fetch_changes(date: str, codes, names: dict | None = None) -> dict:
    """返回 {代码: (涨跌幅%, 最新价)}；取不到的代码为 (None, None)。

    不会抛异常：TickFlow 失败标记降级并回退东财，东财也失败时返回未覆盖的部分。
    """
    codes = sorted({str(code).strip() for code in codes if str(code).strip()})
    if not codes:
        return {}
    prev = ensure_prev_closes(date, codes, names)
    try:
        quotes = data_source_provider.get_active().fetch_quotes(codes)
    except tickflow_client.TickflowError as exc:
        print(f"WARN TickFlow 实时行情批量失败，降级东财 ulist：{exc}")
        mark_degraded()
    else:
        if quotes:
            changes = _quote_changes(codes, quotes, prev)
            # 有行情但全是空值时同样走东财兜底，不能提前返回空结果
            if any(
                change is not None or price is not None
                for change, price in changes.values()
            ):
                clear_degraded()
                return changes
    return _ulist_changes(date, codes, names)
