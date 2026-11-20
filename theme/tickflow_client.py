"""TickFlow 行情客户端（只读，供个股日内分时页使用）。

API Key 只从数据源配置（加密落库，管理端录入）读取，绝不写入日志或响应；
Key 变化时按 sha256 重建单例，无需重启进程。
"""
from __future__ import annotations

import hashlib
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

PERIODS = {"1m", "5m", "15m", "30m", "60m"}
PROBE_TIMEOUT = 5.0

_client = None
_client_key_hash = None
_client_lock = threading.Lock()


class TickflowError(Exception):
    status = 503
    code = "tickflow_error"


class TickflowNotConfigured(TickflowError):
    code = "not_configured"


class TickflowAuthError(TickflowError):
    status = 503
    code = "auth_failed"


class TickflowPermissionError(TickflowError):
    status = 503
    code = "permission_denied"


class TickflowRateLimit(TickflowError):
    status = 429
    code = "rate_limited"


class TickflowNotFound(TickflowError):
    status = 404
    code = "not_found"


class TickflowTimeout(TickflowError):
    status = 504
    code = "timeout"


class TickflowUpstreamError(TickflowError):
    status = 502
    code = "upstream_error"


def normalize_symbol(raw: str) -> str:
    text = str(raw or "").strip().upper()
    match = re.fullmatch(r"(\d{6})(?:\.(SH|SZ|BJ))?", text)
    if not match:
        raise ValueError("symbol 需为 6 位 A 股代码，可带 .SH/.SZ/.BJ")
    code, suffix = match.group(1), match.group(2)
    if suffix:
        return f"{code}.{suffix}"
    if code.startswith("920") or code[0] in {"4", "8"}:
        suffix = "BJ"
    elif code[0] in {"6", "9"}:
        suffix = "SH"
    elif code[0] in {"0", "2", "3"}:
        suffix = "SZ"
    else:
        suffix = "BJ"
    return f"{code}.{suffix}"


def validate_period(period: str) -> str:
    value = str(period or "1m").strip()
    if value not in PERIODS:
        raise ValueError("period 需为 1m/5m/15m/30m/60m")
    return value


def _effective_key() -> str | None:
    try:
        import data_source_config

        return data_source_config.effective_api_key() or None
    except Exception:  # noqa: BLE001 - 配置不可读时视为未配置 Key
        return None


def get_client():
    global _client, _client_key_hash
    key = _effective_key()
    if not key:
        raise TickflowNotConfigured("未配置数据源 API Key（请在管理端「数据源配置」中填写）")
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    if _client is not None and _client_key_hash == digest:
        return _client
    with _client_lock:
        if _client is not None and _client_key_hash == digest:
            return _client
        try:
            from tickflow import TickFlow
        except ImportError as exc:  # pragma: no cover - 环境缺失时给出明确提示
            raise TickflowNotConfigured("TickFlow SDK 未安装（pip install tickflow）") from exc
        try:
            _client = TickFlow(api_key=key, timeout=10.0, max_retries=1)
        except ValueError as exc:
            raise TickflowNotConfigured(str(exc)) from exc
        _client_key_hash = digest
        return _client


_REDACT_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_\-]{4,}"),
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]+"),
    re.compile(r"(?i)(api[_-]?key\s*[=:]\s*)[A-Za-z0-9._\-]+"),
)


def _redact(text) -> str:
    """移除错误文本中可能出现的 Key 片段，避免写入日志/响应。"""
    value = str(text)
    value = _REDACT_PATTERNS[0].sub("***", value)
    value = _REDACT_PATTERNS[1].sub(r"\1***", value)
    value = _REDACT_PATTERNS[2].sub(r"\1***", value)
    return value


