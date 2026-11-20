"""筹码分布近似模型。

按日换手率衰减历史筹码，再把当日成交量按 low→均价→high 的三角分布
叠加到价格网格上；每个快照都按「当日为止的全部成交量」重算价格网格。
这是一个独立实现的近似模型，不保证与任何第三方软件的数值一致。
"""
from __future__ import annotations

import math

FACTOR = 150
WINDOW = 210


def _cost_by_chip(xdata: list[float], total: float, price_min: float, step: float, ratio: float) -> float:
    target = total * ratio
    accumulated = 0.0
    for index, value in enumerate(xdata):
        if accumulated + value > target:
            return price_min + index * step
        accumulated += value
    return price_min + (len(xdata) - 1) * step


def _percent_range(xdata: list[float], total: float, price_min: float, step: float, percent: float) -> dict:
    if total <= 0:
        return {"low": round(price_min, 2), "high": round(price_min, 2), "concentration": 0.0}
    low = _cost_by_chip(xdata, total, price_min, step, (1.0 - percent) / 2.0)
    high = _cost_by_chip(xdata, total, price_min, step, (1.0 + percent) / 2.0)
    concentration = 0.0 if (low + high) == 0 else (high - low) / (high + low)
    return {
        "low": round(low, 2),
        "high": round(high, 2),
        "concentration": round(concentration, 4),
    }


def _snapshot(bar: dict, xdata: list[float], price_min: float, step: float) -> dict:
    total = sum(xdata)
    close = float(bar["close"])
    if total <= 0:
        profit_share = 0.0
        avg_cost = round(close, 2)
        shares = [0.0] * len(xdata)
    else:
        profit = 0.0
        for index, value in enumerate(xdata):
            if close >= price_min + index * step:
                profit += value
        profit_share = profit / total
        avg_cost = round(_cost_by_chip(xdata, total, price_min, step, 0.5), 2)
        shares = [round(value / total, 5) for value in xdata]
    return {
        "date": str(bar["date"]),
        "close": round(close, 3),
        "avg_cost": avg_cost,
        "profit_share": round(profit_share, 4),
        "cost_70": _percent_range(xdata, total, price_min, step, 0.7),
        "cost_90": _percent_range(xdata, total, price_min, step, 0.9),
        "grid": {"low": round(price_min, 3), "step": round(step, 4), "count": len(xdata)},
        "shares": shares,
    }


def _chips_at(rows: list[dict], index: int, price_min: float, step: float, size: int) -> list[float]:
    xdata = [0.0] * size
    for bar in rows[: index + 1]:
        high = float(bar["high"])
        low = float(bar["low"])
        open_price = float(bar["open"])
        close = float(bar["close"])
        turnover = float(bar.get("turnover") or 0.0)
        rate = min(1.0, max(0.0, turnover / 100.0))
        if rate > 0:
            decay = 1.0 - rate
            xdata = [value * decay for value in xdata]

        avg = (open_price + close + high + low) / 4.0
        if rate > 0:
            if high == low:
                slot = min(size - 1, max(0, int(math.floor((avg - price_min) / step))))
                xdata[slot] += (size - 1) * rate / 2.0
            else:
                upper = min(size - 1, max(0, int(math.floor((high - price_min) / step))))
                lower = min(size - 1, max(0, int(math.ceil((low - price_min) / step))))
                weight = 2.0 / (high - low)
                for slot in range(lower, upper + 1):
                    price = price_min + slot * step
                    if price <= avg:
                        if abs(avg - low) < 1e-8:
                            xdata[slot] += weight * rate
                        else:
                            xdata[slot] += (price - low) / (avg - low) * weight * rate
                    else:
                        if abs(high - avg) < 1e-8:
                            xdata[slot] += weight * rate
                        else:
                            xdata[slot] += (high - price) / (high - avg) * weight * rate
    return xdata


def compute_chip_series(
    bars: list[dict],
    factor: int = FACTOR,
    window: int = WINDOW,
    snapshot_days: int = 120,
) -> dict:
    """逐日计算筹码，返回最后若干交易日的快照。

    bars 需按日期升序，含 date/open/high/low/close/turnover（换手率，百分数）。
    """
    rows = list(bars or [])[-max(2, int(window)):]
    if not rows:
        return {"mode": "eastmoney_cyq", "factor": factor, "window": window, "history": [], "latest": None}

    size = max(2, int(factor))
    snapshot_days = max(1, int(snapshot_days))

    prefix_min = []
    prefix_max = []
    running_min = None
    running_max = None
    for bar in rows:
        low = float(bar["low"])
        high = float(bar["high"])
        running_min = low if running_min is None else min(running_min, low)
        running_max = high if running_max is None else max(running_max, high)
        prefix_min.append(running_min)
        prefix_max.append(running_max)

    history = []
    start = max(0, len(rows) - snapshot_days)
    for index in range(start, len(rows)):
        price_min = prefix_min[index]
        step = max(0.01, (prefix_max[index] - price_min) / (size - 1))
        xdata = _chips_at(rows, index, price_min, step, size)
        history.append(_snapshot(rows[index], xdata, price_min, step))

    return {
        "mode": "eastmoney_cyq",
        "factor": size,
        "window": window,
        "history": history,
        "latest": history[-1] if history else None,
    }
