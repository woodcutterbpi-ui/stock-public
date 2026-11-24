#!/usr/bin/env python3
"""拉取官方题材配置并写入 root。

默认只写 root，不创建/修改任何日期版本；加 `--apply-latest` 会把 root 应用
到最新交易日版本（历史版本仍不可变）。
"""
from __future__ import annotations

import argparse
import os
import sys

import official_config
import stock_config


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="同步官方题材配置（只写 root）")
    parser.add_argument("--url", help="导出地址；默认取官方运营地址 + /api/ops/config-share/export")
    parser.add_argument(
        "--token",
        help="拉取令牌；默认取环境变量 OPS_CONFIG_PULL_TOKEN",
    )
    parser.add_argument("--dry-run", action="store_true", help="只拉取校验并打印计数，不写库")
    parser.add_argument(
        "--apply-latest",
        action="store_true",
        help="写入 root 后应用到最新交易日版本（排名即时生效）",
    )
    args = parser.parse_args(argv)

    if args.token:
        os.environ[official_config.PULL_TOKEN_ENV] = args.token

    try:
        result = official_config.sync_official(args.url, dry_run=args.dry_run)
    except official_config.OfficialConfigError as exc:
        print(f"同步官方配置失败：{exc}")
        return 1

    counts = result["counts"]
    prefix = "校验通过（未写库）" if args.dry_run else "已写入根配置"
    print(
        f"{prefix}：题材 {counts['themes']}、手工 {counts['manual']}、"
        f"排除 {counts['exclude']}、停用 {counts['disabled']}"
    )
    if args.dry_run:
        return 0

    if not args.apply_latest:
        print(
            "根配置只影响没有日期版本的日期；如需最新交易日立即生效，"
            "请加 --apply-latest 或使用管理端「应用到最新交易日」"
        )
        return 0

    try:
        applied = stock_config.apply_root_to_latest()
    except stock_config.HTTPException as exc:
        print(f"应用到最新交易日失败：{exc.detail}")
        return 1
    print(
        f"已应用到最新交易日 {applied['date']}：排名即时生效，"
        "洞察页需再次触发 /api/recompute-themes"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