def _translate_error(exc: Exception) -> TickflowError:
    import tickflow as tf

    message = _redact(exc)
    if isinstance(exc, tf.AuthenticationError):
        return TickflowAuthError(message)
    if isinstance(exc, tf.PermissionError):
        return TickflowPermissionError(message)
    if isinstance(exc, tf.RateLimitError):
        return TickflowRateLimit(message)
    if isinstance(exc, tf.NotFoundError):
        return TickflowNotFound(message)
    if isinstance(exc, tf.TimeoutError):
        return TickflowTimeout(message)
    if isinstance(exc, tf.ConnectionError):
        return TickflowUpstreamError(message)
    if isinstance(exc, tf.BadRequestError):
        return TickflowNotFound(message)
    if isinstance(exc, tf.APIError):
        return TickflowUpstreamError(message)
    return TickflowUpstreamError(message)


def fetch_intraday(symbol: str, period: str = "1m", count: int | None = None) -> dict:
    client = get_client()
    kwargs = {"period": period}
    if count is not None:
        kwargs["count"] = count
    try:
        return client.klines.intraday(symbol, **kwargs)
    except TickflowError:
        raise
    except Exception as exc:  # noqa: BLE001 - 统一转换为业务错误
        raise _translate_error(exc) from exc


def _symbol_map(codes) -> dict:
    """归一化代码并保留原始文本：{symbol: 原始代码}。"""
    symbol_to_code = {}
    for code in codes:
        text = str(code or "").strip()
        if not text:
            continue
        try:
            symbol_to_code[normalize_symbol(text)] = text
        except ValueError:
            continue
    return symbol_to_code


def fetch_intraday_series_batch(
    codes, period: str = "5m", count: int = 60
) -> dict:
    """批量分钟序列，返回 {原始代码: columnar bars}。

    优先走 minute_kline 的批量 K 线（Pro 起可用，单批 100 只）；套餐没有
    分钟 K 线时回退到 intraday_batch。返回值可能包含前几个交易日，调用方
    按最后一根 bar 的日期过滤。
    """
    client = get_client()
    symbol_to_code = _symbol_map(codes)
    if not symbol_to_code:
        return {}
    symbols = list(symbol_to_code)
    try:
        data = client.klines.batch(
            symbols, period=period, count=count, adjust="none"
        )
    except TickflowError:
        raise
    except Exception as exc:  # noqa: BLE001 - 统一转换为业务错误
        translated = _translate_error(exc)
        if not isinstance(translated, TickflowPermissionError):
            raise translated from exc
        try:
            data = client.klines.intraday_batch(
                symbols, period=period, count=count
            )
        except TickflowError:
            raise
        except Exception as retry_exc:  # noqa: BLE001
            raise _translate_error(retry_exc) from retry_exc
    result = {}
    for symbol, code in symbol_to_code.items():
        bars = data.get(symbol)
        if bars is None:
            bars = data.get(symbol.split(".")[0])
        if isinstance(bars, dict):
            result[code] = bars
    return result


def _quote_batch() -> int:
    """实时行情 POST 单批上限，按套餐动态钳制到 1–100。"""
    try:
        import data_source_config

        value = int(data_source_config.limits().get("quote_batch") or 100)
    except Exception:  # noqa: BLE001 - 配置不可读时保持保守批量
        value = 100
    return max(1, min(100, value))


