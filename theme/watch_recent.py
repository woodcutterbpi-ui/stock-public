"""题材看板「近期」列：源为自选的「近期」分组，题材归属复用排名口径。

- 成员：`watch_group.name == "近期"` 的分组成员，无时间窗（永远有效）。
- 概念：当日涨停/炸板池内的成员直接用 `daily_stock_concept`（与排名同源）；
  非涨停成员在加入「近期」时用同一个 `strongest_theme.keywords_of`
  （东财热词，带热度）抓一次，常驻存 `app_setting`（无 DDL）；同花顺兜底
  概念用 `stock_f10._fetch_concepts`（与 `st.fetch_ths_cached` 同源）快照。
- 归属：直接调用 `strongest_theme.assign_themes`，规则与 `/api/theme-ranking`
  完全一致（手工优先 → 排除 → 概念别名匹配 + 1/10 热度阈值 → 同花顺兜底）；
  未命中归入「其它」。
"""
from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor

import concept_exclusion
import db_store
import stock_lookup
import strongest_theme as st

RECENT_GROUP_NAME = "近期"
CONCEPTS_KEY = "watch_recent_concepts"
THS_KEY = "watch_recent_ths"
OTHER = "其它"

_LOCK = threading.Lock()


def load_recent_members() -> list[dict]:
    """「近期」分组当前成员（按组内顺序），分组不存在时返回空列表。"""
    try:
        return db_store.load_watch_group_stocks(RECENT_GROUP_NAME)
    except Exception:  # noqa: BLE001 - 自选表异常不影响榜单
        return []


def _load_raw(key: str) -> dict:
    try:
        data = json.loads(db_store.get_setting(key) or "{}")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_raw(key: str, data: dict) -> None:
    db_store.set_setting(key, json.dumps(data, ensure_ascii=False, sort_keys=True))


def load_concepts() -> dict[str, list[list]]:
    """概念快照 {code: [[概念, 热度], ...]}（与 stock_keyword_cache 同结构）。"""
    raw = _load_raw(CONCEPTS_KEY)
    result: dict[str, list[list]] = {}
    for code, items in raw.items():
        if not isinstance(items, list):
            continue
        cleaned = []
        for item in items:
            try:
                concept, heat = item
            except (TypeError, ValueError):
                continue
            cleaned.append([str(concept), int(heat)])
        result[str(code)] = cleaned
    return result


def load_ths() -> dict[str, list[str]]:
    """同花顺概念名快照 {code: [概念名, ...]}。"""
    raw = _load_raw(THS_KEY)
    return {
        str(code): [str(name) for name in names if name]
        for code, names in raw.items()
        if isinstance(names, list)
    }


def save_concepts(code: str, concepts: list) -> None:
    with _LOCK:
        raw = _load_raw(CONCEPTS_KEY)
        raw[str(code)] = [[str(c), int(h)] for c, h in concepts]
        _save_raw(CONCEPTS_KEY, raw)


def save_ths(code: str, names: list) -> None:
    with _LOCK:
        raw = _load_raw(THS_KEY)
        raw[str(code)] = [str(name) for name in names if name]
        _save_raw(THS_KEY, raw)


def remove_concepts(code: str) -> None:
    with _LOCK:
        for key in (CONCEPTS_KEY, THS_KEY):
            raw = _load_raw(key)
            if code in raw:
                raw.pop(code, None)
                _save_raw(key, raw)


def refresh_concepts(code: str) -> bool:
    """用排名同源的东财热词抓一次该股概念并写快照；失败/空不覆盖旧快照。"""
    normalized = stock_lookup.clean_code(code)
    if not normalized:
        return False
    try:
        _, keywords = st.keywords_of(normalized)
    except Exception:  # noqa: BLE001 - 抓取失败静默降级
        keywords = []
    if not keywords:
        return False
    save_concepts(normalized, keywords)
    return True


