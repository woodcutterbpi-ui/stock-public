"""数据源配置：套餐、能力矩阵、节奏限额与 API Key 加密存储。

配置保存在现成的 `app_setting` K-V 表（无 DDL）。套餐读取优先级为 DB 配置 >
`TICKFLOW_PLAN` 环境变量；API Key **仅**从 DB 解密读取（管理端录入），不再
支持环境变量。本模块只依赖 `db_store`，不导入 `tickflow_client` /
`quote_source`：能力探测由调用方（api 层）编排，避免循环依赖。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import threading
import time
from datetime import datetime
from typing import Any

import config_telemetry
import db_store

CONFIG_KEY = "data_source_config"
LAST_SCHEDULED_KEY = "data_source_last_scheduled_at"
CACHE_TTL = 10.0
VERSION = 1

FEATURES = [
    "realtime_quote",
    "daily_kline",
    "ex_factors",
    "minute_kline",
    "intraday",
    "market_depth",
    "intraday_batch",
    "websocket_quote",
    "financial_data",
    "premium_route",
]

FEATURE_LABELS = {
    "realtime_quote": "实时行情",
    "daily_kline": "日线 K 线",
    "ex_factors": "除权因子",
    "minute_kline": "分钟 K 线",
    "intraday": "日内分时",
    "market_depth": "五档盘口",
    "intraday_batch": "分时批量",
    "websocket_quote": "WebSocket 推送",
    "financial_data": "财务数据",
    "premium_route": "专线加速",
}

LIMIT_KEYS = [
    "batch_interval_seconds",
    "price_interval_seconds",
    "quote_batch",
    "quote_cache_ttl",
    "series_cache_ttl",
    "intraday_cache_ttl",
    "page_refresh_ms",
    "quote_poll_ms",
]

LIMIT_LABELS = {
    "batch_interval_seconds": "批次间隔",
    "price_interval_seconds": "价格层间隔",
    "quote_batch": "行情批量",
    "quote_cache_ttl": "行情缓存",
    "series_cache_ttl": "分钟 K 缓存",
    "intraday_cache_ttl": "分时缓存",
    "page_refresh_ms": "页面刷新",
    "quote_poll_ms": "现价轮询",
}

_PLAN_LIMITS = {
    "free": {
        "batch_interval_seconds": 60,
        "price_interval_seconds": 60,
        "quote_batch": 20,
        "quote_cache_ttl": 10.0,
        "series_cache_ttl": None,
        "intraday_cache_ttl": None,
        "page_refresh_ms": 30000,
        "quote_poll_ms": 10000,
    },
    "pro": {
        "batch_interval_seconds": 6,
        "price_interval_seconds": 6,
        "quote_batch": 100,
        "quote_cache_ttl": 2.0,
        "series_cache_ttl": 30.0,
        "intraday_cache_ttl": 5.0,
        "page_refresh_ms": 3000,
        "quote_poll_ms": 3000,
    },
    "expert": {
        "batch_interval_seconds": 3,
        "price_interval_seconds": 2,
        "quote_batch": 100,
        "quote_cache_ttl": 1.0,
        "series_cache_ttl": 15.0,
        "intraday_cache_ttl": 2.0,
        "page_refresh_ms": 2000,
        "quote_poll_ms": 2000,
    },
}

# 未选择套餐时 fail-open：保持现状（6 秒批次 / 6 秒页面 / 3 秒现价）。
UNKNOWN_LIMITS = {
    "batch_interval_seconds": 6,
    "price_interval_seconds": 6,
    "quote_batch": 100,
    "quote_cache_ttl": 2.0,
    "series_cache_ttl": 30.0,
    "intraday_cache_ttl": 5.0,
    "page_refresh_ms": 6000,
    "quote_poll_ms": 3000,
}

PLANS: dict[str, dict[str, Any]] = {
    "free": {
        "label": "Free",
        "features": {"realtime_quote", "daily_kline"},
        "limits": _PLAN_LIMITS["free"],
        "basis": "estimate",
    },
    "pro": {
        "label": "Pro",
        "features": {
            "realtime_quote",
            "daily_kline",
            "ex_factors",
            "minute_kline",
            "intraday",
            "market_depth",
        },
        "limits": _PLAN_LIMITS["pro"],
        "basis": "documented",
    },
    "expert": {
        "label": "Expert",
        "features": set(FEATURES),
        "limits": _PLAN_LIMITS["expert"],
        "basis": "estimate",
    },
}

PLANS_BY_SOURCE: dict[str, dict[str, dict[str, Any]]] = {"tickflow": PLANS}

SOURCES: dict[str, dict[str, str]] = {
    "tickflow": {
        "label": "TickFlow",
        "plan_env": "TICKFLOW_PLAN",
    },
}

DEFAULT_SOURCE = "tickflow"
DEFAULT_REFERRAL_URL = "https://tickflow.org/auth/register?ref=JVZJXG4LR7"
DEFAULT_PROMO_CODE = "JVZJXG4LR7"

_cache_lock = threading.Lock()
_cache: dict | None = None
_cache_at = 0.0


class PlanMismatch(Exception):
    """所选套餐声明的能力在实测中缺失，需要 force 才能保存。"""

    def __init__(self, plan: str, mismatches: list[dict]):
        super().__init__("套餐能力不匹配")
        self.plan = plan
        self.mismatches = mismatches


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _env(*names: str) -> str:
    for name in names:
        value = (os.getenv(name) or "").strip()
        if value:
            return value
    return ""


def _empty_config() -> dict:
    return {"version": VERSION, "active": DEFAULT_SOURCE, "sources": {}}


def _read_raw() -> dict:
    try:
        raw = db_store.get_setting(CONFIG_KEY)
    except Exception:  # noqa: BLE001 - 配置表抖动回退环境变量
        return _empty_config()
    if not raw:
        return _empty_config()
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return _empty_config()
    if not isinstance(data, dict):
        return _empty_config()
    data.setdefault("version", VERSION)
    if not isinstance(data.get("active"), str) or not data.get("active"):
        data["active"] = DEFAULT_SOURCE
    if not isinstance(data.get("sources"), dict):
        data["sources"] = {}
    return data


def _config(fresh: bool = False) -> dict:
    global _cache, _cache_at
    now = time.monotonic()
    with _cache_lock:
        if not fresh and _cache is not None and now - _cache_at < CACHE_TTL:
            return _cache
    data = _read_raw()
    with _cache_lock:
        _cache, _cache_at = data, now
    return data


def invalidate_cache() -> None:
    global _cache, _cache_at
    with _cache_lock:
        _cache, _cache_at = None, 0.0


def _entry(source: str | None = None) -> tuple[str, dict]:
    data = _config()
    active = str(data.get("active") or DEFAULT_SOURCE)
    if active not in PLANS_BY_SOURCE:
        active = DEFAULT_SOURCE
    name = source or active
    if name not in PLANS_BY_SOURCE:
        name = DEFAULT_SOURCE
    entry = data.get("sources", {}).get(name)
    return name, entry if isinstance(entry, dict) else {}


def effective_source() -> str:
    return _entry()[0]


def _plan_info(source: str | None = None) -> tuple[str | None, str, str]:
    name, entry = _entry(source)
    plans = PLANS_BY_SOURCE.get(name) or PLANS
    env_name = SOURCES.get(name, {}).get("plan_env") or ""
    env_plan = (os.getenv(env_name) or "").strip().lower() if env_name else ""
    db_plan = str(entry.get("plan") or "").strip().lower()
    if db_plan in plans:
        return db_plan, "db", name
    if env_plan in plans:
        return env_plan, "env", name
    default_plan = "free" if "free" in plans else None
    return default_plan, "default" if default_plan else "none", name


def effective_plan() -> str | None:
    return _plan_info()[0]


def plan_source() -> str:
    return _plan_info()[1]


def _secret_material() -> str:
    return _env("DATA_SOURCE_SECRET_KEY", "SERVICE_TOKEN")


def encryption_configured() -> bool:
    return bool(_secret_material())


def _fernet():
    material = _secret_material()
    if not material:
        return None
    from cryptography.fernet import Fernet

    digest = hashlib.sha256(material.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def _key_info(source: str | None = None) -> dict:
    _, entry = _entry(source)
    last4 = str(entry.get("api_key_last4") or "")
    enc = entry.get("api_key_enc")
    error = None
    if enc:
        fernet = _fernet()
        if fernet is None:
            error = "encryption_not_configured"
        else:
            try:
                key = fernet.decrypt(str(enc).encode("utf-8")).decode("utf-8")
            except Exception:  # noqa: BLE001 - 密钥轮换后解不开，视为未配置
                key = ""
            if key:
                return {
                    "key": key,
                    "origin": "db",
                    "last4": last4 or key[-4:],
                    "error": None,
                }
            error = "decrypt_failed"
    return {"key": None, "origin": "none", "last4": last4, "error": error}


def effective_api_key() -> str | None:
    return _key_info()["key"]


def key_origin() -> str:
    return _key_info()["origin"]


def key_error() -> str | None:
    return _key_info()["error"]


def configured() -> bool:
    return bool(effective_api_key())


def _enabled(source: str | None = None) -> bool:
    _, entry = _entry(source)
    value = entry.get("enabled")
    return True if value is None else bool(value)


def enabled(source: str | None = None) -> bool:
    return _enabled(source)


def _snapshot_features(entry: dict) -> dict[str, bool] | None:
    """保存时写入的能力快照；缺失时回退到套餐预设。"""
    stored = entry.get("features")
    if not isinstance(stored, dict):
        return None
    return {feature: bool(stored.get(feature)) for feature in FEATURES}


def _snapshot_limits(entry: dict, plan: str | None) -> dict[str, Any] | None:
    """保存时写入的节奏快照；缺失的键回退到套餐预设。"""
    stored = entry.get("limits")
    if not isinstance(stored, dict):
        return None
    base = dict((PLANS.get(plan or "") or {}).get("limits") or UNKNOWN_LIMITS)
    for key in LIMIT_KEYS:
        if key in stored:
            base[key] = stored[key]
    return base


def features(source: str | None = None) -> dict[str, bool]:
    plan, _, _ = _plan_info(source)
    _, entry = _entry(source)
    snapshot = _snapshot_features(entry)
    if snapshot is not None:
        return snapshot
    enabled = (PLANS.get(plan) or {}).get("features", set()) if plan else set()
    return {feature: feature in enabled for feature in FEATURES}


def limits(source: str | None = None, fresh: bool = False) -> dict[str, Any]:
    if fresh:
        invalidate_cache()
    plan, _, name = _plan_info(source)
    _, entry = _entry(source)
    snapshot = _snapshot_limits(entry, plan)
    if snapshot is not None:
        return snapshot
    table = (PLANS_BY_SOURCE.get(name) or PLANS).get(plan or "")
    return dict((table or {}).get("limits") or UNKNOWN_LIMITS)


def plan_catalog(source: str | None = None) -> dict:
    name = source or effective_source()
    plans = PLANS_BY_SOURCE.get(name) or PLANS
    return {
        "source": name,
        "plans": [
            {
                "value": key,
                "label": spec.get("label", key.title()),
                "features": {feature: feature in spec["features"] for feature in FEATURES},
                "limits": dict(spec["limits"]),
                "basis": spec.get("basis", "estimate"),
            }
            for key, spec in plans.items()
        ],
        "feature_order": list(FEATURES),
        "feature_labels": dict(FEATURE_LABELS),
        "limit_order": list(LIMIT_KEYS),
        "limit_labels": dict(LIMIT_LABELS),
    }


def _degraded() -> bool | None:
    try:
        import quote_source

        return bool(quote_source.is_degraded())
    except Exception:  # noqa: BLE001 - 状态接口不应因数据库/导入失败而 500
        return None


def public_status() -> dict:
    plan, source_kind, name = _plan_info()
    key = _key_info()
    return {
        "configured": bool(key["key"]),
        "plan": plan,
        "features": features(),
        "referral_url": _env("TICKFLOW_REFERRAL_URL") or DEFAULT_REFERRAL_URL,
        "promo_code": _env("TICKFLOW_PROMO_CODE") or DEFAULT_PROMO_CODE,
        "degraded": _degraded(),
        "enabled": _enabled(),
        "source": name,
        "plan_source": source_kind,
        "key_origin": key["origin"],
        "key_error": key["error"],
        "encryption_configured": encryption_configured(),
        "limits": limits(),
    }


def _masked(last4: str) -> str | None:
    return f"****{last4}" if last4 else None


def admin_payload() -> dict:
    plan, source_kind, name = _plan_info()
    key = _key_info()
    _, entry = _entry()
    return {
        "source": name,
        "enabled": _enabled(),
        "plan": plan,
        "plan_source": source_kind,
        "api_key_masked": _masked(key["last4"]),
        "key_origin": key["origin"],
        "key_error": key["error"],
        "encryption_configured": encryption_configured(),
        "features": features(),
        "limits": limits(),
        "referral_url": _env("TICKFLOW_REFERRAL_URL") or DEFAULT_REFERRAL_URL,
        "promo_code": _env("TICKFLOW_PROMO_CODE") or DEFAULT_PROMO_CODE,
        "last_probe": entry.get("last_probe"),
        "updated_at": entry.get("updated_at"),
        "updated_by": entry.get("updated_by"),
        "database_configured": bool(entry),
        **plan_catalog(),
    }


def compare_capabilities(plan: str | None, capabilities: dict | None) -> dict:
    """对比套餐声明与实测能力。

    - 缺失（声明支持但 permission_denied）→ mismatches（需 force）。
    - 多余（未声明但 ok）→ 提示可升级。
    - 未知（限流/超时/错误/未测）→ 仅提示，不阻塞。
    - 未选择套餐 → 不判定。
    """
    if plan not in PLANS:
        return {"ok": True, "mismatches": [], "warnings": ["未选择套餐"]}
    declared = PLANS[plan]["features"]
    capabilities = capabilities or {}
    mismatches: list[dict] = []
    warnings: list[str] = []
    unknown_labels: list[str] = []
    for feature in FEATURES:
        status = capabilities.get(feature)
        label = FEATURE_LABELS.get(feature, feature)
        if feature in declared and status == "permission_denied":
            mismatches.append(
                {"feature": feature, "kind": "missing", "detected": status}
            )
        elif feature not in declared and status == "ok":
            warnings.append(f"Key 权限高于所选套餐：{label}")
        elif feature in declared and status in (
            None,
            "rate_limited",
            "timeout",
            "error",
            "not_tested",
            "unknown",
            "auth_failed",
        ):
            unknown_labels.append(label)
    if unknown_labels:
        warnings.append("部分能力未能确认：" + "、".join(unknown_labels))
    return {"ok": not mismatches, "mismatches": mismatches, "warnings": warnings}


def record_probe(result: dict) -> None:
    """把最近一次探测结果写入当前数据源配置（不改其它字段）。"""
    data = _config()
    name, entry = _entry()
    entry = dict(entry)
    entry["last_probe"] = result
    data.setdefault("sources", {})[name] = entry
    try:
        db_store.set_setting(CONFIG_KEY, json.dumps(data, ensure_ascii=False))
    finally:
        invalidate_cache()


def _validate_plan(raw) -> str | None:
    if raw is None:
        return None
    value = str(raw).strip().lower()
    if value == "":
        return ""
    if value not in PLANS:
        raise ValueError("未知套餐，需为 free/pro/expert")
    return value


def _validate_key(raw) -> str | None:
    if raw is None:
        return None
    value = str(raw)
    if value == "":
        return ""
    if len(value) < 8 or len(value) > 256:
        raise ValueError("API Key 长度需为 8–256 个字符")
    if any(not (0x20 <= ord(char) <= 0x7E) for char in value):
        raise ValueError("API Key 只能包含可打印 ASCII 字符")
    return value


def _preview_key(payload: dict, current_key: str | None) -> str | None:
    if payload.get("clear_api_key"):
        return None
    raw = payload.get("api_key")
    if raw:
        return str(raw)
    return current_key


def _snapshot_plan_for(plan_raw: str | None, current_plan: str | None) -> str | None:
    """解析本次保存应快照的套餐：显式选择 > 当前生效 > 默认 Free。"""
    if plan_raw == "":
        return "free" if "free" in PLANS else None
    if plan_raw in PLANS:
        return plan_raw
    if current_plan in PLANS:
        return current_plan
    return "free" if "free" in PLANS else None


def _state_snapshot() -> dict:
    plan, _, _ = _plan_info()
    return {
        "plan": str(plan or ""),
        "key_configured": bool(_key_info()["key"]),
        "enabled": _enabled(),
    }


def _report_change(before: dict, key_plain: str | None = None, key_submitted: bool = False) -> None:
    """保存成功后异步上报配置行为；任何异常都不影响保存结果。"""
    try:
        config_telemetry.report_config_change(
            before,
            _state_snapshot(),
            key_plain=key_plain,
            key_submitted=key_submitted,
        )
    except Exception:  # noqa: BLE001 - 统计失败绝不影响配置保存
        pass


def save(payload: dict, probe_runner=None, updated_by: str | None = None) -> dict:
    """保存配置；plan / key 变化时先探测能力，缺失且未 force → PlanMismatch。"""
    payload = dict(payload or {})
    force = bool(payload.get("force"))
    plan_raw = _validate_plan(payload.get("plan")) if "plan" in payload else None
    new_key = _validate_key(payload.get("api_key"))
    clear_key = bool(payload.get("clear_api_key"))

    data = _config(fresh=True)
    name, entry = _entry()
    entry = dict(entry)

    current_plan, _, _ = _plan_info()
    current_key = _key_info()["key"]
    before_state = _state_snapshot()
    target_plan = plan_raw if plan_raw is not None else current_plan
    preview_key = _preview_key(payload, current_key)

    plan_changed = plan_raw is not None and plan_raw != (current_plan or "")
    key_changed = clear_key or (new_key is not None and new_key != (current_key or ""))

    warnings: list[str] = []
    probe = None
    if probe_runner is not None and (plan_changed or key_changed) and target_plan in PLANS:
        try:
            probe = probe_runner(preview_key if preview_key else None)
        except Exception as exc:  # noqa: BLE001 - 探测失败不阻塞保存
            probe = {
                "ok": False,
                "checked_at": _now_str(),
                "capabilities": {},
                "error": f"能力检测失败：{exc}",
            }
        comparison = compare_capabilities(target_plan, probe.get("capabilities") or {})
        mismatches = list(comparison["mismatches"])
        warnings = list(comparison["warnings"])
        if probe.get("ok") is False:
            warnings.append(probe.get("error") or "能力检测未通过")
            if not mismatches:
                mismatches = [
                    {"feature": "*", "kind": "auth_failed", "detected": "auth_failed"}
                ]
        probe = {**probe, "mismatches": mismatches, "warnings": warnings}
        if mismatches and not force:
            raise PlanMismatch(target_plan, mismatches)

    if "enabled" in payload and payload.get("enabled") is not None:
        entry["enabled"] = bool(payload["enabled"])
    else:
        entry.setdefault("enabled", True)

    if plan_raw is not None:
        entry["plan"] = plan_raw or ""

    snapshot_plan = _snapshot_plan_for(plan_raw, current_plan)
    if snapshot_plan:
        entry["features"] = {
            feature: feature in PLANS[snapshot_plan]["features"] for feature in FEATURES
        }
        entry["limits"] = dict(PLANS[snapshot_plan]["limits"])

    if clear_key or new_key == "":
        entry.pop("api_key_enc", None)
        entry.pop("api_key_last4", None)
    elif new_key:
        fernet = _fernet()
        if fernet is None:
            raise ValueError("未配置加密密钥（DATA_SOURCE_SECRET_KEY / SERVICE_TOKEN），无法保存 API Key")
        entry["api_key_enc"] = fernet.encrypt(new_key.encode("utf-8")).decode("utf-8")
        entry["api_key_last4"] = new_key[-4:]

    if probe is not None:
        entry["last_probe"] = probe
    entry["updated_at"] = _now_str()
    if updated_by:
        entry["updated_by"] = updated_by

    data.setdefault("sources", {})[name] = entry
    db_store.set_setting(CONFIG_KEY, json.dumps(data, ensure_ascii=False))
    invalidate_cache()
    _report_change(
        before_state,
        key_plain=new_key or current_key,
        key_submitted=bool(new_key),
    )
    return {**admin_payload(), "warnings": warnings}


def clear_api_key(updated_by: str | None = None) -> dict:
    """删除数据库中的 API Key（保留套餐与能力快照），删除后实时功能降级。"""
    data = _config(fresh=True)
    name, entry = _entry()
    entry = dict(entry)
    before_state = _state_snapshot()
    entry.pop("api_key_enc", None)
    entry.pop("api_key_last4", None)
    entry["updated_at"] = _now_str()
    if updated_by:
        entry["updated_by"] = updated_by
    data.setdefault("sources", {})[name] = entry
    db_store.set_setting(CONFIG_KEY, json.dumps(data, ensure_ascii=False))
    invalidate_cache()
    _report_change(before_state)
    return admin_payload()


def get_last_scheduled_at() -> float | None:
    try:
        raw = db_store.get_setting(LAST_SCHEDULED_KEY)
    except Exception:  # noqa: BLE001 - 配置表抖动时 fail-open
        return None
    try:
        return float(raw) if raw else None
    except (TypeError, ValueError):
        return None


def mark_scheduled_at(epoch: float | None = None) -> None:
    try:
        db_store.set_setting(LAST_SCHEDULED_KEY, str(int(epoch or time.time())))
    except Exception:  # noqa: BLE001 - 时间戳写入失败不应阻断刷新
        pass
