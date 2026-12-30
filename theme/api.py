#!/usr/bin/env python3
"""题材排名 FastAPI 服务（数据源：MySQL；akshare 采集直接写库，运行时不读 CSV）。"""
import os
import re
import secrets
import threading
import time
from datetime import datetime
from pathlib import Path
from statistics import median

from fastapi import (
    Cookie,
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

import data_source
import concept_exclusion
import config_telemetry
import data_source_config
import db_store
import insight
import intraday
import intraday_chart
import ladder
import live_quotes
import maintenance
import official_config
import quote_source
import stock_config
import stock_daily
import stock_f10
import stock_lookup
import stock_marks
import stock_quote
import strongest_theme as st
import theme_roles
import tickflow_client as tc
import users
import watchlist
import watchlist_quotes
import watch_recent
from almanac.service import calendar_payload, display_mode_payload

BASE_DIR = Path(__file__).resolve().parent

app = FastAPI(title="题材排名 API", version="1.34.0")

# 只读公开数据；H5 与小程序均可能从其它源直接访问
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "OPTIONS", "POST", "PUT", "DELETE"],
    allow_headers=["*"],
)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.on_event("startup")
def _start_live_quotes() -> None:
    """启动价格层线程；失败只记录，不影响 API 可用性。"""
    try:
        live_quotes.start()
    except Exception as exc:  # noqa: BLE001
        print(f"WARN 价格层启动失败：{exc}")


@app.on_event("startup")
def _announce_telemetry() -> None:
    try:
        config_telemetry.announce()
    except Exception as exc:  # noqa: BLE001 - 统计说明不应阻断启动
        print(f"WARN 统计说明打印失败：{exc}")


@app.get("/api/data-source")
def get_data_source():
    """数据源状态：是否配置 TickFlow、套餐能力、推荐链接；不返回 Key。"""
    return data_source.status()


class DataSourceConfigRequest(BaseModel):
    source: str | None = None
    enabled: bool | None = None
    plan: str | None = None
    api_key: str | None = None
    clear_api_key: bool | None = None
    force: bool | None = None


class DataSourceProbeRequest(BaseModel):
    plan: str | None = None
    api_key: str | None = None


@app.get("/api/display-mode")
def get_display_mode():
    return display_mode_payload()


class LoginRequest(BaseModel):
    username: str
    password: str


def _session_token(
    x_session_token: str | None,
    local_session: str | None,
) -> str | None:
    token = (x_session_token or "").strip() or (local_session or "").strip()
    return token or None


def current_user(
    x_session_token: str | None = Header(None, alias="X-Session-Token"),
    local_session: str | None = Cookie(None, alias=users.SESSION_COOKIE),
) -> dict:
    user = users.session_user(_session_token(x_session_token, local_session))
    if not user:
        raise HTTPException(status_code=401, detail="未登录或登录已过期")
    return user


def optional_user(
    x_session_token: str | None = Header(None, alias="X-Session-Token"),
    local_session: str | None = Cookie(None, alias=users.SESSION_COOKIE),
) -> dict | None:
    return users.session_user(_session_token(x_session_token, local_session))


def require_admin(user: dict = Depends(current_user)) -> dict:
    if not user.get("is_admin"):
        raise HTTPException(status_code=403, detail="需要管理员权限")
    return user


def _service_token() -> str:
    return (os.getenv("SERVICE_TOKEN") or "").strip()


def require_refresh_auth(
    x_service_token: str | None = Header(None, alias="X-Service-Token"),
    x_admin_token: str | None = Header(None, alias="X-Admin-Token"),
    x_session_token: str | None = Header(None, alias="X-Session-Token"),
    local_session: str | None = Cookie(None, alias=users.SESSION_COOKIE),
) -> None:
    expected = _service_token()
    token = (x_service_token or x_admin_token or "").strip()
    if expected and token and secrets.compare_digest(token, expected):
        return
    user = users.session_user(_session_token(x_session_token, local_session))
    if not user:
        raise HTTPException(status_code=401, detail="需要服务令牌或管理员登录")
    if not user.get("is_admin"):
        raise HTTPException(status_code=403, detail="需要管理员权限")


def _client_ip(request: Request) -> str:
    # nginx 把真实对端追加到 X-Forwarded-For 末尾，取最后一跳避免客户端伪造首项绕过限流。
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        hops = [part.strip() for part in forwarded.split(",") if part.strip()]
        if hops:
            return hops[-1]
    return request.client.host if request.client else "unknown"


def _cookie_secure(request: Request) -> bool:
    proto = request.headers.get("x-forwarded-proto", "").split(",", 1)[0].strip()
    return proto == "https" or request.url.scheme == "https"


@app.post("/api/auth/login")
def auth_login(payload: LoginRequest, request: Request, response: Response):
    username = payload.username.strip()
    throttle_key = f"{_client_ip(request)}:{username.lower()}"
    remaining = users.login_throttle_remaining(throttle_key)
    if remaining:
        raise HTTPException(
            status_code=429, detail=f"尝试过于频繁，请 {remaining} 秒后再试"
        )
    user = users.authenticate(username, payload.password)
    if not user:
        users.record_login_failure(throttle_key)
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    users.clear_login_failures(throttle_key)
    token = users.create_session(user["id"])
    response.set_cookie(
        users.SESSION_COOKIE,
        token,
        max_age=users.SESSION_TTL_DAYS * 86400,
        httponly=True,
        samesite="lax",
        secure=_cookie_secure(request),
        path="/",
    )
    return {"ok": True, "token": token, "user": user}


@app.post("/api/auth/logout")
def auth_logout(
    request: Request,
    response: Response,
    x_session_token: str | None = Header(None, alias="X-Session-Token"),
    local_session: str | None = Cookie(None, alias=users.SESSION_COOKIE),
):
    users.delete_session(_session_token(x_session_token, local_session))
    response.delete_cookie(users.SESSION_COOKIE, path="/")
    return {"ok": True}


@app.get("/api/auth/me")
def auth_me(
    x_session_token: str | None = Header(None, alias="X-Session-Token"),
    local_session: str | None = Cookie(None, alias=users.SESSION_COOKIE),
):
    user = users.session_user(_session_token(x_session_token, local_session))
    if not user:
        raise HTTPException(status_code=401, detail="未登录或登录已过期")
    return {"ok": True, "user": user}


@app.get("/api/auth/verify")
def auth_verify(
    x_session_token: str | None = Header(None, alias="X-Session-Token"),
    local_session: str | None = Cookie(None, alias=users.SESSION_COOKIE),
):
    if not users.session_user(_session_token(x_session_token, local_session)):
        raise HTTPException(status_code=401, detail="未登录或登录已过期")
    return Response(status_code=204)


@app.get("/api/data-source/config")
def get_data_source_config(_admin: dict = Depends(require_admin)):
    return data_source_config.admin_payload()


@app.post("/api/data-source/probe")
def probe_data_source(
    payload: DataSourceProbeRequest,
    _admin: dict = Depends(require_admin),
):
    """用给定 Key 探测实际能力；不写库、不回显 Key。"""
    result = tc.probe_capabilities(payload.api_key or None)
    comparison = data_source_config.compare_capabilities(
        payload.plan or data_source_config.effective_plan(),
        result.get("capabilities") or {},
    )
    return {
        **result,
        "plan": payload.plan or data_source_config.effective_plan(),
        "mismatches": comparison["mismatches"],
        "warnings": comparison["warnings"],
    }


