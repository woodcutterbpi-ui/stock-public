"""官方题材配置同步（公共侧拉取器）。

只从官方运营地址拉取「最新一份」题材配置，并**只写 root**
（`root_theme_alias` / `root_stock_mapping` / `root_theme_flag`）。
不创建、不修改任何日期版本；需要让最新交易日立刻生效时，单独调用
`stock_config.apply_root_to_latest()` / CLI 的 `--apply-latest`。
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

import concept_exclusion
import config_telemetry
import db_store
import pull_token_store

SCHEMA_VERSION = 1
TIMEOUT_SECONDS = 10
EXPORT_PATH = "/api/ops/config-share/export"
TOKEN_PATH = "/api/ops/config-share/token"
PULL_TOKEN_ENV = "OPS_CONFIG_PULL_TOKEN"
PHONE_RE = re.compile(r"^1[3-9]\d{9}$")
PULL_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,256}$")


def _stored_entry() -> dict | None:
    try:
        return pull_token_store.load()
    except Exception:  # noqa: BLE001 - 本机令牌读取失败按未配置处理
        return None


def pull_token(explicit: str | None = None) -> str:
    """令牌优先级：显式入参 > 环境变量 > 本机已保存令牌。"""
    for value in (explicit, os.getenv(PULL_TOKEN_ENV)):
        text = str(value or "").strip()
        if text:
            return text
    stored = _stored_entry()
    return str((stored or {}).get("token") or "").strip()


def token_status() -> dict:
    if (os.getenv(PULL_TOKEN_ENV) or "").strip():
        return {"configured": True, "source": "env"}
    stored = _stored_entry()
    if stored:
        return {
            "configured": True,
            "source": "stored",
            "phone_masked": stored.get("phone_masked", ""),
            "created_at": stored.get("created_at", ""),
            "applied_at": stored.get("applied_at", ""),
        }
    return {"configured": False, "source": "none"}


class OfficialConfigError(Exception):
    """拉取或校验官方配置失败；调用方应提示用户而不是 500。"""


def export_url() -> str:
    base = config_telemetry.ops_base_url()
    return f"{base}{EXPORT_PATH}" if base else ""


def token_endpoint_url() -> str:
    base = config_telemetry.ops_base_url()
    return f"{base}{TOKEN_PATH}" if base else ""


def _http_detail(exc: urllib.error.HTTPError) -> str:
    try:
        payload = json.loads(exc.read().decode("utf-8"))
    except Exception:  # noqa: BLE001 - 错误响应体不可读时忽略
        return ""
    if isinstance(payload, dict):
        return str(payload.get("detail") or "").strip()
    return ""


def apply_token(phone) -> dict:
    """向官方申请拉取令牌并保存在本机；只返回脱敏状态，不回传令牌全文。"""
    target = token_endpoint_url()
    if not target:
        raise OfficialConfigError(
            "未配置官方运营地址（theme/official_api.py），无法申请拉取令牌"
        )
    cleaned = str(phone or "").strip()
    if not PHONE_RE.fullmatch(cleaned):
        raise ValueError("手机号格式不正确")
    version = config_telemetry.app_version()
    body = json.dumps(
        {
            "schema_version": SCHEMA_VERSION,
            "phone": cleaned,
            "instance_id": config_telemetry.get_instance_id(),
            "app_version": version if version != "unknown" else "",
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        target,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": f"stock-theme/{version}",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        detail = _http_detail(exc)
        if exc.code == 400:
            raise OfficialConfigError(detail or "手机号格式不正确") from exc
        if exc.code == 429:
            raise OfficialConfigError(detail or "申请过于频繁，请稍后再试") from exc
        if exc.code == 503:
            raise OfficialConfigError(detail or "官方端暂不可用，请稍后再试") from exc
        raise OfficialConfigError(f"申请拉取令牌失败：{exc}") from exc
    except Exception as exc:  # noqa: BLE001 - 网络错误统一转成可提示异常
        raise OfficialConfigError(f"申请拉取令牌失败：{exc}") from exc
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise OfficialConfigError("官方令牌响应不是合法 JSON") from exc
    token = str(payload.get("token") or "").strip() if isinstance(payload, dict) else ""
    if not token:
        raise OfficialConfigError("官方令牌响应缺少令牌")
    pull_token_store.save(
        token,
        phone_masked=str(payload.get("phone_masked") or ""),
        created_at=str(payload.get("created_at") or ""),
    )
    return token_status()


def save_token(token) -> dict:
    """保存管理员从小程序复制的拉取令牌；不向官方申请，不回传令牌全文。"""
    cleaned = str(token or "").strip()
    if not PULL_TOKEN_RE.fullmatch(cleaned):
        raise ValueError("TOKEN 格式不正确")
    pull_token_store.save(cleaned)
    return token_status()


def _with_query(url: str, params: dict) -> str:
    values = {key: value for key, value in params.items() if value}
    if not values:
        return url
    separator = "&" if urllib.parse.urlparse(url).query else "?"
    return f"{url}{separator}{urllib.parse.urlencode(values)}"


def fetch_latest(url: str | None = None) -> dict:
    """拉取并校验官方配置；返回 `{aliases, parents, enabled, manual, exclude, source, exported_at}`。"""
    target = (url or export_url()).strip()
    if not target:
        raise OfficialConfigError(
            "未配置官方运营地址（theme/official_api.py），无法同步官方题材配置"
        )
    version = config_telemetry.app_version()
    target = _with_query(
        target,
        {
            "instance_id": config_telemetry.get_instance_id(),
            "app_version": version if version != "unknown" else "",
        },
    )
    headers = {
        "Accept": "application/json",
        "User-Agent": f"stock-theme/{version}",
    }
    token = pull_token()
    if token:
        headers["X-Pull-Token"] = token
    request = urllib.request.Request(
        target,
        method="GET",
        headers=headers,
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise OfficialConfigError(
                "拉取官方配置失败：令牌缺失或错误，请配置 OPS_CONFIG_PULL_TOKEN（需与官方端一致）"
            ) from exc
        if exc.code == 503:
            raise OfficialConfigError(
                "拉取官方配置失败：官方端未配置拉取令牌（OPS_CONFIG_PULL_TOKEN）"
            ) from exc
        raise OfficialConfigError(f"拉取官方配置失败：{exc}") from exc
    except Exception as exc:  # noqa: BLE001 - 网络/HTTP 错误统一转成可提示异常
        raise OfficialConfigError(f"拉取官方配置失败：{exc}") from exc
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise OfficialConfigError("官方配置不是合法 JSON") from exc
    return validate(payload)


def _clean_list(value) -> list[str]:
    if not isinstance(value, list):
        return []
    items: list[str] = []
    for item in value:
        text = str(item).strip()
        if text and text not in items:
            items.append(text)
    return items


def _clean_mapping(value, themes: dict) -> dict:
    if not isinstance(value, dict):
        return {}
    result: dict[str, list[str]] = {}
    for key, themes_value in value.items():
        name = str(key).strip()
        if not name:
            continue
        selected = [theme for theme in _clean_list(themes_value) if theme in themes]
        if selected:
            result[name] = selected
    return result


def validate(payload) -> dict:
    """校验结构并归一化；题材为空视为异常，避免把 root 清空。"""
    if not isinstance(payload, dict):
        raise OfficialConfigError("官方配置格式不正确")
    if payload.get("schema_version") != SCHEMA_VERSION:
        raise OfficialConfigError(
            f"官方配置版本不支持：{payload.get('schema_version')!r}"
        )
    config = payload.get("config")
    if not isinstance(config, dict):
        raise OfficialConfigError("官方配置缺少 config 字段")
    raw_aliases = config.get("aliases")
    if not isinstance(raw_aliases, dict):
        raise OfficialConfigError("官方配置缺少别名表")

    aliases: dict[str, list[str]] = {}
    for theme, values in raw_aliases.items():
        name = str(theme).strip()
        if not name:
            continue
        items = _clean_list(values)
        if items:
            aliases[name] = items
    if not aliases:
        raise OfficialConfigError("官方配置没有任何题材，已中止同步")

    parents: dict[str, str] = {}
    raw_parents = config.get("parents")
    if isinstance(raw_parents, dict):
        for theme, parent in raw_parents.items():
            name = str(theme).strip()
            parent_name = str(parent or "").strip()
            if name in aliases and parent_name and parent_name != name:
                parents[name] = parent_name

    raw_enabled = config.get("enabled")
    enabled: dict[str, bool] = {}
    for theme in aliases:
        enabled[theme] = True
    if isinstance(raw_enabled, dict):
        for theme, value in raw_enabled.items():
            name = str(theme).strip()
            if name in aliases:
                enabled[name] = bool(value)

    raw_excluded = config.get("excluded_concepts")
    excluded_concepts = None
    if raw_excluded is not None:
        try:
            excluded_concepts = concept_exclusion.clean(raw_excluded)
        except ValueError as exc:
            raise OfficialConfigError(f"官方配置的别名排除不合法：{exc}") from exc

    return {
        "aliases": aliases,
        "parents": parents,
        "enabled": enabled,
        "manual": _clean_mapping(config.get("manual"), aliases),
        "exclude": _clean_mapping(config.get("exclude"), aliases),
        "excluded_concepts": excluded_concepts,
        "source": payload.get("source") if isinstance(payload.get("source"), dict) else {},
        "exported_at": payload.get("exported_at"),
    }


def counts(payload: dict) -> dict:
    excluded = payload.get("excluded_concepts")
    return {
        "themes": len(payload["aliases"]),
        "manual": len(payload["manual"]),
        "exclude": len(payload["exclude"]),
        "disabled": sum(1 for value in payload["enabled"].values() if not value),
        "excluded_concepts": len(excluded) if excluded is not None else None,
    }


def apply_root(payload: dict, apply_latest: bool = False) -> dict:
    """在一个事务内整体替换 root 配置与停用标记。

    `apply_latest=True` 时把 root 同时复制为最新交易日的日期版本（更早的历史版本
    不变），返回体附 `applied_date`（无交易日数据时为 `None`）。官方配置携带
    `excluded_concepts` 时同步写入本机别名排除（缺失则保持本机设置不变）。
    """
    disabled = {theme for theme, value in payload["enabled"].items() if not value}
    applied_date = None
    with db_store.transaction() as cur:
        db_store.replace_root_configs(
            cur, payload["aliases"], payload["manual"], payload["exclude"],
            payload["parents"],
        )
        db_store.replace_root_flags(cur, disabled)
        if apply_latest:
            cur.execute("SELECT MAX(trade_date) AS date FROM data_batch")
            latest = (cur.fetchone() or {}).get("date")
            if latest:
                db_store.replace_version_configs(
                    cur, latest, payload["aliases"], payload["manual"],
                    payload["exclude"], note="official sync", parents=payload["parents"],
                )
                db_store.replace_version_flags(cur, "root", latest)
                applied_date = latest
    if payload.get("excluded_concepts") is not None:
        concept_exclusion.set_keywords(payload["excluded_concepts"])
    result = counts(payload)
    result["applied_date"] = applied_date
    return result


def sync_official(url: str | None = None, dry_run: bool = False) -> dict:
    """拉取官方配置，写入 root 并应用到最新交易日；`dry_run` 只校验并返回计数。"""
    payload = fetch_latest(url)
    result = {
        "ok": True,
        "config_version": "root",
        "created_versions": 0,
        "source": payload["source"],
        "exported_at": payload["exported_at"],
        "counts": counts(payload),
        "dry_run": dry_run,
    }
    if dry_run:
        return result
    applied = apply_root(payload, apply_latest=True)
    result["applied_date"] = applied.get("applied_date")
    result["recompute_dates"] = (
        [applied["applied_date"]] if applied.get("applied_date") else []
    )
    return result


def clear_official_config(clear_token: bool = False) -> dict:
    """清空 root，并删除同步时生成的最新交易日配置副本；可选删除本机拉取令牌。

    更早的历史版本保持不变；删除后该日期自动回退到上一个本地快照，没有则为空。
    """
    deleted_version = None
    with db_store.transaction() as cur:
        db_store.replace_root_configs(cur, {}, {}, {}, {})
        db_store.replace_root_flags(cur, set())
        cur.execute("SELECT MAX(trade_date) AS date FROM data_batch")
        latest = (cur.fetchone() or {}).get("date")
        if latest:
            cur.execute(
                "SELECT 1 AS ok FROM config_version WHERE version_id = %s", (latest,)
            )
            if cur.fetchone():
                db_store.delete_version(cur, latest)
                deleted_version = latest
    token_cleared = False
    if clear_token:
        pull_token_store.clear()
        token_cleared = True
    concept_exclusion.reset_keywords()
    return {
        "ok": True,
        "root_cleared": True,
        "deleted_version": deleted_version,
        "token_cleared": token_cleared,
        "excluded_reset": True,
        # 空配置也允许重算（见 maintenance），前端据此把洞察页入队重算
        "recompute_dates": [latest] if latest else [],
    }
