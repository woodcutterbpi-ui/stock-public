"""盘中题材强度：抓取东财涨停/炸板池，按现有题材规则归属并聚合。

采集由 `intraday_collector.py` 驱动；API 只读 MySQL（`strength_payload`），
本模块不参与 Web 请求。日内表与收盘后的 `daily_*` 表完全隔离。
"""
import logging
import re
import time
from datetime import datetime, time as dtime, timedelta
from zoneinfo import ZoneInfo

import akshare as ak
import pandas as pd

import db_store
import strongest_theme as st
from sentiment import _fetch

TZ = ZoneInfo("Asia/Shanghai")

SETTING_ENABLED = "intraday_strength_enabled"
SETTING_INTERVAL = "intraday_strength_interval"
SETTING_REQUEST = "intraday_collect_request"
DEFAULT_INTERVAL = 60
MIN_INTERVAL = 30
MAX_INTERVAL = 300
INTERVAL_STEP = 30
RETENTION_DAYS = 30

SNAPSHOT_WINDOWS = (
    (dtime(9, 25), dtime(11, 30, 59)),
    (dtime(13, 0), dtime(15, 1)),
)
NEW_WINDOW_MINUTES = 5
COLLECTOR_STALE_SECONDS = 180

WEIGHTS = {
    "limit_up": 0.26,
    "new": 0.16,
    "max_board": 0.12,
    "seal": 0.14,
    "share": 0.10,
    "premium": 0.12,
    "break": 0.10,
}

log = logging.getLogger("intraday")


# --------------------------------------------------------------- settings
def collection_enabled() -> bool:
    try:
        return (db_store.get_setting(SETTING_ENABLED) or "0").strip() == "1"
    except db_store.ConfigError:
        log.warning("读取采集开关失败，按关闭处理")
        return False


def set_collection_enabled(flag: bool) -> None:
    db_store.set_setting(SETTING_ENABLED, "1" if flag else "0")


def collection_interval() -> int:
    try:
        raw = db_store.get_setting(SETTING_INTERVAL)
    except db_store.ConfigError:
        return DEFAULT_INTERVAL
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_INTERVAL
    value = max(MIN_INTERVAL, min(MAX_INTERVAL, value))
    return value - value % INTERVAL_STEP


def set_collection_interval(seconds: int) -> None:
    value = int(seconds)
    if value < MIN_INTERVAL or value > MAX_INTERVAL or value % INTERVAL_STEP:
        raise ValueError(
            f"采集周期需为 {MIN_INTERVAL}–{MAX_INTERVAL} 秒且为 {INTERVAL_STEP} 的倍数"
        )
    db_store.set_setting(SETTING_INTERVAL, str(value))


def state_payload() -> dict:
    return {
        "enabled": collection_enabled(),
        "interval": collection_interval(),
        "enabled_updated_at": _setting_time(SETTING_ENABLED),
        "interval_updated_at": _setting_time(SETTING_INTERVAL),
    }


def apply_state(enabled=None, interval=None) -> dict:
    if enabled is not None:
        set_collection_enabled(bool(enabled))
    if interval is not None:
        set_collection_interval(interval)
    return state_payload()


def request_collection() -> str:
    token = now_sh().strftime("%Y%m%d%H%M%S%f")
    db_store.set_setting(SETTING_REQUEST, token)
    return token


def pending_collection_request() -> str | None:
    try:
        return db_store.get_setting(SETTING_REQUEST)
    except db_store.ConfigError:
        return None


def clear_collection_request(token: str) -> None:
    try:
        db_store.delete_setting(SETTING_REQUEST, token)
    except db_store.ConfigError:
        log.warning("清除手动采集请求失败")


def cleanup_old(now: datetime | None = None) -> None:
    cutoff = (now or now_sh()) - timedelta(days=RETENTION_DAYS)
    try:
        removed = db_store.cleanup_intraday(cutoff.strftime("%Y%m%d"))
    except db_store.ConfigError as exc:
        log.warning("清理过期日内数据失败：%s", exc)
        return
    if removed:
        log.info("清理 %s 之前的日内数据，共 %d 行", cutoff.strftime("%Y%m%d"), removed)


