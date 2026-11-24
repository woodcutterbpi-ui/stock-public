"""官方 API 地址配置。

public 部署默认通过该地址拉取官方题材配置、申请拉取令牌并上报匿名配置统计；
私有部署由 ``config_telemetry.DEFAULT_OPS_BASE_URL`` 提供同一地址。两者都可用
环境变量 ``TICKFLOW_OPS_BASE_URL`` 覆盖。
"""
from __future__ import annotations

OFFICIAL_API_BASE = "https://api.woodcutter-bpi.site"


def default_base() -> str:
    return OFFICIAL_API_BASE.strip().rstrip("/")
