"""全局别名排除：命中关键词的概念不参与题材计算。

配置存于 app_setting（key 为 ``excluded_concepts``），无 DDL、无外键；值为
JSON 字符串数组。命中关键词的概念（大小写不敏感子串匹配）在分类入口被丢弃，
不参与别名匹配、热度求和与热度上限。读取带进程内 TTL 缓存，采集进程与 API
进程无需重启即可生效。写入需要管理员会话（由 API 层校验）。
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime

import db_store

KEY = "excluded_concepts"
DEFAULT_KEYWORDS = ("次新股", "ST股")
MAX_KEYWORDS = 100
MAX_LEN = 64
CACHE_TTL = 10.0

_LOCK = threading.Lock()
_CACHE: dict = {"expires": 0.0, "keywords": None}


def _parse(raw: str | None) -> tuple[str, ...] | None:
    if raw is None:
        return None
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, list):
        return None
    result: list[str] = []
    seen: set[str] = set()
    for item in data:
        if not isinstance(item, str):
            continue
        text = item.strip()
        if not text or len(text) > MAX_LEN:
            continue
        marker = text.upper()
        if marker in seen:
            continue
        seen.add(marker)
        result.append(text)
    return tuple(result)


def _updated_at() -> str | None:
    try:
        value = db_store.get_setting_updated_at(KEY)
    except Exception:  # noqa: BLE001 - 读取失败只影响展示
        return None
    if value is None:
        return None
    return value.isoformat(timespec="seconds") if isinstance(value, datetime) else str(value)


def load_keywords() -> tuple[str, ...]:
    """当前生效的排除关键词；配置缺失时回退默认（次新股 / ST股）。"""
    now = time.monotonic()
    cached = _CACHE.get("keywords")
    if cached is not None and now < _CACHE.get("expires", 0.0):
        return cached
    try:
        keywords = _parse(db_store.get_setting(KEY))
    except Exception:  # noqa: BLE001 - 读取失败回退默认值，不阻断分类
        keywords = None
    if keywords is None:
        keywords = DEFAULT_KEYWORDS
    with _LOCK:
        _CACHE["keywords"] = keywords
        _CACHE["expires"] = now + CACHE_TTL
    return keywords


def is_excluded(concept: str) -> bool:
    text = str(concept or "")
    if not text:
        return False
    upper = text.upper()
    return any(token.upper() in upper for token in load_keywords())


def clean(values) -> list[str]:
    if not isinstance(values, (list, tuple)):
        raise ValueError("keywords 必须是数组")
    result: list[str] = []
    seen: set[str] = set()
    for item in values:
        if not isinstance(item, str):
            raise ValueError("关键词必须是字符串")
        text = item.strip()
        if not text:
            continue
        if len(text) > MAX_LEN:
            raise ValueError(f"关键词过长（最多 {MAX_LEN} 字符）")
        marker = text.upper()
        if marker in seen:
            continue
        seen.add(marker)
        result.append(text)
    if len(result) > MAX_KEYWORDS:
        raise ValueError(f"最多 {MAX_KEYWORDS} 个关键词")
    return result


def set_keywords(values) -> dict:
    keywords = clean(values)
    with _LOCK:
        db_store.set_setting(KEY, json.dumps(keywords, ensure_ascii=False))
        _CACHE["keywords"] = tuple(keywords)
        _CACHE["expires"] = time.monotonic() + CACHE_TTL
    return {"keywords": keywords, "updated_at": _updated_at()}


def reset_keywords() -> dict:
    """删除配置，恢复默认关键词（次新股 / ST股）。"""
    with _LOCK:
        db_store.delete_setting(KEY)
        _CACHE["keywords"] = None
        _CACHE["expires"] = 0.0
    return status()


def status() -> dict:
    return {
        "keywords": list(load_keywords()),
        "defaults": list(DEFAULT_KEYWORDS),
        "updated_at": _updated_at(),
    }
