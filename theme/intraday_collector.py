#!/usr/bin/env python3
"""盘中题材强度采集进程。

常驻运行时每 15 秒读一次开关与采集周期；开关关闭时不发起任何东财请求。
采集周期 30–300 秒，默认 60 秒，快照时间对齐到周期边界。
"""
import argparse
import fcntl
import json
import logging
import os
import socket
import time
from datetime import datetime, time as dtime, timedelta
from pathlib import Path

import akshare as ak
import pandas as pd

import intraday

LOCK_PATH = "/tmp/theme-intraday.lock"
SWITCH_POLL_SECONDS = 15
IDLE_SLEEP_SECONDS = 60

log = logging.getLogger("intraday.collector")


class TradeCalendar:
    """交易日判断；日历接口不可用时退化为按东财池子探测。"""

    def __init__(self):
        self._day = None
        self._days = None
        self._attempted = False

    def _reset(self, day) -> None:
        if self._day != day:
            self._day = day
            self._days = None
            self._attempted = False

    def _load(self) -> None:
        if self._attempted:
            return
        self._attempted = True
        try:
            calendar = ak.tool_trade_date_hist_sina()
            self._days = set(
                pd.to_datetime(calendar["trade_date"]).dt.strftime("%Y%m%d")
            )
        except Exception as exc:  # noqa: BLE001 - 网络失败时退化探测
            log.warning("交易日历获取失败，按行情池探测：%s", exc)
            self._days = None

    @property
    def known(self) -> bool:
        return self._days is not None

    def is_trade_day(self, day) -> bool:
        key = day.strftime("%Y%m%d")
        self._reset(day)
        self._load()
        if self._days is None:
            return True
        return key in self._days


def acquire_lock():
    handle = open(LOCK_PATH, "w", encoding="utf-8")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        handle.close()
        raise SystemExit(f"已有采集进程在运行（锁 {LOCK_PATH}）") from exc
    handle.write(str(os.getpid()))
    handle.flush()
    return handle


def sleep_seconds(seconds: float) -> None:
    time.sleep(max(0.2, seconds))


def seconds_until_next_day(now: datetime) -> float:
    tomorrow = (now + timedelta(days=1)).replace(
        hour=9, minute=25, second=0, microsecond=0
    )
    return (tomorrow - now).total_seconds()


def sleep_until_next_day(now: datetime) -> None:
    remaining = seconds_until_next_day(now)
    while remaining > 0:
        chunk = min(remaining, IDLE_SLEEP_SECONDS)
        time.sleep(chunk)
        remaining -= chunk


def collect_once(force: bool = False) -> dict:
    try:
        result = intraday.run_snapshot(force=force)
    except Exception as exc:  # noqa: BLE001 - 单轮失败不退出
        log.exception("采集失败：%s", exc)
        return {"error": str(exc)}
    if result.get("saved"):
        log.info(
            "快照 %s 涨停 %d 炸板 %d 题材 %d 用时 %dms",
            intraday.now_sh().strftime("%H:%M:%S"),
            result["limit_up"],
            result["broken"],
            result["themes"],
            result["used_ms"],
        )
    elif result.get("partial"):
        log.warning("快照跳过：涨停池异常（%d 只）", result["limit_up"])
    elif result.get("empty"):
        log.warning("快照跳过：涨停池为空")
    return result