def refresh_ths(code: str) -> bool:
    """用同花顺 F10 概念（与 st.fetch_ths_cached 同源）抓一次并写快照。"""
    normalized = stock_lookup.clean_code(code)
    if not normalized:
        return False
    import stock_f10  # 惰性导入：避免常规路径加载抓取依赖

    try:
        items = stock_f10._fetch_concepts(normalized, timeout=st.THS_REQUEST_TIMEOUT)
    except Exception:  # noqa: BLE001
        return False
    names = [str(item.get("name")) for item in items if item.get("name")]
    save_ths(normalized, names)
    return True


def refresh_member(code: str) -> None:
    """加入「近期」时刷新概念与同花顺快照（失败不影响自选写入）。"""
    refresh_concepts(code)
    refresh_ths(code)


def _child_hits(code: str, name: str, kw: list, hits: dict, children: dict,
                child_aliases: dict, manual: dict, excludes: dict) -> dict:
    """单只股票在已归入父板块前提下的子板块命中（与 api._child_hits 同口径）。"""
    kw = [(c, h) for c, h in kw if not concept_exclusion.is_excluded(c)]
    assigned = set(st.manual_themes_for(code, name, manual))
    excluded = set(st.themes_for(code, name, excludes))
    result = {}
    for child, parent in children.items():
        if parent not in hits or child in excluded:
            continue
        matched = {c for c, _ in kw if st.match_theme(c, child, child_aliases)}
        if child in assigned or matched:
            result[child] = True
    return result


def classify_recent_members(
    members: list[dict],
    keyword_map: dict,
    ths_map: dict,
    concepts: dict,
    ths: dict,
    themes: list,
    aliases: dict,
    manual: dict,
    excludes: dict,
    disabled_aliases: dict | None = None,
    children: dict | None = None,
    child_aliases: dict | None = None,
) -> dict[str, list[dict]]:
    """把「近期」成员按排名同口径归入题材，返回 {题材: [{code, name}]}。

    直接调用 `st.assign_themes`，不新增/放宽任何规则；命中多个题材全部计入；
    未命中（或无有效手工映射且无概念命中）归入「其它」。
    """
    children = children or {}
    child_aliases = child_aliases or {}
    result: dict[str, list[dict]] = {}
    theme_set = list(themes)
    for member in members:
        code = str(member.get("code") or "")
        name = str(member.get("name") or code)
        if not code:
            continue
        kw = list(keyword_map.get(code) or concepts.get(code) or [])
        ths_names = list(ths_map.get(code) or ths.get(code) or [])
        row = {"代码": code, "名称": name}
        hits, _excluded, _invalid = st.assign_themes(
            row,
            {code: kw},
            theme_set,
            aliases,
            manual,
            excludes,
            disabled_aliases,
            children,
            {code: ths_names} if ths_names else None,
        )
        entry = {"code": code, "name": name}
        if hits:
            for theme in hits:
                result.setdefault(theme, []).append(entry)
            for child in _child_hits(
                code, name, kw, hits, children, child_aliases, manual, excludes
            ):
                result.setdefault(child, []).append(entry)
        else:
            result.setdefault(OTHER, []).append(entry)
    return result


def backfill(refresh: bool = False) -> dict:
    """给当前「近期」全部成员补齐（或 --refresh 重抓）概念/同花顺快照。"""
    members = load_recent_members()
    concepts = load_concepts()
    ths = load_ths()
    todo = [
        m["code"] for m in members
        if refresh or m["code"] not in concepts or m["code"] not in ths
    ]
    if not todo:
        return {"members": len(members), "refreshed": 0}
    with ThreadPoolExecutor(max_workers=st.THS_FETCH_WORKERS) as pool:
        list(pool.map(refresh_member, todo))
    return {"members": len(members), "refreshed": len(todo)}


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="题材看板「近期」列快照维护")
    parser.add_argument("command", choices=["backfill"])
    parser.add_argument(
        "--refresh", action="store_true", help="重抓已有快照（默认只补缺失）"
    )
    args = parser.parse_args()
    print(json.dumps(backfill(refresh=args.refresh), ensure_ascii=False))
