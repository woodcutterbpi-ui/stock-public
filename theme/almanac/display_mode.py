#!/usr/bin/env python3
"""切换站点展示模式：calendar = 今日历，insight = 题材洞察（默认）。"""
import argparse

from core import read_mode, write_mode

LABELS = {
    "calendar": "今日历",
    "insight": "题材洞察（默认）",
}


def show_status() -> None:
    print(f"当前：{LABELS[read_mode()]}")


def main() -> None:
    parser = argparse.ArgumentParser(description="切换站点展示模式")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("calendar", help="展示今日历")
    sub.add_parser("insight", help="展示题材洞察页（默认）")
    sub.add_parser("status", help="查看当前状态")
    args = parser.parse_args()

    if args.action == "status":
        show_status()
        return
    write_mode(args.action)
    print(f"已切换：{LABELS[args.action]}")


if __name__ == "__main__":
    main()
