#!/usr/bin/env python3
"""拉取涨停股，按指定题材归类并划分龙头/中军/跟风。"""
import argparse
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

import akshare as ak
import pandas as pd

import concept_exclusion
import db_store
import quote_source

W_BREADTH = 3    # 每只涨停股
W_MAXBOARD = 5   # 板块内最高连板
MAX_BOARD_CAP = 3  # 评分时最高板按 3 板封顶，避免单只高标主导
W_HEIGHT = 1     # 连板高度和
W_HEAT = 0.01    # 东财人气关键词热度
HEAT_PER_MEMBER_CAP = 1000  # 单只成员计入评分的热度上限，避免一只热票决定榜首（约成员热度 p95）
THEME_HEAT_MIN_RATIO = 10  # 题材命中热度低于该股最大概念热度 1/N 时忽略该归属
THEME_HEAT_WEAK_RATIO = 5  # 归属热度落在 [1/THEME_HEAT_MIN_RATIO, 1/THEME_HEAT_WEAK_RATIO) 时展示为「弱」

MID_MIN_CAP = 100e8   # 中军流通市值下限（严格大于百亿）
MID_MAX_COUNT = 3     # 每个题材最多中军数量

LEADER_MAX_COUNT = 3          # 每个题材最多龙头数量
LEADER_EXTRA_MIN_BOARD = 3    # 非最高板补选龙头的连板下限（严格大于 2）
EARLY_SEAL_TIME = "10:00:00"  # 早封板判定阈值（首次封板时间不晚于该时刻）
LEADER_LABELS = ("龙一", "龙二", "龙三")
HISTORY_TRADE_DAYS = 3  # 回看的交易日数量，用于“历史龙头”
RECENT_LIMIT_TRADE_DAYS = 3  # 回看的交易日数量，用于“近三日涨停表现”
KEYWORD_RETENTION_DAYS = 30  # 概念热度缓存保留天数
POOL_CACHE_TTL = 180  # 东财涨停/炸板池最多 3 分钟拉一次；15 秒定时只刷新行情层
POOL_CACHE_RETENTION_DAYS = 30
THS_RETRY_SECONDS = 300     # 同花顺概念页抓取失败后的冷却秒数
THS_FETCH_WORKERS = 3       # 同花顺概念页并发抓取数
THS_REQUEST_TIMEOUT = 5     # 同花顺概念页单页超时（秒）

_THS_LOCK = threading.Lock()

BASE_DIR = Path(__file__).resolve().parent
# 以下 JSON 仅用于 legacy 导入/快照；正常运行的题材配置以 MySQL 为准。
# 公开仓不再提供这些文件；db_import.py / config_version.py snapshot 需要自备。
CONFIG_DIR = BASE_DIR / "config_versions"
ALIAS_FILE = BASE_DIR / "theme_aliases.json"
MANUAL_FILE = BASE_DIR / "stock_theme_manual.json"
EXCLUDE_FILE = BASE_DIR / "stock_theme_exclude.json"
CONFIG_FILENAMES = (ALIAS_FILE.name, MANUAL_FILE.name, EXCLUDE_FILE.name)

RANKING_COLUMNS = [
    "排名", "题材", "涨停数", "连板高度和", "最高板", "合计热度", "评分",
    "龙头", "历史龙头", "近三日涨停表现", "炸板数", "炸板率", "炸板股",
    "中军", "跟风", "成分股", "强势股",
]


def load_aliases(path: Path = ALIAS_FILE) -> dict:
    if not path.exists():
        raise SystemExit(f"题材映射文件不存在: {path}")
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def load_stock_map(path: Path, label: str) -> dict:
    if not path.exists():
        print(f"未找到{label} {path.name}，按空映射处理")
        return {}
    with path.open(encoding="utf-8") as f:
        raw = json.load(f)
    return {
        str(key).strip(): [str(v).strip() for v in (value if isinstance(value, list) else [value])]
        for key, value in raw.items()
    }


def load_manual(path: Path = MANUAL_FILE) -> dict:
    return load_stock_map(path, "手工映射文件")


def load_excludes(path: Path = EXCLUDE_FILE) -> dict:
    return load_stock_map(path, "排除映射文件")


def snapshot_dirs() -> list:
    if not CONFIG_DIR.is_dir():
        return []
    dirs = []
    for path in CONFIG_DIR.iterdir():
        if not path.is_dir() or not re.fullmatch(r"\d{8}", path.name):
            continue
        missing = [name for name in CONFIG_FILENAMES if not (path / name).is_file()]
        if missing:
            print(f"忽略不完整的配置快照 {path.name}：缺少 {'、'.join(missing)}")
            continue
        dirs.append(path)
    return sorted(dirs, key=lambda path: path.name)


def load_config_files(directory: Path) -> tuple:
    return (
        load_aliases(directory / ALIAS_FILE.name),
        load_manual(directory / MANUAL_FILE.name),
        load_excludes(directory / EXCLUDE_FILE.name),
    )


def load_configs(date: str, include_disabled: bool = False) -> tuple:
    return db_store.load_configs(date, include_disabled=include_disabled)


def themes_for(code: str, name: str, mapping: dict) -> list:
    themes = mapping.get(str(code), []) + mapping.get(name, [])
    return list(dict.fromkeys(themes))


def manual_themes_for(code: str, name: str, manual: dict) -> list:
    return themes_for(code, name, manual)


def match_theme(concept: str, theme: str, aliases: dict) -> bool:
    keys = [theme] + aliases.get(theme, [])
    concept_upper = concept.upper()
    return any(key.upper() in concept_upper for key in keys)


def heat_ceiling(kw, enabled_aliases: dict, disabled_aliases: dict | None = None):
    """该股的概念热度上限：全局别名排除的概念不参与，避免压低题材归属。"""
    def ignored(concept: str) -> bool:
        return concept_exclusion.is_excluded(concept)

    def disabled_only(concept: str) -> bool:
        if any(match_theme(concept, theme, enabled_aliases) for theme in enabled_aliases):
            return False
        return any(match_theme(concept, theme, disabled_aliases) for theme in disabled_aliases)

    return max(
        (
            heat
            for concept, heat in kw
            if not ignored(concept)
            and not (disabled_aliases and disabled_only(concept))
        ),
        default=0,
    )


def is_weak_heat(heat: int, max_heat: int) -> bool:
    """归属热度落在 [1/THEME_HEAT_MIN_RATIO, 1/THEME_HEAT_WEAK_RATIO) 时视为弱归属。"""
    return (
        max_heat > 0
        and heat * THEME_HEAT_MIN_RATIO >= max_heat
        and heat * THEME_HEAT_WEAK_RATIO < max_heat
    )


def ths_concepts_for(ths_map: dict | None, code: str) -> list[str]:
    """该股缓存的同花顺概念（已过全局别名排除）。"""
    names = (ths_map or {}).get(str(code)) or []
    return [name for name in names if name and not concept_exclusion.is_excluded(name)]


def select_ths_theme(names, themes: list, aliases: dict,
                     excluded: set | None = None):
    """同花顺兜底：从命中的题材中选唯一一个，返回 (题材, 命中概念) 或 None。

    选择规则：命中的同花顺概念条数最多者；并列时按 themes 的配置顺序取第一个。
    """
    excluded = excluded or set()
    best = None
    best_count = 0
    for theme in themes:
        if theme in excluded:
            continue
        matched = sorted({name for name in names if match_theme(name, theme, aliases)})
        if len(matched) > best_count:
            best = (theme, matched)
            best_count = len(matched)
    return best


