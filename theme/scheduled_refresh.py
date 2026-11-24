#!/usr/bin/env python3
"""交易日定时拉取当日题材数据：盘中每 15 秒一次（09:26–15:01）。

时点由 theme-refresh.timer 提供；不带 --date 视为定时调用，会跳过午间休市并
在 TickFlow 降级时由 API 收敛到每 15 分钟一次。定时调用失败不在此进程内重试
（15 秒后下一轮会再触发），上一轮尚未结束时直接跳过；交易日历按日缓存在
临时目录，避免每个 tick 都请求 Sina。
"""
import argparse
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, time as dtime
from pathlib import Path
from zoneinfo import ZoneInfo

BASE_DIR = Path(__file__).resolve().parent
TZ = ZoneInfo("Asia/Shanghai")
DEFAULT_API_BASE = "http://127.0.0.1:8000"
RETRY_DELAY = 120
POLL_INTERVAL = 3
JOB_TIMEOUT = 600
REQUEST_TIMEOUT = 20
SESSION_WINDOWS = ((dtime(9, 26), dtime(11, 31)), (dtime(13, 0), dtime(15, 1)))
CALENDAR_CACHE = Path(tempfile.gettempdir()) / "stock-theme-trade-calendar.json"
CALENDAR_TTL = 12 * 3600


def log(message):
    print(f"[{datetime.now(TZ):%Y-%m-%d %H:%M:%S}] {message}", flush=True)


class FatalError(Exception):
    """配置或权限错误，重试没有意义。"""


class RetryableError(Exception):
    """本次拉取失败，可以重试。"""


