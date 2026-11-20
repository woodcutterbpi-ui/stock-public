"""今日历接口的实现层：参数校验、取数与错误映射。"""
from fastapi import HTTPException

from .core import build_calendar, parse_date, read_mode


def display_mode_payload() -> dict:
    return {"mode": read_mode()}


def calendar_payload(date: str | None) -> dict:
    try:
        target = parse_date(date)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        return build_calendar(target)
    except ModuleNotFoundError as exc:
        raise HTTPException(status_code=503, detail="缺少 lunar_python，请在后端安装") from exc