@app.put("/api/data-source/config")
def update_data_source_config(
    payload: DataSourceConfigRequest,
    _admin: dict = Depends(require_admin),
):
    try:
        return data_source_config.save(
            payload.model_dump(exclude_none=True),
            probe_runner=tc.probe_capabilities,
            updated_by=str(_admin.get("username") or ""),
        )
    except data_source_config.PlanMismatch as exc:
        labels = [
            data_source_config.FEATURE_LABELS.get(item.get("feature"), item.get("feature"))
            for item in exc.mismatches
            if item.get("feature") != "*"
        ]
        detail = (
            f"所选套餐（{exc.plan}）缺少以下能力：{'、'.join(labels)}。确认仍要保存？"
            if labels
            else "API Key 能力检测未通过，确认仍要保存？"
        )
        return JSONResponse(
            status_code=409,
            content={
                "detail": detail,
                "code": "plan_mismatch",
                "plan": exc.plan,
                "mismatches": exc.mismatches,
            },
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/data-source/config/key")
def delete_data_source_key(_admin: dict = Depends(require_admin)):
    """删除数据库中的 API Key（保留套餐与能力快照）。"""
    return data_source_config.clear_api_key(updated_by=str(_admin.get("username") or ""))


class ReferralClickRequest(BaseModel):
    source: str | None = None


_REFERRAL_SOURCES = {"datasource_page"}
_REFERRAL_LIMIT = 30
_REFERRAL_WINDOW = 60.0
_referral_lock = threading.Lock()
_referral_hits: dict[str, list[float]] = {}


def _referral_allowed(ip: str) -> bool:
    now = time.monotonic()
    with _referral_lock:
        hits = [
            ts for ts in _referral_hits.get(ip, []) if now - ts < _REFERRAL_WINDOW
        ]
        allowed = len(hits) < _REFERRAL_LIMIT
        if allowed:
            hits.append(now)
        if hits:
            _referral_hits[ip] = hits
        else:
            _referral_hits.pop(ip, None)
        if len(_referral_hits) > 4096:
            for key in list(_referral_hits)[:1024]:
                _referral_hits.pop(key, None)
    return allowed


@app.post("/api/data-source/referral-click")
def track_referral_click(payload: ReferralClickRequest, request: Request):
    """本机公开端点：补齐实例身份后异步转发到私有运营端。超限仍返回 204。"""
    source = (payload.source or "datasource_page").strip() or "datasource_page"
    if source not in _REFERRAL_SOURCES:
        source = "datasource_page"
    if _referral_allowed(_client_ip(request)):
        try:
            config_telemetry.report_referral_click(source=source)
        except Exception:  # noqa: BLE001 - 点击统计失败不影响跳转
            pass
    return Response(status_code=204)


class UserCreateRequest(BaseModel):
    username: str
    password: str
    is_admin: bool = False


class UserPasswordRequest(BaseModel):
    password: str


class UserRenameRequest(BaseModel):
    username: str


class UserStateRequest(BaseModel):
    is_active: bool


class UserAdminRequest(BaseModel):
    is_admin: bool


def _user_http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, users.UserNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, (users.LastAdminError, users.DuplicateUserError)):
        return HTTPException(status_code=409, detail=str(exc))
    return HTTPException(status_code=400, detail=str(exc))