def disabled_alias_map(aliases: dict, flags: dict) -> dict:
    return {theme: values for theme, values in aliases.items() if not flags.get(theme, True)}


def enabled_alias_map(aliases: dict, flags: dict) -> dict:
    return {theme: values for theme, values in aliases.items() if flags.get(theme, True)}


def active_children(parents: dict, aliases: dict, flags: dict) -> dict:
    """启用（且父板块也启用）的子板块 → 父板块。"""
    return {
        child: parent
        for child, parent in parents.items()
        if child in aliases
        and parent in aliases
        and flags.get(child, True)
        and flags.get(parent, True)
    }


def child_alias_map(aliases: dict, children: dict) -> dict:
    return {child: list(aliases.get(child, [])) for child in children}


def effective_alias_maps(raw_aliases: dict, parents: dict, flags: dict) -> tuple:
    """匹配用的 (启用, 停用) 别名表。

    子板块不单独参与匹配：启用子板块的名称与别名并入父板块的匹配范围；父板块或
    子板块任一停用，该子板块整体停用。返回的启用表只含一级题材（键即参与排名的
    题材）。
    """
    children = active_children(parents, raw_aliases, flags)
    enabled = {}
    disabled = {}
    for theme, values in raw_aliases.items():
        if theme in children:
            continue
        if flags.get(theme, True):
            merged = list(values)
            for child, parent in children.items():
                if parent == theme:
                    merged.append(child)
                    merged.extend(raw_aliases.get(child, []))
            enabled[theme] = list(dict.fromkeys(merged))
        else:
            disabled[theme] = list(values)
    for child, values in raw_aliases.items():
        if child in parents and child not in children:
            disabled[child] = list(values)
    return enabled, disabled


def em_symbol(code: str) -> str:
    if code.startswith(("4", "8", "92")):
        return "BJ" + code
    if code.startswith(("6", "9")):
        return "SH" + code
    if code.startswith(("0", "2", "3")):
        return "SZ" + code
    return "BJ" + code


def keywords_of(code: str):
    for _ in range(2):
        try:
            df = ak.stock_hot_keyword_em(symbol=em_symbol(code))
            if df is None or df.empty:
                return code, []
            df = df.assign(热度=pd.to_numeric(df["热度"], errors="coerce").fillna(0))
            df = df.sort_values("热度", ascending=False)
            return code, [(str(r["概念名称"]), int(r["热度"])) for _, r in df.iterrows()]
        except Exception:
            continue
    return code, []


