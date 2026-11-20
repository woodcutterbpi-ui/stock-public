"""从东方财富核心题材接口推导题材的相关标签（别名）。

东财 RPT_F10_CORETHEME_BOARDTYPE 报表同时提供：
- 按板块名查询成员股；
- 按股票代码查询该股票的全部板块及排名。

取成员股的板块排名后，保留比该题材更细的相邻板块（如 贵金属 -> 黄金/白银），
再补充名称包含题材核心词的板块（如 机器人概念 -> 人形机器人）。
网络或解析失败只返回题材名本身并给出警告，不影响新增题材。
"""
import gzip
import json
import math
import re
import time
import urllib.parse
import urllib.request
from collections import Counter

REPORT_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
REPORT_NAME = "RPT_F10_CORETHEME_BOARDTYPE"
REPORT_COLUMNS = "SECURITY_CODE,BOARD_NAME,BOARD_RANK"
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120 Safari/537.36"
)
REFERER = "https://data.eastmoney.com/"

MEMBER_PAGE_SIZE = 500
BOARD_PAGE_SIZE = 1000
MAX_MEMBER_PAGES = 3
MAX_BOARD_PAGES = 2
MAX_SEEDS = 30
MAX_ALIASES = 10
MAX_ALIAS_LENGTH = 64
REQUEST_TIMEOUT = 5.0
TOTAL_TIMEOUT = 12.0

_NOISE_EXACT = frozenset(
    {
        "融资融券", "沪股通", "深股通", "富时罗素", "标准普尔", "MSCI中国",
        "深成500", "中证500", "上证180_", "HS300_", "创业板综", "创业成份",
        "央视50_", "机构重仓", "基金减仓", "基金增持", "社保新进", "社保重仓",
        "私募新进", "QFII重仓", "小盘股", "中盘股", "大盘股", "小盘成长",
        "中盘成长", "大盘成长", "小盘价值", "中盘价值", "大盘价值", "行业龙头",
        "周期股", "连续亏损", "破净股", "破增发价股", "昨日高振幅", "昨日涨停",
        "昨日连板", "昨日触板", "昨日高换手", "央国企改革", "贬值受益",
        "西部大开发", "一带一路", "深圳特区", "注册制次新股", "次新股",
        "专精特新",
    }
)
_REGION_NAMES = frozenset(
    "内蒙古 北京 上海 天津 重庆 河北 山西 辽宁 吉林 黑龙江 江苏 浙江 安徽 "
    "福建 江西 山东 河南 湖北 湖南 广东 广西 海南 四川 贵州 云南 西藏 "
    "陕西 甘肃 青海 宁夏 新疆 深圳 厦门 宁波 青岛 大连 苏州 无锡 杭州 "
    "南京 武汉 成都 西安 合肥 雄安 粤港澳 长三角 珠三角".split()
)
_NOISE_PATTERN = re.compile(r"(\d{4}.*(预增|预减|扭亏|年报|中报|季报)|^昨日)")
_ROMAN_TAIL = re.compile(r"[ⅠⅡⅢⅣⅤ]$")
_CORE_SUFFIX = re.compile(r"(概念|板块|指数|行业)$")
_MEMBER_CODE = re.compile(r"^\d{6}$")


def discover_aliases(theme: str) -> tuple[list[str], list[str]]:
    """返回 (aliases, warnings)，aliases 首项固定为题材名。"""
    warnings: list[str] = []
    safe = re.sub(r'["\\\x00-\x1f]', "", theme).strip()
    if not safe:
        return [theme], ["题材名含无法查询的字符，未自动补充标签"]
    if safe != theme:
        warnings.append("题材名含特殊字符，东财查询可能不完整")

    deadline = time.monotonic() + TOTAL_TIMEOUT
    try:
        members = _fetch_members(safe, deadline)
    except Exception as exc:  # noqa: BLE001 - 外部接口，统一降级
        return [theme], warnings + [f"东财题材成员查询失败：{_short_error(exc)}"]
    if not members:
        return [theme], warnings + [f"东财未收录题材「{theme}」，未自动补充标签"]

    sample = _sample(members, MAX_SEEDS)
    try:
        rows = _fetch_boards(sample, deadline)
    except Exception as exc:  # noqa: BLE001 - 外部接口，统一降级
        return [theme], warnings + [f"东财板块标签查询失败：{_short_error(exc)}"]

    aliases = _derive(theme, sample, rows)
    if len(aliases) == 1:
        warnings.append(f"未从东财找到「{theme}」的相关标签")
    return aliases, warnings