def run_loop() -> None:
    calendar = TradeCalendar()
    enabled = False
    interval = intraday.collection_interval()
    last_switch = 0.0
    last_ts = None
    empty_streak = 0
    cleanup_date = None

    log.info("采集进程启动，开关=%s 周期=%ss", enabled, interval)
    while True:
        now_monotonic = time.monotonic()
        now = intraday.now_sh()
        today = now.strftime("%Y%m%d")
        if cleanup_date != today:
            cleanup_date = today
            intraday.cleanup_old(now)

        token = intraday.pending_collection_request()
        if token:
            intraday.clear_collection_request(token)
            log.info("收到手动采集请求 %s", token)
            result = collect_once(force=True)
            empty_streak = 0
            if result.get("saved"):
                last_ts = intraday.align_ts(now, intraday.collection_interval())
            sleep_seconds(1)
            continue

        if last_switch == 0 or now_monotonic - last_switch >= SWITCH_POLL_SECONDS:
            new_enabled = intraday.collection_enabled()
            interval = intraday.collection_interval()
            if new_enabled != enabled or last_switch == 0:
                log.info(
                    "采集开关：%s｜周期：%ss",
                    "开启" if new_enabled else "关闭",
                    interval,
                )
            enabled = new_enabled
            last_switch = now_monotonic

        if not enabled:
            last_ts = None
            empty_streak = 0
            sleep_seconds(SWITCH_POLL_SECONDS)
            continue

        if not calendar.is_trade_day(now.date()):
            last_ts = None
            empty_streak = 0
            sleep_seconds(IDLE_SLEEP_SECONDS)
            continue

        if not intraday.in_window(now):
            last_ts = None
            empty_streak = 0
            sleep_seconds(min(IDLE_SLEEP_SECONDS, SWITCH_POLL_SECONDS))
            continue

        aligned = intraday.align_ts(now, interval)
        if aligned != last_ts:
            result = collect_once()
            last_ts = aligned
            if result.get("empty") and now.time() >= dtime(9, 35):
                empty_streak += 1
            else:
                empty_streak = 0
            if empty_streak >= 3 and not calendar.known:
                log.warning("连续空池，判定今天无行情，休眠到次日")
                sleep_until_next_day(now)
                empty_streak = 0
                last_ts = None
                continue
        sleep_seconds(1)


def parse_snapshot(trade_date: str, text: str | None) -> datetime:
    text = (text or "15:00:00").strip()
    digits = text.replace(":", "")
    if len(digits) == 6:
        parsed = datetime.strptime(trade_date + digits, "%Y%m%d%H%M%S")
    elif len(digits) == 4:
        parsed = datetime.strptime(trade_date + digits, "%Y%m%d%H%M")
    else:
        raise SystemExit("--snapshot 格式应为 HH:MM 或 HH:MM:SS")
    return parsed.replace(tzinfo=intraday.TZ)


def load_fixture(path: str):
    payload = json.loads(Path(path).read_text(encoding="utf-8"))

    def frame(key, limit_up):
        return intraday.normalize_pool(pd.DataFrame(payload.get(key) or []), limit_up)

    return frame("zt", True), frame("zb", False), frame("prev", False)


def run_fixture(args) -> None:
    trade_date = args.date or intraday.now_sh().strftime("%Y%m%d")
    now = parse_snapshot(trade_date, args.snapshot)
    interval = intraday.collection_interval()
    snapshot_ts = intraday.align_ts(now, interval)
    zt, zb, prev = load_fixture(args.fixture)
    result = intraday.process_pools(
        zt, zb, prev, trade_date, snapshot_ts, now, force=True
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description="盘中题材强度采集")
    parser.add_argument("--loop", action="store_true", help="常驻采集")
    parser.add_argument("--once", action="store_true", help="立即采集一次")
    parser.add_argument("--force", action="store_true", help="忽略采集开关")
    parser.add_argument("--fixture", help="用 JSON 响应回放（离线测试）")
    parser.add_argument("--replay", action="store_true", help="用历史收盘池回放")
    parser.add_argument("--date", help="交易日 YYYYMMDD")
    parser.add_argument("--snapshot", help="快照时间 HH:MM[:SS]")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    socket.setdefaulttimeout(15)

    if args.fixture:
        run_fixture(args)
        return
    if args.replay:
        if not args.date:
            raise SystemExit("--replay 需要 --date YYYYMMDD")
        result = intraday.run_replay(args.date)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    if args.once:
        result = collect_once(force=args.force)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return

    lock = acquire_lock()
    try:
        run_loop()
    finally:
        lock.close()


if __name__ == "__main__":
    main()
