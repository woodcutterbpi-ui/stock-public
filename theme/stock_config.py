"""涨停板题材编辑：列出当日涨停股，并按日期把单只股票的题材/排除配置传播到版本。

配置和行情均来自 MySQL；传播在单个事务内完成，不依赖外键。
"""
import re
import threading
from datetime import datetime

from fastapi import HTTPException
from pydantic import BaseModel, Field

import alias_discovery
import concept_exclusion
import db_store
import stock_lookup

_write_lock = threading.Lock()
_DATE_RE = re.compile(r"^\d{8}$")


class StockSaveRequest(BaseModel):
    date: str
    code: str
    name: str
    manual: list[str] = Field(default_factory=list)
    exclude: list[str] = Field(default_factory=list)


class StockThemeSaveRequest(BaseModel):
    date: str | None = None
    code: str | None = None
    name: str | None = None
    manual: list[str] = Field(default_factory=list)
    exclude: list[str] = Field(default_factory=list)


def _latest_date() -> str | None:
    return db_store.latest_trade_date()


def resolve_date(value: str | None) -> str:
    raw = (value or "").strip()
    if not raw or raw.lower() == "latest":
        target = _latest_date()
        if not target:
            raise HTTPException(status_code=404, detail="数据库中还没有交易日数据")
        return target
    if not _DATE_RE.fullmatch(raw):
        raise HTTPException(status_code=400, detail="date 格式应为 YYYYMMDD 或 latest")
    try:
        datetime.strptime(raw, "%Y%m%d")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"无效日期：{raw}") from exc
    return raw


def editable_date(value: str | None) -> str:
    """写操作只允许落在最新交易日；历史配置（版本、映射、启停）一律只读。"""
    latest = _latest_date()
    if not latest:
        raise HTTPException(status_code=404, detail="数据库中还没有交易日数据")
    target = resolve_date(value)
    if target != latest:
        raise HTTPException(
            status_code=409,
            detail=f"历史配置只读：仅可修改最新交易日 {latest} 的配置",
        )
    return target