def _request(params: dict, deadline: float) -> tuple[list, int]:
    remaining = deadline - time.monotonic()
    if remaining <= 0.2:
        raise TimeoutError("查询超时")
    url = REPORT_URL + "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Referer": REFERER}
    )
    with urllib.request.urlopen(request, timeout=min(REQUEST_TIMEOUT, remaining)) as resp:
        raw = resp.read()
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    payload = json.loads(raw.decode("utf-8-sig"))
    result = payload.get("result") or {}
    return result.get("data") or [], int(result.get("pages") or 0)


def _fetch_rows(filter_text: str, page_size: int, max_pages: int, deadline: float) -> list:
    rows: list = []
    for page in range(1, max_pages + 1):
        if deadline - time.monotonic() <= 0.2:
            break
        data, pages = _request(
            {
                "reportName": REPORT_NAME,
                "columns": REPORT_COLUMNS,
                "filter": filter_text,
                "pageNumber": page,
                "pageSize": page_size,
            },
            deadline,
        )
        rows.extend(data)
        if page >= pages:
            break
    return rows


def _fetch_members(theme: str, deadline: float) -> list[str]:
    rows = _fetch_rows(
        f'(BOARD_NAME="{theme}")', MEMBER_PAGE_SIZE, MAX_MEMBER_PAGES, deadline
    )
    codes = {
        str(row.get("SECURITY_CODE") or "")
        for row in rows
        if _MEMBER_CODE.fullmatch(str(row.get("SECURITY_CODE") or ""))
    }
    return sorted(codes)


def _fetch_boards(codes: list[str], deadline: float) -> list:
    if not codes:
        return []
    listed = ",".join(f'"{code}"' for code in codes)
    return _fetch_rows(
        f"(SECURITY_CODE in ({listed}))", BOARD_PAGE_SIZE, MAX_BOARD_PAGES, deadline
    )


def _sample(values: list[str], limit: int) -> list[str]:
    if len(values) <= limit:
        return values
    step = len(values) / limit
    return [values[min(int(index * step), len(values) - 1)] for index in range(limit)]


def _rank(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 99


def _is_noise(name: str) -> bool:
    if name in _NOISE_EXACT or name in _REGION_NAMES:
        return True
    if name.endswith("板块") or _ROMAN_TAIL.search(name):
        return True
    return bool(_NOISE_PATTERN.search(name))


def _derive(theme: str, sample: list[str], rows: list) -> list[str]:
    per_stock: dict[str, dict[str, int]] = {code: {} for code in sample}
    for row in rows:
        code = str(row.get("SECURITY_CODE") or "")
        if code not in per_stock:
            continue
        name = str(row.get("BOARD_NAME") or "").strip()
        if not name:
            continue
        rank = _rank(row.get("BOARD_RANK"))
        current = per_stock[code].get(name)
        per_stock[code][name] = rank if current is None else min(current, rank)

    counts: Counter = Counter()
    min_rank: dict[str, int] = {}
    rank1: Counter = Counter()
    for boards in per_stock.values():
        for name, rank in boards.items():
            counts[name] += 1
            min_rank[name] = min(min_rank.get(name, 99), rank)
        primary = [name for name, rank in boards.items() if rank == 1]
        if primary:
            rank1[primary[0]] += 1

    theme_ranks = Counter(
        boards[theme] for boards in per_stock.values() if theme in boards
    )
    theme_rank = theme_ranks.most_common(1)[0][0] if theme_ranks else None
    ranked_stocks = sum(1 for boards in per_stock.values() if any(r == 1 for r in boards.values()))
    industry = False
    if rank1 and ranked_stocks:
        top_count = rank1.most_common(1)[0][1]
        industry = top_count / ranked_stocks >= 0.7

    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    core = _CORE_SUFFIX.sub("", theme).strip()
    aliases = [theme]
    seen = {theme.casefold()}

    def add(name: str) -> None:
        name = name.strip()
        if not name or len(name) > MAX_ALIAS_LENGTH or len(aliases) >= MAX_ALIASES:
            return
        key = name.casefold()
        if key in seen or _is_noise(name):
            return
        seen.add(key)
        aliases.append(name)

    if industry and theme_rank is not None:
        need = max(2, math.ceil(0.1 * len(sample)))
        for name, count in ordered:
            if count < need:
                continue
            rank = min_rank.get(name, 99)
            if theme_rank < rank <= theme_rank + 2:
                add(name)

    if core:
        for name, count in ordered:
            if count >= 2 and core.casefold() in name.casefold():
                add(name)

    for base in list(aliases[1:]):
        for name, count in ordered:
            if count >= 2 and base.casefold() in name.casefold():
                add(name)

    return aliases


def _short_error(exc: Exception) -> str:
    text = str(exc).strip() or exc.__class__.__name__
    return text if len(text) <= 120 else text[:117] + "..."
