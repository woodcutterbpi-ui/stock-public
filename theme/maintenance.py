"""数据刷新与题材重算：供管理端点调用。

- refresh_data：后台子进程运行 strongest_theme.py，重新抓取当日数据并写入 MySQL。
- recompute_themes：只读数据库中已保存的当日涨停股，按该日期生效配置重算
  `daily_stock_theme` / `daily_theme_ranking`，不访问 akshare。
"""
import os
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

import pandas as pd
from fastapi import HTTPException

import concept_exclusion
import data_source_config
import db_store
import quote_source
import strongest_theme as st

BASE_DIR = Path(__file__).resolve().parent

_operation_lock = threading.Lock()
_job_lock = threading.Lock()
_job = {
    "id": None,
    "status": "idle",
    "date": None,
    "started_at": None,
    "finished_at": None,
    "result": None,
    "error": None,
}
REFRESH_TIMEOUT = 600


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def refresh_status() -> dict:
    with _job_lock:
        return {"job": dict(_job)}


def _batch_interval() -> float | None:
    """套餐批次间隔；配置表/DB 异常时 fail-open（返回 None 表示不限制）。"""
    try:
        value = data_source_config.limits(fresh=True).get("batch_interval_seconds")
        return float(value) if value else None
    except Exception:  # noqa: BLE001 - 配置抖动不应停掉刷新链路
        return None


def start_refresh(date: str, scheduled: bool = False) -> dict:
    if scheduled and not quote_source.scheduled_allowed():
        return {
            "ok": True,
            "skipped": True,
            "reason": "行情源降级中，定时刷新暂收敛为每 15 分钟一次",
        }
    if scheduled:
        interval = _batch_interval()
        last = data_source_config.get_last_scheduled_at()
        if interval and last and time.time() - last < interval:
            return {
                "ok": True,
                "skipped": True,
                "reason": f"未到套餐批次间隔（{int(interval)} 秒）",
            }
    if not _operation_lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="已有刷新或重算任务在运行，请稍后再试")
    with _job_lock:
        _job.update(
            id=uuid.uuid4().hex[:12],
            status="running",
            date=date,
            started_at=_now(),
            finished_at=None,
            result=None,
            error=None,
        )
        job = dict(_job)
    # 手动 / 定时都记录最近一次实际启动时间，避免手动刷新后定时紧接着重复跑。
    data_source_config.mark_scheduled_at()
    try:
        threading.Thread(target=_run_refresh, args=(date,), daemon=True).start()
    except BaseException as exc:
        with _job_lock:
            _job.update(status="error", error=f"启动任务失败：{exc}", finished_at=_now())
        _operation_lock.release()
        raise HTTPException(status_code=500, detail=f"启动刷新任务失败：{exc}") from exc
    return {"ok": True, "job": job}


def _run_refresh(date: str) -> None:
    try:
        # DEMO_MODE=1 时不访问外部数据源，改写入示例交易日。
        script = "demo_seed.py" if os.getenv("DEMO_MODE", "").strip() == "1" else "strongest_theme.py"
        completed = subprocess.run(
            [sys.executable, str(BASE_DIR / script), "--date", date],
            cwd=BASE_DIR,
            capture_output=True,
            text=True,
            timeout=REFRESH_TIMEOUT,
        )
        if completed.returncode != 0:
            details = (completed.stderr or completed.stdout).strip().splitlines()
            raise RuntimeError("；".join(details[-6:]) or f"退出码 {completed.returncode}")
        batch = db_store.get_batch(date)
        if batch is None:
            raise RuntimeError(f"刷新进程已结束，但数据库中未找到 {date} 的数据")
        with _job_lock:
            _job.update(
                status="done",
                finished_at=_now(),
                result={
                    "returncode": completed.returncode,
                    "date": date,
                    "stats": batch.get("stats") or {},
                    "output_tail": completed.stdout.strip().splitlines()[-15:],
                },
            )
    except Exception as exc:  # noqa: BLE001 - 任务错误写入状态
        with _job_lock:
            _job.update(status="error", finished_at=_now(), error=str(exc))
    finally:
        _operation_lock.release()


def recompute_themes(date: str) -> dict:
    if not _operation_lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="已有刷新或重算任务在运行，请稍后再试")
    try:
        return _recompute(date)
    finally:
        _operation_lock.release()


def _load_raw(date: str) -> tuple[pd.DataFrame, dict, dict]:
    stocks = db_store.load_stock_rows(date)
    if not stocks:
        raise HTTPException(
            status_code=404,
            detail=f"未找到 {date} 的涨停数据，请先重新获取数据",
        )
    keyword_map = db_store.load_keyword_map(date)
    zt = pd.DataFrame(stocks).sort_values("代码").reset_index(drop=True)
    zt["连板数"] = (
        pd.to_numeric(zt["连板数"], errors="coerce").fillna(1).astype(int)
    )
    zt["炸板次数"] = (
        pd.to_numeric(zt["炸板次数"], errors="coerce").fillna(0).astype(int)
    )
    for column in ("成交额", "流通市值", "封板资金"):
        zt[column] = pd.to_numeric(zt[column], errors="coerce").fillna(0)
    display = {str(row["代码"]): row for row in stocks}
    return zt, keyword_map, display