def fetch_quotes(codes) -> dict:
    """批量行情快照，返回 {原始代码: quote}；缺失的代码不出现在结果里。

    使用 POST 批量接口（get_by_symbols），单批 100 只；部分批次失败时保留
    成功批次，只有全部失败才抛错。
    """
    client = get_client()
    symbol_to_code = _symbol_map(codes)
    if not symbol_to_code:
        return {}

    symbols = list(symbol_to_code)
    batch = _quote_batch()
    result = {}
    first_error = None
    for start in range(0, len(symbols), batch):
        chunk = symbols[start : start + batch]
        try:
            quotes = client.quotes.get_by_symbols(chunk)
        except TickflowError as exc:
            first_error = first_error or exc
            continue
        except Exception as exc:  # noqa: BLE001 - 统一转换为业务错误
            first_error = first_error or _translate_error(exc)
            continue

        chunk_quotes = [quote for quote in (quotes or []) if isinstance(quote, dict)]
        mapped = {}
        for quote in chunk_quotes:
            symbol = str(quote.get("symbol") or "").strip().upper()
            code = symbol_to_code.get(symbol)
            if code is None:
                ext_code = str((quote.get("ext") or {}).get("code") or "").strip()
                if ext_code:
                    code = next(
                        (
                            original
                            for candidate, original in symbol_to_code.items()
                            if candidate.split(".")[0] == ext_code
                        ),
                        None,
                    )
            if code is not None:
                mapped[code] = quote
        if not mapped and len(chunk_quotes) == len(chunk):
            # 上游未给 symbol 字段时按请求顺序兜底
            for symbol, quote in zip(chunk, chunk_quotes):
                mapped[symbol_to_code[symbol]] = quote
        result.update(mapped)

    if first_error is not None and not result:
        raise first_error
    return result


def fetch_instruments(codes) -> dict:
    """批量基础资料，返回 {原始代码: instrument}；缺失的代码不出现在结果里。

    上游 instruments 接口支持一次最多 1000 个 symbol，这里一次 POST 取回，
    供自选页读取 ext.float_shares（流通股本）计算流通市值。
    """
    client = get_client()
    symbol_to_code = _symbol_map(codes)
    if not symbol_to_code:
        return {}
    try:
        rows = client.instruments.batch(list(symbol_to_code))
    except TickflowError:
        raise
    except Exception as exc:  # noqa: BLE001 - 统一转换为业务错误
        raise _translate_error(exc) from exc

    result = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        symbol = str(row.get("symbol") or "").strip().upper()
        code = symbol_to_code.get(symbol)
        if code is None:
            ext_code = str(row.get("code") or "").strip()
            if ext_code:
                code = next(
                    (
                        original
                        for candidate, original in symbol_to_code.items()
                        if candidate.split(".")[0] == ext_code
                    ),
                    None,
                )
        if code is not None:
            result[code] = row
    return result


def fetch_intraday_batch(codes, period: str = "1m", count: int = 1) -> dict:
    """批量取最新分时收盘价，返回 {6 位代码: float|None}。

    SDK 每 100 个标的自动拆批；单个请求即可覆盖当日涨停/炸板/历史龙头全集。
    """
    symbol_to_code = _symbol_map(codes)
    series = fetch_intraday_series_batch(codes, period, count)
    result = {code: None for code in symbol_to_code.values()}
    for code, bars in series.items():
        closes = bars.get("close") or []
        latest = closes[-1] if closes else None
        try:
            result[code] = float(latest) if latest is not None else None
        except (TypeError, ValueError):
            result[code] = None
    return result


def fetch_daily(symbol: str, count: int = 250, adjust: str = "forward") -> dict:
    client = get_client()
    try:
        return client.klines.get(symbol, period="1d", count=count, adjust=adjust)
    except TickflowError:
        raise
    except Exception as exc:  # noqa: BLE001 - 统一转换为业务错误
        raise _translate_error(exc) from exc


def fetch_klines_range(
    symbol: str,
    period: str = "1d",
    start_time: int | None = None,
    end_time: int | None = None,
    count: int = 1000,
    adjust: str = "none",
) -> dict:
    """按毫秒时间戳区间取 K 线，供历史分时与昨收参考。"""
    client = get_client()
    try:
        return client.klines.get(
            symbol,
            period=period,
            count=count,
            start_time=start_time,
            end_time=end_time,
            adjust=adjust,
        )
    except TickflowError:
        raise
    except Exception as exc:  # noqa: BLE001 - 统一转换为业务错误
        raise _translate_error(exc) from exc


def fetch_instrument(symbol: str) -> dict:
    client = get_client()
    try:
        return client.instruments.get(symbol)
    except TickflowError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise _translate_error(exc) from exc