def _to_int(value, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _load_stocks(date: str) -> list[dict]:
    stocks = db_store.load_stock_rows(date)
    if not stocks:
        raise HTTPException(
            status_code=404,
            detail=f"未找到 {date} 的涨停数据，请先运行 strongest_theme.py --date {date}",
        )
    keyword_map = db_store.load_keyword_map(date)
    result = []
    for row in stocks:
        code = str(row["代码"])
        result.append(
            {
                "code": code,
                "name": row["名称"],
                "board": int(row["连板数"]),
                "industry": row["所属行业"],
                "change": float(row["涨跌幅"] or 0),
                "amount": float(row["成交额"] or 0),
                "float_cap": float(row["流通市值"] or 0),
                "first_seal": row["首次封板时间"],
                "break_count": int(row["炸板次数"]),
                "seal_fund": float(row["封板资金"] or 0),
                "concepts": [
                    {"name": concept, "heat": heat}
                    for concept, heat in sorted(
                        keyword_map.get(code, []), key=lambda item: -item[1]
                    )
                ],
            }
        )
    result.sort(key=lambda item: (-item["board"], item["code"]))
    return result


def _resolve_configs(date: str, include_disabled: bool = False):
    try:
        return db_store.load_configs(date, include_disabled=include_disabled)
    except db_store.ConfigError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


def _root_aliases(include_disabled: bool = False) -> dict:
    try:
        return db_store.load_root_configs(include_disabled=include_disabled)[0]
    except db_store.ConfigError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


def _assigned_themes(
    stock: dict, themes: list[str], aliases: dict, manual: dict, excludes: dict,
    disabled_aliases: dict | None = None, children: dict | None = None,
    ths_map: dict | None = None,
) -> tuple[list[str], list[str], list[str]]:
    """按该日期生效配置计算标的实际归属，规则与 api.analyze 一致。

    返回 (归属题材, 弱归属题材, 同花顺兜底题材)。弱归属指概念命中热度落在
    [1/THEME_HEAT_MIN_RATIO, 1/THEME_HEAT_WEAK_RATIO) 区间；手工映射不算弱。
    同花顺兜底仅在东财未归属且无手工映射时补一个题材（热度 0），不算弱。
    """
    children = children or {}
    code = str(stock["code"])
    name = stock["name"]
    st = _strongest_theme()
    heat_map = {
        concept["name"]: concept["heat"]
        for concept in stock["concepts"]
        if not concept_exclusion.is_excluded(concept["name"])
    }
    excluded = set(st.themes_for(code, name, excludes))
    valid_manual = list(
        dict.fromkeys(
            children.get(theme, theme)
            for theme in st.manual_themes_for(code, name, manual)
            if children.get(theme, theme) in themes
        )
    )

    hits = {}
    weak: set[str] = set()
    if valid_manual:
        for theme in valid_manual:
            if theme in excluded:
                continue
            matched = {
                concept for concept in heat_map if st.match_theme(concept, theme, aliases)
            }
            hits[theme] = sum(heat_map[concept] for concept in matched)
    else:
        enabled_aliases = {
            theme: values
            for theme, values in aliases.items()
            if not disabled_aliases or theme not in disabled_aliases
        }
        max_heat = st.heat_ceiling(heat_map.items(), enabled_aliases, disabled_aliases)
        for theme in themes:
            matched = {
                concept for concept in heat_map if st.match_theme(concept, theme, aliases)
            }
            if not matched or theme in excluded:
                continue
            heat = sum(heat_map[concept] for concept in matched)
            if heat * st.THEME_HEAT_MIN_RATIO < max_heat:
                continue
            hits[theme] = heat
            if st.is_weak_heat(heat, max_heat):
                weak.add(theme)
    assigned_ths: list[str] = []
    if not valid_manual and not hits and ths_map:
        picked = st.select_ths_theme(
            st.ths_concepts_for(ths_map, code), themes, aliases, excluded
        )
        if picked:
            theme, _matched = picked
            hits[theme] = 0
            assigned_ths.append(theme)
    ordered = [theme for theme, _ in sorted(hits.items(), key=lambda item: -item[1])]
    return ordered, [theme for theme in ordered if theme in weak], assigned_ths


def _assigned_children(
    stock: dict, children: dict, child_aliases: dict, manual: dict, excludes: dict,
    parent_assigned: list[str],
) -> list[str]:
    """父板块已归入的前提下，标的命中的子板块（编辑弹窗展示用）。"""
    code = str(stock["code"])
    name = stock["name"]
    st = _strongest_theme()
    heat_map = {
        concept["name"]: concept["heat"]
        for concept in stock["concepts"]
        if not concept_exclusion.is_excluded(concept["name"])
    }
    assigned = set(st.manual_themes_for(code, name, manual))
    excluded = set(st.themes_for(code, name, excludes))
    parents = set(parent_assigned)
    result = []
    for child, parent in children.items():
        if parent not in parents or child in excluded:
            continue
        matched = {concept for concept in heat_map if st.match_theme(concept, child, child_aliases)}
        if child in assigned or matched:
            result.append(child)
    return result


def _strongest_theme():
    # 延迟导入，避免以模块常量形式在导入期拉起 akshare/pandas
    import strongest_theme as st

    return st


def _propagation_targets(date: str) -> tuple[list[str], bool, bool]:
    latest = _latest_date()
    if date != latest:
        return [], False, False
    if db_store.resolve_version(date) == date:
        return [date], False, True
    return [], True, True


def _pool_stocks(date: str) -> list[dict]:
    """当日涨停池；该日期没有涨停数据时返回空列表而不是 404。"""
    try:
        return _load_stocks(date)
    except HTTPException as exc:
        if exc.status_code == 404:
            return []
        raise


def _resolve_stock_identity(pool: list[dict], code, name) -> tuple[str, str, dict | None]:
    """代码优先；只有名称时经 stock_lookup 解析。返回 (code, name, 涨停池行|None)。"""
    raw_code = str(code or "").strip()
    raw_name = str(name or "").strip()
    if raw_code:
        cleaned = stock_lookup.clean_code(raw_code)
        if not cleaned:
            raise HTTPException(status_code=400, detail=f"无效股票代码：{raw_code}")
        stock = next((item for item in pool if item["code"] == cleaned), None)
        if stock:
            return stock["code"], stock["name"], stock
        resolved = stock_lookup.resolve_name(cleaned)
        if not resolved:
            raise HTTPException(status_code=404, detail=f"无法解析股票名称：{cleaned}")
        return cleaned, resolved, None

    if not raw_name:
        raise HTTPException(status_code=400, detail="code 与 name 至少提供一个")
    hit = stock_lookup.resolve_code(raw_name)
    if not hit or not hit.get("code"):
        raise HTTPException(status_code=404, detail=f"无法解析股票：{raw_name}")
    cleaned = hit["code"]
    stock = next((item for item in pool if item["code"] == cleaned), None)
    if stock:
        return stock["code"], stock["name"], stock
    name_value = hit.get("name") or stock_lookup.resolve_name(cleaned) or raw_name
    return cleaned, name_value, None


def _validate_mapping_themes(manual: list[str], exclude: list[str]) -> None:
    known = set(_root_aliases())
    invalid = [theme for theme in manual + exclude if theme not in known]
    if invalid:
        raise HTTPException(
            status_code=400,
            detail=f"题材不在根配置中：{'、'.join(invalid)}",
        )
    overlap = sorted(set(manual) & set(exclude))
    if overlap:
        raise HTTPException(
            status_code=400, detail=f"同一题材不能同时属于和排除：{'、'.join(overlap)}"
        )


def limit_up_payload(date: str | None) -> dict:
    target = resolve_date(date)
    stocks = _load_stocks(target)
    aliases, manual, excludes, version = _resolve_configs(target, include_disabled=True)
    themes = list(_root_aliases(include_disabled=True))
    root_flags = db_store.theme_flags("root")
    version_flags = db_store.theme_flags(version)
    st = _strongest_theme()
    parents = db_store.load_parents(version)
    effective, disabled_aliases = st.effective_alias_maps(aliases, parents, version_flags)
    active = st.active_children(parents, aliases, version_flags)
    theme_list = list(effective)
    snapshots, create_snapshot, root_updated = _propagation_targets(target)
    ths_map = db_store.load_ths_map(target)

    items = []
    for stock in stocks:
        assigned, assigned_weak, assigned_ths = _assigned_themes(
            stock, theme_list, effective, manual, excludes, disabled_aliases, active,
            ths_map,
        )
        items.append(
            {
                **stock,
                "manual": _strongest_theme().themes_for(stock["code"], stock["name"], manual),
                "exclude": _strongest_theme().themes_for(stock["code"], stock["name"], excludes),
                "assigned": assigned,
                "assigned_weak": assigned_weak,
                "assigned_ths": assigned_ths,
            }
        )

    latest = _latest_date()
    return {
        "date": target,
        "config_version": version,
        "editable": target == latest,
        "editable_date": latest,
        "root_differs": db_store.root_differs(version),
        "themes": themes,
        "enabled": {theme: root_flags.get(theme, True) for theme in themes},
        "version_enabled": {theme: version_flags.get(theme, True) for theme in themes},
        "stock_count": len(items),
        "propagation": {
            "snapshots": snapshots,
            "create_snapshot": create_snapshot,
            "root": root_updated,
        },
        "stocks": items,
    }


def stock_theme_payload(code: str | None, name: str | None, date: str | None) -> dict:
    """单只股票的题材配置；支持任意 A 股（不要求当日涨停）。"""
    target = resolve_date(date)
    pool = _pool_stocks(target)
    code_value, name_value, stock = _resolve_stock_identity(pool, code, name)

    aliases, manual, excludes, version = _resolve_configs(target, include_disabled=True)
    root_alias_map = _root_aliases(include_disabled=True)
    root_themes = list(root_alias_map)
    root_parents = db_store.load_root_parents()
    root_flags = db_store.theme_flags("root")
    version_flags = db_store.theme_flags(version)
    st = _strongest_theme()
    manual_themes = st.themes_for(code_value, name_value, manual)
    exclude_themes = st.themes_for(code_value, name_value, excludes)

    parents = db_store.load_parents(version)
    effective, disabled_aliases = st.effective_alias_maps(aliases, parents, version_flags)
    active = st.active_children(parents, aliases, version_flags)
    assigned: list[str] = []
    assigned_weak: list[str] = []
    assigned_ths: list[str] = []
    assigned_children: list[str] = []
    if stock:
        assigned, assigned_weak, assigned_ths = _assigned_themes(
            stock, list(effective), effective, manual, excludes, disabled_aliases, active,
            db_store.load_ths_map(target),
        )
        assigned_children = _assigned_children(
            stock, active, st.child_alias_map(aliases, active), manual, excludes, assigned
        )

    latest = _latest_date()
    concepts = stock["concepts"] if stock else []
    if not concepts and code_value:
        # 非涨停股（如自选「近期」成员）用加入时抓的概念快照兜底，便于编辑弹层参考
        try:
            import watch_recent

            concepts = [
                {"name": concept, "heat": heat}
                for concept, heat in watch_recent.load_concepts().get(
                    str(code_value), []
                )
            ]
        except Exception:  # noqa: BLE001 - 概念兜底失败不影响编辑弹层
            concepts = []
    return {
        "date": target,
        "config_version": version,
        "code": code_value,
        "name": name_value,
        "in_pool": stock is not None,
        "editable": target == latest,
        "editable_date": latest,
        "root_differs": db_store.root_differs(version),
        "themes": root_themes,
        "parent_map": {
            theme: parent for theme, parent in root_parents.items() if theme in root_alias_map
        },
        "enabled": {theme: root_flags.get(theme, True) for theme in root_themes},
        "version_enabled": {
            theme: version_flags.get(theme, True) for theme in root_themes
        },
        "manual": manual_themes,
        "exclude": exclude_themes,
        "assigned": assigned,
        "assigned_weak": assigned_weak,
        "assigned_ths": assigned_ths,
        "assigned_children": assigned_children,
        "concepts": concepts,
    }


def save_stock_themes(payload: dict) -> dict:
    """保存任意 A 股的手工/排除题材；非涨停股按代码解析名称。"""
    target = editable_date(payload.get("date"))
    pool = _pool_stocks(target)
    code, name, _stock = _resolve_stock_identity(pool, payload.get("code"), payload.get("name"))

    manual = _normalize_themes(payload.get("manual"), "manual")
    exclude = _normalize_themes(payload.get("exclude"), "exclude")
    _validate_mapping_themes(manual, exclude)

    with _write_lock:
        return _apply_and_write(target, code, name, manual, exclude)


def _config_counts(aliases: dict, manual: dict, excludes: dict, flags: dict) -> dict:
    return {
        "themes": len(aliases),
        "manual": len(manual),
        "exclude": len(excludes),
        "disabled": sum(1 for theme in aliases if not flags.get(theme, True)),
    }


def theme_config_payload(date: str | None) -> dict:
    target = resolve_date(date)
    aliases, manual, excludes, version = _resolve_configs(target, include_disabled=True)
    try:
        root_aliases, root_manual, root_excludes = db_store.load_root_configs(
            include_disabled=True
        )
    except db_store.ConfigError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    flags = db_store.theme_flags(version)
    root_flags = db_store.theme_flags("root")
    parents = db_store.load_parents(version)
    root_parents = db_store.load_root_parents()

    snapshots = [
        {
            "date": item["version"],
            "themes": item["themes"],
            "manual": item["manual"],
            "exclude": item["exclude"],
            "disabled": item.get("disabled", 0),
            "active": item["version"] == version,
        }
        for item in db_store.list_versions()
    ]

    latest = _latest_date()
    return {
        "date": target,
        "config_version": version,
        "editable": target == latest,
        "editable_date": latest,
        "latest_version": db_store.resolve_version(latest),
        "root_differs": db_store.root_differs(version),
        "aliases": aliases,
        "enabled": {theme: flags.get(theme, True) for theme in aliases},
        "root_enabled": {theme: root_flags.get(theme, True) for theme in root_aliases},
        "parent_map": parents,
        "root_parent_map": root_parents,
        "manual": manual,
        "exclude": excludes,
        "counts": _config_counts(aliases, manual, excludes, flags),
        "root_counts": _config_counts(
            root_aliases, root_manual, root_excludes, root_flags
        ),
        "snapshots": snapshots,
    }


def _normalize_themes(value, label: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise HTTPException(status_code=400, detail=f"{label} 必须是字符串列表")
    result = []
    for item in value:
        text = item.strip()
        if text and text not in result:
            result.append(text)
    return result


def save_stock(payload: dict) -> dict:
    target = editable_date(payload.get("date"))
    code = str(payload.get("code") or "").strip()
    name = str(payload.get("name") or "").strip()
    if not code or not name:
        raise HTTPException(status_code=400, detail="code 与 name 不能为空")

    stocks = _load_stocks(target)
    stock = next((item for item in stocks if item["code"] == code), None)
    if stock is None:
        raise HTTPException(status_code=404, detail=f"{target} 涨停池中没有股票 {code}")
    if stock["name"] != name:
        raise HTTPException(
            status_code=400,
            detail=f"股票名称不匹配：{code} 应为 {stock['name']}",
        )

    manual = _normalize_themes(payload.get("manual"), "manual")
    exclude = _normalize_themes(payload.get("exclude"), "exclude")
    _validate_mapping_themes(manual, exclude)

    with _write_lock:
        return _apply_and_write(target, code, name, manual, exclude)


def _edit_scope(cur, date: str) -> tuple[str, str | None, str]:
    """Resolve where an edit lands: (target_version, created_version, source).

    Callers pass the latest trade date only (see ``editable_date``). The edit
    patches/creates that date's version (always syncing root); historical
    versions are never touched.
    """
    resolved = db_store.resolve_version_cur(cur, date)
    if resolved == date:
        return date, None, date
    return date, date, resolved


def _create_version(cur, version: str, source: str, note: str) -> None:
    aliases, manual, excludes = db_store.read_version_configs_cur(cur, source)
    parents = db_store.read_version_parents_cur(cur, source)
    db_store.replace_version_configs(
        cur, version, aliases, manual, excludes, note=note, parents=parents
    )
    db_store.copy_version_flags(cur, source, version)


def _write_note(action: str) -> str:
    return f"created by {action} on {datetime.now():%Y-%m-%d %H:%M:%S}"


def _apply_and_write(
    date: str, code: str, name: str, manual: list[str], exclude: list[str]
) -> dict:
    created_snapshot = None
    updated_snapshots = []
    root_updated = False

    try:
        with db_store.transaction() as cur:
            target_version, created_version, source = _edit_scope(cur, date)
            if created_version:
                _create_version(cur, created_version, source, _write_note("stock edit"))
                created_snapshot = created_version

            if created_version:
                db_store.patch_mapping(
                    cur, target_version, code, name, manual, exclude
                )
            elif db_store.patch_mapping(
                cur, target_version, code, name, manual, exclude
            ):
                updated_snapshots.append(target_version)

            root_updated = db_store.patch_mapping(
                cur, "root", code, name, manual, exclude
            )
    except db_store.ConfigError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - 事务已回滚，统一映射
        raise HTTPException(status_code=500, detail=f"写入配置失败：{exc}") from exc

    changed = bool(created_snapshot or updated_snapshots or root_updated)
    return {
        "ok": True,
        "date": date,
        "stock": {
            "code": code,
            "name": name,
            "manual": manual,
            "exclude": exclude,
        },
        "created_snapshot": created_snapshot,
        "updated_snapshots": updated_snapshots,
        "root_updated": root_updated,
        "recompute_dates": [date] if changed else [],
    }


class ThemeCreateRequest(BaseModel):
    theme: str
    parent: str | None = None
    aliases: list[str] = Field(default_factory=list)
    enabled: bool = True
    date: str | None = None
    discover_aliases: bool = True


class ThemeStateRequest(BaseModel):
    theme: str
    enabled: bool
    date: str | None = None


class ThemeDeleteRequest(BaseModel):
    theme: str
    date: str | None = None


class ThemeAliasesRequest(BaseModel):
    theme: str
    aliases: list[str] = Field(default_factory=list)
    date: str | None = None


class ThemeParentRequest(BaseModel):
    theme: str
    parent: str | None = None
    date: str | None = None


def _normalize_theme_name(value) -> str:
    theme = str(value or "").strip()
    if not theme:
        raise HTTPException(status_code=400, detail="题材名不能为空")
    if len(theme) > 64:
        raise HTTPException(status_code=400, detail="题材名不能超过 64 个字符")
    if theme == "其它":
        raise HTTPException(status_code=400, detail="题材名不能为「其它」")
    return theme


def _normalize_theme_aliases(theme: str, values) -> list[str]:
    if values and (
        not isinstance(values, list) or any(not isinstance(item, str) for item in values)
    ):
        raise HTTPException(status_code=400, detail="aliases 必须是字符串列表")
    result = []
    for item in values or []:
        text = item.strip()
        if not text:
            continue
        if len(text) > 64:
            raise HTTPException(status_code=400, detail="别名不能超过 64 个字符")
        if text not in result:
            result.append(text)
    return result or [theme]


def _merge_theme_aliases(*groups) -> list[str]:
    result = []
    seen = set()
    for group in groups:
        for item in group:
            text = str(item or "").strip()
            if not text or len(text) > 64:
                continue
            key = text.casefold()
            if key in seen:
                continue
            seen.add(key)
            result.append(text)
    return result


def preview_theme_aliases(theme_value) -> dict:
    theme = _normalize_theme_name(theme_value)

    warnings = []
    try:
        discovered, warnings = alias_discovery.discover_aliases(theme)
    except Exception as exc:  # noqa: BLE001 - 外部接口失败不应阻止编辑
        discovered = [theme]
        warnings = [f"自动标签获取失败：{str(exc)[:120]}"]

    known = theme.casefold()
    candidates = _merge_theme_aliases(
        [alias for alias in discovered if alias.casefold() != known]
    )
    return {"theme": theme, "candidates": candidates, "warnings": warnings}


def create_theme(payload: dict) -> dict:
    target = editable_date(payload.get("date"))
    theme = _normalize_theme_name(payload.get("theme"))
    parent_value = str(payload.get("parent") or "").strip()
    parent = _normalize_theme_name(parent_value) if parent_value else None
    if parent == theme:
        raise HTTPException(status_code=400, detail="父题材不能是自身")
    manual_aliases = _normalize_theme_aliases(theme, payload.get("aliases"))
    enabled = bool(payload.get("enabled", True))

    auto_aliases = []
    warnings = []
    if payload.get("discover_aliases", True):
        try:
            discovered, warnings = alias_discovery.discover_aliases(theme)
        except Exception as exc:  # noqa: BLE001 - 外部接口失败不应阻止新增
            discovered = [theme]
            warnings = [f"自动标签获取失败：{str(exc)[:120]}"]
        known = {alias.casefold() for alias in manual_aliases}
        auto_aliases = [alias for alias in discovered if alias.casefold() not in known]

    aliases = _merge_theme_aliases(manual_aliases, auto_aliases) or [theme]

    created_snapshot = None
    updated_snapshots = []
    root_updated = False
    target_version = "root"

    with _write_lock:
        try:
            with db_store.transaction() as cur:
                target_version, created_version, source = _edit_scope(cur, target)
                if created_version:
                    _create_version(cur, created_version, source, _write_note("theme add"))
                    created_snapshot = created_version

                if db_store.theme_exists_in(cur, target_version, theme):
                    raise HTTPException(
                        status_code=409, detail=f"题材已存在：{theme}"
                    )
                if db_store.theme_exists_in(cur, "root", theme):
                    raise HTTPException(
                        status_code=409, detail=f"根配置中已存在题材：{theme}"
                    )
                if parent:
                    version_parents = db_store.read_version_parents_cur(
                        cur, target_version
                    )
                    root_parents = db_store.read_version_parents_cur(cur, "root")
                    if not db_store.theme_exists_in(cur, target_version, parent):
                        raise HTTPException(
                            status_code=400, detail=f"父题材不存在：{parent}"
                        )
                    if parent in version_parents:
                        raise HTTPException(
                            status_code=400, detail=f"父题材不能是子板块：{parent}"
                        )
                    if not db_store.theme_exists_in(cur, "root", parent) or (
                        parent in root_parents
                    ):
                        raise HTTPException(
                            status_code=400, detail=f"根配置中的父题材无效：{parent}"
                        )

                db_store.add_theme(
                    cur, target_version, theme, aliases, enabled, parent
                )
                updated_snapshots.append(target_version)
                db_store.add_theme(cur, "root", theme, aliases, enabled, parent)
                root_updated = True
        except HTTPException:
            raise
        except db_store.ConfigError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 - 事务已回滚，统一映射
            raise HTTPException(status_code=500, detail=f"写入配置失败：{exc}") from exc

    return {
        "ok": True,
        "date": target,
        "theme": theme,
        "parent": parent,
        "aliases": aliases,
        "auto_aliases": auto_aliases,
        "warnings": warnings,
        "enabled": enabled,
        "edited_version": target_version,
        "created_snapshot": created_snapshot,
        "updated_snapshots": updated_snapshots,
        "root_updated": root_updated,
        "recompute_dates": [target],
    }


def delete_theme(payload: dict) -> dict:
    target = editable_date(payload.get("date"))
    theme = _normalize_theme_name(payload.get("theme"))

    created_snapshot = None
    updated_snapshots = []
    root_updated = False
    target_version = "root"

    with _write_lock:
        try:
            with db_store.transaction() as cur:
                target_version, created_version, source = _edit_scope(cur, target)
                if created_version:
                    _create_version(
                        cur, created_version, source, _write_note("theme delete")
                    )
                    created_snapshot = created_version

                if not db_store.theme_exists_in(cur, target_version, theme):
                    raise HTTPException(
                        status_code=404, detail=f"题材不存在：{theme}"
                    )

                if db_store.delete_theme(cur, target_version, theme):
                    updated_snapshots.append(target_version)

                if db_store.theme_exists_in(cur, "root", theme):
                    root_updated = db_store.delete_theme(cur, "root", theme)
        except HTTPException:
            raise
        except db_store.ConfigError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 - 事务已回滚，统一映射
            raise HTTPException(status_code=500, detail=f"删除题材失败：{exc}") from exc

    return {
        "ok": True,
        "date": target,
        "theme": theme,
        "edited_version": target_version,
        "created_snapshot": created_snapshot,
        "updated_snapshots": updated_snapshots,
        "root_updated": root_updated,
        "recompute_dates": [target],
    }


def update_theme_aliases(payload: dict) -> dict:
    target = editable_date(payload.get("date"))
    theme = _normalize_theme_name(payload.get("theme"))
    raw_aliases = _normalize_theme_aliases(theme, payload.get("aliases"))
    aliases = _merge_theme_aliases(raw_aliases) or [theme]
    requested_tags = [
        alias for alias in aliases if alias.strip().casefold() != theme.casefold()
    ]

    created_snapshot = None
    updated_snapshots = []
    root_updated = False
    edited_version = "root"
    recompute_dates = []

    with _write_lock:
        try:
            with db_store.transaction() as cur:
                resolved = db_store.resolve_version_cur(cur, target)
                current_aliases, _, _ = db_store.read_version_configs_cur(cur, resolved)
                if theme not in current_aliases:
                    raise HTTPException(status_code=404, detail=f"题材不存在：{theme}")
                edited_version = resolved

                current = current_aliases[theme]
                current_tags = [
                    alias
                    for alias in current
                    if alias.strip().casefold() != theme.casefold()
                ]
                if current_tags == requested_tags:
                    # 题材名本身始终参与匹配，不因存储里有没有这一行而制造版本。
                    aliases = current
                    if resolved == target:
                        root_aliases, _, _ = db_store.read_version_configs_cur(
                            cur, "root"
                        )
                        if theme in root_aliases and root_aliases[theme] != current:
                            root_updated = db_store.replace_theme_aliases(
                                cur, "root", theme, current
                            )
                else:
                    target_version, created_version, source = _edit_scope(
                        cur, target
                    )
                    edited_version = target_version
                    if created_version:
                        _create_version(
                            cur,
                            created_version,
                            source,
                            _write_note("theme aliases"),
                        )
                        created_snapshot = created_version

                    if not db_store.theme_exists_in(cur, target_version, theme):
                        raise HTTPException(
                            status_code=404, detail=f"题材不存在：{theme}"
                        )
                    if db_store.replace_theme_aliases(
                        cur, target_version, theme, aliases
                    ):
                        updated_snapshots.append(target_version)

                    root_aliases, _, _ = db_store.read_version_configs_cur(
                        cur, "root"
                    )
                    if theme in root_aliases:
                        root_updated = db_store.replace_theme_aliases(
                            cur, "root", theme, aliases
                        )

                    if updated_snapshots or root_updated:
                        recompute_dates = [target]
        except HTTPException:
            raise
        except db_store.ConfigError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 - 事务已回滚，统一映射
            raise HTTPException(
                status_code=500, detail=f"写入题材标签失败：{exc}"
            ) from exc

    return {
        "ok": True,
        "date": target,
        "theme": theme,
        "aliases": aliases,
        "edited_version": edited_version,
        "created_snapshot": created_snapshot,
        "updated_snapshots": updated_snapshots,
        "root_updated": root_updated,
        "recompute_dates": recompute_dates,
    }


def set_theme_state(payload: dict) -> dict:
    target = editable_date(payload.get("date"))
    theme = _normalize_theme_name(payload.get("theme"))
    enabled = bool(payload.get("enabled"))

    created_snapshot = None
    updated_snapshots = []
    root_updated = False
    target_version = "root"

    with _write_lock:
        try:
            with db_store.transaction() as cur:
                target_version, created_version, source = _edit_scope(cur, target)
                if created_version:
                    _create_version(
                        cur, created_version, source, _write_note("theme state")
                    )
                    created_snapshot = created_version

                if not db_store.theme_exists_in(cur, target_version, theme):
                    raise HTTPException(
                        status_code=404, detail=f"题材不存在：{theme}"
                    )
                if db_store.set_theme_enabled(cur, target_version, theme, enabled):
                    updated_snapshots.append(target_version)

                if db_store.theme_exists_in(cur, "root", theme):
                    root_updated = db_store.set_theme_enabled(
                        cur, "root", theme, enabled
                    )
        except HTTPException:
            raise
        except db_store.ConfigError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 - 事务已回滚，统一映射
            raise HTTPException(status_code=500, detail=f"写入配置失败：{exc}") from exc

    return {
        "ok": True,
        "date": target,
        "theme": theme,
        "enabled": enabled,
        "edited_version": target_version,
        "created_snapshot": created_snapshot,
        "updated_snapshots": updated_snapshots,
        "root_updated": root_updated,
    }


def set_theme_parent(payload: dict) -> dict:
    target = editable_date(payload.get("date"))
    theme = _normalize_theme_name(payload.get("theme"))
    parent_value = str(payload.get("parent") or "").strip()
    parent = _normalize_theme_name(parent_value) if parent_value else None
    if parent == theme:
        raise HTTPException(status_code=400, detail="父题材不能是自身")

    created_snapshot = None
    updated_snapshots = []
    root_updated = False
    target_version = "root"
    previous_parent = None
    recompute_dates = []

    with _write_lock:
        try:
            with db_store.transaction() as cur:
                target_version, created_version, source = _edit_scope(cur, target)
                if created_version:
                    _create_version(
                        cur, created_version, source, _write_note("theme parent")
                    )
                    created_snapshot = created_version

                if not db_store.theme_exists_in(cur, target_version, theme):
                    raise HTTPException(
                        status_code=404, detail=f"题材不存在：{theme}"
                    )

                version_parents = db_store.read_version_parents_cur(
                    cur, target_version
                )
                root_parents = db_store.read_version_parents_cur(cur, "root")
                previous_parent = version_parents.get(theme)

                if parent:
                    if not db_store.theme_exists_in(cur, target_version, parent):
                        raise HTTPException(
                            status_code=400, detail=f"父题材不存在：{parent}"
                        )
                    if parent in version_parents:
                        raise HTTPException(
                            status_code=400, detail=f"父题材不能是子板块：{parent}"
                        )
                    if not db_store.theme_exists_in(cur, "root", parent) or (
                        parent in root_parents
                    ):
                        raise HTTPException(
                            status_code=400, detail=f"根配置中的父题材无效：{parent}"
                        )
                    if theme in set(version_parents.values()) or (
                        theme in set(root_parents.values())
                    ):
                        raise HTTPException(
                            status_code=400,
                            detail=f"题材下有子板块，不能挂到其他题材下：{theme}",
                        )

                if previous_parent != parent:
                    if db_store.set_theme_parent(
                        cur, target_version, theme, parent
                    ):
                        updated_snapshots.append(target_version)

                if db_store.theme_exists_in(cur, "root", theme) and (
                    root_parents.get(theme) != parent
                ):
                    root_updated = db_store.set_theme_parent(
                        cur, "root", theme, parent
                    )

                if updated_snapshots or root_updated:
                    recompute_dates = [target]
        except HTTPException:
            raise
        except db_store.ConfigError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 - 事务已回滚，统一映射
            raise HTTPException(
                status_code=500, detail=f"调整父题材失败：{exc}"
            ) from exc

    return {
        "ok": True,
        "date": target,
        "theme": theme,
        "parent": parent,
        "previous_parent": previous_parent,
        "edited_version": target_version,
        "created_snapshot": created_snapshot,
        "updated_snapshots": updated_snapshots,
        "root_updated": root_updated,
        "recompute_dates": recompute_dates,
    }


def apply_root_to_latest() -> dict:
    """用 root 配置完整替换最新交易日版本；更早的历史版本保持不变。

    root 自身不被修改，因此返回 `root_updated: false`。应用后排名即时生效，
    洞察页仍需调用 `POST /api/recompute-themes`。
    """
    latest = _latest_date()
    if not latest:
        raise HTTPException(status_code=404, detail="数据库中还没有交易日数据")

    created_snapshot = None
    updated_snapshots = []
    with _write_lock:
        try:
            with db_store.transaction() as cur:
                aliases, manual, excludes = db_store.read_version_configs_cur(
                    cur, "root"
                )
                if not aliases:
                    raise HTTPException(
                        status_code=400, detail="根配置没有任何题材，无法应用到交易日"
                    )
                parents = db_store.read_version_parents_cur(cur, "root")
                resolved = db_store.resolve_version_cur(cur, latest)
                if resolved == latest:
                    cur.execute(
                        "SELECT note FROM config_version WHERE version_id = %s",
                        (latest,),
                    )
                    row = cur.fetchone()
                    note = (row or {}).get("note") or ""
                    updated_snapshots.append(latest)
                else:
                    note = _write_note("apply root")
                    created_snapshot = latest
                db_store.replace_version_configs(
                    cur, latest, aliases, manual, excludes,
                    note=note, parents=parents,
                )
                db_store.replace_version_flags(cur, "root", latest)
        except HTTPException:
            raise
        except db_store.ConfigError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 - 事务已回滚，统一映射
            raise HTTPException(
                status_code=500, detail=f"应用根配置失败：{exc}"
            ) from exc

    return {
        "ok": True,
        "date": latest,
        "config_version": latest,
        "created_snapshot": created_snapshot,
        "updated_snapshots": updated_snapshots,
        "root_updated": False,
        "recompute_dates": [latest],
    }
