"""题材排名龙头/中军的人工调整。

调整只影响 /api/theme-ranking 的角色列展示，不改变涨停数、评分、排名，也不写
daily_stock_theme / daily_theme_ranking（洞察页口径不变）。按交易日整体存于
app_setting，key 为 ``theme_role_override:YYYYMMDD``；只有最新交易日可写历史
日期读取时仍套用当日保存过的调整。
"""
import json
import threading

import db_store
import stock_lookup
import stock_marks
import strongest_theme as st

KEY_PREFIX = "theme_role_override:"
MAX_LEADERS = st.LEADER_MAX_COUNT
MAX_MIDS = st.MID_MAX_COUNT
MAX_STRONG = 20

_WRITE_LOCK = threading.Lock()


def _key(date: str) -> str:
    return KEY_PREFIX + date


def _clean_names(value) -> list[str]:
    if not isinstance(value, list):
        return []
    names: list[str] = []
    for item in value:
        if not isinstance(item, str):
            continue
        name = item.strip()
        if name and name not in names:
            names.append(name)
    return names


def _clean_strong(value) -> list[dict]:
    if not isinstance(value, list):
        return []
    result: list[dict] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, dict):
            continue
        code = stock_lookup.clean_code(item.get("code"))
        if not code or code in seen:
            continue
        name = str(item.get("name") or "").strip() or code
        seen.add(code)
        result.append({"code": code, "name": name})
        if len(result) >= MAX_STRONG:
            break
    return result


def _resolve_strong(value) -> list[dict]:
    """名称/代码 → [{code, name}]；前端已带 code+name 时不再访问外部数据源。"""
    result: list[dict] = []
    seen: set[str] = set()
    for item in value or []:
        if isinstance(item, dict):
            text = str(item.get("code") or item.get("name") or "").strip()
            provided_name = str(item.get("name") or "").strip()
        elif isinstance(item, str):
            text = item.strip()
            provided_name = ""
        else:
            continue
        if not text:
            continue
        code = stock_lookup.clean_code(text)
        if code and provided_name:
            name = provided_name
        else:
            row = stock_lookup.resolve_code(text)
            if not row:
                raise ValueError(f"未找到标的 {text}")
            code = row["code"]
            name = provided_name or row.get("name") or code
        if code in seen:
            continue
        seen.add(code)
        result.append({"code": code, "name": name or code})
        if len(result) >= MAX_STRONG:
            break
    return result


def load_overrides(date: str) -> dict:
    raw = db_store.get_setting(_key(date))
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    result = {}
    for theme, item in data.items():
        if not isinstance(item, dict):
            continue
        result[str(theme)] = {
            "leaders": _clean_names(item.get("leaders"))[:MAX_LEADERS],
            "mids": _clean_names(item.get("mids"))[:MAX_MIDS],
            "strong": _clean_strong(item.get("strong")),
        }
    return result


def apply_override(stat: dict, override: dict) -> None:
    """把人工调整套到 rollup 结果上；已不在成分股中的名称自动丢弃。"""
    members = stat["members"]
    leaders = [
        name for name in override.get("leaders", []) if name in members
    ][:MAX_LEADERS]
    leader_set = set(leaders)
    mids = [
        name
        for name in override.get("mids", [])
        if name in members and name not in leader_set
    ][:MAX_MIDS]
    mid_set = set(mids)
    followers = [name for name in members if name not in leader_set and name not in mid_set]
    followers.sort(key=lambda name: (-members[name]["board"], -members[name]["amount"]))

    stat["leaders"] = leaders
    stat["leader_roles"] = {
        name: st.LEADER_LABELS[index] for index, name in enumerate(leaders)
    }
    stat["mids"] = mids
    stat["followers"] = followers
    stat["strong"] = override.get("strong", [])
    stat["role_override"] = True


def starred_members(stat: dict) -> list[str]:
    """该题材成分股中已加星标的名称（星标全站共享，不再存于角色调整）。"""
    marked_codes = {
        item["code"] for item in stock_marks.load_marks()["marks"] if item.get("code")
    }
    return [
        name
        for name, member in stat["members"].items()
        if str(member.get("code") or "") in marked_codes
    ]


def _sync_stars(member_names: set[str], marked_names: list[str]) -> list[str]:
    """把本题材的星标状态同步到 stock_marks；只增删该题材成分股。"""
    wanted = set(marked_names)
    existing = {
        item["name"]: item["code"]
        for item in stock_marks.load_marks()["marks"]
        if item.get("code") and item.get("name")
    }
    additions: list[tuple[str, str]] = []
    for name in sorted(wanted):
        if name in existing:
            continue
        row = stock_lookup.resolve_code(name)
        if not row or not row.get("code"):
            raise ValueError(f"未找到标的 {name}")
        additions.append((row["code"], name))
    for code, name in additions:
        stock_marks.set_mark(code, name, True)
    for name in sorted(member_names):
        if name in wanted:
            continue
        code = existing.get(name)
        if code:
            stock_marks.set_mark(code, name, False)
    return [name for name in sorted(member_names) if name in wanted]


def save_override(date: str, theme: str, leaders, mids, marked, strong,
                  member_names: set) -> dict:
    leader_names = _clean_names(leaders)
    mid_names = _clean_names(mids)
    marked_names = _clean_names(marked)
    strong_items = _resolve_strong(strong)
    if len(leader_names) > MAX_LEADERS:
        raise ValueError(f"龙头最多 {MAX_LEADERS} 只")
    if len(mid_names) > MAX_MIDS:
        raise ValueError(f"中军最多 {MAX_MIDS} 只")
    overlap = set(leader_names) & set(mid_names)
    if overlap:
        raise ValueError("同一只股票不能同时是龙头和中军：" + "、".join(sorted(overlap)))
    unknown = [
        name for name in leader_names + mid_names + marked_names
        if name not in member_names
    ]
    if unknown:
        raise ValueError("不在该题材当日成分股中：" + "、".join(unknown))

    with _WRITE_LOCK:
        starred = _sync_stars(member_names, marked_names)
        db_store.replace_strong_stocks(date, theme, strong_items)
        data = load_overrides(date)
        data[theme] = {
            "leaders": leader_names,
            "mids": mid_names,
            "strong": strong_items,
        }
        db_store.set_setting(_key(date), json.dumps(data, ensure_ascii=False))
    return {
        "leaders": leader_names,
        "mids": mid_names,
        "marked": starred,
        "strong": strong_items,
    }


def backfill_strong_stocks(date: str | None = None, days: int = 3) -> dict:
    """把已有调整 JSON 回填到 daily_theme_strong_stock（按旧→新保留首次添加日期）。"""
    target = date or db_store.latest_trade_date()
    if not target:
        return {"dates": [], "themes": 0, "items": 0}
    dates = db_store.recent_trade_dates(target, days)
    themes = items = 0
    for day in reversed(dates):
        for theme, item in load_overrides(day).items():
            strong = item.get("strong") or []
            if not strong:
                continue
            db_store.replace_strong_stocks(day, theme, strong)
            themes += 1
            items += len(strong)
    return {"dates": sorted(dates), "themes": themes, "items": items}


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="题材强势股明细维护")
    parser.add_argument("command", choices=["backfill-strong"])
    parser.add_argument("--date", help="目标交易日，默认最新交易日")
    parser.add_argument("--days", type=int, default=3, help="回填窗口（交易日数）")
    args = parser.parse_args()
    print(
        json.dumps(
            backfill_strong_stocks(args.date, args.days), ensure_ascii=False
        )
    )