def _user_payload(user_id) -> dict:
    user = users.get_user(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    return user


@app.get("/api/users")
def list_users(_admin: dict = Depends(require_admin)):
    return {"ok": True, "users": users.list_users()}


@app.post("/api/users")
def create_user(payload: UserCreateRequest, _admin: dict = Depends(require_admin)):
    try:
        created = users.create_user(
            payload.username, payload.password, payload.is_admin
        )
    except ValueError as exc:
        raise _user_http_error(exc) from exc
    return {"ok": True, "user": created}


@app.put("/api/users/{user_id}/password")
def reset_user_password(
    user_id: int,
    payload: UserPasswordRequest,
    _admin: dict = Depends(require_admin),
):
    try:
        users.reset_password_by_id(user_id, payload.password)
    except ValueError as exc:
        raise _user_http_error(exc) from exc
    return {"ok": True, "user": _user_payload(user_id), "sessions_revoked": True}


@app.put("/api/users/{user_id}/username")
def rename_user(
    user_id: int,
    payload: UserRenameRequest,
    _admin: dict = Depends(require_admin),
):
    try:
        users.rename_user_by_id(user_id, payload.username)
    except ValueError as exc:
        raise _user_http_error(exc) from exc
    return {"ok": True, "user": _user_payload(user_id)}


@app.put("/api/users/{user_id}/state")
def set_user_state(
    user_id: int,
    payload: UserStateRequest,
    _admin: dict = Depends(require_admin),
):
    try:
        users.set_active(user_id, payload.is_active)
    except ValueError as exc:
        raise _user_http_error(exc) from exc
    return {"ok": True, "user": _user_payload(user_id)}


@app.put("/api/users/{user_id}/admin")
def set_user_admin(
    user_id: int,
    payload: UserAdminRequest,
    _admin: dict = Depends(require_admin),
):
    try:
        users.set_admin(user_id, payload.is_admin)
    except ValueError as exc:
        raise _user_http_error(exc) from exc
    return {"ok": True, "user": _user_payload(user_id)}


@app.delete("/api/users/{user_id}")
def delete_user(user_id: int, _admin: dict = Depends(require_admin)):
    try:
        deleted = users.delete_user_by_id(user_id)
    except ValueError as exc:
        raise _user_http_error(exc) from exc
    return {"ok": True, "deleted": deleted}


@app.get("/api/limit-up")
def get_limit_up(
    date: str | None = Query(
        None, description="交易日，格式 YYYYMMDD 或 latest；默认最新已生成日期"
    ),
    _admin: dict = Depends(require_admin),
):
    return stock_config.limit_up_payload(date)


@app.get("/api/theme-config")
def get_theme_config(
    date: str | None = Query(
        None, description="生效日期，格式 YYYYMMDD 或 latest；默认最新已生成日期"
    ),
    _admin: dict = Depends(require_admin),
):
    return stock_config.theme_config_payload(date)


class PullTokenRequest(BaseModel):
    phone: str = ""
    token: str = ""


@app.get("/api/theme-config/pull-token")
def get_pull_token_status(_admin: dict = Depends(require_admin)):
    """本机拉取令牌来源（env / stored / none）；不返回令牌全文。"""
    return official_config.token_status()


@app.post("/api/theme-config/pull-token")
def request_pull_token(
    payload: PullTokenRequest, _admin: dict = Depends(require_admin)
):
    """保存粘贴的拉取令牌，或向官方按手机号申请；响应只含脱敏状态。"""
    token = (payload.token or "").strip()
    if token:
        try:
            return official_config.save_token(token)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not official_config.token_endpoint_url():
        raise HTTPException(
            status_code=503,
            detail="未配置官方运营地址，无法申请拉取令牌",
        )
    try:
        return official_config.apply_token(payload.phone)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except official_config.OfficialConfigError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/theme-config/sync-official")
def sync_official_theme_config(_admin: dict = Depends(require_admin)):
    """拉取官方题材配置并写入 root；不创建/修改任何日期版本。"""
    if not official_config.export_url():
        raise HTTPException(
            status_code=503,
            detail="未配置官方运营地址，无法同步官方题材配置",
        )
    try:
        return official_config.sync_official()
    except official_config.OfficialConfigError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/theme-config/apply-root")
def apply_root_theme_config(_admin: dict = Depends(require_admin)):
    """把 root 完整覆盖到最新交易日版本；历史版本不变。"""
    return stock_config.apply_root_to_latest()


class ClearOfficialRequest(BaseModel):
    clear_token: bool = False


@app.post("/api/theme-config/clear-official")
def clear_official_theme_config(
    payload: ClearOfficialRequest, _admin: dict = Depends(require_admin)
):
    """清除官方同步来的配置：删除 root 与最新交易日副本；可选删除拉取令牌。"""
    return official_config.clear_official_config(payload.clear_token)


@app.put("/api/limit-up/stock")
def update_limit_up_stock(
    payload: stock_config.StockSaveRequest,
    _admin: dict = Depends(require_admin),
):
    return stock_config.save_stock(payload.model_dump())


@app.get("/api/stock-themes")
def get_stock_themes(
    code: str | None = Query(None, description="6 位股票代码"),
    name: str | None = Query(None, description="股票名称（无代码时使用）"),
    date: str | None = Query(None, description="交易日，默认最新"),
    _user: dict = Depends(current_user),
):
    return stock_config.stock_theme_payload(code, name, date)


@app.put("/api/stock-themes")
def update_stock_themes(
    payload: stock_config.StockThemeSaveRequest,
    _admin: dict = Depends(require_admin),
):
    return stock_config.save_stock_themes(payload.model_dump())


@app.post("/api/themes")
def create_theme(
    payload: stock_config.ThemeCreateRequest,
    _admin: dict = Depends(require_admin),
):
    return stock_config.create_theme(payload.model_dump())


@app.delete("/api/themes")
def delete_theme(
    payload: stock_config.ThemeDeleteRequest,
    _admin: dict = Depends(require_admin),
):
    return stock_config.delete_theme(payload.model_dump())


@app.get("/api/themes/aliases")
def preview_theme_aliases(
    theme: str = Query(..., description="题材名"),
    _admin: dict = Depends(require_admin),
):
    return stock_config.preview_theme_aliases(theme)


@app.put("/api/themes/aliases")
def update_theme_aliases(
    payload: stock_config.ThemeAliasesRequest,
    _admin: dict = Depends(require_admin),
):
    return stock_config.update_theme_aliases(payload.model_dump())


@app.put("/api/themes/state")
def update_theme_state(
    payload: stock_config.ThemeStateRequest,
    _admin: dict = Depends(require_admin),
):
    return stock_config.set_theme_state(payload.model_dump())


@app.put("/api/themes/parent")
def update_theme_parent(
    payload: stock_config.ThemeParentRequest,
    _admin: dict = Depends(require_admin),
):
    return stock_config.set_theme_parent(payload.model_dump())


@app.get("/api/watchlist")
def get_watchlist(_user: dict = Depends(current_user)):
    return watchlist.watchlist_payload()


@app.get("/api/watchlist/quotes")
def get_watchlist_quotes(
    codes: str | None = Query(
        None, description="逗号分隔的 6 位代码；省略则取全部自选"
    ),
    period: str = Query("5m", description="分时周期：1m/5m/15m/30m/60m"),
    count: int = Query(60, ge=10, le=300, description="最近 K 线数量"),
    _user: dict = Depends(current_user),
):
    code_list = None
    if codes is not None:
        code_list = [item.strip() for item in codes.split(",") if item.strip()]
    try:
        payload = watchlist_quotes.build_watchlist_quotes(code_list, period, count)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except tc.TickflowError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - 统一映射为 500
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return JSONResponse(payload, headers={"Cache-Control": "no-store"})


@app.post("/api/watchlist/groups")
def create_watchlist_group(
    payload: watchlist.GroupCreateRequest,
    _admin: dict = Depends(require_admin),
):
    return watchlist.create_group(payload.model_dump())


@app.put("/api/watchlist/groups/{group_id}")
def rename_watchlist_group(
    group_id: int,
    payload: watchlist.GroupRenameRequest,
    _admin: dict = Depends(require_admin),
):
    return watchlist.rename_group(group_id, payload.model_dump())


@app.delete("/api/watchlist/groups/{group_id}")
def delete_watchlist_group(
    group_id: int,
    _admin: dict = Depends(require_admin),
):
    return watchlist.delete_group(group_id)


@app.post("/api/watchlist/stocks")
def upsert_watchlist_stock(
    payload: watchlist.StockUpsertRequest,
    _admin: dict = Depends(require_admin),
):
    result = watchlist.upsert_stock(payload.model_dump())
    try:
        stock = result.get("stock") or {}
        code = str(stock.get("code") or "")
        recent_group = db_store.find_watch_group_by_name(watch_recent.RECENT_GROUP_NAME)
        in_recent = bool(
            recent_group and recent_group["id"] in (stock.get("group_ids") or [])
        )
        if in_recent:
            concepts = watch_recent.load_concepts()
            ths = watch_recent.load_ths()
            if code and (code not in concepts or code not in ths):
                threading.Thread(
                    target=watch_recent.refresh_member, args=(code,), daemon=True
                ).start()
        else:
            watch_recent.remove_concepts(code)
    except Exception:  # noqa: BLE001 - 概念快照维护不影响自选写入
        pass
    return result


@app.delete("/api/watchlist/stocks/{code}")
def delete_watchlist_stock(
    code: str,
    _admin: dict = Depends(require_admin),
):
    result = watchlist.delete_stock(code)
    try:
        watch_recent.remove_concepts(str(result.get("code") or code))
    except Exception:  # noqa: BLE001
        pass
    return result


@app.put("/api/watchlist/groups/{group_id}/order")
def reorder_watchlist_group_stocks(
    group_id: int,
    payload: watchlist.StockOrderRequest,
    _admin: dict = Depends(require_admin),
):
    return watchlist.reorder_group_stocks(group_id, payload.model_dump())


@app.put("/api/watchlist/order")
def reorder_watchlist_stocks(
    payload: watchlist.StockOrderRequest,
    _admin: dict = Depends(require_admin),
):
    return watchlist.reorder_stocks(payload.model_dump())


@app.post("/api/refresh-data")
def start_refresh_data(
    date: str | None = Query(
        None, description="交易日 YYYYMMDD；默认最新已生成日期。可指定尚不存在的日期"
    ),
    scheduled: bool = Query(
        False, description="定时器调用：TickFlow 降级时收敛为每 15 分钟一次"
    ),
    _auth: None = Depends(require_refresh_auth),
):
    return maintenance.start_refresh(stock_config.resolve_date(date), scheduled)


@app.get("/api/refresh-data")
def get_refresh_data_status(_auth: None = Depends(require_refresh_auth)):
    return maintenance.refresh_status()


@app.post("/api/recompute-themes")
def recompute_themes(
    date: str | None = Query(
        None, description="交易日 YYYYMMDD 或 latest；默认最新已生成日期"
    ),
    _admin: dict = Depends(require_admin),
):
    return maintenance.recompute_themes(stock_config.resolve_date(date))


@app.get("/api/calendar")
def get_calendar(
    date: str | None = Query(None, description="日期，格式 YYYYMMDD；默认服务器当天"),
):
    return calendar_payload(date)


@app.get("/api/ladder")
def get_ladder(
    date: str | None = Query(
        None, description="交易日 YYYYMMDD 或 latest；默认最新已生成日期"
    ),
    _user: dict = Depends(current_user),
):
    try:
        return ladder.build_ladder(date)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - 统一映射为 500
        raise HTTPException(status_code=500, detail=str(exc)) from exc


class StockMarkRequest(BaseModel):
    code: str
    name: str | None = None
    marked: bool = True


@app.get("/api/stock-marks")
def get_stock_marks(_user: dict = Depends(current_user)):
    return JSONResponse(
        content=stock_marks.load_marks(), headers={"Cache-Control": "no-store"}
    )


@app.put("/api/stock-marks")
def update_stock_marks(
    payload: StockMarkRequest,
    _admin: dict = Depends(require_admin),
):
    try:
        return stock_marks.set_mark(payload.code, payload.name, payload.marked)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class ConceptExclusionsRequest(BaseModel):
    keywords: list = []


@app.get("/api/concept-exclusions")
def get_concept_exclusions(_admin: dict = Depends(require_admin)):
    return JSONResponse(
        content=concept_exclusion.status(), headers={"Cache-Control": "no-store"}
    )


@app.put("/api/concept-exclusions")
def update_concept_exclusions(
    payload: ConceptExclusionsRequest,
    _admin: dict = Depends(require_admin),
):
    try:
        result = concept_exclusion.set_keywords(payload.keywords)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    latest = db_store.latest_trade_date()
    result["ok"] = True
    result["recompute_dates"] = [latest] if latest else []
    return result


@app.get("/api/insight")
def get_insight(
    date: str | None = Query(
        None, description="交易日 YYYYMMDD 或 latest；默认最新已生成日期"
    ),
):
    try:
        return insight.build_insight(date)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - 统一映射为 500
        raise HTTPException(status_code=500, detail=str(exc)) from exc


class IntradayStateRequest(BaseModel):
    enabled: bool | None = None
    interval: int | None = None


@app.get("/api/theme-strength")
def get_theme_strength(
    date: str | None = Query(
        None, description="交易日 YYYYMMDD 或 latest；默认最新有数据的日期"
    ),
    _user: dict = Depends(current_user),
):
    try:
        return intraday.strength_payload(date)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - 统一映射为 500
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.get("/api/theme-strength/history")
def get_theme_strength_history(
    date: str | None = Query(
        None, description="交易日 YYYYMMDD 或 latest；默认最新有数据的日期"
    ),
    themes: str | None = Query(None, description="逗号分隔的题材，缺省返回全部"),
):
    try:
        return intraday.theme_history_payload(date, themes)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - 统一映射为 500
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.get("/api/stock-symbol")
def get_stock_symbol(
    name: str = Query(..., description="股票名称或 6 位代码"),
    _user: dict = Depends(current_user),
):
    name = name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="name 不能为空")
    try:
        row = stock_lookup.resolve_code(name)
    except Exception as exc:  # noqa: BLE001 - 统一映射为 500
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    if not row:
        raise HTTPException(status_code=404, detail=f"未找到股票 {name} 的代码")
    return row


