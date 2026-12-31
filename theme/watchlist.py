"""我的自选：全站共享的标的与分组。

读取公开；写入由 API 层要求管理员会话。分组与标的多对多，
删除分组只清成员关系，标的仍留在自选中；没有外键，关联行在同一事务里维护。
"""
import re
import threading

import pymysql
from fastapi import HTTPException
from pydantic import BaseModel, Field

import db_store
import stock_lookup

_write_lock = threading.Lock()
_CODE_RE = re.compile(r"^(?:[A-Z]{2})?(\d{6})(?:\.[A-Z]{2})?$")


class GroupCreateRequest(BaseModel):
    name: str


class GroupRenameRequest(BaseModel):
    name: str


class StockUpsertRequest(BaseModel):
    code: str | None = None
    name: str | None = None
    group_ids: list[int] = Field(default_factory=list)


class StockOrderRequest(BaseModel):
    codes: list[str] = Field(default_factory=list)


def _clean_group_name(raw) -> str:
    name = str(raw or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="分组名称不能为空")
    if len(name) > 64:
        raise HTTPException(status_code=400, detail="分组名称不能超过 64 个字符")
    return name


def _clean_code(raw) -> str:
    text = str(raw or "").strip().upper()
    match = _CODE_RE.fullmatch(text)
    if not match:
        raise HTTPException(
            status_code=400, detail="代码格式应为 6 位数字（可带 .SH/.SZ/.BJ）"
        )
    return match.group(1)


def _normalize_group_ids(values) -> list:
    if values is None:
        return []
    if not isinstance(values, list):
        raise HTTPException(status_code=400, detail="group_ids 必须是整数列表")
    result = []
    for value in values:
        try:
            group_id = int(value)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="group_ids 必须是整数列表") from exc
        if group_id <= 0:
            raise HTTPException(status_code=400, detail="group_ids 含有无效分组")
        if group_id not in result:
            result.append(group_id)
    return result


def _validate_group_ids(group_ids: list) -> None:
    if not group_ids:
        return
    existing = db_store.existing_watch_group_ids(group_ids)
    missing = [str(group_id) for group_id in group_ids if group_id not in existing]
    if missing:
        raise HTTPException(status_code=400, detail=f"分组不存在：{'、'.join(missing)}")


def _run_write(action):
    try:
        return action()
    except pymysql.err.IntegrityError as exc:
        if exc.args and exc.args[0] == 1062:
            raise HTTPException(status_code=409, detail="分组名称已存在") from exc
        raise
    except pymysql.err.ProgrammingError as exc:
        raise HTTPException(
            status_code=503, detail="自选数据表尚未创建，请先执行 watch_* 建表语句"
        ) from exc


def watchlist_payload() -> dict:
    return db_store.load_watchlist()


def create_group(payload: dict) -> dict:
    name = _clean_group_name(payload.get("name"))
    with _write_lock:
        def action():
            if db_store.find_watch_group_by_name(name):
                raise HTTPException(status_code=409, detail="分组名称已存在")
            return db_store.create_watch_group(name)

        group = _run_write(action)
    return {"ok": True, "group": group}


def rename_group(group_id: int, payload: dict) -> dict:
    name = _clean_group_name(payload.get("name"))
    with _write_lock:
        def action():
            group = db_store.get_watch_group(group_id)
            if not group:
                raise HTTPException(status_code=404, detail="分组不存在")
            if db_store.find_watch_group_by_name(name, exclude_id=group_id):
                raise HTTPException(status_code=409, detail="分组名称已存在")
            renamed = db_store.rename_watch_group(group_id, name)
            if not renamed:
                raise HTTPException(status_code=404, detail="分组不存在")
            return renamed

        group = _run_write(action)
    return {"ok": True, "group": group}


def delete_group(group_id: int) -> dict:
    with _write_lock:
        def action():
            group = db_store.get_watch_group(group_id)
            if not group:
                raise HTTPException(status_code=404, detail="分组不存在")
            if group["is_default"]:
                raise HTTPException(status_code=409, detail="默认分组不可删除")
            removed = db_store.delete_watch_group(group_id)
            if not removed:
                raise HTTPException(status_code=404, detail="分组不存在")
            return removed

        removed = _run_write(action)
    return {"ok": True, **removed}


def upsert_stock(payload: dict) -> dict:
    raw_code = str(payload.get("code") or "").strip()
    raw_name = str(payload.get("name") or "").strip()
    group_ids = _normalize_group_ids(payload.get("group_ids"))

    if raw_code:
        code = _clean_code(raw_code)
        code = stock_lookup.canonical_code(code) or code
        name = raw_name or stock_lookup.resolve_name(code)
    else:
        if not raw_name:
            raise HTTPException(status_code=400, detail="缺少股票代码或名称")
        found = stock_lookup.resolve_code(raw_name)
        if not found:
            raise HTTPException(
                status_code=404, detail=f"未找到「{raw_name}」对应的股票代码"
            )
        code = found["code"]
        name = found.get("name") or raw_name
    if not name:
        raise HTTPException(status_code=400, detail="缺少股票名称")
    if len(name) > 64:
        raise HTTPException(status_code=400, detail="股票名称不能超过 64 个字符")

    with _write_lock:
        def action():
            _validate_group_ids(group_ids)
            resolved = list(group_ids)
            if not resolved and not db_store.watch_stock_exists(code):
                resolved = [db_store.ensure_default_watch_group()]
            return db_store.upsert_watch_stock(code, name, resolved)

        stock = _run_write(action)
    return {"ok": True, "stock": stock, "created": stock["created"]}


def delete_stock(code: str) -> dict:
    normalized = _clean_code(code)
    with _write_lock:
        def action():
            if not db_store.delete_watch_stock(normalized):
                raise HTTPException(status_code=404, detail="标的不在自选中")
            return {"code": normalized}

        result = _run_write(action)
    return {"ok": True, **result}


def reorder_group_stocks(group_id: int, payload: dict) -> dict:
    raw = payload.get("codes")
    if not isinstance(raw, list) or not raw:
        raise HTTPException(status_code=400, detail="codes 不能为空")

    codes = []
    seen = set()
    for value in raw:
        code = _clean_code(value)
        if code in seen:
            raise HTTPException(status_code=400, detail="codes 不能重复")
        seen.add(code)
        codes.append(code)

    with _write_lock:
        if not db_store.get_watch_group(group_id):
            raise HTTPException(status_code=404, detail="分组不存在")
        result = _run_write(
            lambda: db_store.reorder_watch_group_stocks(group_id, codes)
        )
    if result is None:
        raise HTTPException(status_code=409, detail="分组成员已变化，请刷新后重试")
    return {"ok": True, **result}


def reorder_stocks(payload: dict) -> dict:
    raw = payload.get("codes")
    if not isinstance(raw, list) or not raw:
        raise HTTPException(status_code=400, detail="codes 不能为空")

    codes = []
    seen = set()
    for value in raw:
        code = _clean_code(value)
        if code in seen:
            raise HTTPException(status_code=400, detail="codes 不能重复")
        seen.add(code)
        codes.append(code)

    with _write_lock:
        result = _run_write(lambda: db_store.reorder_watch_stocks(codes))
    if result is None:
        raise HTTPException(status_code=409, detail="自选已变化，请刷新后重试")
    return {"ok": True, **result}
