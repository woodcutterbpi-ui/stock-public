#!/usr/bin/env python3
"""题材强度采集开关与周期配置。"""
import argparse

import db_store
import intraday


def show_status() -> None:
    state = intraday.state_payload()
    today = intraday.now_sh().strftime("%Y%m%d")
    latest_date = db_store.latest_intraday_trade_date()
    latest_ts = db_store.latest_intraday_snapshot_ts(today)
    count = db_store.intraday_snapshot_count(today)

    print(f"采集开关：{'开启' if state['enabled'] else '关闭'}")
    print(f"采集周期：{state['interval']} 秒")
    print(f"今日快照：{count} 个")
    if latest_ts:
        print(f"今日最后有效快照：{latest_ts.strftime('%Y-%m-%d %H:%M:%S')}")
    else:
        print("今日最后有效快照：—")
    print(f"最近有数据的交易日：{latest_date or '—'}")


def main() -> None:
    parser = argparse.ArgumentParser(description="题材强度采集控制")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("on", help="开启采集")
    sub.add_parser("off", help="关闭采集")
    sub.add_parser("status", help="查看状态")
    interval = sub.add_parser("interval", help="设置采集周期（30–300 秒，30 的倍数）")
    interval.add_argument("seconds", type=int)
    args = parser.parse_args()

    if args.action == "status":
        show_status()
        return
    if args.action == "on":
        intraday.set_collection_enabled(True)
        print("已开启题材强度采集")
    elif args.action == "off":
        intraday.set_collection_enabled(False)
        print("已关闭题材强度采集")
    else:
        try:
            intraday.set_collection_interval(args.seconds)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        print(f"采集周期已设置为 {intraday.collection_interval()} 秒")


if __name__ == "__main__":
    main()
