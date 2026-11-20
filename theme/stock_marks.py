"""全站共享的个股星标。

数据存于 app_setting（key 为 ``stock_marks``），无 DDL、无外键；值为
``{code: {name, marked_at}}`` 的 JSON，最多 1000 只。读取公开，写入需要
管理员会话（由 API 层校验）。
"""
import json
import threading
from datetime import datetime

import db_store
import stock_lookup

KEY = "stock_marks"
MAX_MARKS = 1000

_LOCK = threading.Lock()


def _load_raw() -> dict:
    try:
        data = json.loads(db_store.get_setting(KEY) or "{}")
    except (TypeError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(code): item for code, item in data.items() if isinstance(item, dict)}


def load_marks() -> dict:
    raw = _load_raw()
    marks = [
        {
            "code": code,
            "name": str(item.get("name") or ""),
            "marked_at": str(item.get("marked_at") or ""),
        }
        for code, item in sorted(raw.items())
    ]
    result = {"marks": marks}
    updated_at = db_store.get_setting_updated_at(KEY)
    if updated_at is not None:
        result["updated_at"] = (
            updated_at.isoformat(timespec="seconds")
            if isinstance(updated_at, datetime)
            else str(updated_at)
        )
    return result


def set_mark(code, name, marked) -> dict:
    cleaned = stock_lookup.clean_code(code)
    if not cleaned:
        raise ValueError("股票代码无效")
    with _LOCK:
        raw = _load_raw()
        if marked:
            if cleaned not in raw and len(raw) >= MAX_MARKS:
                raise ValueError(f"最多标注 {MAX_MARKS} 只标的")
            label = str(name or "").strip()
            if not label:
                hit = stock_lookup.resolve_code(cleaned)
                label = str((hit or {}).get("name") or "").strip()
            raw[cleaned] = {
                "name": label or cleaned,
                "marked_at": datetime.now().isoformat(timespec="seconds"),
            }
        else:
            raw.pop(cleaned, None)
        db_store.set_setting(
            KEY, json.dumps(raw, ensure_ascii=False, sort_keys=True)
        )
    return load_marks()


ROLE_PREFIX = "theme_role_override:"


def migrate_role_marks(date: str | None = None) -> dict:
    """把旧题材「特殊标记」并入星标（默认取最新交易日的那份调整）。"""
    rows = db_store.list_settings(ROLE_PREFIX)
    parsed: list[tuple[str, dict]] = []
    for row in rows:
        key = str(row.get("key_name") or "")
        try:
            data = json.loads(row.get("value") or "{}")
        except (TypeError, ValueError):
            continue
        if isinstance(data, dict):
            parsed.append((key, data))
    if date:
        parsed = [item for item in parsed if item[0] == ROLE_PREFIX + date]
    elif parsed:
        latest = max(key for key, _ in parsed)
        parsed = [item for item in parsed if item[0] == latest]
    names: list[str] = []
    for _, data in parsed:
        for item in data.values():
            if not isinstance(item, dict):
                continue
            for name in item.get("marked") or []:
                if isinstance(name, str):
                    name = name.strip()
                    if name and name not in names:
                        names.append(name)
    added: list[dict] = []
    for name in names:
        hit = stock_lookup.resolve_code(name)
        if not hit or not hit.get("code"):
            continue
        label = str(hit.get("name") or name).strip() or name
        set_mark(hit["code"], label, True)
        added.append({"code": hit["code"], "name": label})
    return {
        "date": parsed[0][0][len(ROLE_PREFIX):] if parsed else (date or ""),
        "names": names,
        "added": added,
    }


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="个股星标维护")
    parser.add_argument("command", choices=["migrate-role-marks"])
    parser.add_argument("--date", help="只迁移该交易日的题材调整")
    args = parser.parse_args()
    print(json.dumps(migrate_role_marks(args.date), ensure_ascii=False))
