"""个股日K与东财口径筹码分布的响应组装。"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from zoneinfo import ZoneInfo

import chip_model
import data_source_provider
import tickflow_client as tc

TZ = ZoneInfo("Asia/Shanghai")
DEFAULT_COUNT = 250
CHIP_WINDOW = 210
SNAPSHOT_DAYS = 120


def _bar_date(ts: int) -> str:
    return datetime.fromtimestamp(ts / 1000, TZ).strftime("%Y%m%d")


def build_daily_payload(
    raw_symbol: str,
    count: int = DEFAULT_COUNT,
    include_chips: bool = True,
) -> dict:
    symbol = tc.normalize_symbol(raw_symbol)
    count = max(30, min(500, int(count)))

    with ThreadPoolExecutor(max_workers=3) as pool:
        provider = data_source_provider.get_active()
        bars_future = pool.submit(provider.fetch_daily, symbol, count, "forward")
        instrument_future = pool.submit(provider.fetch_instrument, symbol)
        quote_future = pool.submit(provider.fetch_quote, symbol)
        bars = bars_future.result()
        try:
            instrument = instrument_future.result() or {}
        except Exception:  # noqa: BLE001 - 流通股本缺失只影响筹码
            instrument = {}
        try:
            quote = quote_future.result() or {}
        except Exception:  # noqa: BLE001 - 实时快照缺失不阻断日K
            quote = {}

    timestamps = list(bars.get("timestamp") or [])
    if not timestamps:
        raise tc.TickflowNotFound(f"{symbol} 暂无日K数据")

    def series(key: str) -> list:
        values = list(bars.get(key) or [])
        return values[: len(timestamps)]

    opens = [float(value) for value in series("open")]
    highs = [float(value) for value in series("high")]
    lows = [float(value) for value in series("low")]
    closes = [float(value) for value in series("close")]
    volumes = [int(value or 0) for value in series("volume")]
    amounts = [round(float(value or 0), 2) for value in series("amount")]
    dates = [_bar_date(ts) for ts in timestamps]

    size = min(len(dates), len(opens), len(highs), len(lows), len(closes), len(volumes), len(amounts))
    dates, opens, highs, lows, closes = dates[-size:], opens[-size:], highs[-size:], lows[-size:], closes[-size:]
    volumes, amounts = volumes[-size:], amounts[-size:]

    ext = instrument.get("ext") or {} if isinstance(instrument, dict) else {}
    float_shares = None
    try:
        raw_shares = ext.get("float_shares")
        if raw_shares is not None and float(raw_shares) > 0:
            float_shares = float(raw_shares)
    except (TypeError, ValueError):
        float_shares = None

    changes = []
    turnovers = []
    for index in range(size):
        if index == 0:
            changes.append(None)
        else:
            base = closes[index - 1]
            changes.append(round((closes[index] / base - 1) * 100, 4) if base else None)
        if float_shares:
            turnovers.append(round(volumes[index] * 100 / float_shares * 100, 4))
        else:
            turnovers.append(None)

    quote_ext = quote.get("ext") or {}
    name = quote_ext.get("name") or (instrument.get("name") if isinstance(instrument, dict) else None) or symbol
    current_price = quote.get("last_price")
    if current_price is None:
        current_price = closes[-1] if closes else None
    float_market_cap = None
    if float_shares and current_price is not None:
        float_market_cap = round(float(float_shares) * float(current_price), 2)
    quote_turnover = quote_ext.get("turnover_rate")
    try:
        current_turnover = round(float(quote_turnover) * 100, 4) if quote_turnover is not None else turnovers[-1]
    except (TypeError, ValueError):
        current_turnover = turnovers[-1]

    chips = None
    chips_error = None
    if include_chips:
        if not float_shares:
            chips_error = "缺少流通股本，无法计算东财口径筹码分布"
        else:
            rows = [
                {
                    "date": dates[index],
                    "open": opens[index],
                    "high": highs[index],
                    "low": lows[index],
                    "close": closes[index],
                    "turnover": turnovers[index] or 0.0,
                }
                for index in range(size)
            ]
            series_payload = chip_model.compute_chip_series(
                rows,
                window=CHIP_WINDOW,
                snapshot_days=min(SNAPSHOT_DAYS, size),
            )
            if series_payload.get("latest"):
                chips = series_payload
            else:
                chips_error = "暂无足够日K数据计算筹码分布"

    now = datetime.now(TZ)
    return {
        "symbol": symbol,
        "code": symbol.split(".")[0],
        "name": name,
        "date": dates[-1] if dates else None,
        "source": "tickflow",
        "adjust": "forward",
        "fetched_at": now.isoformat(timespec="seconds"),
        "float_shares": float_shares,
        "float_market_cap": float_market_cap,
        "current_price": round(float(current_price), 3) if current_price is not None else None,
        "turnover_rate": current_turnover,
        "kline": {
            "dates": dates,
            "open": [round(value, 3) for value in opens],
            "high": [round(value, 3) for value in highs],
            "low": [round(value, 3) for value in lows],
            "close": [round(value, 3) for value in closes],
            "volume": volumes,
            "amount": amounts,
            "change_pct": changes,
            "turnover": turnovers,
        },
        "chips": chips,
        "chips_error": chips_error,
    }
