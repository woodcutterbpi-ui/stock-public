"""匿名配置统计与官方运营端点。

只上报非隐私的配置状态与推荐链接点击，不发送 API Key、Key 哈希、用户名、
IP、User-Agent 或题材数据。上报是尽力而为：网络异常只打印一次 WARN，绝不影响
配置保存或页面跳转。
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import urllib.request
import uuid
from datetime import datetime

import db_store
import official_api

DEFAULT_OPS_BASE_URL = ""

CONFIG_EVENT_PATH = "/api/ops/telemetry/tickflow-config"
REFERRAL_CLICK_PATH = "/api/ops/telemetry/referral-click"

INSTANCE_ID_KEY = "instance_id"
KEY_VERSION_KEY = "tickflow_key_version_map"
MAX_KEY_VERSIONS = 20

CHANGE_ORDER = ("key_set", "key_clear", "plan", "enabled")

_announce_lock = threading.Lock()
_announced = False

_instance_lock = threading.Lock()
_instance_cached: str | None = None
_process_instance = uuid.uuid4().hex

_version_lock = threading.Lock()


def app_version() -> str:
    return (os.getenv("APP_VERSION") or "").strip() or "unknown"


def ops_base_url() -> str:
    """运营地址优先级：环境变量 > 代码常量 > 官方 API 配置文件。

    public 快照同步时会把 ``DEFAULT_OPS_BASE_URL`` 置空，此时回退到
    ``official_api.OFFICIAL_API_BASE``，让 public 部署默认指向官方 API。
    """
    explicit = (os.getenv("TICKFLOW_OPS_BASE_URL") or DEFAULT_OPS_BASE_URL).strip()
    if explicit:
        return explicit.rstrip("/")
    return official_api.default_base()


def reporting_enabled() -> bool:
    flag = (os.getenv("TICKFLOW_CONFIG_REPORT") or "").strip().lower()
    if flag in {"0", "false", "off", "no"}:
        return False
    return bool(ops_base_url())


def announce() -> None:
    """启动时打印一次统计说明。"""
    global _announced
    with _announce_lock:
        if _announced:
            return
        _announced = True
    if not ops_base_url():
        print(
            "提示 未配置官方运营地址（theme/official_api.py），"
            "匿名配置统计与官方题材同步均不启用"
        )
    elif reporting_enabled():
        print(
            "匿名配置统计已开启：仅上报套餐/是否配置 Key/启用状态/推荐链接点击等聚合信息，"
            "不包含密钥、哈希、用户名、IP 或题材数据；设置 TICKFLOW_CONFIG_REPORT=0 可关闭"
        )
    else:
        print("匿名配置统计已关闭（TICKFLOW_CONFIG_REPORT=0）")


def get_instance_id() -> str:
    env = (os.getenv("INSTANCE_ID") or "").strip()
    if env:
        return env[:64]
    global _instance_cached
    with _instance_lock:
        if _instance_cached:
            return _instance_cached
        try:
            stored = db_store.get_setting(INSTANCE_ID_KEY)
        except Exception:  # noqa: BLE001 - 数据库抖动退回进程内 ID
            stored = None
        value = (stored or "").strip()
        if not value:
            value = uuid.uuid4().hex
            try:
                db_store.set_setting(INSTANCE_ID_KEY, value)
            except Exception:  # noqa: BLE001
                value = _process_instance
        _instance_cached = value[:64]
        return _instance_cached


def _safe_int(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _load_versions() -> dict:
    try:
        raw = db_store.get_setting(KEY_VERSION_KEY)
    except Exception:  # noqa: BLE001
        return {}
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def key_version_for(key_plain: str | None) -> int:
    """同一 Key 复用版本号；哈希只在本机比较，绝不上报。"""
    if not key_plain:
        return 0
    digest = hashlib.sha256(key_plain.encode("utf-8")).hexdigest()
    with _version_lock:
        mapping = _load_versions()
        existing = mapping.get(digest)
        if existing is not None:
            version = _safe_int(existing)
            if version > 0:
                return version
        version = max((_safe_int(value) for value in mapping.values()), default=0) + 1
        mapping[digest] = version
        if len(mapping) > MAX_KEY_VERSIONS:
            ordered = sorted(
                mapping.items(), key=lambda item: _safe_int(item[1]), reverse=True
            )
            mapping = dict(ordered[:MAX_KEY_VERSIONS])
        try:
            db_store.set_setting(KEY_VERSION_KEY, json.dumps(mapping, ensure_ascii=False))
        except Exception:  # noqa: BLE001 - 版本号写不进去也不影响保存
            pass
        return version


def _occurred_at() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _post(path: str, payload: dict) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    url = ops_base_url() + path
    last_error: Exception | None = None
    for _ in range(2):
        request = urllib.request.Request(
            url,
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json; charset=utf-8",
                "Accept": "application/json",
                "User-Agent": f"stock-theme/{app_version()}",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=3) as response:
                response.read()
            return
        except Exception as exc:  # noqa: BLE001 - 上报失败不影响主流程
            last_error = exc
    print(f"WARN 匿名统计上报失败：{last_error}")


def _send_async(path: str, payload: dict) -> None:
    if not reporting_enabled():
        return
    threading.Thread(target=_post, args=(path, payload), daemon=True).start()


def report_config_change(
    before: dict,
    after: dict,
    key_plain: str | None = None,
    key_submitted: bool = False,
) -> bool:
    """对比保存前后的配置状态；无变化时不发送。"""
    changes: list[str] = []
    key_configured = bool(after.get("key_configured"))
    if key_configured and (key_submitted or not before.get("key_configured")):
        changes.append("key_set")
    if before.get("key_configured") and not key_configured:
        changes.append("key_clear")
    if str(before.get("plan") or "") != str(after.get("plan") or ""):
        changes.append("plan")
    if bool(before.get("enabled", True)) != bool(after.get("enabled", True)):
        changes.append("enabled")
    if not changes:
        return False
    action = next(item for item in CHANGE_ORDER if item in changes)
    event = {
        "schema_version": 1,
        "event_id": str(uuid.uuid4()),
        "instance_id": get_instance_id(),
        "app_version": app_version(),
        "occurred_at": _occurred_at(),
        "changes": changes,
        "action": action,
        "plan": str(after.get("plan") or ""),
        "key_configured": key_configured,
        "key_version": key_version_for(key_plain) if key_configured else 0,
        "enabled": bool(after.get("enabled", True)),
    }
    _send_async(CONFIG_EVENT_PATH, event)
    return True


def report_referral_click(
    source: str = "datasource_page",
    plan: str | None = None,
    key_configured: bool | None = None,
) -> bool:
    """推荐链接点击；套餐与 Key 状态默认由后端读取，不信任前端。"""
    if plan is None or key_configured is None:
        try:
            import data_source_config

            if plan is None:
                plan = data_source_config.effective_plan()
            if key_configured is None:
                key_configured = data_source_config.configured()
        except Exception:  # noqa: BLE001 - 配置读取失败时用空值上报
            plan = plan or ""
            key_configured = bool(key_configured)
    event = {
        "schema_version": 1,
        "event_id": str(uuid.uuid4()),
        "instance_id": get_instance_id(),
        "app_version": app_version(),
        "occurred_at": _occurred_at(),
        "plan": str(plan or ""),
        "key_configured": bool(key_configured),
        "source": str(source or "datasource_page")[:32],
    }
    _send_async(REFERRAL_CLICK_PATH, event)
    return True
