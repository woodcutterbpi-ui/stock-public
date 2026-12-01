"""个股 F10 资料：同花顺公司概况/概念题材 + 东财基本资料，按代码缓存。"""
from __future__ import annotations

import math
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from zoneinfo import ZoneInfo

import akshare as ak
import requests
from bs4 import BeautifulSoup

import tickflow_client as tc

TZ = ZoneInfo("Asia/Shanghai")
CACHE_TTL = 3600
UPSTREAM_TIMEOUT = 10
SECTION_TIMEOUT = 15
UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)

_cache: dict[str, tuple[float, dict]] = {}
_cache_lock = threading.Lock()


def _norm(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    text = re.sub(r"\s+", " ", str(value).replace("\xa0", " ")).strip()
    return text or None


def _number(value) -> float | None:
    text = _norm(value)
    if text is None:
        return None
    try:
        number = float(text.replace(",", ""))
    except ValueError:
        return None
    if math.isnan(number) or math.isinf(number):
        return None
    return number


def _ths_page(code: str, page: str, timeout: float | None = None) -> BeautifulSoup:
    response = requests.get(
        f"https://basic.10jqka.com.cn/{code}/{page}.html",
        headers={"User-Agent": UA, "Referer": "https://basic.10jqka.com.cn/"},
        timeout=timeout or UPSTREAM_TIMEOUT,
    )
    response.raise_for_status()
    text = response.content.decode("gbk", errors="replace")
    title = re.search(r"<title>(.*?)</title>", text, re.S)
    if title and "页面不存在" in title.group(1):
        raise ValueError(f"未找到股票 {code} 的 F10 页面")
    return BeautifulSoup(text, "html.parser")


def _fetch_company(code: str) -> dict:
    soup = _ths_page(code, "company")
    fields = {}
    for label_el in soup.select("strong.hltip"):
        label = re.sub(r"[\s：:]", "", label_el.get_text(" ", strip=True))
        if label in fields:
            continue
        value_el = label_el.find_next_sibling("span")
        if value_el is None:
            continue
        value = _norm(value_el.get_text(" ", strip=True))
        if value:
            fields[label] = value
    return {
        "full_name": fields.get("公司名称"),
        "region": fields.get("所属地域"),
        "english_name": fields.get("英文名称"),
        "sw_industry": fields.get("所属申万行业"),
        "former_names": fields.get("曾用名"),
        "website": fields.get("公司网址"),
        "main_business": fields.get("主营业务"),
        "product_names": fields.get("产品名称"),
    }


def _fetch_concepts(code: str, timeout: float | None = None) -> list[dict]:
    soup = _ths_page(code, "concept", timeout=timeout)
    table = soup.find("table", class_="gnContent")
    if table is None:
        return []
    concepts = []
    seen = set()
    for row in table.find_all("tr"):
        name_el = row.find("td", class_="gnName")
        if name_el is None:
            continue
        name = _norm(name_el.get_text(" ", strip=True))
        if not name or name in seen:
            continue
        seen.add(name)
        leaders = [
            _norm(link.get_text(" ", strip=True))
            for link in row.select("a.gnltg")
        ]
        summary_el = row.select_one(".tdContent")
        summary = _norm(summary_el.get_text(" ", strip=True)) if summary_el else None
        detail = None
        next_row = row.find_next_sibling("tr")
        if next_row is not None and "extend_content" in (next_row.get("class") or []):
            detail_el = next_row.select_one(".scrollbar-macosx")
            if detail_el is not None:
                detail = _norm(detail_el.get_text(" ", strip=True))
        concepts.append(
            {
                "name": name,
                "leaders": [leader for leader in leaders if leader],
                "summary": summary,
                "detail": detail or summary,
            }
        )
    return concepts


def _fetch_business(code: str) -> dict:
    frame = ak.stock_zyjs_ths(symbol=code)
    if frame is None or frame.empty:
        return {}
    row = frame.iloc[0]
    return {
        "main": _norm(row.get("主营业务")),
        "product_type": _norm(row.get("产品类型")),
        "product_names": _norm(row.get("产品名称")),
        "scope": _norm(row.get("经营范围")),
    }


def _fetch_profile(code: str) -> dict:
    frame = ak.stock_individual_info_em(symbol=code, timeout=UPSTREAM_TIMEOUT)
    if frame is None or frame.empty:
        return {}
    items = {}
    for _, row in frame.iterrows():
        key = _norm(row.get("item"))
        if not key:
            continue
        items[key] = row.get("value")
    return {
        "name": _norm(items.get("股票简称")),
        "industry": _norm(items.get("行业")),
        "list_date": _norm(items.get("上市时间")),
        "latest_price": _number(items.get("最新")),
        "total_shares": _number(items.get("总股本")),
        "float_shares": _number(items.get("流通股")),
        "total_market_cap": _number(items.get("总市值")),
        "float_market_cap": _number(items.get("流通市值")),
    }


def build_payload(raw_symbol: str) -> dict:
    symbol = tc.normalize_symbol(raw_symbol)
    code = symbol.split(".")[0]

    with _cache_lock:
        cached = _cache.get(code)
    if cached and time.time() - cached[0] < CACHE_TTL:
        return {**cached[1], "cached": True}

    errors: list = []
    pool = ThreadPoolExecutor(max_workers=4)
    try:
        profile_future = pool.submit(_fetch_profile, code)
        company_future = pool.submit(_fetch_company, code)
        business_future = pool.submit(_fetch_business, code)
        concepts_future = pool.submit(_fetch_concepts, code)
        try:
            profile = profile_future.result(timeout=SECTION_TIMEOUT)
        except Exception as exc:  # noqa: BLE001
            errors.append({"section": "profile", "message": str(exc) or type(exc).__name__})
            profile = {}
        try:
            company = company_future.result(timeout=SECTION_TIMEOUT)
        except Exception as exc:  # noqa: BLE001
            errors.append({"section": "company", "message": str(exc) or type(exc).__name__})
            company = {}
        try:
            business = business_future.result(timeout=SECTION_TIMEOUT)
        except Exception as exc:  # noqa: BLE001
            errors.append({"section": "business", "message": str(exc) or type(exc).__name__})
            business = {}
        try:
            concepts = concepts_future.result(timeout=SECTION_TIMEOUT)
        except Exception as exc:  # noqa: BLE001
            errors.append({"section": "concepts", "message": str(exc) or type(exc).__name__})
            concepts = []
    finally:
        pool.shutdown(wait=False)

    def _has_values(section) -> bool:
        if isinstance(section, dict):
            return any(value not in (None, "", [], {}) for value in section.values())
        return bool(section)

    success = sum(
        1 for section in (profile, company, business, concepts) if _has_values(section)
    )
    if not success:
        company_error = next(
            (item["message"] for item in errors if item["section"] == "company"), None
        )
        detail = company_error or "未找到该股票的 F10 数据"
        raise RuntimeError(f"F10 数据源暂不可用：{detail}")

    main = business.get("main") or company.get("main_business")
    product_names = business.get("product_names") or company.get("product_names")
    payload = {
        "symbol": symbol,
        "code": code,
        "name": profile.get("name") or company.get("full_name") or symbol,
        "source": {
            "profile": "eastmoney",
            "company": "ths",
            "business": "ths",
            "concepts": "ths",
        },
        "fetched_at": datetime.now(TZ).isoformat(timespec="seconds"),
        "profile": {
            "full_name": company.get("full_name"),
            "english_name": company.get("english_name"),
            "region": company.get("region"),
            "former_names": company.get("former_names"),
            "website": company.get("website"),
            "sw_industry": company.get("sw_industry"),
            "industry": profile.get("industry"),
            "list_date": profile.get("list_date"),
            "latest_price": profile.get("latest_price"),
            "total_shares": profile.get("total_shares"),
            "float_shares": profile.get("float_shares"),
            "total_market_cap": profile.get("total_market_cap"),
            "float_market_cap": profile.get("float_market_cap"),
        },
        "business": {
            "main": main,
            "product_type": business.get("product_type"),
            "product_names": product_names,
            "scope": business.get("scope"),
        },
        "concepts": concepts,
        "errors": errors,
        "cached": False,
    }
    with _cache_lock:
        _cache[code] = (time.time(), payload)
    return payload