@app.get("/api/intraday-minute")
def get_intraday_minute(
    symbol: str = Query(..., description="6 位 A 股代码，可带 .SH/.SZ/.BJ"),
    period: str = Query("1m", description="周期：1m/5m/15m/30m/60m"),
    count: int = Query(250, ge=1, le=300, description="最近 K 线数量"),
    chips: bool = Query(True, description="是否计算成交量价格分布"),
    date: str | None = Query(
        None, description="历史交易日 YYYYMMDD；省略返回最新实时分时"
    ),
    _user: dict = Depends(current_user),
):
    try:
        payload = intraday_chart.build_minute_payload(
            symbol, period, count, chips, date
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except tc.TickflowError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - 统一映射为 500
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return JSONResponse(payload, headers={"Cache-Control": "no-store"})


@app.get("/api/stock-quote")
def get_stock_quote(
    symbols: str = Query(..., description="逗号分隔的 6 位代码，最多 100 只"),
    _user: dict = Depends(current_user),
):
    symbol_list = [item.strip() for item in symbols.split(",") if item.strip()]
    try:
        payload = stock_quote.build_quote_payload(symbol_list)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except tc.TickflowError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - 统一映射为 500
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return JSONResponse(payload, headers={"Cache-Control": "no-store"})


@app.get("/api/live-quotes")
def get_live_quotes(
    codes: str = Query(..., description="逗号分隔的 6 位代码，最多 100 只"),
    _user: dict = Depends(current_user),
):
    """直接读价格层进程内缓存，不触发上游请求；缓存未命中的代码不返回。"""
    code_list = [item.strip() for item in codes.split(",") if item.strip()]
    if not code_list:
        raise HTTPException(status_code=400, detail="codes 不能为空")
    quotes = live_quotes.get_many(code_list)
    fetched_at = max(
        (entry.get("fetched_at") or "" for entry in quotes.values()), default=None
    )
    payload = {
        "fetched_at": fetched_at,
        "source": "live",
        "quotes": list(quotes.values()),
    }
    return JSONResponse(payload, headers={"Cache-Control": "no-store"})


@app.get("/api/stock-daily")
def get_stock_daily(
    symbol: str = Query(..., description="6 位 A 股代码，可带 .SH/.SZ/.BJ"),
    count: int = Query(250, ge=30, le=500, description="最近日K数量"),
    chips: bool = Query(True, description="是否计算东财口径筹码分布"),
    _user: dict = Depends(current_user),
):
    try:
        payload = stock_daily.build_daily_payload(symbol, count, chips)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except tc.TickflowError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - 统一映射为 500
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return JSONResponse(payload, headers={"Cache-Control": "no-store"})


@app.get("/api/stock-f10")
def get_stock_f10(
    symbol: str = Query(..., description="6 位 A 股代码，可带 .SH/.SZ/.BJ"),
    _user: dict = Depends(current_user),
):
    try:
        payload = stock_f10.build_payload(symbol)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - 上游失败统一映射为 502
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return JSONResponse(payload, headers={"Cache-Control": "no-store"})


@app.get("/api/intraday-strength/state")
def get_intraday_state():
    try:
        return intraday.state_payload()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/intraday-strength/collect")
def trigger_intraday_collect(
    _admin: dict = Depends(require_admin),
):
    try:
        token = intraday.request_collection()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {"ok": True, "requested_at": token, "interval": intraday.collection_interval()}


@app.put("/api/intraday-strength/state")
def update_intraday_state(
    payload: IntradayStateRequest,
    _admin: dict = Depends(require_admin),
):
    if payload.enabled is None and payload.interval is None:
        raise HTTPException(status_code=400, detail="enabled 与 interval 至少提供一个")
    try:
        return intraday.apply_state(payload.enabled, payload.interval)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


def latest_date() -> str | None:
    return db_store.latest_trade_date()


def to_float(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def to_int(value, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def to_optional_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _preopen_change_lookup(target_date: str):
    """集合竞价窗口内返回实时涨跌幅查询函数（只读 live_quotes 进程内缓存），否则 None。"""
    try:
        latest = latest_date()
    except Exception:  # noqa: BLE001 - 行情叠加失败不影响榜单
        return None
    if not latest or target_date != latest:
        return None
    if not live_quotes.preopen_auction_active(latest):
        return None

    def lookup(code):
        entry = live_quotes.get(str(code))
        if not entry:
            return None
        change = entry.get("change_pct")
        if change is None:
            return None
        try:
            return float(change)
        except (TypeError, ValueError):
            return None

    return lookup


def load_history(date: str, change_lookup=None) -> dict:
    return db_store.load_history_map(date, change_lookup)


def load_yesterday(date: str, change_lookup=None) -> dict:
    return db_store.load_yesterday_map(date, change_lookup)


def apply_live_broken_changes(rows: list, change_lookup) -> None:
    """竞价窗口内用实时涨跌幅覆盖炸板股 change_pct（只改展示，不改炸板数/率）。"""
    if change_lookup is None:
        return
    for row in rows:
        items = row.get("炸板股")
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            code = item.get("code")
            if not code:
                continue
            live = change_lookup(str(code))
            if live is not None:
                item["change_pct"] = live


def enrich_strong_changes(target_date: str, rows: list) -> None:
    """给强势股补当日涨跌幅；直接读取价格层快照。

    价格层（`live_quotes`）按套餐节奏（Free 60s / Pro 6s / Expert 2s）刷新，
    这里只读当前快照，不做请求级缓存；历史日期不取实时值（展示 —），
    价格层缺失的代码降级为 None。
    """
    items = [
        item for row in rows for item in (row.get("强势股") or [])
        if isinstance(item, dict) and item.get("code")
    ]
    if not items:
        return
    try:
        latest = latest_date()
    except Exception:  # noqa: BLE001 - 行情增强不应影响榜单
        latest = None
    if not latest or target_date != latest:
        for item in items:
            item["change_pct"] = None
        return

    codes = sorted({str(item["code"]) for item in items})
    changes = {
        code: entry.get("change_pct")
        for code, entry in live_quotes.get_many(codes).items()
    }
    for item in items:
        item["change_pct"] = changes.get(str(item["code"]))


def enrich_recent_changes(target_date: str, rows: list, live_lookup=None) -> None:
    """给「近期」列补涨跌幅，口径与页面其它个股标签一致。

    竞价窗口（live_lookup 非空）取实时价；非竞价的最新交易日取价格层快照；
    历史日期置 None（前端显示 —）。
    """
    items = [
        item for row in rows for item in (row.get("近期") or [])
        if isinstance(item, dict) and item.get("code")
    ]
    if not items:
        return
    if live_lookup is not None:
        for item in items:
            item["change_pct"] = live_lookup(str(item["code"]))
        return
    try:
        latest = latest_date()
    except Exception:  # noqa: BLE001 - 行情增强不应影响榜单
        latest = None
    if not latest or target_date != latest:
        for item in items:
            item["change_pct"] = None
        return
    codes = sorted({str(item["code"]) for item in items})
    changes = {
        code: entry.get("change_pct")
        for code, entry in live_quotes.get_many(codes).items()
    }
    for item in items:
        item["change_pct"] = changes.get(str(item["code"]))


def effective_strong_items(theme: str, recent: dict, overrides: dict,
                           target_date: str) -> list[dict]:
    """题材的强势股展示列表：人工调整优先（空列表即显式清空），否则沿用窗口内
    最近一次保存的快照；早于窗口起点（最近七日）的添加不再展示。"""
    oldest = (
        db_store.recent_trade_dates(target_date, db_store.STRONG_STOCK_DAYS)
        or [target_date]
    )[-1]
    override = overrides.get(theme)
    if override is not None:
        added = {
            item["code"]: item["added_date"]
            for item in recent.get(theme, [])
        }
        items = [
            {
                "code": str(item.get("code") or ""),
                "name": item.get("name") or str(item.get("code") or ""),
                "added_date": added.get(str(item.get("code") or ""), target_date),
            }
            for item in override.get("strong", [])
            if item.get("code")
        ]
    else:
        items = [dict(item) for item in recent.get(theme, [])]
    return [item for item in items if item["added_date"] >= oldest]


def apply_strong_stocks(rows: list, recent: dict, overrides: dict,
                        target_date: str) -> None:
    """强势股列展示最近七日添加的标的（口径见 effective_strong_items）。"""
    for row in rows:
        row["强势股"] = effective_strong_items(
            row.get("题材"), recent, overrides, target_date
        )


def load_dataset(date: str) -> tuple[list, dict, str, list, dict, dict]:
    stocks = db_store.load_stock_rows(date)
    if not stocks:
        raise FileNotFoundError(date)
    codes = db_store.theme_codes(date)
    if codes:
        stocks = [row for row in stocks if str(row["代码"]) in codes]
    keyword_map = db_store.load_keyword_map(date)
    broken_stocks = db_store.load_broken_stock_rows(date)
    broken_keyword_map = db_store.load_broken_keyword_map(date)
    ths_map = db_store.load_ths_map(date)
    return stocks, keyword_map, "MySQL", broken_stocks, broken_keyword_map, ths_map


def member_from_row(row: dict, heat: int) -> dict:
    stat_days, stat_boards = st.parse_limit_stat(row.get("涨停统计"))
    return {
        "code": str(row["代码"]),
        "board": to_int(row["连板数"], 1),
        "heat": int(heat),
        "amount": to_float(row["成交额"]),
        "float_cap": to_float(row["流通市值"]),
        "first_seal": st.seal_time_key(row["首次封板时间"]),
        "break_count": to_int(row["炸板次数"]),
        "seal_fund": to_float(row["封板资金"]),
        "stat_days": stat_days,
        "stat_boards": stat_boards,
    }


def _child_hits(row: dict, kw: list, heat_map: dict, hits: dict, children: dict,
                child_aliases: dict, assigned: set, excluded: set) -> dict:
    """单只股票在已归入父板块前提下的子板块命中，返回 {子板块: 热度}。"""
    kw = [(c, h) for c, h in kw if not concept_exclusion.is_excluded(c)]
    heat_map = {c: h for c, h in heat_map.items() if not concept_exclusion.is_excluded(c)}
    result = {}
    for child, parent in children.items():
        if parent not in hits or child in excluded:
            continue
        matched = sorted(
            {c for c, _ in kw if st.match_theme(c, child, child_aliases)},
            key=lambda c: -heat_map[c],
        )
        if child in assigned or matched:
            result[child] = sum(heat_map[c] for c in matched)
    return result


def analyze(stocks: list, keyword_map: dict, themes: list, aliases: dict, manual: dict,
            excludes: dict, history: dict, yesterday: dict,
            disabled_aliases: dict | None = None,
            broken_stocks: list | None = None,
            broken_keyword_map: dict | None = None,
            role_overrides: dict | None = None,
            children: dict | None = None,
            child_aliases: dict | None = None,
            ths_map: dict | None = None,
            recent_by_theme: dict | None = None) -> dict:
    children = children or {}
    child_aliases = child_aliases or {}
    mid_amount = median(to_float(row["成交额"]) for row in stocks)
    mid_cap = median(to_float(row["流通市值"]) for row in stocks)

    theme_members = {theme: {} for theme in themes}
    weak_members = {theme: set() for theme in themes}
    ths_members = {theme: set() for theme in themes}
    manual_members = {theme: set() for theme in themes}
    child_members = {child: {} for child in children}
    child_manual_members = {child: set() for child in children}
    assigned_codes = set()
    for row in stocks:
        code = str(row["代码"])
        name = row["名称"]
        kw = [(c, h) for c, h in keyword_map.get(code, []) if not concept_exclusion.is_excluded(c)]
        heat_map = dict(kw)
        assigned = st.manual_themes_for(code, name, manual)
        valid_manual = list(
            dict.fromkeys(
                children.get(theme, theme)
                for theme in assigned
                if children.get(theme, theme) in themes
            )
        )
        excluded_all = set(st.themes_for(code, name, excludes))
        excluded = {theme for theme in excluded_all if theme in themes}

        hits = {}
        if valid_manual:
            for theme in valid_manual:
                matched = sorted(
                    {concept for concept, _ in kw if st.match_theme(concept, theme, aliases)},
                    key=lambda concept: -heat_map[concept],
                )
                if theme in excluded:
                    continue
                heat = sum(heat_map[concept] for concept in matched)
                hits[theme] = heat
                theme_members[theme][name] = member_from_row(row, heat)
                manual_members[theme].add(name)
        else:
            matched_themes = []
            for theme in themes:
                matched = sorted(
                    {concept for concept, _ in kw if st.match_theme(concept, theme, aliases)},
                    key=lambda concept: -heat_map[concept],
                )
                if not matched or theme in excluded:
                    continue
                matched_themes.append((theme, sum(heat_map[concept] for concept in matched)))
            max_heat = st.heat_ceiling(kw, aliases, disabled_aliases)
            for theme, heat in matched_themes:
                if heat * st.THEME_HEAT_MIN_RATIO < max_heat:
                    continue
                hits[theme] = heat
                theme_members[theme][name] = member_from_row(row, heat)
                if st.is_weak_heat(heat, max_heat):
                    weak_members[theme].add(name)
            # 同花顺兜底：东财未归属且无手工映射时只补一个题材（热度 0，不算弱）。
            if not hits and ths_map:
                picked = st.select_ths_theme(
                    st.ths_concepts_for(ths_map, code), themes, aliases, excluded
                )
                if picked:
                    theme, _matched = picked
                    hits[theme] = 0
                    theme_members[theme][name] = member_from_row(row, 0)
                    ths_members[theme].add(name)

        for child, heat in _child_hits(
            row, kw, heat_map, hits, children, child_aliases, set(assigned),
            excluded_all,
        ).items():
            child_members[child][name] = member_from_row(row, heat)
            if child in assigned:
                child_manual_members[child].add(name)

        if hits:
            assigned_codes.add(code)

    broken_by_theme: dict[str, list] = {}
    child_broken: dict[str, list] = {}
    other_broken: list = []
    for row in broken_stocks or []:
        broken_kw = (broken_keyword_map or {}).get(str(row["代码"]), [])
        hits, _, _ = st.assign_themes(
            row, broken_keyword_map or {}, themes, aliases, manual, excludes,
            disabled_aliases, children, ths_map,
        )
        entry = {
            "code": str(row["代码"]),
            "name": row["名称"],
            "break_count": to_int(row.get("炸板次数"), 0),
            "change_pct": to_optional_float(row.get("涨跌幅")),
            "ths": any(source == "同花顺" for _, _, source in hits.values()),
            "manual": any(source == "手工" for _, _, source in hits.values()),
        }
        if hits:
            for theme in hits:
                broken_by_theme.setdefault(theme, []).append(entry)
            child_heat = _child_hits(
                row, broken_kw, dict(broken_kw), hits, children, child_aliases,
                set(st.manual_themes_for(str(row["代码"]), row["名称"], manual)),
                set(st.themes_for(str(row["代码"]), row["名称"], excludes)),
            )
            for child in child_heat:
                child_broken.setdefault(child, []).append(entry)
        else:
            other_broken.append(entry)

    stats = [st.rollup(theme, theme_members[theme], mid_amount, mid_cap) for theme in themes]
    for stat in stats:
        stat["weak"] = sorted(weak_members.get(stat["theme"], ()))
        stat["ths"] = sorted(ths_members.get(stat["theme"], ()))
        stat["manual"] = sorted(manual_members.get(stat["theme"], ()))
    child_stats = [
        st.rollup(child, members, mid_amount, mid_cap)
        for child, members in child_members.items()
    ]
    for stat in child_stats:
        stat["manual"] = sorted(child_manual_members.get(stat["theme"], ()))
    if role_overrides:
        for stat in stats + child_stats:
            override = role_overrides.get(stat["theme"])
            if override:
                theme_roles.apply_override(stat, override)
    other_heat = {
        str(code): sum(heat for _, heat in kw) for code, kw in keyword_map.items()
    }
    ranking = build_ranking(
        stats, history, yesterday, stocks, assigned_codes, other_heat,
        broken_by_theme, other_broken, recent_by_theme,
    )
    return {
        "mid_amount": mid_amount,
        "mid_cap": mid_cap,
        "ranking_rows": ranking["ranking_rows"],
        "other": ranking["other"],
        "stats": stats,
        "child_stats": child_stats,
        "child_broken": child_broken,
    }


def broken_payload(items: list, breadth: int) -> dict:
    items = sorted(items, key=lambda item: (-item["break_count"], item["name"]))
    count = len(items)
    total = breadth + count
    return {
        "炸板数": count,
        "炸板率": round(count / total * 100, 2) if total else None,
        "炸板股": items,
    }


def stat_fields(stat: dict, history: dict, yesterday: dict,
                broken_items: list | None = None) -> dict:
    """题材行的展示字段（不含排名），父板块与子板块共用同一口径。"""
    return {
        "题材": stat["theme"],
        "涨停数": stat["breadth"],
        "连板高度和": stat["height"],
        "最高板": stat["max_board"],
        "合计热度": stat["heat"],
        "评分": round(stat["score"], 2),
        "龙头": st.fmt_leaders(stat["members"], stat["leaders"], stat["leader_roles"]),
        "历史龙头": history.get(stat["theme"], "—"),
        "近三日涨停表现": yesterday.get(stat["theme"], "—"),
        **broken_payload(broken_items or [], stat["breadth"]),
        "中军": st.fmt_members(stat["members"], stat["mids"]),
        "跟风": st.fmt_members(stat["members"], stat["followers"]),
        "标记": [],
        "强势股": stat.get("strong", []),
        "弱归属": stat.get("weak", []),
        "同花顺归属": stat.get("ths", []),
        "手工归属": stat.get("manual", []),
        "成分股": "、".join(
            f"{name}({member['board']}板)"
            for name, member in sorted(
                stat["members"].items(),
                key=lambda item: (-item[1]["board"], -item[1]["amount"]),
            )
        )
        or "—",
    }


def build_ranking(stats: list, history: dict, yesterday: dict, stocks: list,
                  assigned_codes: set, other_heat: dict | None = None,
                  broken_by_theme: dict | None = None,
                  other_broken: list | None = None,
                  recent_by_theme: dict | None = None) -> dict:
    other_heat = other_heat or {}
    broken_by_theme = broken_by_theme or {}
    other_broken = other_broken or []
    recent_by_theme = recent_by_theme or {}

    stats = sorted(stats, key=lambda stat: (-stat["score"], -stat["breadth"]))
    ranking_rows = [
        {
            "排名": index,
            **stat_fields(stat, history, yesterday, broken_by_theme.get(stat["theme"])),
            "近期": recent_by_theme.get(stat["theme"], []),
        }
        for index, stat in enumerate(stats, 1)
    ]

    other_stocks = [row for row in stocks if str(row["代码"]) not in assigned_codes]
    other_recent = recent_by_theme.get(watch_recent.OTHER, [])
    other = None
    if other_stocks or other_broken or other_recent:
        other = {
            "排名": "—",
            "题材": "其它",
            "涨停数": len(other_stocks),
            "连板高度和": sum(to_int(row["连板数"], 1) for row in other_stocks),
            "最高板": max((to_int(row["连板数"], 1) for row in other_stocks), default=0),
            "合计热度": sum(
                other_heat.get(str(row["代码"]), 0) for row in other_stocks
            ),
            "评分": "—",
            "龙头": "—",
            "历史龙头": "—",
            "近三日涨停表现": "—",
            **broken_payload(other_broken, len(other_stocks)),
            "中军": "—",
            "跟风": "—",
            "标记": [],
            "强势股": [],
            "近期": other_recent,
            "成分股": "、".join(
                f"{row['名称']}({to_int(row['连板数'], 1)}板)"
                for row in sorted(
                    other_stocks, key=lambda row: -to_int(row["连板数"], 1)
                )
            )
            or "—",
        }

    return {"ranking_rows": ranking_rows, "other": other}


def resolve_theme_selection(target_date: str, themes: str | None) -> dict:
    raw_aliases, manual, excludes, config_version = db_store.load_configs(
        target_date, include_disabled=True
    )
    flags = db_store.theme_flags(config_version)
    parents = db_store.load_parents(config_version)
    aliases, disabled_aliases = st.effective_alias_maps(raw_aliases, parents, flags)
    active = st.active_children(parents, raw_aliases, flags)

    requested = [t.strip() for t in re.split(r"[,，/、]+", themes) if t.strip()] if themes else []
    explicit = bool(requested)
    theme_list = list(dict.fromkeys(requested or list(aliases)))
    if not theme_list:
        raise ValueError("配置文件中没有题材")
    # 子板块不参与排名：请求里的子板块归并到父板块，停用的父/子板块整体跳过。
    mapped = []
    for theme in theme_list:
        if theme in parents and theme not in active:
            continue
        parent = active.get(theme, parents.get(theme, theme))
        if parent in disabled_aliases:
            continue
        if parent not in mapped:
            mapped.append(parent)
    theme_list = mapped
    if not theme_list:
        raise ValueError("所选题材均已停用" if explicit else "配置文件中没有启用中的题材")
    children = {
        child: parent for child, parent in active.items() if parent in theme_list
    }
    return {
        "themes": theme_list,
        "aliases": aliases,
        "manual": manual,
        "excludes": excludes,
        "disabled_aliases": disabled_aliases,
        "children": children,
        "child_aliases": st.child_alias_map(raw_aliases, children),
        "config_version": config_version,
        "explicit": explicit,
    }


@app.get("/api/theme-ranking")
def get_theme_ranking(
    date: str | None = Query(
        None, description="交易日，格式 YYYYMMDD；传 latest 使用最新已生成日期，默认当天"
    ),
    themes: str | None = Query(None, description="可选；不传时使用该日期生效配置版本的启用题材列表"),
    _user: dict = Depends(current_user),
):
    if date and date.strip().lower() == "latest":
        target_date = latest_date()
        if not target_date:
            raise HTTPException(status_code=404, detail="数据库中还没有交易日数据")
    else:
        target_date = date or datetime.now().strftime("%Y%m%d")
        if not re.fullmatch(r"\d{8}", target_date):
            raise HTTPException(status_code=400, detail="date 格式应为 YYYYMMDD 或 latest")

    try:
        selection = resolve_theme_selection(target_date, themes)
    except db_store.ConfigError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    theme_list = selection["themes"]
    aliases = selection["aliases"]
    manual = selection["manual"]
    excludes = selection["excludes"]
    disabled_aliases = selection["disabled_aliases"]
    children = selection["children"]
    child_aliases = selection["child_aliases"]
    config_version = selection["config_version"]
    explicit = selection["explicit"]

    try:
        (
            stocks, keyword_map, source_name, broken_stocks, broken_keyword_map, ths_map
        ) = load_dataset(target_date)
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail=f"未找到 {target_date} 的涨停数据，请先运行 strongest_theme.py --date {target_date}",
        ) from exc
    if not stocks:
        raise HTTPException(status_code=404, detail=f"{target_date} 没有可用的涨停数据")

    live_lookup = _preopen_change_lookup(target_date)
    history = load_history(target_date, live_lookup)
    yesterday = load_yesterday(target_date, live_lookup)
    role_overrides = theme_roles.load_overrides(target_date)
    recent_strong = db_store.load_recent_strong_stocks(target_date)
    recent_members = watch_recent.load_recent_members()
    recent_concepts = watch_recent.load_concepts()
    recent_ths = watch_recent.load_ths()
    recent_by_theme = watch_recent.classify_recent_members(
        recent_members, keyword_map, ths_map, recent_concepts, recent_ths,
        theme_list, aliases, manual, excludes, disabled_aliases,
        children, child_aliases,
    )
    analysis = analyze(
        stocks, keyword_map, theme_list, aliases, manual, excludes, history, yesterday,
        disabled_aliases, broken_stocks, broken_keyword_map,
        role_overrides=role_overrides,
        children=children, child_aliases=child_aliases, ths_map=ths_map,
        recent_by_theme=recent_by_theme,
    )
    ranking_rows = analysis["ranking_rows"]
    if explicit:
        ranking_rows = [row for row in ranking_rows if row["题材"] in theme_list]
    elif analysis["other"]:
        ranking_rows.append(analysis["other"])
    apply_live_broken_changes(ranking_rows, live_lookup)
    apply_strong_stocks(ranking_rows, recent_strong, role_overrides, target_date)
    enrich_strong_changes(target_date, ranking_rows)

    child_map: dict[str, list] = {}
    for child, parent in children.items():
        child_map.setdefault(parent, []).append(child)
    child_ranking = {
        stat["theme"]: {
            **stat_fields(
                stat, history, yesterday, analysis["child_broken"].get(stat["theme"])
            ),
            "排名": "—",
            "父题材": children[stat["theme"]],
            "子板块": True,
            "近期": recent_by_theme.get(stat["theme"], []),
        }
        for stat in analysis["child_stats"]
    }
    apply_live_broken_changes(list(child_ranking.values()), live_lookup)
    apply_strong_stocks(
        list(child_ranking.values()), recent_strong, role_overrides, target_date
    )
    enrich_strong_changes(target_date, list(child_ranking.values()))
    enrich_recent_changes(
        target_date,
        ranking_rows + list(child_ranking.values()),
        live_lookup,
    )
    # 全部标签始终展示涨跌幅：竞价窗口内为实时值，其余时间为该交易日存储值
    stock_changes = db_store.load_ranking_stock_changes(target_date, live_lookup)

    batch = db_store.get_batch(target_date) or {}
    batch_stats = batch.get("stats") or {}
    generated_at = batch.get("generated_at")
    if hasattr(generated_at, "strftime"):
        generated_at = generated_at.strftime("%Y-%m-%d %H:%M:%S")

    return {
        "date": target_date,
        "config_version": config_version,
        "source": source_name,
        "configs": ["mysql"],
        "themes": theme_list,
        "children": child_map,
        "child_ranking": child_ranking,
        "limit_up_count": len(stocks),
        "mid_amount": analysis["mid_amount"],
        "mid_cap": analysis["mid_cap"],
        "columns": st.RANKING_COLUMNS,
        "ranking": ranking_rows,
        "stock_changes": stock_changes,
        "broken_available": bool(batch_stats.get("broken_available")),
        "generated_at": generated_at,
    }


class ThemeRoleSaveRequest(BaseModel):
    date: str | None = None
    theme: str
    leaders: list[str] = []
    mids: list[str] = []
    marked: list[str] = []
    strong: list = []


def _analyzed_theme(target_date: str, theme: str) -> tuple[dict, dict]:
    """重算单个题材，返回 (rollup 结果, 当日保存的人工调整)。"""
    theme = (theme or "").strip()
    if not theme:
        raise HTTPException(status_code=400, detail="theme 不能为空")
    try:
        selection = resolve_theme_selection(target_date, None)
    except db_store.ConfigError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    children = selection["children"]
    if theme in children:
        parent = children[theme]
        is_child = True
    elif theme in selection["themes"]:
        parent = theme
        is_child = False
    else:
        raise HTTPException(
            status_code=404, detail=f"{target_date} 没有启用中的题材 {theme}"
        )
    try:
        stocks, keyword_map, _, _, _, ths_map = load_dataset(target_date)
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=404, detail=f"未找到 {target_date} 的涨停数据"
        ) from exc

    overrides = theme_roles.load_overrides(target_date)
    child_scope = {
        child: child_parent
        for child, child_parent in children.items()
        if child_parent == parent
    }
    analysis = analyze(
        stocks, keyword_map, [parent], selection["aliases"], selection["manual"],
        selection["excludes"], {}, {}, selection["disabled_aliases"], [], {},
        role_overrides=overrides,
        children=child_scope,
        child_aliases={
            child: selection["child_aliases"].get(child, [])
            for child in child_scope
        },
        ths_map=ths_map,
    )
    candidates = analysis["child_stats"] if is_child else analysis["stats"]
    stat = next((item for item in candidates if item["theme"] == theme), None)
    if stat is None or not stat["members"]:
        raise HTTPException(
            status_code=404, detail=f"{target_date} 的题材 {theme} 没有成分股"
        )
    return stat, overrides


def theme_role_state(target_date: str, theme: str) -> dict:
    stat, overrides = _analyzed_theme(target_date, theme)
    latest = latest_date()

    def entries(names: list[str]) -> list[dict]:
        return [
            {
                "name": name,
                "code": stat["members"][name].get("code", ""),
                "board": stat["members"][name]["board"],
                "label": stat["leader_roles"].get(name, ""),
            }
            for name in names
        ]

    return {
        "date": target_date,
        "theme": stat["theme"],
        "editable": target_date == latest,
        "editable_date": latest,
        "overridden": stat["theme"] in overrides,
        "limits": {"leaders": theme_roles.MAX_LEADERS, "mids": None},
        "leaders": entries(stat["leaders"]),
        "mids": entries(stat["mids"]),
        "followers": entries(stat["followers"]),
        "marked": theme_roles.starred_members(stat),
        "strong": effective_strong_items(
            stat["theme"],
            db_store.load_recent_strong_stocks(target_date),
            overrides,
            target_date,
        ),
    }


@app.get("/api/theme-roles")
def get_theme_roles(
    theme: str = Query(..., description="题材名称"),
    date: str | None = Query(None, description="交易日，默认最新"),
    _user: dict = Depends(current_user),
):
    return theme_role_state(stock_config.resolve_date(date), theme)


@app.put("/api/theme-roles")
def update_theme_roles(
    payload: ThemeRoleSaveRequest,
    _admin: dict = Depends(require_admin),
):
    target_date = stock_config.editable_date(payload.date)
    stat, _ = _analyzed_theme(target_date, payload.theme)
    try:
        saved = theme_roles.save_override(
            target_date, stat["theme"], payload.leaders, payload.mids,
            payload.marked, payload.strong, set(stat["members"]),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "ok": True,
        "date": target_date,
        "theme": stat["theme"],
        "overridden": True,
        **saved,
    }


def run() -> None:
    import os

    import uvicorn

    host = os.getenv("API_HOST", "0.0.0.0")
    port = int(os.getenv("API_PORT", "8000"))
    cert_file = Path(os.getenv("SSL_CERTFILE") or BASE_DIR / "certs" / "server.crt")
    key_file = Path(os.getenv("SSL_KEYFILE") or BASE_DIR / "certs" / "server.key")
    ssl_setting = os.getenv("API_SSL", "auto").strip().lower()
    certs_exist = cert_file.is_file() and key_file.is_file()

    if ssl_setting in {"0", "false", "no", "off"}:
        use_tls = False
    elif ssl_setting in {"1", "true", "yes", "on"}:
        if not certs_exist:
            raise SystemExit(f"API_SSL={ssl_setting} 但未找到证书 {cert_file} / {key_file}")
        use_tls = True
    else:
        use_tls = certs_exist

    tls = {}
    if use_tls:
        tls = {"ssl_certfile": str(cert_file), "ssl_keyfile": str(key_file)}
        password = os.getenv("SSL_KEYFILE_PASSWORD")
        if password:
            tls["ssl_keyfile_password"] = password
        scheme = "https"
    else:
        scheme = "http"
        if not certs_exist:
            print(f"未找到证书 {cert_file} / {key_file}，以 HTTP 启动", flush=True)
    print(f"服务地址：{scheme}://{host}:{port}", flush=True)
    uvicorn.run("api:app", host=host, port=port, **tls)


if __name__ == "__main__":
    run()
