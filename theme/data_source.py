"""数据源状态与 TickFlow 推荐配置（兼容旧接口）。

实际实现已迁移到 `data_source_config`（DB 配置 + 环境变量回退）；本模块保留
`status()` 供既有调用方使用，绝不返回 API Key 本身。
"""
from __future__ import annotations

from typing import Any

import data_source_config


def status() -> dict[str, Any]:
    return data_source_config.public_status()