def _match_rows(zt, keyword_map, stock_hits, role_map, display) -> list:
    rows = []
    for row, hits, source in stock_hits:
        info = st.market_info(display[str(row["代码"])])
        if hits:
            for theme, (heat, matched, src) in hits.items():
                rows.append(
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
            rows.append(
                {
                    **info,
                    "代码": row["代码"],
                    "名称": row["名称"],
                    "连板数": int(row["连板数"]),
                    "题材": "其它",
                    "角色": "其它",
                    "匹配概念": "、".join(concept for concept, _ in kw[:3]),
                    "热度": sum(heat for _, heat in kw),
                    "来源": "其它",
                }
            )
    return rows


def _recompute(date: str) -> dict:
    zt, keyword_map, display = _load_raw(date)
    try:
        raw_aliases, manual, excludes, version = st.load_configs(
            date, include_disabled=True
        )
    except db_store.ConfigError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    flags = db_store.theme_flags(version)
    parents = db_store.load_parents(version)
    aliases, disabled_aliases = st.effective_alias_maps(raw_aliases, parents, flags)
    children = {
        child: parent
        for child, parent in st.active_children(parents, raw_aliases, flags).items()
        if parent in aliases
    }
    # 允许空配置：所有个股归入「其它」，用于清除官方配置后刷新洞察页
    themes = list(aliases)

    # 读时重算只读当日同花顺缓存（不抓取）；无缓存即纯东财。
    ths_map = db_store.load_ths_map(date)
    theme_members, stock_hits, _, _ = st.classify_pool(
        zt, keyword_map, themes, aliases, manual, excludes, disabled_aliases, children,
        ths_map,
    )
    broken_theme_rows = st.build_broken_theme_rows(
        db_store.load_broken_stock_rows(date),
        db_store.load_broken_keyword_map(date),
        themes, aliases, manual, excludes, disabled_aliases, children,
        st.child_alias_map(raw_aliases, children), ths_map,
    )
    mid_amount = float(zt["成交额"].median())
    mid_cap = float(zt["流通市值"].median())
    stats = [st.rollup(theme, theme_members[theme], mid_amount, mid_cap) for theme in themes]
    stats.sort(key=lambda stat: (-stat["score"], -stat["breadth"]))

    role_map = {}
    for stat in stats:
        for name in stat["leaders"]:
            role_map[(stat["theme"], name)] = stat["leader_roles"][name]
        for name in stat["mids"]:
            role_map[(stat["theme"], name)] = "中军"
        for name in stat["followers"]:
            role_map[(stat["theme"], name)] = "跟风"

    history_map = db_store.load_history_map(date)
    yesterday_map = db_store.load_yesterday_map(date)

    ranking_rows = [
        {
            "排名": index,
            "题材": stat["theme"],
            "涨停数": stat["breadth"],
            "连板高度和": stat["height"],
            "最高板": stat["max_board"],
            "合计热度": stat["heat"],
            "评分": round(stat["score"], 2),
            "龙头": st.fmt_leaders(stat["members"], stat["leaders"], stat["leader_roles"]),
            "历史龙头": history_map.get(stat["theme"], "—"),
            "近三日涨停表现": yesterday_map.get(stat["theme"], "—"),
            "中军": st.fmt_members(stat["members"], stat["mids"]),
            "跟风": st.fmt_members(stat["members"], stat["followers"]),
            "成分股": "、".join(
                f"{name}({member['board']}板)"
                for name, member in sorted(
                    stat["members"].items(),
                    key=lambda item: (-item[1]["board"], -item[1]["amount"]),
                )
            )
            or "—",
        }
        for index, stat in enumerate(stats, 1)
    ]

    other_stocks = [row for row, hits, _ in stock_hits if not hits]
    other_count = len(other_stocks)
    other_names = "、".join(
        f"{row['名称']}({row['连板数']}板)"
        for row in sorted(other_stocks, key=lambda row: -int(row["连板数"]))
    )
    if other_count:
        ranking_rows.append(
            {
                "排名": "—",
                "题材": "其它",
                "涨停数": other_count,
                "连板高度和": sum(int(row["连板数"]) for row in other_stocks),
                "最高板": max((int(row["连板数"]) for row in other_stocks), default=0),
                "合计热度": sum(
                    sum(
                        heat
                        for concept, heat in keyword_map.get(row["代码"], [])
                        if not concept_exclusion.is_excluded(concept)
                    )
                    for row in other_stocks
                ),
                "评分": "—",
                "龙头": "—",
                "历史龙头": "—",
                "近三日涨停表现": "—",
                "中军": "—",
                "跟风": "—",
                "成分股": other_names,
            }
        )

    match_rows = sorted(
        _match_rows(zt, keyword_map, stock_hits, role_map, display),
        key=lambda row: (str(row["代码"]), row["题材"]),
    )
    batch = db_store.get_batch(date) or {}
    stats = dict(batch.get("stats") or {})
    stats.update(
        {
            "limit_up_count": int(len(zt)),
            "themes": len(themes),
            "other_count": other_count,
        }
    )
    db_store.replace_derived(
        date, match_rows, ranking_rows, version, stats, broken_theme_rows
    )

    return {
        "ok": True,
        "date": date,
        "config_version": version,
        "themes": len(themes),
        "limit_up_count": int(len(zt)),
        "other_count": other_count,
        "saved": ["指定题材归入", "指定题材排名"],
    }