def fetch_quote(symbol: str) -> dict:
    client = get_client()
    try:
        quotes = client.quotes.get(symbols=[symbol])
    except TickflowError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise _translate_error(exc) from exc
    return quotes[0] if quotes else {}


# ------------------------------------------------------------ capability probe
_PROBE_CALLS = {
    "realtime_quote": lambda client: client.quotes.get(symbols=["600000.SH"]),
    "daily_kline": lambda client: client.klines.get("600000.SH", period="1d", count=2),
    "minute_kline": lambda client: client.klines.get("600000.SH", period="5m", count=2),
    "intraday": lambda client: client.klines.intraday("600000.SH", period="1m", count=2),
    "intraday_batch": lambda client: client.klines.intraday_batch(
        ["600000.SH", "000001.SZ"], period="1m", count=1
    ),
    "market_depth": lambda client: client.depth.get("600000.SH"),
    "ex_factors": lambda client: client.klines.ex_factors(["600000.SH"]),
    "financial_data": lambda client: client.financials.metrics(
        ["600000.SH"], latest=True
    ),
}

# 无法通过探针确认的能力：作为「未确认」登记，不参与不匹配判定。
_UNTESTED = {
    "websocket_quote": "not_tested",
    "premium_route": "unknown",
}


def _probe_status(exc: Exception) -> str:
    try:
        translated = _translate_error(exc)
    except Exception:  # noqa: BLE001 - SDK 异常类型不可用
        return "error"
    if isinstance(translated, TickflowAuthError):
        return "auth_failed"
    if isinstance(translated, TickflowPermissionError):
        return "permission_denied"
    if isinstance(translated, TickflowRateLimit):
        return "rate_limited"
    if isinstance(translated, TickflowTimeout):
        return "timeout"
    return "error"


def probe_capabilities(api_key: str | None = None) -> dict:
    """并发探测 API Key 的实际能力，返回归一化状态；不写库、不打印 Key。

    单个探针失败只记录状态；auth_failed 时短路（其余标记为 auth_failed）。
    总预算约 10 秒（6 个并发，单探针 5 秒超时）。
    """
    key = (api_key or "").strip() or _effective_key()
    checked_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if not key:
        return {
            "ok": False,
            "checked_at": checked_at,
            "capabilities": {},
            "error": "未配置 API Key",
            "mismatches": [],
        }
    try:
        from tickflow import TickFlow
    except ImportError:
        return {
            "ok": False,
            "checked_at": checked_at,
            "capabilities": {},
            "error": "TickFlow SDK 未安装（pip install tickflow）",
            "mismatches": [],
        }
    try:
        client = TickFlow(api_key=key, timeout=PROBE_TIMEOUT, max_retries=0)
    except Exception as exc:  # noqa: BLE001 - 构造失败按鉴权失败处理
        return {
            "ok": False,
            "checked_at": checked_at,
            "capabilities": {},
            "error": _redact(exc),
            "mismatches": [],
        }

    capabilities = dict(_UNTESTED)
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {
            feature: pool.submit(call, client) for feature, call in _PROBE_CALLS.items()
        }
        for feature, future in futures.items():
            try:
                future.result(timeout=PROBE_TIMEOUT + 3)
                capabilities[feature] = "ok"
            except Exception as exc:  # noqa: BLE001 - 单个探针失败只记录状态
                capabilities[feature] = _probe_status(exc)

    if "auth_failed" in capabilities.values():
        capabilities = {feature: "auth_failed" for feature in capabilities}
        return {
            "ok": False,
            "checked_at": checked_at,
            "capabilities": capabilities,
            "error": "API Key 无效或已过期",
            "mismatches": [],
        }

    return {
        "ok": True,
        "checked_at": checked_at,
        "capabilities": capabilities,
        "error": None,
        "mismatches": [],
    }
