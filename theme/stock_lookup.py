"""股票代码/名称解析回退。

`daily_stock` 只保存当日涨停股，不能作为全市场符号表。这里按以下顺序
解析，并用进程内 TTL 缓存避免重复请求：

- 名称 → 代码：daily_stock → 东财 suggest
- 代码 → 名称：daily_stock → TickFlow 行情 → 东财 suggest

东财建议接口是公开只读接口，不需要 API Key。
"""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.parse
import urllib.request

import db_store
import tickflow_client as tc

_CODE_RE = re.compile(r"^(?:(SH|SZ|BJ))?(\d{6})(?:\.(SH|SZ|BJ))?$")
_OLD_BJ_RE = re.compile(r"^[48]\d{5}$")
_A_SHARE_CLASSIFY = frozenset({"AStock", "23", "NEEQ"})
_A_SHARE_TYPE_NAMES = frozenset({"沪A", "深A", "京A", "科创板"})
_EM_URL = "https://searchapi.eastmoney.com/api/suggest/get"
_EM_TOKEN = "D43BF722C8E33BDC906FB84D85E326E8"
_EM_TIMEOUT = 4.0
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
_HIT_TTL = 6 * 3600.0
_MISS_TTL = 60.0

_cache: dict[str, tuple[float, str]] = {}
_cache_lock = threading.Lock()


def _cache_get(key: str) -> str | None:
    with _cache_lock:
        item = _cache.get(key)
        if not item:
            return None
        expires, value = item
        if expires < time.time():
            _cache.pop(key, None)
            return None
        return value


def _cache_set(key: str, value: str, ttl: float) -> None:
    with _cache_lock:
        if len(_cache) > 500:
            now = time.time()
            for stale in [k for k, (exp, _) in _cache.items() if exp < now]:
                _cache.pop(stale, None)
        _cache[key] = (time.time() + ttl, value)


def clean_code(raw) -> str | None:
    text = str(raw or "").strip().upper()
    match = _CODE_RE.fullmatch(text)
    return match.group(2) if match else None


def _is_a_share(item: dict) -> bool:
    """东财 suggest 候选是否 A 股（含科创板 23、北交所 NEEQ）。"""
    classify = str(item.get("Classify") or "").strip()
    type_name = str(item.get("SecurityTypeName") or "").strip()
    return classify in _A_SHARE_CLASSIFY or type_name in _A_SHARE_TYPE_NAMES


def _is_old_bj_code(code: str) -> bool:
    """北交所旧代码（4/8 开头）；东财会重定向到新的 920 代码。"""
    return bool(_OLD_BJ_RE.fullmatch(code))


def canonical_code(raw) -> str | None:
    """归一化为当前交易代码；北交所旧代码按东财提示映射为新的 920 代码。"""
    code = clean_code(raw)
    if not code:
        return None
    if _is_old_bj_code(code):
        hit = _eastmoney_lookup(code)
        if hit and hit.get("code"):
            return hit["code"]
    return code


def _eastmoney_lookup(text: str) -> dict | None:
    query = urllib.parse.urlencode(
        {"input": text, "type": 14, "token": _EM_TOKEN, "count": 10}
    )
    request = urllib.request.Request(
        f"{_EM_URL}?{query}",
        headers={"User-Agent": _UA, "Referer": "https://quote.eastmoney.com/"},
    )
    try:
        with urllib.request.urlopen(request, timeout=_EM_TIMEOUT) as response:
            payload = json.loads(response.read().decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001 - 外部搜索失败不阻断调用方
        return None

    table = payload.get("QuotationCodeTable") or {}
    items = table.get("Data") or []
    candidates = []
    for item in items:
        if not isinstance(item, dict):
            continue
        code = str(item.get("Code") or "").strip()
        name = str(item.get("Name") or "").strip()
        if not _CODE_RE.fullmatch(code) or not name:
            continue
        if not _is_a_share(item):
            continue
        candidates.append({"code": code, "name": name})
    if not candidates:
        return None

    lowered = text.strip().lower()
    for item in candidates:
        if item["code"] == lowered or item["name"].lower() == lowered:
            return item
    if _is_old_bj_code(lowered) and len(candidates) == 1:
        # 旧北交所代码已重定向到 920 新代码
        return candidates[0]
    return candidates[0]


def resolve_name(raw) -> str | None:
    """6 位代码 → 股票名称；所有来源都失败时返回 None。"""
    code = clean_code(raw)
    if not code:
        return None

    key = f"name:{code}"
    cached = _cache_get(key)
    if cached is not None:
        return cached or None

    name = None
    try:
        name = db_store.find_stock_name(code)
    except Exception:  # noqa: BLE001 - DB 异常时继续尝试其它来源
        name = None

    if not name:
        try:
            quotes = tc.fetch_quotes([code])
            quote = quotes.get(code) or next(iter(quotes.values()), None)
            name = str(((quote or {}).get("ext") or {}).get("name") or "").strip() or None
        except Exception:  # noqa: BLE001 - TickFlow 不可用时回退东财
            name = None

    if not name:
        hit = _eastmoney_lookup(code)
        if hit and (hit["code"] == code or _is_old_bj_code(code)):
            name = hit["name"]

    _cache_set(key, name or "", _HIT_TTL if name else _MISS_TTL)
    return name


def resolve_code(raw) -> dict | None:
    """名称或代码 → {code, name}；无法解析时返回 None。"""
    text = str(raw or "").strip()
    if not text:
        return None

    code = clean_code(text)
    if code:
        mapped = canonical_code(code) or code
        name = resolve_name(mapped) or ""
        if mapped != code:
            hit = _eastmoney_lookup(code)
            name = (hit or {}).get("name") or name
        return {"code": mapped, "name": name}

    key = f"code:{text.lower()}"
    cached = _cache_get(key)
    if cached is not None:
        return {"code": cached, "name": text} if cached else None

    try:
        row = db_store.find_stock_code(text)
    except Exception:  # noqa: BLE001 - DB 异常时回退东财搜索
        row = None
    if row:
        found = {"code": str(row["code"]), "name": row.get("name") or text}
        _cache_set(key, found["code"], _HIT_TTL)
        return found

    hit = _eastmoney_lookup(text)
    if hit:
        _cache_set(key, hit["code"], _HIT_TTL)
        return hit

    _cache_set(key, "", _MISS_TTL)
    return None