def _calendar_cache_get(date):
    try:
        data = json.loads(CALENDAR_CACHE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if data.get("date") != date:
        return None
    if time.time() - float(data.get("at") or 0) > CALENDAR_TTL:
        return None
    value = data.get("trading")
    return value if isinstance(value, bool) else None


def _calendar_cache_put(date, trading) -> None:
    payload = {"date": date, "trading": trading, "at": time.time()}
    try:
        CALENDAR_CACHE.write_text(json.dumps(payload), encoding="utf-8")
    except OSError:
        pass


def is_trading_day(date):
    cached = _calendar_cache_get(date)
    if cached is not None:
        return cached
    try:
        import akshare as ak
        import pandas as pd
    except Exception as exc:  # noqa: BLE001 - 日历不可用时不应误跳过
        log(f"WARN 交易日历依赖不可用（{exc}），按交易日继续")
        return None
    try:
        calendar = ak.tool_trade_date_hist_sina()
        days = set(pd.to_datetime(calendar["trade_date"]).dt.strftime("%Y%m%d"))
        trading = date in days
        _calendar_cache_put(date, trading)
        return trading
    except Exception as exc:  # noqa: BLE001
        log(f"WARN 获取交易日历失败（{exc}），按交易日继续")
        return None


def request_json(method, url, token=None, body=None, timeout=REQUEST_TIMEOUT):
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["X-Service-Token"] = token
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            detail = json.loads(raw).get("detail") or raw
        except (ValueError, AttributeError):
            detail = raw
        message = f"HTTP {exc.code}：{detail}"
        if exc.code in (401, 403):
            raise FatalError(message) from exc
        raise RetryableError(message) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RetryableError(f"接口请求失败：{exc}") from exc


def poll_job(api_base, job_id, token=None):
    deadline = time.monotonic() + JOB_TIMEOUT
    while time.monotonic() < deadline:
        payload = request_json(
            "GET", f"{api_base}/api/refresh-data", token=token
        )
        job = payload.get("job") or {}
        status = job.get("status")
        if job.get("id") != job_id:
            raise RetryableError(
                f"任务状态已被覆盖（期望 {job_id}，实际 {job.get('id')}）"
            )
        if status == "done":
            return job
        if status in ("error", "idle", None):
            raise RetryableError(job.get("error") or f"任务状态异常：{status}")
        time.sleep(POLL_INTERVAL)
    raise RetryableError(f"等待任务完成超时（{JOB_TIMEOUT} 秒）")


def in_session(now: dtime) -> bool:
    return any(start <= now <= end for start, end in SESSION_WINDOWS)


def refresh_once(api_base, date, token, scheduled=False):
    query = f"date={date}" + ("&scheduled=1" if scheduled else "")
    try:
        payload = request_json(
            "POST", f"{api_base}/api/refresh-data?{query}", token=token
        )
    except RetryableError as exc:
        # 15 秒节奏下上一轮可能还没跑完，撞上 409 只需跳过本轮
        if "HTTP 409" in str(exc):
            return {"skipped": True, "reason": "上一轮刷新仍在运行"}
        raise
    if payload.get("skipped"):
        return {"skipped": True, "reason": payload.get("reason") or "本次刷新被跳过"}
    job = payload.get("job") or {}
    job_id = job.get("id")
    if not job_id:
        raise RetryableError("接口未返回任务 id")

    final = poll_job(api_base, job_id, token)
    if final.get("date") != date:
        raise RetryableError(f"任务日期不符（{final.get('date')}）")

    result = final.get("result") or {}
    if result.get("date") != date:
        raise RetryableError("任务完成但未返回写入的交易日")
    stats = result.get("stats") or {}
    if not stats.get("limit_up_count"):
        raise RetryableError(f"任务完成但 {date} 的涨停数据为空")
    return final


def _loop_interval() -> float:
    """套餐批次间隔（热更新）；读取失败回退 6 秒。"""
    try:
        import data_source_config

        value = data_source_config.limits(fresh=True).get("batch_interval_seconds")
        return max(0.2, float(value)) if value else 6.0
    except Exception as exc:  # noqa: BLE001 - 配置抖动回退现状
        log(f"WARN 读取套餐批次间隔失败，回退 6 秒：{exc}")
        return 6.0


def loop_mode(api_base, token, dry_run=False, force=False):
    """常驻循环：按套餐批次间隔发起刷新，交易时段外每 15 秒探活。"""
    while True:
        now = datetime.now(TZ)
        date = now.strftime("%Y%m%d")
        if not in_session(now.time()):
            log(f"{now:%H:%M:%S} 不在交易时段，15 秒后重试")
            if dry_run:
                return 0
            time.sleep(15)
            continue
        interval = _loop_interval()
        started = time.monotonic()
        ok = True
        try:
            if not force and is_trading_day(date) is False:
                log(f"{date} 不是交易日，等待下一轮")
            else:
                final = refresh_once(api_base, date, token, scheduled=True)
                if final.get("skipped"):
                    log(f"跳过本次刷新：{final.get('reason')}")
                else:
                    log(f"拉取成功：任务 {final.get('id')}，日期 {date}")
        except FatalError as exc:
            ok = False
            log(f"ERROR {exc}（等待下一轮）")
        except Exception as exc:  # noqa: BLE001 - 循环模式不在进程内重试
            ok = False
            log(f"WARN 本轮失败：{exc}")
        elapsed = time.monotonic() - started
        effective = max(interval, elapsed)
        log(f"配置间隔 {interval:.1f}s / 本轮耗时 {elapsed:.1f}s / 有效节奏 {effective:.1f}s")
        if dry_run:
            return 0
        if ok:
            time.sleep(max(0.2, interval - elapsed))
        else:
            time.sleep(min(max(interval, 5.0), 60.0))


def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--date", help="目标日期 YYYYMMDD，默认当天（Asia/Shanghai）")
    group.add_argument(
        "--loop", action="store_true", help="常驻循环，按套餐批次间隔刷新（systemd）"
    )
    parser.add_argument("--api-base", default=DEFAULT_API_BASE)
    parser.add_argument("--force", action="store_true", help="跳过交易日判断")
    parser.add_argument("--dry-run", action="store_true", help="只检查参数，不提交任务")
    args = parser.parse_args()

    api_base = args.api_base.rstrip("/")
    if args.loop:
        token = (os.getenv("SERVICE_TOKEN") or "").strip()
        if not token:
            log("ERROR 未配置 SERVICE_TOKEN")
            return 2
        log(f"常驻循环模式，接口 {api_base}")
        return loop_mode(api_base, token, dry_run=args.dry_run, force=args.force)

    now = datetime.now(TZ)
    date = args.date or now.strftime("%Y%m%d")
    if not re.fullmatch(r"\d{8}", date):
        log(f"ERROR 日期格式应为 YYYYMMDD：{date}")
        return 2
    scheduled = args.date is None
    if scheduled and not in_session(now.time()):
        log(f"{now:%H:%M:%S} 不在交易时段，跳过")
        return 0
    log(f"目标日期 {date}，接口 {api_base}")

    if args.force:
        log("已指定 --force，跳过交易日判断")
    else:
        trading = is_trading_day(date)
        if trading is False:
            log(f"{date} 不是交易日，跳过")
            return 0
        if trading is True:
            log(f"{date} 是交易日")

    if args.dry_run:
        log("dry-run：不提交任务")
        return 0

    token = (os.getenv("SERVICE_TOKEN") or "").strip()
    if not token:
        log("ERROR 未配置 SERVICE_TOKEN")
        return 2

    for attempt in (1, 2):
        log(f"第 {attempt}/2 次拉取开始")
        try:
            final = refresh_once(api_base, date, token, scheduled=scheduled)
            if final.get("skipped"):
                log(f"跳过本次刷新：{final.get('reason')}")
                return 0
            log(f"拉取成功：任务 {final.get('id')}，日期 {date}")
            return 0
        except FatalError as exc:
            log(f"ERROR {exc}（不重试）")
            return 2
        except RetryableError as exc:
            log(f"第 {attempt} 次失败：{exc}")
        except Exception as exc:  # noqa: BLE001 - 未预期异常同样进入重试
            log(f"第 {attempt} 次异常：{exc}")
        if attempt == 1:
            if scheduled:
                log("定时轮次失败，等待下一次定时触发")
                return 1
            log(f"{RETRY_DELAY} 秒后重试")
            time.sleep(RETRY_DELAY)

    log("ERROR 两次拉取均失败")
    return 1


if __name__ == "__main__":
    sys.exit(main())
