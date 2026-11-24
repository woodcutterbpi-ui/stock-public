"""public 实例本机保存的官方拉取令牌。

存于 app_setting（key ``official_pull_token``），无 DDL：
``{"token": "...", "phone_masked": "138****1234", "created_at": "...", "applied_at": "..."}``。
只保存令牌与脱敏手机号，不保存完整手机号。
"""
from __future__ import annotations

import json
import threading
from datetime import datetime

import db_store

KEY = "official_pull_token"

_LOCK = threading.Lock()


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def load() -> dict | None:
    try:
        data = json.loads(db_store.get_setting(KEY) or "{}")
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    token = str(data.get("token") or "").strip()
    if not token:
        return None
    return {
        "token": token,
        "phone_masked": str(data.get("phone_masked") or ""),
        "created_at": str(data.get("created_at") or ""),
        "applied_at": str(data.get("applied_at") or ""),
    }


def save(token: str, phone_masked: str = "", created_at: str = "") -> dict:
    cleaned = str(token or "").strip()
    if not cleaned:
        raise ValueError("令牌不能为空")
    entry = {
        "token": cleaned,
        "phone_masked": str(phone_masked or ""),
        "created_at": str(created_at or ""),
        "applied_at": _now(),
    }
    with _LOCK:
        db_store.set_setting(KEY, json.dumps(entry, ensure_ascii=False, sort_keys=True))
    return entry


def clear() -> None:
    with _LOCK:
        db_store.delete_setting(KEY)


def status() -> dict:
    entry = load()
    if not entry:
        return {"configured": False}
    return {
        "configured": True,
        "phone_masked": entry["phone_masked"],
        "created_at": entry["created_at"],
        "applied_at": entry["applied_at"],
    }