def _setting_time(key: str):
    try:
        value = db_store.get_setting_updated_at(key)
    except db_store.ConfigError:
        return None
    return value.strftime("%Y-%m-%d %H:%M:%S") if value else None


# ------------------------------------------------------------------ time
def now_sh() -> datetime:
    return datetime.now(TZ)


def align_ts(now: datetime, interval: int) -> datetime:
    epoch = int(now.timestamp())
    return datetime.fromtimestamp(epoch - epoch % interval, tz=TZ)


def in_window(now: datetime) -> bool:
    current = now.time()
    return any(start <= current <= end for start, end in SNAPSHOT_WINDOWS)


def trade_date_of(now: datetime) -> str:
    return now.strftime("%Y%m%d")


# ---------------------------------------------------------------- fetching
def _code(value) -> str:
    text = str(value).strip()
    if text.isdigit() and len(text) < 6:
        return text.zfill(6)
    return text


def _text(value) -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    return str(value).strip()


def _number(value, default=0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return default if pd.isna(number) else number


def _int(value, default=0) -> int:
    return int(_number(value, default))


def normalize_pool(df, limit_up: bool):
    if df is None:
        return pd.DataFrame()
    df = df.copy()
    numeric = ["涨跌幅", "最新价", "成交额", "流通市值", "总市值", "换手率"]
    if limit_up:
        numeric.append("封板资金")
    for column in numeric:
        if column in df:
            df[column] = pd.to_numeric(df[column], errors="coerce").fillna(0.0)
    if "连板数" in df:
        df["连板数"] = (
            pd.to_numeric(df["连板数"], errors="coerce").fillna(1).astype(int)
        )
    else:
        df["连板数"] = 1
    if "炸板次数" in df:
        df["炸板次数"] = (
            pd.to_numeric(df["炸板次数"], errors="coerce").fillna(0).astype(int)
        )
    else:
        df["炸板次数"] = 0
    for column in ("代码", "名称", "首次封板时间", "最后封板时间", "涨停统计", "所属行业"):
        if column in df:
            df[column] = df[column].fillna("").astype(str)
        else:
            df[column] = ""
    df = df[df["代码"].str.strip() != ""]
    return df.reset_index(drop=True)


def fetch_pools(trade_date: str):
    zt = _fetch(ak.stock_zt_pool_em, trade_date)
    if zt is None or zt.empty:
        return pd.DataFrame(), pd.DataFrame(), pd.DataFrame()
    zb = _fetch(ak.stock_zt_pool_zbgc_em, trade_date)
    try:
        prev = _fetch(ak.stock_zt_pool_previous_em, trade_date)
    except Exception as exc:  # noqa: BLE001 - 昨日池失败不影响主快照
        log.warning("昨日涨停池获取失败：%s", exc)
        prev = pd.DataFrame()
    return normalize_pool(zt, True), normalize_pool(zb, False), normalize_pool(prev, False)


def keywords_for(trade_date: str, codes) -> dict:
    if not codes:
        return {}
    return st.fetch_keywords_cached(trade_date, codes)


def load_rules(trade_date: str):
    raw_aliases, manual, excludes, version = db_store.load_configs(
        trade_date, include_disabled=True
    )
    flags = db_store.theme_flags(version)
    parents = db_store.load_parents(version)
    aliases, disabled_aliases = st.effective_alias_maps(raw_aliases, parents, flags)
    children = {
        child: parent
        for child, parent in st.active_children(parents, raw_aliases, flags).items()
        if parent in aliases
    }
    return (
        list(aliases),
        aliases,
        manual,
        excludes,
        disabled_aliases,
        version,
        children,
    )


def theme_map_for(pool, keyword_map, themes, aliases, manual, excludes,
                  disabled_aliases, children=None, ths_map=None):
    result = {}
    for _, row in pool.iterrows():
        hits, _, _ = st.assign_themes(
            row, keyword_map, themes, aliases, manual, excludes, disabled_aliases,
            children, ths_map,
        )
        if hits:
            result[_code(row["代码"])] = {
                theme: _int(value[0]) for theme, value in hits.items()
            }
    return result


# ------------------------------------------------------------- aggregation
def _seal_dt(trade_date: str, value):
    text = re.sub(r"\D", "", str(value or ""))
    if len(text) != 6:
        return None
    try:
        return datetime.strptime(trade_date + text, "%Y%m%d%H%M%S").replace(tzinfo=TZ)
    except ValueError:
        return None


def _seal_key(value) -> str:
    text = re.sub(r"\D", "", str(value or ""))
    return text if len(text) == 6 else "999999"


def _percentile(value, present):
    if value is None or not present:
        return 0.5
    less = sum(1 for item in present if item < value)
    equal = sum(1 for item in present if item == value)
    return (less + 0.5 * equal) / len(present)


def _top_stocks(rows: list) -> list:
    ordered = sorted(
        rows,
        key=lambda row: (
            -_int(row.get("连板数"), 1),
            _int(row.get("炸板次数"), 0),
            _seal_key(row.get("首次封板时间")),
            str(row.get("名称", "")),
        ),
    )
    return [
        {
            "code": _code(row["代码"]),
            "name": _text(row.get("名称")),
            "board": _int(row.get("连板数"), 1),
            "seal_fund": round(_number(row.get("封板资金")), 2),
        }
        for row in ordered[:2]
    ]


def build_theme_rows(zt, zb, zt_themes, zb_themes, trade_date, now, prev_changes,
                     yesterday_themes) -> tuple[list, float]:
    theme_limit_up = {}
    for _, row in zt.iterrows():
        for theme in zt_themes.get(_code(row["代码"]), []):
            theme_limit_up.setdefault(theme, []).append(row)

    theme_broken = {}
    for _, row in zb.iterrows():
        for theme in zb_themes.get(_code(row["代码"]), []):
            theme_broken.setdefault(theme, []).append(row)

    cutoff = now - timedelta(minutes=NEW_WINDOW_MINUTES)
    total_amount = sum(_number(row.get("成交额")) for _, row in zt.iterrows())
    metrics = []
    for theme in sorted(theme_limit_up):
        rows = theme_limit_up[theme]
        broken = theme_broken.get(theme, [])
        new_5m = 0
        for row in rows:
            sealed = _seal_dt(trade_date, row.get("首次封板时间"))
            if sealed is not None and cutoff <= sealed <= now:
                new_5m += 1

        amount = sum(_number(row.get("成交额")) for row in rows)
        float_cap = sum(_number(row.get("流通市值")) for row in rows)
        seal_fund = sum(_number(row.get("封板资金")) for row in rows)
        limit_up = len(rows)
        break_count = len(broken)

        prev_codes = {_code(code) for code in yesterday_themes.get(theme, set())}
        prev_values = [
            prev_changes[code] for code in prev_codes if code in prev_changes
        ]
        prev_premium = (
            round(sum(prev_values) / len(prev_values), 2) if prev_values else None
        )
        prev_positive = (
            round(sum(1 for value in prev_values if value > 0) / len(prev_values) * 100, 2)
            if prev_values
            else None
        )

        metrics.append(
            {
                "theme": theme,
                "limit_up_count": limit_up,
                "new_5m": new_5m,
                "broken_count": break_count,
                "break_rate": round(
                    break_count / (limit_up + break_count) * 100, 2
                ) if limit_up + break_count else None,
                "max_board": max(_int(row.get("连板数"), 1) for row in rows),
                "height_sum": sum(_int(row.get("连板数"), 1) for row in rows),
                "seal_fund_sum": round(seal_fund, 2),
                "seal_ratio": round(seal_fund / float_cap * 100, 2) if float_cap else None,
                "amount_sum": round(amount, 2),
                "amount_share": round(amount / total_amount * 100, 2) if total_amount else None,
                "prev_premium": prev_premium,
                "prev_positive": prev_positive,
                "leaders": _top_stocks(rows),
            }
        )

    present = {
        "premium": [m["prev_premium"] for m in metrics if m["prev_premium"] is not None],
        "break": [m["break_rate"] for m in metrics if m["break_rate"] is not None],
    }
    for metric in metrics:
        percentile = {
            "limit_up": _percentile(metric["limit_up_count"], [m["limit_up_count"] for m in metrics]),
            "new": _percentile(metric["new_5m"], [m["new_5m"] for m in metrics]),
            "max_board": _percentile(metric["max_board"], [m["max_board"] for m in metrics]),
            "seal": _percentile(metric["seal_ratio"], [m["seal_ratio"] for m in metrics]),
            "share": _percentile(metric["amount_share"], [m["amount_share"] for m in metrics]),
            "premium": _percentile(metric["prev_premium"], present["premium"]),
            "break": 1 - _percentile(metric["break_rate"], present["break"]),
        }
        score = sum(WEIGHTS[key] * percentile[key] for key in WEIGHTS)
        metric["attack_score"] = round(max(0.0, min(1.0, score)) * 100, 1)

    metrics.sort(
        key=lambda item: (
            -item["attack_score"],
            -item["limit_up_count"],
            -item["max_board"],
            item["theme"],
        )
    )
    for index, metric in enumerate(metrics, 1):
        metric["rank_no"] = index
    return metrics, total_amount


def build_stock_rows(zt, zb, zt_themes, zb_themes, trade_date: str, snapshot_ts) -> list:
    rows = []
    seen = set()
    for pool, status, mapping in ((zt, 1, zt_themes), (zb, 0, zb_themes)):
        for _, row in pool.iterrows():
            code = _code(row["代码"])
            if code in seen:
                continue
            seen.add(code)
            rows.append(
                {
                    "trade_date": trade_date,
                    "snapshot_ts": snapshot_ts,
                    "code": code,
                    "name": _text(row.get("名称")),
                    "status": status,
                    "price": _number(row.get("最新价"), None),
                    "change_pct": _number(row.get("涨跌幅"), None),
                    "amount": _number(row.get("成交额"), None),
                    "float_cap": _number(row.get("流通市值"), None),
                    "turnover": _number(row.get("换手率"), None),
                    "seal_fund": _number(row.get("封板资金"), None),
                    "first_seal": _text(row.get("首次封板时间")),
                    "last_seal": _text(row.get("最后封板时间")),
                    "break_count": _int(row.get("炸板次数"), 0),
                    "board": _int(row.get("连板数"), 1),
                    "limit_stat": _text(row.get("涨停统计")),
                    "industry": _text(row.get("所属行业")),
                    "themes": list(mapping.get(code, {})),
                }
            )
    return rows


def build_membership_rows(zt, zb, zt_themes, zb_themes, trade_date: str, snapshot_ts) -> list:
    rows = []
    for pool, mapping in ((zt, zt_themes), (zb, zb_themes)):
        for _, row in pool.iterrows():
            code = _code(row["代码"])
            for theme, heat in mapping.get(code, {}).items():
                rows.append(
                    {
                        "trade_date": trade_date,
                        "snapshot_ts": snapshot_ts,
                        "code": code,
                        "theme": theme,
                        "heat": heat,
                    }
                )
    return rows


def build_watch_quotes(prev, trade_date: str, snapshot_ts) -> list:
    rows = []
    for _, row in prev.iterrows():
        code = _code(row["代码"])
        if not code:
            continue
        rows.append(
            {
                "trade_date": trade_date,
                "snapshot_ts": snapshot_ts,
                "code": code,
                "change_pct": _number(row.get("涨跌幅"), None),
                "price": _number(row.get("最新价"), None),
            }
        )
    return rows


def _safe_number(value):
    try:
        return None if value is None else round(float(value), 2)
    except (TypeError, ValueError):
        return None


# --------------------------------------------------------------- snapshot
def suspicious(zt, now: datetime) -> bool:
    current = now.time()
    if current < dtime(9, 30):
        return False
    if current >= dtime(14, 57):
        return False
    count = len(zt)
    if count == 0:
        return True
    if current >= dtime(9, 35) and count < 5:
        return True
    return False


def process_pools(zt, zb, prev, trade_date: str, snapshot_ts, now: datetime,
                  force: bool = False) -> dict:
    started = time.monotonic()
    limit_up = len(zt)
    broken = len(zb)

    if not force and suspicious(zt, now):
        meta = {
            "trade_date": trade_date,
            "snapshot_ts": snapshot_ts,
            "status": "partial",
            "stock_count": limit_up + broken,
            "limit_up": limit_up,
            "broken": broken,
            "used_ms": int((time.monotonic() - started) * 1000),
        }
        db_store.write_intraday_meta(meta)
        return {"partial": True, "limit_up": limit_up, "broken": broken}

    if limit_up == 0:
        meta = {
            "trade_date": trade_date,
            "snapshot_ts": snapshot_ts,
            "status": "partial",
            "stock_count": broken,
            "limit_up": 0,
            "broken": broken,
            "used_ms": int((time.monotonic() - started) * 1000),
            "error": "涨停池为空",
        }
        db_store.write_intraday_meta(meta)
        return {"empty": True, "limit_up": 0, "broken": broken}

    (
        themes,
        aliases,
        manual,
        excludes,
        disabled_aliases,
        _version,
        children,
    ) = load_rules(trade_date)
    codes = {_code(row["代码"]) for _, row in zt.iterrows()}
    codes |= {_code(row["代码"]) for _, row in zb.iterrows()}
    keyword_map = keywords_for(trade_date, codes)
    # 同花顺只给东财未归属的标的兜底：先纯东财预分类，只抓未归属代码。
    untagged = []
    for pool in (zt, zb):
        for _, row in pool.iterrows():
            hits, _, _ = st.assign_themes(
                row, keyword_map, themes, aliases, manual, excludes,
                disabled_aliases, children,
            )
            if not hits:
                untagged.append(_code(row["代码"]))
    ths_map = st.fetch_ths_cached(trade_date, untagged) if untagged else {}

    zt_themes = theme_map_for(
        zt, keyword_map, themes, aliases, manual, excludes, disabled_aliases, children,
        ths_map,
    )
    zb_themes = theme_map_for(
        zb, keyword_map, themes, aliases, manual, excludes, disabled_aliases, children,
        ths_map,
    )

    prev_date = db_store.previous_trade_date(trade_date)
    yesterday_themes = (
        db_store.load_theme_codes_by_theme(prev_date) if prev_date else {}
    )
    prev_changes = {}
    for _, row in prev.iterrows():
        prev_changes[_code(row["代码"])] = _number(row.get("涨跌幅"))

    theme_rows, total_amount = build_theme_rows(
        zt, zb, zt_themes, zb_themes, trade_date, now, prev_changes, yesterday_themes
    )

    assigned = set()
    for code, theme_list in zt_themes.items():
        if theme_list:
            assigned.add(code)
    other_count = len({_code(row["代码"]) for _, row in zt.iterrows()} - assigned)

    prev_values = list(prev_changes.values())
    market_prev_premium = (
        round(sum(prev_values) / len(prev_values), 2) if prev_values else None
    )
    market_prev_positive = (
        round(sum(1 for value in prev_values if value > 0) / len(prev_values) * 100, 2)
        if prev_values
        else None
    )
    total_seal = limit_up + broken
    meta = {
        "trade_date": trade_date,
        "snapshot_ts": snapshot_ts,
        "status": "ok",
        "stock_count": limit_up + broken,
        "limit_up": limit_up,
        "broken": broken,
        "break_rate": round(broken / total_seal * 100, 2) if total_seal else None,
        "prev_premium": market_prev_premium,
        "prev_positive": market_prev_positive,
        "amount_sum": round(total_amount, 2),
        "other_count": other_count,
        "used_ms": int((time.monotonic() - started) * 1000),
    }

    for row in theme_rows:
        row["trade_date"] = trade_date
        row["snapshot_ts"] = snapshot_ts
    stock_rows = build_stock_rows(
        zt, zb, zt_themes, zb_themes, trade_date, snapshot_ts
    )
    memberships = build_membership_rows(
        zt, zb, zt_themes, zb_themes, trade_date, snapshot_ts
    )
    quotes = build_watch_quotes(prev, trade_date, snapshot_ts)

    db_store.upsert_intraday_snapshot(meta, theme_rows, stock_rows, memberships, quotes)
    return {
        "saved": True,
        "limit_up": limit_up,
        "broken": broken,
        "themes": len(theme_rows),
        "used_ms": meta["used_ms"],
    }


def run_snapshot(now: datetime | None = None, force: bool = False) -> dict:
    now = now or now_sh()
    trade_date = trade_date_of(now)
    interval = collection_interval()
    snapshot_ts = align_ts(now, interval)

    if not force and not collection_enabled():
        return {"skipped": "disabled"}
    if not force and db_store.intraday_snapshot_exists(trade_date, snapshot_ts):
        return {"skipped": "exists"}

    zt, zb, prev = fetch_pools(trade_date)
    return process_pools(zt, zb, prev, trade_date, snapshot_ts, now, force=force)


def run_replay(trade_date: str, snapshot_ts=None) -> dict:
    now = datetime.strptime(trade_date + "150000", "%Y%m%d%H%M%S").replace(tzinfo=TZ)
    snapshot_ts = snapshot_ts or now.replace(second=0, microsecond=0)
    zt, zb, prev = fetch_pools(trade_date)
    if zt.empty:
        raise ValueError(f"{trade_date} 涨停池为空（非交易日或数据未发布）")
    return process_pools(zt, zb, prev, trade_date, snapshot_ts, now, force=True)


# ------------------------------------------------------------------ reads
def resolve_date(raw: str | None) -> tuple[str, bool]:
    text = (raw or "").strip()
    if not text or text.lower() == "latest":
        today = now_sh().strftime("%Y%m%d")
        latest = db_store.latest_intraday_trade_date()
        return (today if latest == today else (latest or today)), False
    if not re.fullmatch(r"\d{8}", text):
        raise ValueError("date 格式应为 YYYYMMDD 或 latest")
    try:
        datetime.strptime(text, "%Y%m%d")
    except ValueError as exc:
        raise ValueError("date 不是有效日期") from exc
    return text, True


def trade_state(target: str) -> str:
    return _trade_state(target)


def _trade_state(target: str) -> str:
    now = now_sh()
    if target != now.strftime("%Y%m%d"):
        return "closed"
    current = now.time()
    if current < dtime(9, 25):
        return "pre_open"
    if dtime(11, 31) <= current < dtime(13, 0):
        return "lunch"
    if current > dtime(15, 1):
        return "closed"
    return "trading"


def _theme_payload(row: dict, heat: int, score_heat: int) -> dict:
    return {
        "rank": row["rank_no"],
        "theme": row["theme"],
        "attack_score": _safe_number(row["attack_score"]),
        "limit_up_count": row["limit_up_count"],
        "new_5m": row["new_5m"],
        "broken_count": row["broken_count"],
        "break_rate": _safe_number(row.get("break_rate")),
        "max_board": row["max_board"],
        "height_sum": row["height_sum"],
        "heat": heat,
        "rank_score": round(
            st.ranking_score(
                row["limit_up_count"], row["max_board"], row["height_sum"], score_heat
            ),
            2,
        ),
        "seal_fund_sum": _safe_number(row.get("seal_fund_sum")),
        "seal_ratio": _safe_number(row.get("seal_ratio")),
        "amount_sum": _safe_number(row.get("amount_sum")),
        "amount_share": _safe_number(row.get("amount_share")),
        "prev_premium": _safe_number(row.get("prev_premium")),
        "prev_positive": _safe_number(row.get("prev_positive")),
        "top_stocks": row.get("leaders") or [],
    }


def strength_payload(raw_date: str | None = None) -> dict:
    target, explicit = resolve_date(raw_date)
    enabled = collection_enabled()
    interval = collection_interval()
    meta = db_store.latest_intraday_meta(target)
    snapshot_ts = db_store.latest_intraday_snapshot_ts(target)

    if snapshot_ts is None:
        if explicit:
            raise FileNotFoundError(f"{target} 没有日内强度数据")
        return {
            "date": target,
            "snapshot_ts": None,
            "snapshot_time": None,
            "age_seconds": None,
            "status": "disabled" if not enabled else "empty",
            "trade_state": _trade_state(target),
            "enabled": enabled,
            "collector": {
                "enabled": enabled,
                "interval": interval,
                "last_ok_ts": None,
                "last_meta_ts": meta["snapshot_ts"].strftime("%Y-%m-%d %H:%M:%S")
                if meta
                else None,
                "age_seconds": None,
                "status": "disabled" if not enabled else "empty",
                "error": None,
            },
            "market": None,
            "themes": [],
        }

    age = max(
        0,
        int((now_sh().replace(tzinfo=None) - snapshot_ts).total_seconds()),
    )
    status = "ok"
    if not enabled:
        status = "disabled"
    elif meta and meta["status"] == "error" and age > max(interval * 2, 120):
        status = "error"
    elif age > max(COLLECTOR_STALE_SECONDS, interval * 3):
        status = "stale"
    elif meta:
        status = meta["status"]

    meta_at = db_store.intraday_meta_at(target, snapshot_ts) or meta or {}
    theme_rows = db_store.load_intraday_themes(target, snapshot_ts)
    heat_map = db_store.load_intraday_theme_heat(
        target, snapshot_ts, st.HEAT_PER_MEMBER_CAP
    )

    return {
        "date": target,
        "snapshot_ts": snapshot_ts.strftime("%Y-%m-%d %H:%M:%S"),
        "snapshot_time": snapshot_ts.strftime("%H:%M:%S"),
        "age_seconds": age,
        "status": status,
        "trade_state": _trade_state(target),
        "enabled": enabled,
        "collector": {
            "enabled": enabled,
            "interval": interval,
            "last_ok_ts": snapshot_ts.strftime("%Y-%m-%d %H:%M:%S"),
            "last_meta_ts": meta["snapshot_ts"].strftime("%Y-%m-%d %H:%M:%S")
            if meta
            else None,
            "age_seconds": age,
            "status": status,
            "error": meta.get("error") if meta else None,
        },
        "market": {
            "limit_up": meta_at.get("limit_up", 0),
            "broken": meta_at.get("broken", 0),
            "touch": (meta_at.get("limit_up", 0) or 0) + (meta_at.get("broken", 0) or 0),
            "break_rate": _safe_number(meta_at.get("break_rate")),
            "prev_premium": _safe_number(meta_at.get("prev_premium")),
            "prev_positive": _safe_number(meta_at.get("prev_positive")),
            "amount_sum": _safe_number(meta_at.get("amount_sum")),
            "other_count": meta_at.get("other_count", 0),
        },
        "themes": [
            _theme_payload(
                row,
                heat_map.get(row["theme"], {}).get("heat", 0),
                heat_map.get(row["theme"], {}).get("score_heat", 0),
            )
            for row in theme_rows
        ],
    }


def theme_history_payload(
    raw_date: str | None = None, raw_themes: str | None = None
) -> dict:
    """单日全部快照的进攻分序列，按题材对齐到同一时间轴。"""
    target, explicit = resolve_date(raw_date)
    rows = db_store.load_intraday_theme_history(target)
    if not rows:
        if explicit:
            raise FileNotFoundError(f"{target} 没有日内强度数据")
        return {"date": target, "times": [], "series": []}

    requested = {
        item.strip()
        for item in (raw_themes or "").replace("，", ",").split(",")
        if item.strip()
    }
    times = sorted({row["snapshot_ts"] for row in rows})
    slot = {ts: index for index, ts in enumerate(times)}
    latest_ts = times[-1]

    latest_rank: dict[str, int] = {}
    values_by_theme: dict[str, list] = {}
    for row in rows:
        theme = row["theme"]
        values = values_by_theme.setdefault(theme, [None] * len(times))
        values[slot[row["snapshot_ts"]]] = _safe_number(row["attack_score"])
        if row["snapshot_ts"] == latest_ts:
            latest_rank[theme] = row["rank_no"]

    themes = [theme for theme in values_by_theme if not requested or theme in requested]
    themes.sort(key=lambda theme: (latest_rank.get(theme, 10**6), theme))
    return {
        "date": target,
        "start_time": times[0].strftime("%H:%M"),
        "end_time": latest_ts.strftime("%H:%M"),
        "times": [ts.strftime("%H:%M") for ts in times],
        "series": [
            {
                "theme": theme,
                "rank": latest_rank.get(theme),
                "values": values_by_theme[theme],
            }
            for theme in themes
        ],
    }