def fetch_keywords_cached(date: str, codes, names: dict | None = None) -> dict:
    """当日概念热度缓存：当天首次抓取后落库冻结，只补抓新出现的代码。"""
    cache = db_store.load_keyword_cache(date)
    missing = sorted({str(code) for code in codes if str(code) and str(code) not in cache})
    if not missing:
        return cache
    fetched = {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        for code, kw in pool.map(keywords_of, missing):
            fetched[code] = kw
    db_store.save_keyword_cache(date, fetched, names)
    try:
        cutoff = (
            datetime.strptime(date, "%Y%m%d") - timedelta(days=KEYWORD_RETENTION_DAYS)
        ).strftime("%Y%m%d")
        db_store.cleanup_keyword_cache(cutoff)
    except ValueError:
        pass
    cache.update(fetched)
    return cache


def fetch_ths_cached(date: str, codes) -> dict:
    """当日同花顺概念缓存：按交易日存 stock_pool_cache(kind='ths')，只补抓缺失/冷却期满的代码。

    payload = {"concepts": {code: [概念名]}, "attempts": {code: epoch}}；失败代码记
    attempts，冷却 THS_RETRY_SECONDS 内不再重试，返回空列表（该股本次保持「其它」）。
    """
    cache = db_store.load_pool_cache(date, "ths") or {}
    raw_concepts = cache.get("concepts")
    raw_attempts = cache.get("attempts")
    concepts = {
        str(code): [str(name) for name in names if name]
        for code, names in (raw_concepts.items() if isinstance(raw_concepts, dict) else [])
        if isinstance(names, list)
    }
    attempts = {
        str(code): float(ts)
        for code, ts in (raw_attempts.items() if isinstance(raw_attempts, dict) else [])
        if isinstance(ts, (int, float))
    }
    now = time.time()
    wanted = sorted({str(code) for code in codes if str(code)})
    missing = [
        code for code in wanted
        if code not in concepts and now - attempts.get(code, 0) > THS_RETRY_SECONDS
    ]
    if not missing:
        return concepts

    import stock_f10  # 惰性导入：避免常规路径加载抓取依赖

    def fetch(code: str) -> tuple:
        try:
            items = stock_f10._fetch_concepts(code, timeout=THS_REQUEST_TIMEOUT)
            return code, [str(item.get("name")) for item in items if item.get("name")], True
        except Exception:
            return code, [], False

    with _THS_LOCK:
        with ThreadPoolExecutor(max_workers=THS_FETCH_WORKERS) as pool:
            for code, names, ok in pool.map(fetch, missing):
                # 成功（含空概念页）才写入 concepts；失败只记 attempts，冷却后再试。
                if ok:
                    concepts[code] = names
                attempts[code] = now
        db_store.save_pool_cache(date, "ths", {"concepts": concepts, "attempts": attempts})
    return concepts


def recent_trade_dates(date: str, count: int = HISTORY_TRADE_DAYS) -> list:
    """按落库批次回溯最近交易日（由近到远），无需交易日历或探测涨停池。"""
    found = []
    cursor = date
    while len(found) < count:
        prev = db_store.previous_trade_date(cursor)
        if not prev:
            break
        found.append(prev)
        cursor = prev
    return found


def _hist_change(date: str, code: str):
    try:
        df = ak.stock_zh_a_hist(
            symbol=str(code), period="daily", start_date=date, end_date=date, adjust=""
        )
        if df is not None and not df.empty:
            row = df.iloc[0]
            change = pd.to_numeric(row["涨跌幅"], errors="coerce")
            close = pd.to_numeric(row["收盘"], errors="coerce")
            return str(code), (
                None if pd.isna(change) else float(change),
                None if pd.isna(close) else float(close),
            )
    except Exception:
        pass
    return str(code), (None, None)


def fetch_changes(date: str, codes, names: dict | None = None) -> dict:
    """当日走 quote_source（昨收 + TickFlow 分时）；历史日期仍按日线取当日涨跌幅。"""
    codes = sorted({str(code) for code in codes if str(code)})
    if not codes:
        return {}
    if date == datetime.now().strftime("%Y%m%d"):
        return quote_source.fetch_changes(date, codes, names)
    with ThreadPoolExecutor(max_workers=6) as pool:
        return dict(pool.map(lambda code: _hist_change(date, code), codes))


def _median(values) -> float:
    values = sorted(float(v) for v in values)
    if not values:
        return 0.0
    mid = len(values) // 2
    if len(values) % 2:
        return values[mid]
    return (values[mid - 1] + values[mid]) / 2


def fmt_history_item(name: str, leader_date: str, change) -> str:
    day = f"{leader_date[4:6]}-{leader_date[6:8]}" if len(leader_date) == 8 else leader_date
    pct = "—" if change is None else f"{change:+.2f}%"
    return f"{name}({day} {pct})"


def fmt_recent_limit_item(name: str, limit_date: str, board: int, change) -> str:
    day = f"{limit_date[4:6]}-{limit_date[6:8]}" if len(limit_date) == 8 else limit_date
    pct = "—" if change is None else f"{change:+.2f}%"
    return f"{name}({day} {board}板 {pct})"


def parse_limit_stat(value) -> tuple[int, int]:
    """解析涨停统计 "N/M"（N 天 M 板），无法解析时返回 (0, 0)。"""
    match = re.fullmatch(r"\s*(\d+)\s*/\s*(\d+)\s*", str(value or ""))
    if not match:
        return 0, 0
    return int(match.group(1)), int(match.group(2))


def leader_eligible(member: dict) -> bool:
    """首板不算龙头：连板 > 2，或 N 天 M 板且 M ≥ 2、M > N-M
    （3天2板/5天3板/7天5板…；4天2板、8天4板不算）。"""
    if member["board"] > 2:
        return True
    days = member.get("stat_days", 0)
    boards = member.get("stat_boards", 0)
    return boards >= 2 and days > 0 and boards > days - boards


def member_info(row, heat: int) -> dict:
    stat_days, stat_boards = parse_limit_stat(row.get("涨停统计", ""))
    return {
        "board": int(row["连板数"]),
        "heat": int(heat),
        "amount": float(row["成交额"]),
        "float_cap": float(row["流通市值"]),
        "first_seal": seal_time_key(row["首次封板时间"]),
        "break_count": int(row["炸板次数"]),
        "seal_fund": float(row["封板资金"]),
        "stat_days": stat_days,
        "stat_boards": stat_boards,
    }


def fmt_members(members: dict, names: list) -> str:
    return "、".join(f"{n}({members[n]['board']}板)" for n in names) or "—"


def fmt_leaders(members: dict, names: list, roles: dict) -> str:
    return "、".join(
        f"{roles[n]} {n}({members[n]['board']}板)" for n in names
    ) or "—"


def fmt_time(value) -> str:
    text = str(value).strip()
    if len(text) == 6 and text.isdigit():
        return f"{text[:2]}:{text[2:4]}:{text[4:6]}"
    return text


def seal_time_key(value) -> str:
    text = fmt_time(value)
    return text if re.fullmatch(r"\d{2}:\d{2}:\d{2}", text) else "99:99:99"


def market_info(row) -> dict:
    return {
        "所属行业": row["所属行业"],
        "涨跌幅": row["涨跌幅"],
        "最新价": row["最新价"],
        "成交额": row["成交额"],
        "流通市值": row["流通市值"],
        "总市值": row["总市值"],
        "换手率": row["换手率"],
        "封板资金": row["封板资金"],
        "首次封板时间": fmt_time(row["首次封板时间"]),
        "最后封板时间": fmt_time(row["最后封板时间"]),
        "炸板次数": row["炸板次数"],
        "涨停统计": row["涨停统计"],
    }


def ranking_score(breadth: int, max_board: int, height: int, heat: int) -> float:
    """题材评分：收盘管线、盘中快照与洞察页共用同一口径（最高板按 3 板封顶）。

    heat 传入的是「计入评分的热度」：滚动汇总时按 HEAT_PER_MEMBER_CAP 逐成员封顶，
    展示用的原始合计热度不参与本函数。
    """
    return (
        breadth * W_BREADTH
        + min(max_board, MAX_BOARD_CAP) * W_MAXBOARD
        + height * W_HEIGHT
        + heat * W_HEAT
    )


def score_heat(members: dict) -> int:
    """成员热度合计：单只最多计入 HEAT_PER_MEMBER_CAP，防止一只热票单日决定榜首。"""
    return sum(min(m["heat"], HEAT_PER_MEMBER_CAP) for m in members.values())


def rollup(theme: str, members: dict, mid_amount: float, mid_cap: float) -> dict:
    breadth = len(members)
    height = sum(m["board"] for m in members.values())
    max_board = max((m["board"] for m in members.values()), default=0)
    heat = sum(m["heat"] for m in members.values())
    score = ranking_score(breadth, max_board, height, score_heat(members))

    def leader_key(name: str):
        member = members[name]
        return (
            -member["board"],
            member["break_count"],
            member["first_seal"],
            -member["seal_fund"],
            -member["amount"],
        )

    eligible = {n for n, m in members.items() if leader_eligible(m)}
    leader_candidates = [
        n
        for n, m in members.items()
        if n in eligible
        and (
            (max_board and m["board"] == max_board)
            or (
                m["board"] >= LEADER_EXTRA_MIN_BOARD
                and m["first_seal"] <= EARLY_SEAL_TIME
            )
        )
    ]
    leader_candidates.sort(key=leader_key)
    leaders = leader_candidates[:LEADER_MAX_COUNT]

    # 龙头不足 3 个时，从其余合格个股中补位（按同一口径排序）
    if len(leaders) < LEADER_MAX_COUNT:
        fillers = sorted(
            (n for n in members if n not in leaders and n in eligible),
            key=leader_key,
        )
        leaders += fillers[: LEADER_MAX_COUNT - len(leaders)]

    leader_roles = {n: LEADER_LABELS[i] for i, n in enumerate(leaders)}

    rest = [n for n in members if n not in leaders]
    mids = sorted(
        (
            n
            for n in rest
            if members[n]["amount"] >= mid_amount
            and members[n]["float_cap"] >= mid_cap
            and members[n]["float_cap"] > MID_MIN_CAP
        ),
        key=lambda n: (-members[n]["amount"], -members[n]["float_cap"]),
    )[:MID_MAX_COUNT]
    followers = [n for n in rest if n not in mids]

    followers.sort(key=lambda n: (-members[n]["board"], -members[n]["amount"]))

    return {
        "theme": theme,
        "breadth": breadth,
        "height": height,
        "max_board": max_board,
        "heat": heat,
        "score": score,
        "members": members,
        "leaders": leaders,
        "leader_roles": leader_roles,
        "mids": mids,
        "followers": followers,
    }


def fetch_pool(date: str) -> pd.DataFrame:
    zt = ak.stock_zt_pool_em(date=date)
    if zt is None or zt.empty:
        raise ValueError(f"{date} 无涨停数据（非交易日或数据尚未发布）")
    return zt.assign(
        连板数=pd.to_numeric(zt["连板数"], errors="coerce").fillna(1).astype(int),
        成交额=pd.to_numeric(zt["成交额"], errors="coerce").fillna(0),
        流通市值=pd.to_numeric(zt["流通市值"], errors="coerce").fillna(0),
        炸板次数=pd.to_numeric(zt["炸板次数"], errors="coerce").fillna(0).astype(int),
        封板资金=pd.to_numeric(zt["封板资金"], errors="coerce").fillna(0),
    )


def fetch_broken_pool(date: str) -> tuple[pd.DataFrame, bool]:
    """抓取炸板池。返回 (DataFrame, 是否成功获取)；失败时保留已有落库数据。"""
    try:
        zb = ak.stock_zt_pool_zbgc_em(date=date)
    except Exception as exc:  # noqa: BLE001 - 炸板池失败不影响主批次
        print(f"炸板池获取失败（{date}）：{exc}")
        return pd.DataFrame(), False
    if zb is None or zb.empty:
        return pd.DataFrame(), True
    for column, default in (
        ("成交额", 0.0),
        ("流通市值", 0.0),
        ("总市值", 0.0),
        ("换手率", 0.0),
        ("最新价", 0.0),
        ("涨跌幅", 0.0),
    ):
        if column in zb:
            zb[column] = pd.to_numeric(zb[column], errors="coerce").fillna(default)
        else:
            zb[column] = default
    zb["炸板次数"] = (
        pd.to_numeric(zb["炸板次数"], errors="coerce").fillna(0).astype(int)
        if "炸板次数" in zb
        else 0
    )
    for column in ("代码", "名称", "所属行业", "首次封板时间", "涨停统计"):
        if column in zb:
            zb[column] = zb[column].fillna("").astype(str)
    zb = zb[zb["代码"].str.strip() != ""]
    return zb.reset_index(drop=True), True


def _retention_cutoff(date: str) -> str:
    try:
        base = datetime.strptime(date, "%Y%m%d")
    except ValueError:
        return date
    return (base - timedelta(days=POOL_CACHE_RETENTION_DAYS)).strftime("%Y%m%d")


def _pool_payload(df: pd.DataFrame, ok: bool = True) -> dict:
    return {"ok": ok, "rows": json.loads(df.to_json(orient="split"))}


def _pool_frame(rows) -> pd.DataFrame:
    if not isinstance(rows, dict) or not rows.get("columns"):
        return pd.DataFrame()
    try:
        return pd.DataFrame(
            rows.get("data") or [],
            index=rows.get("index") or None,
            columns=rows["columns"],
        )
    except (TypeError, ValueError):
        return pd.DataFrame()


def _pool_cache_fresh(cached: dict | None) -> bool:
    return cached is not None and cached.get("age", POOL_CACHE_TTL) < POOL_CACHE_TTL


def fetch_pool_cached(date: str) -> tuple[pd.DataFrame, bool]:
    """返回 (涨停池, 本轮是否真的请求了东财)。

    定时器 15 秒一轮，但东财池子最多 3 分钟拉一次：缓存新鲜时直接复用，
    涨跌幅/最新价仍由每轮 TickFlow 实时行情更新。失败同样缓存 3 分钟，
    避免连续失败把东财请求频率抬高。
    """
    cached = db_store.load_pool_cache(date, "zt")
    if _pool_cache_fresh(cached):
        if cached.get("ok") and cached.get("rows"):
            return _pool_frame(cached["rows"]), False
        raise ValueError(f"{date} 无涨停数据（非交易日或数据尚未发布）")
    try:
        zt = fetch_pool(date)
    except Exception:
        db_store.save_pool_cache(date, "zt", {"ok": False})
        raise
    db_store.save_pool_cache(date, "zt", _pool_payload(zt))
    db_store.cleanup_pool_cache(_retention_cutoff(date))
    return zt, True


def fetch_broken_pool_cached(date: str) -> tuple[pd.DataFrame, bool, bool]:
    """返回 (炸板池, 是否获取成功, 本轮是否真的请求了东财)。"""
    cached = db_store.load_pool_cache(date, "zb")
    if _pool_cache_fresh(cached):
        if not cached.get("ok"):
            return pd.DataFrame(), False, False
        return _pool_frame(cached.get("rows")), True, False
    zb, ok = fetch_broken_pool(date)
    db_store.save_pool_cache(
        date, "zb", _pool_payload(zb) if ok else {"ok": False}
    )
    return zb, ok, True


def build_stock_rows(zt: pd.DataFrame, keyword_map: dict) -> list:
    rows = []
    for _, row in zt.iterrows():
        base = {
            "代码": row["代码"],
            "名称": row["名称"],
            "连板数": int(row["连板数"]),
            "所属行业": row["所属行业"],
            "涨跌幅": row["涨跌幅"],
            "最新价": row["最新价"],
            "成交额": row["成交额"],
            "流通市值": row["流通市值"],
            "总市值": row["总市值"],
            "换手率": row["换手率"],
            "封板资金": row["封板资金"],
            "首次封板时间": fmt_time(row["首次封板时间"]),
            "最后封板时间": fmt_time(row["最后封板时间"]),
            "炸板次数": row["炸板次数"],
            "涨停统计": row["涨停统计"],
        }
        concepts = keyword_map.get(row["代码"], [])
        if not concepts:
            # 无概念数据也要保留在个股表，归入阶段会把它算作“其它”
            rows.append({**base, "概念名称": "", "热度": 0})
            continue
        for concept, heat in concepts:
            rows.append({**base, "概念名称": concept, "热度": heat})
    return rows


def build_broken_rows(zb: pd.DataFrame, keyword_map: dict) -> list:
    rows = []
    for _, row in zb.iterrows():
        code = str(row["代码"])
        base = {
            "代码": code,
            "名称": row["名称"],
            "所属行业": row.get("所属行业", ""),
            "涨跌幅": row.get("涨跌幅", 0),
            "最新价": row.get("最新价", 0),
            "成交额": row.get("成交额", 0),
            "流通市值": row.get("流通市值", 0),
            "总市值": row.get("总市值", 0),
            "换手率": row.get("换手率", 0),
            "首次封板时间": fmt_time(row.get("首次封板时间", "")),
            "炸板次数": int(row.get("炸板次数", 0)),
            "涨停统计": row.get("涨停统计", ""),
        }
        concepts = keyword_map.get(code, [])
        if not concepts:
            rows.append({**base, "概念名称": "", "热度": 0})
            continue
        for concept, heat in concepts:
            rows.append({**base, "概念名称": concept, "热度": heat})
    return rows


def build_broken_theme_rows(broken_rows, keyword_map: dict, themes: list,
                            aliases: dict, manual: dict, excludes: dict,
                            disabled_aliases: dict | None = None,
                            children: dict | None = None,
                            child_aliases: dict | None = None,
                            ths_map: dict | None = None) -> list:
    """把炸板股按题材归类，落盘为 per-theme 明细；未归类的记为「其它」。"""
    children = children or {}
    child_aliases = child_aliases or {}
    rows = []
    seen = set()
    for row in broken_rows or []:
        code = str(row["代码"])
        if code in seen:
            continue
        seen.add(code)
        hits, _, _ = assign_themes(
            row, keyword_map, themes, aliases, manual, excludes,
            disabled_aliases, children, ths_map,
        )
        entry = {
            "代码": code,
            "名称": row.get("名称") or "",
            "炸板次数": int(row.get("炸板次数") or 0),
            "涨跌幅": row.get("涨跌幅"),
        }
        for theme in (list(hits) or ["其它"]):
            rows.append({**entry, "题材": theme})
        if not hits:
            continue
        kw = [(c, h) for c, h in keyword_map.get(code, []) if not concept_exclusion.is_excluded(c)]
        assigned = manual_themes_for(code, str(row.get("名称") or ""), manual)
        excluded_all = set(themes_for(code, str(row.get("名称") or ""), excludes))
        for child, parent in children.items():
            if parent not in hits or child in excluded_all:
                continue
            matched = {c for c, _ in kw if match_theme(c, child, child_aliases)}
            if child in assigned or matched:
                rows.append({**entry, "题材": child})
    return rows


def assign_themes(row, keyword_map: dict, themes: list, aliases: dict, manual: dict,
                  excludes: dict, disabled_aliases: dict | None = None,
                  children: dict | None = None, ths_map: dict | None = None):
    """单只股票的题材归属，返回 (hits, excluded_themes, invalid_manual)。

    hits 形如 {题材: (命中热度, 命中概念, "手工"|"概念"|"同花顺")}；规则与收盘管线
    一致，盘中采集复用本函数以保证与题材排名同口径。children 是启用子板块 → 父板块
    的映射：手工映射到子板块等同于映射到父板块，子板块的排除不影响父板块。
    ths_map 为当日同花顺概念缓存：仅当东财没有给出任何归属且无有效手工映射时，
    用同花顺概念补一个题材（热度 0）。
    """
    children = children or {}
    code = str(row["代码"])
    name = row["名称"]
    kw = [(c, h) for c, h in keyword_map.get(code, []) if not concept_exclusion.is_excluded(c)]
    heat_map = dict(kw)
    assigned = manual_themes_for(code, name, manual)
    valid_manual = []
    for theme in assigned:
        parent = children.get(theme, theme)
        if parent in themes and parent not in valid_manual:
            valid_manual.append(parent)
    invalid_manual = {
        t for t in assigned if t not in themes and t not in children
    }
    excluded = {t for t in themes_for(code, name, excludes) if t in themes}

    hits = {}
    excluded_hits = []
    if valid_manual:
        for theme in valid_manual:
            matched = sorted(
                {c for c, _ in kw if match_theme(c, theme, aliases)}, key=lambda c: -heat_map[c]
            )
            if theme in excluded:
                excluded_hits.append(theme)
                continue
            heat = sum(heat_map[c] for c in matched)
            hits[theme] = (heat, matched, "手工")
    else:
        matched_themes = []
        for theme in themes:
            matched = sorted(
                {c for c, _ in kw if match_theme(c, theme, aliases)}, key=lambda c: -heat_map[c]
            )
            if not matched:
                continue
            if theme in excluded:
                excluded_hits.append(theme)
                continue
            matched_themes.append((theme, sum(heat_map[c] for c in matched), matched))
        # 只保留热度占该股最大概念热度 1/THEME_HEAT_MIN_RATIO 及以上的题材
        max_heat = heat_ceiling(kw, aliases, disabled_aliases)
        for theme, heat, matched in matched_themes:
            if heat * THEME_HEAT_MIN_RATIO < max_heat:
                continue
            hits[theme] = (heat, matched, "概念")
    if ths_map and not hits and not valid_manual:
        picked = select_ths_theme(
            ths_concepts_for(ths_map, code), themes, aliases, excluded
        )
        if picked:
            theme, matched = picked
            hits[theme] = (0, matched, "同花顺")
    return hits, excluded_hits, invalid_manual


def _pool_rows(pool):
    """同时接受 akshare DataFrame 与 db_store.load_stock_rows() 的 list[dict]。"""
    if isinstance(pool, pd.DataFrame):
        for _, row in pool.iterrows():
            yield row
    else:
        yield from pool


def classify_pool(zt, keyword_map: dict, themes: list, aliases: dict, manual: dict,
                  excludes: dict, disabled_aliases: dict | None = None,
                  children: dict | None = None, ths_map: dict | None = None):
    theme_members = {theme: {} for theme in themes}
    stock_hits = []
    exclusions = []
    manual_invalid = set()
    for row in _pool_rows(zt):
        hits, excluded_hits, invalid = assign_themes(
            row, keyword_map, themes, aliases, manual, excludes, disabled_aliases,
            children, ths_map,
        )
        manual_invalid.update(invalid)
        exclusions.extend(f"{row['名称']}({theme})" for theme in excluded_hits)
        for theme, (heat, _, _) in hits.items():
            theme_members[theme][row["名称"]] = member_info(row, heat)
        sources = {source for _, _, source in hits.values()}
        if "手工" in sources:
            source = "手工"
        elif "概念" in sources:
            source = "概念"
        elif "同花顺" in sources:
            source = "同花顺"
        else:
            source = "其它"
        stock_hits.append((row, hits, source))
    return theme_members, stock_hits, exclusions, manual_invalid


def decompose_children(rows, keyword_map: dict, theme_members: dict, children: dict,
                       child_aliases: dict, manual: dict, excludes: dict) -> dict:
    """把父板块已归入的个股拆到子板块，返回 {子板块: {名称: member_info}}。

    子板块只细分父板块成分股，不额外扩大父板块范围；不做 1/10 热度阈值（父板块
    已经做过）；手工映射到子板块直接生效，子板块自己的排除只影响子板块。
    """
    result = {child: {} for child in children}
    for row in _pool_rows(rows):
        code = str(row["代码"])
        name = row["名称"]
        member_parents = {
            parent
            for parent in dict.fromkeys(children.values())
            if name in theme_members.get(parent, {})
        }
        if not member_parents:
            continue
        kw = [(c, h) for c, h in keyword_map.get(code, []) if not concept_exclusion.is_excluded(c)]
        heat_map = dict(kw)
        assigned = manual_themes_for(code, name, manual)
        excluded = set(themes_for(code, name, excludes))
        for child, child_parent in children.items():
            if child_parent not in member_parents or child in excluded:
                continue
            matched = sorted(
                {c for c, _ in kw if match_theme(c, child, child_aliases)},
                key=lambda c: -heat_map[c],
            )
            if child in assigned or matched:
                result[child][name] = member_info(row, sum(heat_map[c] for c in matched))
    return result


def history_leaders(date: str, themes: list, aliases: dict, manual: dict,
                    excludes: dict, disabled_aliases: dict | None = None,
                    children: dict | None = None,
                    child_aliases: dict | None = None):
    """前 3 个交易日的龙头，直接回放落库数据（不重新抓池/概念）。"""
    prev_dates = recent_trade_dates(date)
    if not prev_dates:
        return [], ["未找到前 3 个交易日的落库数据，历史龙头未计算"]

    entries = {}
    for prev_date in prev_dates:  # 由近到远，重复股票保留最近一次
        rows = db_store.load_stock_rows(prev_date)
        if not rows:
            continue
        keyword_map = db_store.load_keyword_map(prev_date)
        ths_map = db_store.load_ths_map(prev_date)
        mid_amount = _median(row["成交额"] for row in rows)
        mid_cap = _median(row["流通市值"] for row in rows)
        members_by_theme, _, _, _ = classify_pool(
            rows, keyword_map, themes, aliases, manual, excludes, disabled_aliases,
            children, ths_map,
        )
        stats = {
            theme: rollup(theme, members_by_theme[theme], mid_amount, mid_cap)
            for theme in themes
        }
        if children:
            # 子板块细分保持纯东财（同花顺兜底只落到父题材）
            child_members = decompose_children(
                rows, keyword_map, members_by_theme, children, child_aliases or {},
                manual, excludes,
            )
            for child, members in child_members.items():
                stats[child] = rollup(child, members, mid_amount, mid_cap)
        code_by_name = {row["名称"]: row["代码"] for row in rows}
        for theme, stat in stats.items():
            for name in stat["leaders"]:
                code = code_by_name.get(name)
                if not code:
                    continue
                key = (theme, code)
                if key in entries:
                    continue
                entries[key] = {
                    "题材": theme,
                    "代码": code,
                    "名称": name,
                    "龙头日期": prev_date,
                    "连板数": stat["members"][name]["board"],
                    "涨跌幅": None,
                    "收盘价": None,
                }

    history_rows = sorted(
        entries.values(),
        key=lambda e: (e["题材"], e["龙头日期"], e["连板数"]),
        reverse=True,
    )
    return history_rows, []


def recent_limit_performance(date: str, themes: list, children: dict | None = None,
                             child_aliases: dict | None = None, aliases: dict | None = None,
                             manual: dict | None = None, excludes: dict | None = None,
                             disabled_aliases: dict | None = None):
    """最近三个交易日的涨停股（题材取各自交易日的归入结果）在目标日的涨跌表现。

    同一股票在窗口内多次涨停只保留最近一次，题材与连板数取该次归属。子板块没有
    落库到 daily_stock_theme，按目标日配置回放各交易日再拆分子板块。
    """
    prev_dates = recent_trade_dates(date, RECENT_LIMIT_TRADE_DAYS)
    if not prev_dates:
        return [], [
            f"未找到前 {RECENT_LIMIT_TRADE_DAYS} 个交易日的落库数据，近三日涨停表现未计算"
        ]

    entries = {}
    for prev_date in prev_dates:  # 由近到远，重复股票保留最近一次
        for item in db_store.load_previous_theme_members(prev_date, themes):
            key = (item["题材"], item["代码"])
            if key in entries:
                continue
            entries[key] = {
                "题材": item["题材"],
                "代码": item["代码"],
                "名称": item["名称"],
                "涨停日期": prev_date,
                "连板数": item["连板数"],
                "涨跌幅": None,
                "收盘价": None,
            }
    if children:
        for prev_date in prev_dates:  # 由近到远，重复股票保留最近一次
            rows = db_store.load_stock_rows(prev_date)
            if not rows:
                continue
            keyword_map = db_store.load_keyword_map(prev_date)
            mid_amount = _median(row["成交额"] for row in rows)
            mid_cap = _median(row["流通市值"] for row in rows)
            members_by_theme, _, _, _ = classify_pool(
                rows, keyword_map, themes, aliases or {}, manual or {}, excludes or {},
                disabled_aliases, children,
            )
            child_members = decompose_children(
                rows, keyword_map, members_by_theme, children, child_aliases or {},
                manual or {}, excludes or {},
            )
            code_by_name = {row["名称"]: row["代码"] for row in rows}
            for child, members in child_members.items():
                for name, info in members.items():
                    code = code_by_name.get(name)
                    if not code:
                        continue
                    key = (child, code)
                    if key in entries:
                        continue
                    entries[key] = {
                        "题材": child,
                        "代码": code,
                        "名称": name,
                        "涨停日期": prev_date,
                        "连板数": info["board"],
                        "涨跌幅": None,
                        "收盘价": None,
                    }
    if not entries:
        return [], []

    theme_order = {
        theme: index for index, theme in enumerate(list(themes) + list(children or {}))
    }
    rows = sorted(
        entries.values(),
        key=lambda e: (
            theme_order[e["题材"]],
            -int(e["涨停日期"]),
            -e["连板数"],
            e["名称"],
        ),
    )
    return rows, []


def history_text(themes: list, history_rows: list) -> dict:
    result = {}
    for theme in themes:
        items = [e for e in history_rows if e["题材"] == theme]
        result[theme] = "、".join(
            fmt_history_item(e["名称"], e["龙头日期"], e["涨跌幅"]) for e in items
        ) or "—"
    return result


def recent_limit_text(
    themes: list, yesterday_rows: list, exclude_codes: set | None = None
) -> dict:
    """展示文本；exclude_codes（今日涨停股）已由龙头/中军/跟风等列覆盖，不再重复。"""
    exclude = exclude_codes or set()
    result = {}
    for theme in themes:
        items = [
            e
            for e in yesterday_rows
            if e["题材"] == theme and e["代码"] not in exclude
        ]
        result[theme] = "、".join(
            fmt_recent_limit_item(
                e["名称"], e["涨停日期"], e["连板数"], e["涨跌幅"]
            )
            for e in items
        ) or "—"
    return result


def compute(date: str, themes: list, config_version: str | None = None) -> dict:
    requested = list(dict.fromkeys(themes))
    version = config_version or db_store.resolve_version(date)
    flags = db_store.theme_flags(version)
    raw_aliases, manual, excludes = db_store.load_version_configs(
        version, include_disabled=True
    )
    parents = db_store.load_parents(version)
    enabled_children = active_children(parents, raw_aliases, flags)
    # 子板块不参与排名：请求里的子板块归并到父板块；停用的父/子板块整体跳过。
    themes = []
    disabled = []
    for theme in requested:
        parent = enabled_children.get(theme, parents.get(theme, theme))
        if theme in parents and theme not in enabled_children:
            if theme not in disabled:
                disabled.append(theme)
            continue
        if not flags.get(parent, True):
            if parent not in disabled:
                disabled.append(parent)
            continue
        if parent not in themes:
            themes.append(parent)
    aliases, disabled_aliases = effective_alias_maps(raw_aliases, parents, flags)
    children = {
        child: parent for child, parent in enabled_children.items() if parent in themes
    }
    child_aliases = child_alias_map(raw_aliases, children)
    zt, pool_fresh = fetch_pool_cached(date)
    mid_amount = float(zt["成交额"].median())
    mid_cap = float(zt["流通市值"].median())
    zb, broken_ok, _ = fetch_broken_pool_cached(date)
    keyword_codes = [str(code) for code in zt["代码"]]
    keyword_names = {str(row["代码"]): str(row["名称"]) for _, row in zt.iterrows()}
    if broken_ok and not zb.empty:
        keyword_codes.extend(str(code) for code in zb["代码"])
        keyword_names.update(
            {str(row["代码"]): str(row["名称"]) for _, row in zb.iterrows()}
        )
    keyword_map = fetch_keywords_cached(date, keyword_codes, keyword_names)
    # 同花顺只兜底「东财未归属」的标的：先做一次纯东财预分类，只抓未归属代码。
    untagged = []
    if themes:
        for pool in (zt, zb if broken_ok else None):
            if pool is None:
                continue
            for row in _pool_rows(pool):
                hits, _, _ = assign_themes(
                    row, keyword_map, themes, aliases, manual, excludes,
                    disabled_aliases, children,
                )
                if not hits:
                    untagged.append(str(row["代码"]))
    ths_map = fetch_ths_cached(date, untagged) if untagged else {}
    prior_stats = (db_store.get_batch(date) or {}).get("stats") or {}
    broken_available = broken_ok or bool(prior_stats.get("broken_available"))
    broken_count = len(zb) if broken_ok else int(prior_stats.get("broken_count") or 0)
    broken_rows = build_broken_rows(zb, keyword_map) if broken_ok else None
    broken_theme_rows = (
        build_broken_theme_rows(
            broken_rows, keyword_map, themes, aliases, manual, excludes,
            disabled_aliases, children, child_aliases, ths_map,
        )
        if broken_rows is not None
        else None
    )
    broken_warnings = (
        []
        if broken_ok
        else [
            "炸板池获取失败"
            + ("，保留上次炸板数据" if prior_stats.get("broken_available") else "")
        ]
    )

    result = {
        "date": date,
        "config_version": version,
        "themes": themes,
        "children": children,
        "limit_up_count": len(zt),
        "mid_amount": mid_amount,
        "mid_cap": mid_cap,
        "aliases": aliases,
        "manual_count": len(manual),
        "exclude_count": len(excludes),
        "stock_rows": build_stock_rows(zt, keyword_map),
        "broken_rows": broken_rows,
        "broken_theme_rows": broken_theme_rows,
        "broken_available": broken_available,
        "broken_count": broken_count,
        "ranking_rows": [],
        "child_ranking_rows": [],
        "match_rows": [],
        "stock_hits": [],
        "warnings": (
            [f"已停用题材不参与统计：{'、'.join(disabled)}"] if disabled else []
        )
        + broken_warnings,
        "exclusions": [],
        "history_rows": [],
        "history_map": {},
        "yesterday_rows": [],
        "yesterday_map": {},
        "other_count": 0,
        "other_names": "",
        "top": None,
        # 供情绪缓存复用本轮已抓取的池子，避免重复请求东财（不写库、不展示）
        "sentiment_pools": {"zt": zt, "zb": zb if broken_ok else None},
        # 本轮是否真的重抓了东财池子（缓存复用时跳过情绪刷新，保持 3 分钟频率）
        "pool_fresh": pool_fresh,
    }
    if not themes:
        return result

    theme_members, stock_hits, exclusions, manual_invalid = classify_pool(
        zt, keyword_map, themes, aliases, manual, excludes, disabled_aliases, children,
        ths_map,
    )
    child_members = decompose_children(
        zt, keyword_map, theme_members, children, child_aliases, manual, excludes
    )

    history_rows, history_warnings = history_leaders(
        date, themes, aliases, manual, excludes, disabled_aliases, children,
        child_aliases,
    )
    yesterday_rows, yesterday_warnings = recent_limit_performance(
        date, themes, children, child_aliases, aliases, manual, excludes,
        disabled_aliases,
    )
    change_codes = [e["代码"] for e in history_rows] + [e["代码"] for e in yesterday_rows]
    change_names = {e["代码"]: e["名称"] for e in history_rows}
    change_names.update({e["代码"]: e["名称"] for e in yesterday_rows})
    changes = fetch_changes(date, change_codes, change_names)
    for entry in history_rows:
        entry["涨跌幅"], entry["收盘价"] = changes.get(entry["代码"], (None, None))
    for row in yesterday_rows:
        row["涨跌幅"], row["收盘价"] = changes.get(row["代码"], (None, None))
    display_themes = themes + list(children)
    history_map = history_text(display_themes, history_rows)
    today_limit_codes = {str(code) for code in zt["代码"]}
    yesterday_map = recent_limit_text(display_themes, yesterday_rows, today_limit_codes)

    warnings = list(result["warnings"]) + list(history_warnings) + list(yesterday_warnings)
    if manual_invalid:
        warnings.append(f"手工映射题材不在 --themes 中，已忽略：{'、'.join(sorted(manual_invalid))}")
    if exclusions:
        warnings.append(f"排除配置生效：{'、'.join(exclusions)}")
    present = set(zt["代码"].astype(str)) | set(zt["名称"])
    unused_manual = [key for key in manual if key not in present]
    if unused_manual:
        warnings.append(f"手工映射今日未涨停：{'、'.join(unused_manual)}")
    unused_excludes = [key for key in excludes if key not in present]
    if unused_excludes:
        warnings.append(f"排除配置今日未涨停：{'、'.join(unused_excludes)}")

    stats = [rollup(theme, theme_members[theme], mid_amount, mid_cap) for theme in themes]
    stats.sort(key=lambda s: (-s["score"], -s["breadth"]))
    child_stats = {
        child: rollup(child, members, mid_amount, mid_cap)
        for child, members in child_members.items()
    }
    role_map = {}
    for stat in stats:
        for name in stat["leaders"]:
            role_map[(stat["theme"], name)] = stat["leader_roles"][name]
        for name in stat["mids"]:
            role_map[(stat["theme"], name)] = "中军"
        for name in stat["followers"]:
            role_map[(stat["theme"], name)] = "跟风"

    hits_print = []
    for row, hits, source in stock_hits:
        detail = " ｜ ".join(
            f"{t}({h})[{role_map.get((t, row['名称']), '—')}]"
            for t, (h, _, _) in hits.items()
        )
        hits_print.append(
            {
                "代码": row["代码"],
                "名称": row["名称"],
                "连板数": int(row["连板数"]),
                "detail": detail or "其它",
                "手工": source == "手工",
            }
        )

    match_rows = []
    for row, hits, source in stock_hits:
        info = market_info(row)
        if hits:
            for theme, (heat, matched, src) in hits.items():
                match_rows.append(
                    {
                        **info,
                        "代码": row["代码"],
                        "名称": row["名称"],
                        "连板数": int(row["连板数"]),
                        "题材": theme,
                        "角色": role_map.get((theme, row["名称"]), "—"),
                        "匹配概念": "、".join(matched) or "手工指定",
                        "热度": heat,
                        "来源": src,
                    }
                )
        else:
            kw = [
                (c, h)
                for c, h in keyword_map.get(row["代码"], [])
                if not concept_exclusion.is_excluded(c)
            ]
            match_rows.append(
                {
                    **info,
                    "代码": row["代码"],
                    "名称": row["名称"],
                    "连板数": int(row["连板数"]),
                    "题材": "其它",
                    "角色": "其它",
                    "匹配概念": "、".join(c for c, _ in kw[:3]),
                    "热度": sum(h for _, h in kw),
                    "来源": "其它",
                }
            )

    other_stocks = [row for row, hits, _ in stock_hits if not hits]
    other_count = len(other_stocks)
    other_height = sum(int(row["连板数"]) for row in other_stocks)
    other_max = max((int(row["连板数"]) for row in other_stocks), default=0)
    other_heat = sum(
        sum(
            h
            for c, h in keyword_map.get(row["代码"], [])
            if not concept_exclusion.is_excluded(c)
        )
        for row in other_stocks
    )
    other_names = "、".join(
        f"{row['名称']}({row['连板数']}板)"
        for row in sorted(other_stocks, key=lambda x: -int(x["连板数"]))
    )

    ranking_rows = [
        {
            "排名": i,
            "题材": stat["theme"],
            "涨停数": stat["breadth"],
            "连板高度和": stat["height"],
            "最高板": stat["max_board"],
            "合计热度": stat["heat"],
            "评分": round(stat["score"], 2),
            "龙头": fmt_leaders(stat["members"], stat["leaders"], stat["leader_roles"]),
            "历史龙头": history_map.get(stat["theme"], "—"),
            "近三日涨停表现": yesterday_map.get(stat["theme"], "—"),
            "中军": fmt_members(stat["members"], stat["mids"]),
            "跟风": fmt_members(stat["members"], stat["followers"]),
            "成分股": "、".join(
                f"{n}({m['board']}板)"
                for n, m in sorted(
                    stat["members"].items(), key=lambda x: (-x[1]["board"], -x[1]["amount"])
                )
            )
            or "—",
        }
        for i, stat in enumerate(stats, 1)
    ]
    if other_count:
        ranking_rows.append(
            {
                "排名": "—",
                "题材": "其它",
                "涨停数": other_count,
                "连板高度和": other_height,
                "最高板": other_max,
                "合计热度": other_heat,
                "评分": "—",
                "龙头": "—",
                "历史龙头": "—",
                "近三日涨停表现": "—",
                "中军": "—",
                "跟风": "—",
                "成分股": other_names,
            }
        )

    child_ranking_rows = [
        {
            "父题材": children[child],
            "题材": child,
            "涨停数": stat["breadth"],
            "连板高度和": stat["height"],
            "最高板": stat["max_board"],
            "合计热度": stat["heat"],
            "评分": round(stat["score"], 2),
            "龙头": fmt_leaders(stat["members"], stat["leaders"], stat["leader_roles"]),
            "中军": fmt_members(stat["members"], stat["mids"]),
            "跟风": fmt_members(stat["members"], stat["followers"]),
        }
        for child, stat in sorted(
            child_stats.items(), key=lambda item: (-item[1]["score"], item[0])
        )
    ]

    result.update(
        {
            "ranking_rows": ranking_rows,
            "child_ranking_rows": child_ranking_rows,
            "match_rows": match_rows,
            "stock_hits": hits_print,
            "warnings": warnings,
            "exclusions": exclusions,
            "history_rows": history_rows,
            "history_map": history_map,
            "yesterday_rows": yesterday_rows,
            "yesterday_map": yesterday_map,
            "other_count": other_count,
            "other_names": other_names,
            "top": ranking_rows[0] if stats and stats[0]["breadth"] > 0 else None,
        }
    )
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", default=datetime.now().strftime("%Y%m%d"))
    parser.add_argument(
        "--themes",
        default="",
        help="逗号分隔的题材列表；不传时默认使用根配置中的题材",
    )
    args = parser.parse_args()

    targets = [t.strip() for t in re.split(r"[,，/、]+", args.themes) if t.strip()]
    version = db_store.resolve_version(args.date)
    if (
        re.fullmatch(r"\d{8}", args.date)
        and args.date >= datetime.now().strftime("%Y%m%d")
        and db_store.root_differs(version)
    ):
        print(
            f"提示：根配置与版本 {version} 不同，本次仍使用 {version}；"
            "配置修改请通过 API 按日期写入（MySQL 为权威来源，JSON 仅用于一次性导入）",
            flush=True,
        )
    if not targets:
        targets = list(db_store.load_version_configs(version)[0])
        print(f"未指定 --themes，默认使用版本 {version} 的 {len(targets)} 个已启用题材")
    result = compute(args.date, targets, version)
    targets = result["themes"]
    aliases = result["aliases"]

    print(
        f"配置版本：{result['config_version']}（按 {args.date} 解析）"
        f"｜题材映射（{len(aliases)} 个题材）"
        f"｜手工映射（{result['manual_count']} 只）"
        f"｜排除映射（{result['exclude_count']} 只）"
    )
    if result["broken_rows"] is None:
        broken_text = "获取失败" + ("（保留上次数据）" if result["broken_available"] else "")
    else:
        broken_text = f"{result['broken_count']} 只"
    print(
        f"交易日 {result['date']}｜涨停 {result['limit_up_count']} 只"
        f"｜炸板 {broken_text}"
    )
    print(
        f"评分 = 涨停家数×{W_BREADTH} + 最高板×{W_MAXBOARD} + 连板高度和×{W_HEIGHT} "
        f"+ 合计热度×{W_HEAT}（单只成员热度最多计 {HEAT_PER_MEMBER_CAP}）"
    )
    print(
        f"龙头口径：首板不计入；需连板 > 2，或涨停统计满足 N 天 M 板且 M ≥ 2、"
        f"M > N-M（如 3天2板/5天3板/7天5板）；最高板优先，"
        f"连板 > 2 且首次封板 ≤ {EARLY_SEAL_TIME} 的也可入选；"
        f"不足 {LEADER_MAX_COUNT} 只时由其余合格个股补位；"
        f"最多 {LEADER_MAX_COUNT} 只（{'/'.join(LEADER_LABELS)}）"
    )
    print(
        f"中军口径：非龙头，且成交额 ≥ {result['mid_amount'] / 1e8:.2f} 亿、"
        f"流通市值 ≥ {result['mid_cap'] / 1e8:.2f} 亿（当日涨停股中位数）"
        f"且 > {MID_MIN_CAP / 1e8:.0f} 亿；每题材最多 {MID_MAX_COUNT} 只"
    )

    if not targets:
        print("\n根配置中没有题材，跳过题材排名")
    else:
        print("\n" + "=" * 120)
        print("指定题材归入情况（优先使用手工映射，其次按概念关键词匹配）")
        for theme in targets:
            print(f"  {theme} ← {' / '.join([theme] + aliases.get(theme, []))}")
        print()
        for warning in result["warnings"]:
            print(f"  {warning}")

        print(f"{'代码':<8}{'名称':<7}{'板数':>3}  命中题材(热度)[角色]")
        for item in result["stock_hits"]:
            tag = "  [手工]" if item["手工"] else ""
            print(f"{item['代码']:<8}{item['名称']:<7}{item['连板数']:>4}  {item['detail']}{tag}")

        print("\n指定题材聚合排名")
        print(
            f"{'排名':<4}{'题材':<10}{'涨停数':>5}{'高度和':>6}{'最高板':>6}{'热度':>8}{'评分':>8}"
            f"  龙头 / 中军 / 跟风"
        )
        for row in result["ranking_rows"]:
            score_text = f"{row['评分']:.1f}" if isinstance(row["评分"], (int, float)) else str(row["评分"])
            print(
                f"{str(row['排名']):<5}{row['题材']:<10}{row['涨停数']:>6}{row['连板高度和']:>8}"
                f"{row['最高板']:>8}{row['合计热度']:>10}{score_text:>9}  "
                f"龙头: {row['龙头']}｜中军: {row['中军']}｜跟风: {row['跟风']}"
            )

        if result["child_ranking_rows"]:
            print("\n子板块细分（不参与排名）")
            for row in result["child_ranking_rows"]:
                print(
                    f"  {row['父题材']} / {row['题材']}：涨停 {row['涨停数']} 只，"
                    f"最高 {row['最高板']} 板，热度 {row['合计热度']}，评分 {row['评分']:.1f}"
                    f"｜龙头: {row['龙头']}｜中军: {row['中军']}｜跟风: {row['跟风']}"
                )

        print(
            f"\n归为其它：{result['other_count']} 只"
            + (f"（{result['other_names']}）" if result["other_count"] else "")
        )

        print(f"\n历史龙头（前 {HISTORY_TRADE_DAYS} 个交易日龙头）")
        for theme in targets:
            print(f"  {theme}：{result['history_map'].get(theme, '—')}")

        print(
            f"\n近三日涨停表现（前 {RECENT_LIMIT_TRADE_DAYS} 个交易日涨停股，"
            "括号内为涨停日、板数与今日涨跌幅）"
        )
        for theme in targets:
            print(f"  {theme}：{result['yesterday_map'].get(theme, '—')}")

        if result["top"]:
            top = result["top"]
            print(
                f"指定题材中最强风口：{top['题材']}（评分 {top['评分']:.1f}，"
                f"涨停 {top['涨停数']} 只，最高 {top['最高板']} 板，热度 {top['合计热度']}）"
            )

    stats = {
        "limit_up_count": result["limit_up_count"],
        "themes": len(targets),
        "other_count": result["other_count"],
        "history_count": len(result["history_rows"]),
        "yesterday_count": len(result["yesterday_rows"]),
        "mid_amount": result["mid_amount"],
        "mid_cap": result["mid_cap"],
        "broken_count": result["broken_count"],
        "broken_available": result["broken_available"],
    }
    source = "akshare"
    db_store.replace_daily_batch(
        args.date,
        result["config_version"],
        source,
        stats,
        result["stock_rows"],
        result["match_rows"],
        result["ranking_rows"],
        result["history_rows"],
        result["yesterday_rows"],
        result["broken_rows"],
        result["broken_theme_rows"],
    )

    print(f"\n结果已写入 MySQL 交易日 {args.date}")

    try:
        import sentiment

        if result.get("pool_fresh", True):
            print("\n更新大盘情绪缓存（最近 7 个交易日，目标日强制刷新）")
            sentiment.update_cache(
                args.date,
                days=7,
                force_dates={args.date},
                pools=result.get("sentiment_pools"),
            )
        else:
            print("\n东财池子复用 3 分钟缓存，本轮跳过情绪刷新")
    except Exception as exc:  # noqa: BLE001 - 情绪缓存失败不阻塞主流程
        print(f"\n情绪缓存更新失败：{exc}")


if __name__ == "__main__":
    main()
