"""今日历数据：公历、农历、节气、干支与建除十二神。"""
import re
import sys
from datetime import date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

_THEME_DIR = Path(__file__).resolve().parent.parent
if str(_THEME_DIR) not in sys.path:
    sys.path.insert(0, str(_THEME_DIR))

import db_store

MODE_KEY = "display_mode"
MODES = {"calendar", "insight"}
TZ = ZoneInfo("Asia/Shanghai")

WEEKDAYS = ["一", "二", "三", "四", "五", "六", "日"]

ZHI_SHEN = ["建", "除", "满", "平", "定", "执", "破", "危", "成", "收", "开", "闭"]

ZHI_SHEN_ADVICE = {
    "建": "今日天时主‘立始’。万象更新，宜开张布局、立志谋远；忌因循观望。",
    "除": "今日天时主‘涤除’。尘埃尽扫，宜除旧布新、祛病解厄；忌姑息迁延。",
    "满": "今日天时主‘充盈’。气数圆足，宜庆贺纳福、盘点收成；忌贪多冒进。",
    "平": "今日天时主‘平常’。气机持平，宜守常修整、按部就班；忌妄动求奇。",
    "定": "今日天时主‘安定’。根基已固，宜定盟立约、安床置业；忌反复无常。",
    "执": "今日天时主‘把持’。气场凝聚，宜坚守原则、固本培元；忌轻易动摇。",
    "破": "今日天时主‘破散’。气冲力竭，宜拆解旧物、疗伤祛疾；忌缔约远行。",
    "危": "今日天时主‘危疑’。气机悬而未决，宜审时度势、谨言慎行；忌登高涉险。",
    "成": "今日天时主‘成就’。气数圆满，宜庆功立约、开市纳吉；忌半途而废。",
    "收": "今日天时主‘收敛’。气机归藏，宜纳财收账、修仓蓄势；忌张扬外露。",
    "开": "今日天时主‘开辟’。气门洞开，宜开市动土、求医出行；忌故步自封。",
    "闭": "今日天时主‘闭藏’。气机内守，宜静养修整、守成封仓；忌开张远行。",
}


def read_mode() -> str:
    """读取展示模式；缺失、损坏或数据库不可用时回退到题材洞察。"""
    try:
        mode = db_store.get_setting(MODE_KEY)
    except db_store.ConfigError:
        return "insight"
    return mode if mode in MODES else "insight"


def write_mode(mode: str) -> None:
    if mode not in MODES:
        raise ValueError(f"未知展示模式: {mode}")
    db_store.set_setting(MODE_KEY, mode)


def parse_date(raw: str | None) -> date:
    text = (raw or "").strip()
    if not text:
        return datetime.now(TZ).date()
    if not re.fullmatch(r"\d{8}", text):
        raise ValueError("date 格式应为 YYYYMMDD")
    try:
        return datetime.strptime(text, "%Y%m%d").date()
    except ValueError as exc:
        raise ValueError("日期不存在，请检查 YYYYMMDD") from exc


def _term(jieqi) -> dict:
    return {"name": jieqi.getName(), "date": jieqi.getSolar().toYmd().replace("-", "")}


def build_calendar(target: date) -> dict:
    from lunar_python import Lunar  # 延迟导入：缺少依赖时不影响题材接口

    # 取当日 23:59:59：节气当天按“整日”进入新月/新年，与建除十二神的口径一致
    lunar = Lunar.fromDate(datetime.combine(target, time(23, 59, 59)))
    month_text = lunar.getMonthInChinese()
    day_text = lunar.getDayInChinese()
    is_leap = lunar.getMonth() < 0

    year_gz = lunar.getYearInGanZhiExact()
    month_gz = lunar.getMonthInGanZhiExact()
    day_gz = lunar.getDayInGanZhi()

    today_term = lunar.getJieQi()
    current_term = (
        {"name": today_term, "date": target.strftime("%Y%m%d")}
        if today_term
        else _term(lunar.getPrevJieQi(True))
    )

    zhi = lunar.getZhiXing()
    return {
        "date": target.strftime("%Y%m%d"),
        "gregorian": {
            "text": f"{target.year}年{target.month}月{target.day}日",
            "weekday": f"星期{WEEKDAYS[target.weekday()]}",
        },
        "lunar": {
            "text": f"{month_text}月{day_text}",
            "month": month_text,
            "day": day_text,
            "leap": is_leap,
        },
        "ganzhi": {
            "year": year_gz,
            "month": month_gz,
            "day": day_gz,
            "text": f"{year_gz}年 {month_gz}月 {day_gz}日",
        },
        "solar_term": {
            "current": current_term,
            "next": _term(lunar.getNextJieQi(True)),
        },
        "zhi_shen": {
            "current": zhi,
            "text": f"{zhi}日",
            "index": ZHI_SHEN.index(zhi),
            "advice": ZHI_SHEN_ADVICE.get(zhi, ""),
            "all": list(ZHI_SHEN),
        },
    }
