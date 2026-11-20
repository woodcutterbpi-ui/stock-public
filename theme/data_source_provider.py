"""数据源 Provider 抽象：把业务模块与具体 SDK 解耦。

v1 只有 TickFlow；新增数据源时实现同一组方法并在 `_PROVIDERS` 注册即可，
业务模块只依赖 `get_active()`，不直接导入 `tickflow_client` 的具体实现。
"""
from __future__ import annotations

from typing import Callable, Protocol

import tickflow_client as tc


class DataSourceProvider(Protocol):
    name: str

    def fetch_quotes(self, codes) -> dict: ...
    def fetch_daily(self, symbol: str, count: int = 250, adjust: str = "forward") -> dict: ...
    def fetch_minute_batch(self, codes, period: str = "5m", count: int = 60) -> dict: ...
    def fetch_intraday(self, symbol: str, period: str = "1m", count: int | None = None) -> dict: ...
    def fetch_instruments(self, codes) -> dict: ...
    def fetch_instrument(self, symbol: str) -> dict: ...
    def fetch_quote(self, symbol: str) -> dict: ...
    def fetch_klines_range(
        self,
        symbol: str,
        period: str = "1d",
        start_time: int | None = None,
        end_time: int | None = None,
        count: int = 1000,
        adjust: str = "none",
    ) -> dict: ...
    def probe(self, api_key: str | None = None) -> dict: ...


class TickflowProvider:
    """TickFlow SDK 的薄包装，不复制业务逻辑。"""

    name = "tickflow"

    def fetch_quotes(self, codes) -> dict:
        return tc.fetch_quotes(codes)

    def fetch_daily(self, symbol: str, count: int = 250, adjust: str = "forward") -> dict:
        return tc.fetch_daily(symbol, count=count, adjust=adjust)

    def fetch_minute_batch(self, codes, period: str = "5m", count: int = 60) -> dict:
        return tc.fetch_intraday_series_batch(codes, period=period, count=count)

    def fetch_intraday(self, symbol: str, period: str = "1m", count: int | None = None) -> dict:
        return tc.fetch_intraday(symbol, period=period, count=count)

    def fetch_instruments(self, codes) -> dict:
        return tc.fetch_instruments(codes)

    def fetch_instrument(self, symbol: str) -> dict:
        return tc.fetch_instrument(symbol)

    def fetch_quote(self, symbol: str) -> dict:
        return tc.fetch_quote(symbol)

    def fetch_klines_range(
        self,
        symbol: str,
        period: str = "1d",
        start_time: int | None = None,
        end_time: int | None = None,
        count: int = 1000,
        adjust: str = "none",
    ) -> dict:
        return tc.fetch_klines_range(
            symbol,
            period=period,
            start_time=start_time,
            end_time=end_time,
            count=count,
            adjust=adjust,
        )

    def probe(self, api_key: str | None = None) -> dict:
        return tc.probe_capabilities(api_key)


_PROVIDERS: dict[str, Callable[[], DataSourceProvider]] = {
    "tickflow": TickflowProvider,
}


def get_active() -> DataSourceProvider:
    """按当前生效数据源返回实现；未知源或初始化失败回退 TickFlow。"""
    try:
        import data_source_config

        name = data_source_config.effective_source()
    except Exception:  # noqa: BLE001 - 配置不可读时回退默认源
        name = "tickflow"
    factory = _PROVIDERS.get(name) or _PROVIDERS["tickflow"]
    return factory()
