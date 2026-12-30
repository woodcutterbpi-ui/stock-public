"""MySQL access layer for configs, daily batches, sentiment, and app settings.

No foreign keys: callers use `transaction()` and rewrite related rows together.
Column names are English; public read helpers return the original Chinese-key
dicts so the API contract does not change.
"""
import json
import os
import re
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import pymysql

BASE_DIR = Path(__file__).resolve().parent
# 兼容旧部署：/etc 下的环境文件仍是最后一个候选。
ENV_FILE = "/etc/stock-theme-db.env"
_ENV_CANDIDATES = (
    BASE_DIR.parent / ".env",
    BASE_DIR / ".env",
    Path(ENV_FILE),
)
_ENV_LOADED = False

BROKEN_TABLES = (
    "daily_broken_stock",
    "daily_broken_concept",
    "daily_theme_broken_stock",
)

DAILY_TABLES = (
    "daily_stock",
    "daily_stock_concept",
    *BROKEN_TABLES,
    "daily_stock_theme",
    "daily_theme_ranking",
    "daily_theme_history",
    "daily_theme_yesterday",
)


class ConfigError(Exception):
    """配置版本不存在或数据库不可用。"""


def _load_env_file(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


def _load_env() -> None:
    """进程环境优先；缺失时依次读取仓库 .env、theme/.env、/etc 旧配置。"""
    global _ENV_LOADED
    if _ENV_LOADED:
        return
    required = ("STOCK_DB_HOST", "STOCK_DB_NAME", "STOCK_DB_USER", "STOCK_DB_PASSWORD")
    if not all(os.getenv(key) for key in required):
        for candidate in _ENV_CANDIDATES:
            _load_env_file(candidate)
    _ENV_LOADED = True


def connection(autocommit: bool = True) -> pymysql.Connection:
    _load_env()
    missing = [
        key
        for key in ("STOCK_DB_HOST", "STOCK_DB_NAME", "STOCK_DB_USER", "STOCK_DB_PASSWORD")
        if not os.getenv(key)
    ]
    if missing:
        raise ConfigError(f"缺少数据库环境变量：{'、'.join(missing)}")
    return pymysql.connect(
        host=os.environ["STOCK_DB_HOST"],
        port=int(os.environ.get("STOCK_DB_PORT", "3306")),
        user=os.environ["STOCK_DB_USER"],
        password=os.environ["STOCK_DB_PASSWORD"],
        database=os.environ["STOCK_DB_NAME"],
        charset="utf8mb4",
        autocommit=autocommit,
    )


@contextmanager
def transaction():
    conn = connection(autocommit=False)
    cur = conn.cursor(pymysql.cursors.DictCursor)
    try:
        yield cur
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


@contextmanager
def _dict_cursor():
    conn = connection()
    cur = conn.cursor(pymysql.cursors.DictCursor)
    try:
        yield cur
    finally:
        cur.close()
        conn.close()


def _read(sql, params=()):
    with _dict_cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def _read_one(sql, params=()):
    rows = _read(sql, params)
    return rows[0] if rows else None


# ------------------------------------------------------------------ config
def _json_list(value) -> list:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(item).strip() for item in value]
    try:
        data = json.loads(value)
    except (TypeError, ValueError):
        return []
    if isinstance(data, str):
        data = [data]
    return [str(item).strip() for item in data if str(item).strip()]


def _alias_map(cur, version: str) -> dict:
    if version == "root":
        cur.execute(
            "SELECT theme, aliases FROM root_theme_alias "
            "ORDER BY theme_order, theme"
        )
    else:
        cur.execute(
            "SELECT theme, aliases FROM theme_alias WHERE version_id = %s "
            "ORDER BY theme_order, theme",
            (version,),
        )
    return {row["theme"]: _json_list(row["aliases"]) for row in cur.fetchall()}


def _parent_map_cur(cur, version: str) -> dict:
    """子板块 → 父板块。parent 为 NULL 表示一级题材。"""
    if version == "root":
        cur.execute(
            "SELECT theme, parent FROM root_theme_alias "
            "WHERE parent IS NOT NULL ORDER BY theme_order, theme"
        )
    else:
        cur.execute(
            "SELECT theme, parent FROM theme_alias "
            "WHERE version_id = %s AND parent IS NOT NULL ORDER BY theme_order, theme",
            (version,),
        )
    return {row["theme"]: row["parent"] for row in cur.fetchall()}


def load_parents(version: str) -> dict:
    with _dict_cursor() as cur:
        return _parent_map_cur(cur, version)


def load_root_parents() -> dict:
    return load_parents("root")


def _flag_map(cur, version: str) -> dict:
    if version == "root":
        cur.execute("SELECT theme, enabled FROM root_theme_flag")
    else:
        cur.execute(
            "SELECT theme, enabled FROM theme_flag WHERE version_id = %s", (version,)
        )
    return {row["theme"]: bool(row["enabled"]) for row in cur.fetchall()}


def theme_flags(version: str) -> dict:
    with _dict_cursor() as cur:
        return _flag_map(cur, version)


def flags_for_date(date: str) -> dict:
    with _dict_cursor() as cur:
        return _flag_map(cur, resolve_version_cur(cur, date))


def disabled_themes(date: str) -> set:
    return {theme for theme, enabled in flags_for_date(date).items() if not enabled}


def copy_version_flags(cur, source: str, target: str) -> None:
    if source == "root":
        cur.execute("SELECT theme, enabled FROM root_theme_flag")
    else:
        cur.execute(
            "SELECT theme, enabled FROM theme_flag WHERE version_id = %s", (source,)
        )
    rows = cur.fetchall()
    if not rows:
        return
    if target == "root":
        cur.executemany(
            "INSERT INTO root_theme_flag (theme, enabled) VALUES (%s, %s) "
            "ON DUPLICATE KEY UPDATE enabled = VALUES(enabled)",
            [(row["theme"], row["enabled"]) for row in rows],
        )
    else:
        cur.executemany(
            "INSERT INTO theme_flag (version_id, theme, enabled) VALUES (%s, %s, %s) "
            "ON DUPLICATE KEY UPDATE enabled = VALUES(enabled)",
            [(target, row["theme"], row["enabled"]) for row in rows],
        )


def replace_version_flags(cur, source: str, target: str) -> None:
    """用源版本的停用行整体替换目标版本 flags；缺行即启用，避免残留旧停用题材。"""
    if source == "root":
        cur.execute("SELECT theme FROM root_theme_flag WHERE enabled = 0")
    else:
        cur.execute(
            "SELECT theme FROM theme_flag WHERE version_id = %s AND enabled = 0",
            (source,),
        )
    themes = [row["theme"] for row in cur.fetchall()]
    if target == "root":
        cur.execute("DELETE FROM root_theme_flag")
        if themes:
            cur.executemany(
                "INSERT INTO root_theme_flag (theme, enabled) VALUES (%s, 0)",
                [(theme,) for theme in themes],
            )
    else:
        cur.execute("DELETE FROM theme_flag WHERE version_id = %s", (target,))
        if themes:
            cur.executemany(
                "INSERT INTO theme_flag (version_id, theme, enabled) "
                "VALUES (%s, %s, 0)",
                [(target, theme) for theme in themes],
            )


def replace_root_flags(cur, disabled) -> None:
    """整体重写 root 停用行；缺行即启用。"""
    cur.execute("DELETE FROM root_theme_flag")
    rows = [(str(theme),) for theme in disabled if str(theme or "").strip()]
    if rows:
        cur.executemany(
            "INSERT INTO root_theme_flag (theme, enabled) VALUES (%s, 0)", rows
        )


def _upsert_flag(cur, version: str, theme: str, enabled: bool) -> None:
    if version == "root":
        cur.execute(
            "INSERT INTO root_theme_flag (theme, enabled) VALUES (%s, %s) "
            "ON DUPLICATE KEY UPDATE enabled = VALUES(enabled)",
            (theme, int(enabled)),
        )
    else:
        cur.execute(
            "INSERT INTO theme_flag (version_id, theme, enabled) VALUES (%s, %s, %s) "
            "ON DUPLICATE KEY UPDATE enabled = VALUES(enabled)",
            (version, theme, int(enabled)),
        )


def theme_exists_in(cur, version: str, theme: str) -> bool:
    if version == "root":
        cur.execute(
            "SELECT 1 AS ok FROM root_theme_alias WHERE theme = %s LIMIT 1", (theme,)
        )
    else:
        cur.execute(
            "SELECT 1 AS ok FROM theme_alias WHERE version_id = %s AND theme = %s LIMIT 1",
            (version, theme),
        )
    return cur.fetchone() is not None


def add_theme(cur, version: str, theme: str, aliases: list, enabled: bool = True,
              parent: str | None = None) -> None:
    if version == "root":
        cur.execute("SELECT COALESCE(MAX(theme_order), -1) AS m FROM root_theme_alias")
    else:
        cur.execute(
            "SELECT COALESCE(MAX(theme_order), -1) AS m FROM theme_alias "
            "WHERE version_id = %s",
            (version,),
        )
    theme_order = int(cur.fetchone()["m"]) + 1
    values = list(dict.fromkeys(alias for alias in aliases if alias))
    if not values:
        values = [theme]
    payload = json.dumps(values, ensure_ascii=False)
    if version == "root":
        cur.execute(
            "INSERT INTO root_theme_alias (theme, parent, aliases, theme_order) "
            "VALUES (%s, %s, %s, %s)",
            (theme, parent, payload, theme_order),
        )
    else:
        cur.execute(
            "INSERT INTO theme_alias "
            "(version_id, theme, parent, aliases, theme_order) "
            "VALUES (%s, %s, %s, %s, %s)",
            (version, theme, parent, payload, theme_order),
        )
    _upsert_flag(cur, version, theme, enabled)


def set_theme_parent(cur, version: str, theme: str, parent: str | None) -> bool:
    if not theme_exists_in(cur, version, theme):
        return False
    if version == "root":
        cur.execute(
            "UPDATE root_theme_alias SET parent = %s WHERE theme = %s",
            (parent, theme),
        )
    else:
        cur.execute(
            "UPDATE theme_alias SET parent = %s "
            "WHERE version_id = %s AND theme = %s",
            (parent, version, theme),
        )
    return True


def set_theme_enabled(cur, version: str, theme: str, enabled: bool) -> bool:
    if not theme_exists_in(cur, version, theme):
        return False
    current = _flag_map(cur, version).get(theme, True)
    if current == enabled:
        return False
    _upsert_flag(cur, version, theme, enabled)
    return True


def _delete_theme_mappings(cur, version: str, theme: str) -> None:
    if version == "root":
        cur.execute("SELECT map_key, manual_themes, excludes FROM root_stock_mapping")
        table, where, params = "root_stock_mapping", "", ()
    else:
        cur.execute(
            "SELECT map_key, manual_themes, excludes FROM stock_mapping "
            "WHERE version_id = %s",
            (version,),
        )
        table, where, params = "stock_mapping", " AND version_id = %s", (version,)
    for row in cur.fetchall():
        manual = _json_list(row["manual_themes"])
        excludes = _json_list(row["excludes"])
        new_manual = [item for item in manual if item != theme]
        new_excludes = [item for item in excludes if item != theme]
        if new_manual == manual and new_excludes == excludes:
            continue
        if not new_manual and not new_excludes:
            cur.execute(
                f"DELETE FROM {table} WHERE map_key = %s{where}",
                (row["map_key"], *params),
            )
        else:
            cur.execute(
                f"UPDATE {table} SET manual_themes = %s, excludes = %s "
                f"WHERE map_key = %s{where}",
                (
                    json.dumps(new_manual, ensure_ascii=False) if new_manual else None,
                    json.dumps(new_excludes, ensure_ascii=False) if new_excludes else None,
                    row["map_key"],
                    *params,
                ),
            )


def theme_children(cur, version: str, parent: str) -> list:
    if version == "root":
        cur.execute(
            "SELECT theme FROM root_theme_alias WHERE parent = %s "
            "ORDER BY theme_order, theme",
            (parent,),
        )
    else:
        cur.execute(
            "SELECT theme FROM theme_alias "
            "WHERE version_id = %s AND parent = %s ORDER BY theme_order, theme",
            (version, parent),
        )
    return list(dict.fromkeys(row["theme"] for row in cur.fetchall()))


def delete_theme(cur, version: str, theme: str) -> bool:
    """Delete a theme (and its children) plus every reference in one version/root."""
    if not theme_exists_in(cur, version, theme):
        return False
    for child in theme_children(cur, version, theme):
        delete_theme(cur, version, child)
    if version == "root":
        cur.execute("DELETE FROM root_theme_alias WHERE theme = %s", (theme,))
        cur.execute("DELETE FROM root_theme_flag WHERE theme = %s", (theme,))
    else:
        cur.execute(
            "DELETE FROM theme_alias WHERE version_id = %s AND theme = %s",
            (version, theme),
        )
        cur.execute(
            "DELETE FROM theme_flag WHERE version_id = %s AND theme = %s",
            (version, theme),
        )
    _delete_theme_mappings(cur, version, theme)
    return True


def _theme_alias_row(cur, version: str, theme: str) -> dict | None:
    if version == "root":
        cur.execute(
            "SELECT aliases, parent, theme_order FROM root_theme_alias WHERE theme = %s",
            (theme,),
        )
    else:
        cur.execute(
            "SELECT aliases, parent, theme_order FROM theme_alias "
            "WHERE version_id = %s AND theme = %s",
            (version, theme),
        )
    return cur.fetchone()


def replace_theme_aliases(cur, version: str, theme: str, aliases: list) -> bool:
    """Replace one theme's aliases; False when the theme is absent or unchanged."""
    row = _theme_alias_row(cur, version, theme)
    values = list(dict.fromkeys(alias for alias in aliases if alias))
    if not row or not values:
        return False
    if _json_list(row["aliases"]) == values:
        return False

    payload = json.dumps(values, ensure_ascii=False)
    if version == "root":
        cur.execute(
            "UPDATE root_theme_alias SET aliases = %s WHERE theme = %s",
            (payload, theme),
        )
    else:
        cur.execute(
            "UPDATE theme_alias SET aliases = %s "
            "WHERE version_id = %s AND theme = %s",
            (payload, version, theme),
        )
    return True


def _mapping_maps(cur, version: str) -> tuple:
    if version == "root":
        cur.execute(
            "SELECT map_key, manual_themes, excludes FROM root_stock_mapping "
            "ORDER BY map_key"
        )
    else:
        cur.execute(
            "SELECT map_key, manual_themes, excludes FROM stock_mapping "
            "WHERE version_id = %s ORDER BY map_key",
            (version,),
        )
    manual, excludes = {}, {}
    for row in cur.fetchall():
        if row["manual_themes"] is not None:
            values = _json_list(row["manual_themes"])
            if values:
                manual[row["map_key"]] = values
        if row["excludes"] is not None:
            values = _json_list(row["excludes"])
            if values:
                excludes[row["map_key"]] = values
    return manual, excludes


def read_version_parents_cur(cur, version: str) -> dict:
    return _parent_map_cur(cur, version)


def load_version_configs(version: str, include_disabled: bool = False) -> tuple:
    with _dict_cursor() as cur:
        aliases = _alias_map(cur, version)
        manual, excludes = _mapping_maps(cur, version)
        if not include_disabled:
            disabled = {
                theme for theme, enabled in _flag_map(cur, version).items() if not enabled
            }
            if disabled:
                aliases = {
                    theme: values
                    for theme, values in aliases.items()
                    if theme not in disabled
                }
    return aliases, manual, excludes


def load_root_configs(include_disabled: bool = False) -> tuple:
    return load_version_configs("root", include_disabled=include_disabled)


def read_version_configs_cur(cur, version: str) -> tuple:
    aliases = _alias_map(cur, version)
    manual, excludes = _mapping_maps(cur, version)
    return aliases, manual, excludes


def resolve_version_cur(cur, date: str) -> str:
    if not re.fullmatch(r"\d{8}", date or ""):
        return "root"
    cur.execute(
        "SELECT version_id FROM config_version WHERE version_id <= %s "
        "ORDER BY version_id DESC LIMIT 1",
        (date,),
    )
    row = cur.fetchone()
    if row:
        return row["version_id"]
    cur.execute("SELECT version_id FROM config_version ORDER BY version_id ASC LIMIT 1")
    row = cur.fetchone()
    return row["version_id"] if row else "root"


def resolve_version(date: str) -> str:
    with _dict_cursor() as cur:
        return resolve_version_cur(cur, date)


def load_configs(date: str, include_disabled: bool = False) -> tuple:
    version = resolve_version(date)
    aliases, manual, excludes = load_version_configs(
        version, include_disabled=include_disabled
    )
    return aliases, manual, excludes, version


def list_versions() -> list:
    with _dict_cursor() as cur:
        cur.execute("SELECT version_id, created_at FROM config_version ORDER BY version_id")
        versions = {row["version_id"]: row["created_at"] for row in cur.fetchall()}
        cur.execute(
            "SELECT version_id, COUNT(DISTINCT theme) AS n FROM theme_alias "
            "GROUP BY version_id"
        )
        aliases = {row["version_id"]: int(row["n"]) for row in cur.fetchall()}
        cur.execute(
            "SELECT version_id, "
            "SUM(manual_themes IS NOT NULL) AS manual, "
            "SUM(excludes IS NOT NULL) AS excludes "
            "FROM stock_mapping GROUP BY version_id"
        )
        mappings = {
            row["version_id"]: (int(row["manual"] or 0), int(row["excludes"] or 0))
            for row in cur.fetchall()
        }
        cur.execute(
            "SELECT version_id, COUNT(*) AS n FROM theme_flag "
            "WHERE enabled = 0 GROUP BY version_id"
        )
        disabled = {row["version_id"]: int(row["n"]) for row in cur.fetchall()}
    result = []
    for version, created_at in versions.items():
        manual_count, exclude_count = mappings.get(version, (0, 0))
        result.append(
            {
                "version": version,
                "created_at": created_at,
                "themes": aliases.get(version, 0),
                "manual": manual_count,
                "exclude": exclude_count,
                "disabled": disabled.get(version, 0),
            }
        )
    return result


def root_differs(version: str) -> bool:
    if version == "root":
        return False
    try:
        root = load_root_configs(include_disabled=True)
        current = load_version_configs(version, include_disabled=True)
        root_parents = load_root_parents()
        current_parents = load_parents(version)
    except ConfigError:
        return True
    return root != current or root_parents != current_parents


def _mapping_rows(manual: dict, excludes: dict) -> list:
    rows = []
    for key in sorted(set(manual) | set(excludes)):
        manual_json = (
            json.dumps(manual[key], ensure_ascii=False) if manual.get(key) else None
        )
        exclude_json = (
            json.dumps(excludes[key], ensure_ascii=False) if excludes.get(key) else None
        )
        if manual_json is None and exclude_json is None:
            continue
        rows.append((key, manual_json, exclude_json))
    return rows


def _insert_aliases(cur, version: str, aliases: dict,
                    parents: dict | None = None) -> None:
    parents = parents or {}
    rows = []
    for theme_order, (theme, values) in enumerate(aliases.items()):
        unique = list(dict.fromkeys(values))
        if not unique:
            continue  # an empty alias list means the theme does not exist
        rows.append(
            (
                theme,
                parents.get(theme),
                json.dumps(unique, ensure_ascii=False),
                theme_order,
            )
        )
    if version == "root":
        if rows:
            cur.executemany(
                "INSERT INTO root_theme_alias "
                "(theme, parent, aliases, theme_order) "
                "VALUES (%s, %s, %s, %s)",
                rows,
            )
    else:
        if rows:
            cur.executemany(
                "INSERT INTO theme_alias "
                "(version_id, theme, parent, aliases, theme_order) "
                "VALUES (%s, %s, %s, %s, %s)",
                [(version, *row) for row in rows],
            )


def _insert_mappings(cur, version: str, manual: dict, excludes: dict) -> None:
    rows = _mapping_rows(manual, excludes)
    if version == "root":
        if rows:
            cur.executemany(
                "INSERT INTO root_stock_mapping (map_key, manual_themes, excludes) "
                "VALUES (%s, %s, %s)",
                rows,
            )
    else:
        if rows:
            cur.executemany(
                "INSERT INTO stock_mapping "
                "(version_id, map_key, manual_themes, excludes) "
                "VALUES (%s, %s, %s, %s)",
                [(version, *row) for row in rows],
            )


def replace_version_configs(
    cur, version: str, aliases: dict, manual: dict, excludes: dict, note: str = "",
    parents: dict | None = None,
) -> None:
    cur.execute("DELETE FROM theme_alias WHERE version_id = %s", (version,))
    cur.execute("DELETE FROM stock_mapping WHERE version_id = %s", (version,))
    _insert_aliases(cur, version, aliases, parents)
    _insert_mappings(cur, version, manual, excludes)
    cur.execute(
        "INSERT INTO config_version (version_id, created_at, note) "
        "VALUES (%s, %s, %s) ON DUPLICATE KEY UPDATE note = VALUES(note)",
        (version, datetime.now(), note),
    )


def delete_version(cur, version: str) -> None:
    """整体删除一个日期版本（含别名/映射/停用标记）；不处理 root。"""
    if version == "root":
        return
    cur.execute("DELETE FROM theme_alias WHERE version_id = %s", (version,))
    cur.execute("DELETE FROM stock_mapping WHERE version_id = %s", (version,))
    cur.execute("DELETE FROM theme_flag WHERE version_id = %s", (version,))
    cur.execute("DELETE FROM config_version WHERE version_id = %s", (version,))


def replace_root_configs(cur, aliases: dict, manual: dict, excludes: dict,
                         parents: dict | None = None) -> None:
    cur.execute("DELETE FROM root_theme_alias")
    cur.execute("DELETE FROM root_stock_mapping")
    _insert_aliases(cur, "root", aliases, parents)
    _insert_mappings(cur, "root", manual, excludes)


def patch_mapping(
    cur, version: str, code: str, name: str, manual: list, exclude: list
) -> bool:
    """Patch one stock's mapping. Returns whether anything changed."""
    current_manual, current_excludes = _mapping_maps(cur, version)
    new_manual = dict(current_manual)
    new_excludes = dict(current_excludes)
    for mapping in (new_manual, new_excludes):
        mapping.pop(code, None)
        mapping.pop(name, None)
    if manual:
        new_manual[name] = list(manual)
    if exclude:
        new_excludes[name] = list(exclude)
    if new_manual == current_manual and new_excludes == current_excludes:
        return False

    if version == "root":
        cur.execute(
            "DELETE FROM root_stock_mapping WHERE map_key IN (%s, %s)", (code, name)
        )
    else:
        cur.execute(
            "DELETE FROM stock_mapping WHERE version_id = %s AND map_key IN (%s, %s)",
            (version, code, name),
        )
    manual_json = json.dumps(new_manual[name], ensure_ascii=False) if manual else None
    exclude_json = json.dumps(new_excludes[name], ensure_ascii=False) if exclude else None
    if manual_json is None and exclude_json is None:
        return True
    if version == "root":
        cur.execute(
            "INSERT INTO root_stock_mapping (map_key, manual_themes, excludes) "
            "VALUES (%s, %s, %s)",
            (name, manual_json, exclude_json),
        )
    else:
        cur.execute(
            "INSERT INTO stock_mapping "
            "(version_id, map_key, manual_themes, excludes) VALUES (%s, %s, %s, %s)",
            (version, name, manual_json, exclude_json),
        )
    return True


# -------------------------------------------------------------- daily reads
def latest_trade_date() -> str | None:
    row = _read_one("SELECT MAX(trade_date) AS date FROM data_batch")
    return row["date"] if row else None


def date_exists(date: str) -> bool:
    return _read_one("SELECT 1 AS ok FROM data_batch WHERE trade_date = %s", (date,)) is not None


def previous_trade_date(date: str) -> str | None:
    row = _read_one(
        "SELECT MAX(trade_date) AS date FROM data_batch WHERE trade_date < %s",
        (date,),
    )
    return row["date"] if row else None


def get_batch(date: str) -> dict | None:
    row = _read_one("SELECT * FROM data_batch WHERE trade_date = %s", (date,))
    if not row:
        return None
    stats = row.get("stats")
    if isinstance(stats, str):
        try:
            stats = json.loads(stats)
        except ValueError:
            stats = None
    row["stats"] = stats
    return row


def stock_count(date: str) -> int:
    row = _read_one("SELECT COUNT(*) AS n FROM daily_stock WHERE trade_date = %s", (date,))
    return int(row["n"]) if row else 0


def find_stock_code(name: str) -> dict | None:
    row = _read_one(
        "SELECT code, name, trade_date FROM daily_stock WHERE name = %s "
        "ORDER BY trade_date DESC LIMIT 1",
        (name,),
    )
    if not row:
        return None
    return {"code": str(row["code"]), "name": row["name"], "date": row["trade_date"]}


def load_stock_rows(date: str) -> list:
    rows = _read(
        "SELECT code, name, board, industry, change_pct, price, amount, float_cap, "
        "total_cap, turnover, seal_fund, first_seal, last_seal, break_count, limit_stat "
        "FROM daily_stock WHERE trade_date = %s ORDER BY code",
        (date,),
    )
    result = []
    for row in rows:
        result.append(
            {
                "代码": str(row["code"]),
                "名称": row["name"],
                "连板数": int(row["board"]),
                "所属行业": row["industry"],
                "涨跌幅": float(row["change_pct"] or 0),
                "最新价": float(row["price"] or 0),
                "成交额": float(row["amount"] or 0),
                "流通市值": float(row["float_cap"] or 0),
                "总市值": float(row["total_cap"] or 0),
                "换手率": float(row["turnover"] or 0),
                "封板资金": float(row["seal_fund"] or 0),
                "首次封板时间": row["first_seal"],
                "最后封板时间": row["last_seal"],
                "炸板次数": int(row["break_count"]),
                "涨停统计": row["limit_stat"],
            }
        )
    return result


def load_broken_stock_rows(date: str) -> list:
    try:
        rows = _read(
            "SELECT code, name, industry, change_pct, price, amount, float_cap, "
            "total_cap, turnover, first_seal, break_count, limit_stat "
            "FROM daily_broken_stock WHERE trade_date = %s "
            "ORDER BY break_count DESC, code",
            (date,),
        )
    except pymysql.err.ProgrammingError:
        # 滚动上线时炸板表可能尚未创建；排名仍应可用
        return []
    return [
        {
            "代码": str(row["code"]),
            "名称": row["name"],
            "所属行业": row["industry"],
            "涨跌幅": float(row["change_pct"] or 0),
            "最新价": float(row["price"] or 0),
            "成交额": float(row["amount"] or 0),
            "流通市值": float(row["float_cap"] or 0),
            "总市值": float(row["total_cap"] or 0),
            "换手率": float(row["turnover"] or 0),
            "首次封板时间": row["first_seal"],
            "炸板次数": int(row["break_count"]),
            "涨停统计": row["limit_stat"],
        }
        for row in rows
    ]


def load_broken_keyword_map(date: str) -> dict:
    try:
        rows = _read(
            "SELECT code, concept, heat FROM daily_broken_concept "
            "WHERE trade_date = %s ORDER BY code, item_order",
            (date,),
        )
    except pymysql.err.ProgrammingError:
        return {}
    keyword_map = {}
    for row in rows:
        keyword_map.setdefault(str(row["code"]), []).append(
            (row["concept"], int(row["heat"]))
        )
    return keyword_map


def load_ladder_stocks(date: str) -> list:
    rows = _read(
        "SELECT code, name, board, limit_stat, stat_days, stat_boards, "
        "first_seal, last_seal, break_count, change_pct, turnover, amount, seal_fund "
        "FROM daily_stock WHERE trade_date = %s ORDER BY code",
        (date,),
    )
    return [
        {
            "code": str(row["code"]),
            "name": row["name"],
            "board": max(1, int(row["board"])),
            "limit_stat": str(row["limit_stat"] or ""),
            "stat_days": int(row["stat_days"] or 0),
            "stat_boards": int(row["stat_boards"] or 0),
            "first_seal": str(row["first_seal"] or ""),
            "last_seal": str(row["last_seal"] or ""),
            "break_count": int(row["break_count"] or 0),
            "change_pct": row["change_pct"],
            "turnover": row["turnover"],
            "amount": row["amount"],
            "seal_fund": row["seal_fund"],
        }
        for row in rows
    ]


def load_theme_tags(date: str) -> dict:
    rows = _read(
        "SELECT code, theme FROM daily_stock_theme "
        "WHERE trade_date = %s AND theme <> '其它' ORDER BY code, heat DESC, theme",
        (date,),
    )
    tags = {}
    for row in rows:
        tags.setdefault(str(row["code"]), []).append(row["theme"])
    return tags


def load_promotion_pairs(date: str, prev_date: str) -> list:
    return _read(
        "SELECT a.code, a.name, a.board AS prev_board, a.first_seal AS prev_first_seal, "
        "b.board AS today_board, b.change_pct AS today_change_pct "
        "FROM daily_stock a "
        "LEFT JOIN daily_stock b ON b.trade_date = %s AND b.code = a.code "
        "WHERE a.trade_date = %s",
        (date, prev_date),
    )


def load_yesterday_change_map(date: str) -> dict:
    rows = _read(
        "SELECT code, MAX(change_pct) AS change_pct FROM daily_theme_yesterday "
        "WHERE trade_date = %s GROUP BY code",
        (date,),
    )
    return {str(row["code"]): row["change_pct"] for row in rows}


def load_keyword_map(date: str) -> dict:
    rows = _read(
        "SELECT code, concept, heat FROM daily_stock_concept "
        "WHERE trade_date = %s ORDER BY code, item_order",
        (date,),
    )
    keyword_map = {}
    for row in rows:
        keyword_map.setdefault(str(row["code"]), []).append(
            (row["concept"], int(row["heat"]))
        )
    return keyword_map


def load_theme_rows(date: str) -> list:
    rows = _read(
        "SELECT code, name, theme, role_name, matched_concepts, heat, source_name "
        "FROM daily_stock_theme WHERE trade_date = %s ORDER BY code, theme",
        (date,),
    )
    return [
        {
            "代码": str(row["code"]),
            "名称": row["name"],
            "题材": row["theme"],
            "角色": row["role_name"],
            "匹配概念": row["matched_concepts"] or "",
            "热度": int(row["heat"]),
            "来源": row["source_name"],
        }
        for row in rows
    ]


def load_previous_theme_members(date: str, themes: list) -> list:
    if not themes:
        return []
    placeholders = ", ".join(["%s"] * len(themes))
    rows = _read(
        "SELECT t.theme, t.code, t.name, COALESCE(s.board, 1) AS board "
        "FROM daily_stock_theme t "
        "LEFT JOIN daily_stock s ON s.trade_date = t.trade_date AND s.code = t.code "
        f"WHERE t.trade_date = %s AND t.theme IN ({placeholders}) "
        "ORDER BY t.code, t.theme",
        (date, *themes),
    )
    seen, result = set(), []
    for row in rows:
        key = (row["theme"], str(row["code"]))
        if key in seen:
            continue
        seen.add(key)
        result.append(
            {
                "题材": row["theme"],
                "代码": str(row["code"]),
                "名称": row["name"],
                "连板数": int(row["board"] or 1),
            }
        )
    return result


def load_ranking_rows(date: str) -> list:
    rows = _read(
        "SELECT theme, rank_no, board_count, height_sum, max_board, heat_sum, score, "
        "leaders, history_leaders, yesterday_perf, mids, followers, members "
        "FROM daily_theme_ranking WHERE trade_date = %s "
        "ORDER BY (rank_no IS NULL), rank_no, theme",
        (date,),
    )
    return [
        {
            "排名": row["rank_no"] if row["rank_no"] is not None else "—",
            "题材": row["theme"],
            "涨停数": int(row["board_count"]),
            "连板高度和": int(row["height_sum"]),
            "最高板": int(row["max_board"]),
            "合计热度": int(row["heat_sum"]),
            "评分": float(row["score"]) if row["score"] is not None else "—",
            "龙头": row["leaders"] or "",
            "历史龙头": row["history_leaders"] or "",
            "近三日涨停表现": row["yesterday_perf"] or "",
            "中军": row["mids"] or "",
            "跟风": row["followers"] or "",
            "成分股": row["members"] or "",
        }
        for row in rows
    ]


def _fmt_history_item(name: str, leader_date: str, change) -> str:
    day = f"{leader_date[4:6]}-{leader_date[6:8]}" if len(leader_date) == 8 else leader_date
    pct = "—" if change is None else f"{change:+.2f}%"
    return f"{name}({day} {pct})"


def _fmt_recent_limit_item(name: str, limit_date: str, board: int, change) -> str:
    day = f"{limit_date[4:6]}-{limit_date[6:8]}" if len(limit_date) == 8 else limit_date
    pct = "—" if change is None else f"{change:+.2f}%"
    return f"{name}({day} {board}板 {pct})"


def _overlay_change(code, stored, change_lookup):
    """竞价阶段读时叠加：change_lookup(code) 有实时涨跌幅时覆盖存储值。"""
    if change_lookup is None or not code:
        return stored
    try:
        live = change_lookup(str(code))
    except Exception:  # noqa: BLE001 - 实时覆盖失败不应影响存储值展示
        return stored
    if live is None:
        return stored
    try:
        return float(live)
    except (TypeError, ValueError):
        return stored


def load_history_map(date: str, change_lookup=None) -> dict:
    rows = _read(
        "SELECT code, theme, name, leader_date, change_pct FROM daily_theme_history "
        "WHERE trade_date = %s ORDER BY theme, item_order",
        (date,),
    )
    grouped = {}
    for row in rows:
        change = None if row["change_pct"] is None else float(row["change_pct"])
        change = _overlay_change(row.get("code"), change, change_lookup)
        grouped.setdefault(row["theme"], []).append(
            _fmt_history_item(row["name"], row["leader_date"], change)
        )
    return {theme: "、".join(items) for theme, items in grouped.items()}


def load_yesterday_map(date: str, change_lookup=None) -> dict:
    rows = _read(
        "SELECT y.code, y.theme, y.name, y.limit_date, y.board, y.change_pct "
        "FROM daily_theme_yesterday y "
        "LEFT JOIN daily_stock s ON s.trade_date = y.trade_date AND s.code = y.code "
        "WHERE y.trade_date = %s AND s.code IS NULL "
        "ORDER BY y.theme, y.item_order",
        (date,),
    )
    grouped = {}
    for row in rows:
        change = None if row["change_pct"] is None else float(row["change_pct"])
        change = _overlay_change(row.get("code"), change, change_lookup)
        grouped.setdefault(row["theme"], []).append(
            _fmt_recent_limit_item(
                row["name"], str(row["limit_date"]), int(row["board"]), change
            )
        )
    return {theme: "、".join(items) for theme, items in grouped.items()}


def load_ranking_price_codes(date: str) -> set:
    """题材排名展示里需要实时价的额外代码：前 3 日龙头、前 3 日涨停表现、炸板股。"""
    queries = (
        "SELECT code FROM daily_theme_history WHERE trade_date = %s",
        "SELECT code FROM daily_theme_yesterday WHERE trade_date = %s",
        "SELECT code FROM daily_broken_stock WHERE trade_date = %s",
    )
    codes = set()
    for query in queries:
        try:
            rows = _read(query, (date,))
        except pymysql.err.ProgrammingError:
            continue
        codes.update(str(row["code"]) for row in rows if row.get("code"))
    return codes


def load_ranking_stock_changes(date: str, change_lookup=None) -> dict:
    """题材排名页全部标的涨跌幅 {名称: change_pct}。

    来源：当日涨停池、历史龙头、近三日涨停表现、炸板池；竞价窗口传入 change_lookup 时
    以实时价覆盖，窗口外使用该交易日存储的 change_pct。
    """
    queries = (
        "SELECT code, name, change_pct FROM daily_stock WHERE trade_date = %s",
        "SELECT code, name, change_pct FROM daily_theme_history WHERE trade_date = %s",
        "SELECT code, name, change_pct FROM daily_theme_yesterday WHERE trade_date = %s",
        "SELECT code, name, change_pct FROM daily_broken_stock WHERE trade_date = %s",
    )
    result = {}
    for query in queries:
        try:
            rows = _read(query, (date,))
        except pymysql.err.ProgrammingError:
            continue
        for row in rows:
            name = str(row.get("name") or "").strip()
            if not name:
                continue
            stored = None if row["change_pct"] is None else float(row["change_pct"])
            result[name] = _overlay_change(row.get("code"), stored, change_lookup)
    return result


def recent_trade_dates(date: str, days: int = 3) -> list[str]:
    """目标交易日及其之前最近的 days 个 data_batch 日期（含目标日，新→旧）。"""
    dates = [date]
    cursor = date
    while len(dates) < days:
        prev = previous_trade_date(cursor)
        if not prev:
            break
        dates.append(prev)
        cursor = prev
    return dates


def replace_strong_stocks(date: str, theme: str, items: list[dict]) -> None:
    """整体替换某题材当日的强势股快照；跨快照保留首次添加日期。"""
    with transaction() as cur:
        cur.execute(
            "SELECT trade_date FROM daily_theme_strong_stock "
            "WHERE theme = %s AND trade_date < %s "
            "ORDER BY trade_date DESC LIMIT 1",
            (theme, date),
        )
        prev = cur.fetchone()
        added: dict[str, str] = {}
        if prev:
            cur.execute(
                "SELECT code, added_date FROM daily_theme_strong_stock "
                "WHERE trade_date = %s AND theme = %s",
                (prev["trade_date"], theme),
            )
            added = {
                str(row["code"]): str(row["added_date"]) for row in cur.fetchall()
            }
        cur.execute(
            "DELETE FROM daily_theme_strong_stock WHERE trade_date = %s AND theme = %s",
            (date, theme),
        )
        values = [
            (
                date,
                theme,
                item["code"],
                item["name"],
                added.get(item["code"], date),
                order,
            )
            for order, item in enumerate(items)
        ]
        if values:
            cur.executemany(
                "INSERT INTO daily_theme_strong_stock (trade_date, theme, code, name, "
                "added_date, item_order) VALUES (%s, %s, %s, %s, %s, %s)",
                values,
            )


STRONG_STOCK_DAYS = 7  # 强势股列展示最近 7 个交易日内新增的标的


def load_recent_strong_stocks(date: str, days: int = STRONG_STOCK_DAYS) -> dict:
    """最近 days 个交易日内最新一次保存的强势股，按题材分组。

    每个题材取窗口内最新 trade_date 的快照（无保存则沿用窗口内上一次快照），
    只保留 added_date 不早于窗口起点的条目；更早添加的强势股不再展示。
    """
    dates = recent_trade_dates(date, days)
    placeholders = ", ".join(["%s"] * len(dates))
    try:
        rows = _read(
            "SELECT trade_date, theme, code, name, added_date, item_order "
            f"FROM daily_theme_strong_stock WHERE trade_date IN ({placeholders}) "
            "ORDER BY theme, trade_date DESC, item_order",
            tuple(dates),
        )
    except pymysql.err.ProgrammingError:
        # 滚动上线时明细表可能尚未创建
        return {}
    oldest = dates[-1]
    latest: dict[str, str] = {}
    grouped: dict[str, list] = {}
    for row in rows:
        theme = str(row["theme"])
        trade_date = str(row["trade_date"])
        if theme not in latest:
            latest[theme] = trade_date
        if trade_date != latest[theme]:
            continue
        added_date = str(row["added_date"])
        if added_date < oldest:
            continue
        grouped.setdefault(theme, []).append(
            {
                "code": str(row["code"]),
                "name": str(row["name"]),
                "added_date": added_date,
            }
        )
    return grouped


def theme_codes(date: str) -> set:
    rows = _read("SELECT DISTINCT code FROM daily_stock_theme WHERE trade_date = %s", (date,))
    return {str(row["code"]) for row in rows}


def ranking_dates(target: str, days: int = 7) -> list:
    rows = _read(
        "SELECT DISTINCT trade_date FROM daily_theme_ranking "
        "WHERE trade_date <= %s ORDER BY trade_date DESC LIMIT %s",
        (target, days),
    )
    return sorted(row["trade_date"] for row in rows)


def ranking_day(date: str, disabled=None) -> dict:
    rows = _read(
        "SELECT theme, rank_no, board_count, max_board, height_sum, heat_sum, score "
        "FROM daily_theme_ranking WHERE trade_date = %s AND theme <> '其它' "
        "ORDER BY (rank_no IS NULL), rank_no, theme",
        (date,),
    )
    disabled = set(disabled or ())
    result = {}
    for row in rows:
        if row["theme"] in disabled:
            continue
        breadth = int(row["board_count"])
        max_board = int(row["max_board"])
        height = int(row["height_sum"])
        heat = int(row["heat_sum"] or 0)
        # 直接使用写入时的评分：盘中快照会按单只成员热度封顶（不能只凭合计热度复算）。
        # 缺分数（历史空值）时退回旧口径，保证读取不失败。
        score = row["score"]
        if score is None:
            score = 3 * breadth + 5 * min(max_board, 3) + height + 0.01 * heat
        result[row["theme"]] = {
            "breadth": breadth,
            "max_board": max_board,
            "height": height,
            "heat": heat,
            "rank": int(row["rank_no"] or 0),
            "score": float(score),
        }
    if result:
        return result

    themes = _read(
        "SELECT theme, COUNT(*) AS breadth, MAX(s.board) AS max_board, "
        "SUM(s.board) AS height "
        "FROM daily_stock_theme t "
        "LEFT JOIN daily_stock s ON s.trade_date = t.trade_date AND s.code = t.code "
        "WHERE t.trade_date = %s AND t.theme <> '其它' GROUP BY t.theme",
        (date,),
    )
    ordered = sorted(
        themes,
        key=lambda row: -(
            3 * int(row["breadth"] or 0)
            + 5 * min(int(row["max_board"] or 0), 3)
            + int(row["height"] or 0)
        ),
    )
    for index, row in enumerate(ordered, 1):
        if row["theme"] in disabled:
            continue
        breadth = int(row["breadth"] or 0)
        max_board = int(row["max_board"] or 0)
        height = int(row["height"] or 0)
        result[row["theme"]] = {
            "breadth": breadth,
            "max_board": max_board,
            "height": height,
            "heat": 0,
            "rank": index,
            "score": 3 * breadth + 5 * min(max_board, 3) + height,
        }
    return result


def previous_performance(target: str) -> dict:
    # 持续力口径保持“前一交易日涨停成员”，表内新增的近三日行按最近涨停日过滤。
    rows = _read(
        "SELECT theme, code, change_pct FROM daily_theme_yesterday "
        "WHERE trade_date = %s AND theme <> '其它' AND limit_date = ("
        "SELECT MAX(limit_date) FROM daily_theme_yesterday WHERE trade_date = %s"
        ") ORDER BY theme, code",
        (target, target),
    )
    grouped = {}
    for row in rows:
        change = None if row["change_pct"] is None else float(row["change_pct"])
        grouped.setdefault(row["theme"], []).append((str(row["code"]), change))
    return grouped


def today_codes(target: str) -> set:
    rows = _read("SELECT code FROM daily_stock_theme WHERE trade_date = %s", (target,))
    if rows:
        return {str(row["code"]) for row in rows}
    rows = _read("SELECT code FROM daily_stock WHERE trade_date = %s", (target,))
    return {str(row["code"]) for row in rows}


def other_count(target: str, disabled=None) -> int:
    disabled = set(disabled or ())
    if not disabled:
        row = _read_one(
            "SELECT board_count FROM daily_theme_ranking "
            "WHERE trade_date = %s AND theme = '其它'",
            (target,),
        )
        if row:
            return int(row["board_count"])
    # 无 stored「其它」行（如尚未配置任何题材）时按当日涨停全集动态计算。
    rows = _read(
        "SELECT code FROM daily_stock WHERE trade_date = %s", (target,)
    )
    if rows:
        universe = {str(row["code"]) for row in rows}
    else:
        rows = _read(
            "SELECT DISTINCT code FROM daily_stock_theme WHERE trade_date = %s",
            (target,),
        )
        universe = {str(row["code"]) for row in rows}
    if not universe:
        return 0
    params = [target]
    condition = "theme <> '其它'"
    if disabled:
        placeholders = ", ".join(["%s"] * len(disabled))
        condition += f" AND theme NOT IN ({placeholders})"
        params.extend(sorted(disabled))
    rows = _read(
        f"SELECT DISTINCT code FROM daily_stock_theme WHERE trade_date = %s AND {condition}",
        tuple(params),
    )
    assigned = {str(row["code"]) for row in rows}
    return len(universe - assigned)


def other_board_stats(target: str, disabled=None) -> dict:
    """未归类涨停股的板数统计（去重到代码），供无题材配置时的「其它」行使用。"""
    disabled = set(disabled or ())
    params = [target]
    condition = "t.theme <> '其它'"
    if disabled:
        placeholders = ", ".join(["%s"] * len(disabled))
        condition += f" AND t.theme NOT IN ({placeholders})"
        params.extend(sorted(disabled))
    rows = _read(
        "SELECT s.code, MAX(s.board) AS board FROM daily_stock s "
        "WHERE s.trade_date = %s AND NOT EXISTS ("
        "SELECT 1 FROM daily_stock_theme t WHERE t.trade_date = s.trade_date "
        f"AND t.code = s.code AND {condition}) "
        "GROUP BY s.code",
        tuple(params),
    )
    boards = [max(1, int(row["board"] or 1)) for row in rows]
    return {
        "breadth": len(boards),
        "max_board": max(boards, default=0),
        "height": sum(boards),
    }


def board_ladder(target: str) -> dict:
    rows = _read(
        "SELECT code, name, board, limit_stat FROM daily_stock WHERE trade_date = %s",
        (target,),
    )
    stocks = {}
    for row in rows:
        code = str(row["code"])
        if code in stocks:
            continue
        stocks[code] = {
            "name": row["name"],
            "board": max(1, int(row["board"])),
            "stat": row["limit_stat"],
        }
    grouped = {}
    for stock in stocks.values():
        grouped.setdefault(stock["board"], []).append(stock)
    levels = []
    for board in sorted(grouped, reverse=True):
        items = sorted(grouped[board], key=lambda item: item["name"])
        levels.append(
            {
                "board": board,
                "count": len(items),
                "stocks": [{"name": item["name"], "stat": item["stat"]} for item in items],
            }
        )
    max_board = max(grouped, default=0)
    return {
        "total": len(stocks),
        "max_board": max_board,
        "max_count": len(grouped.get(max_board, [])),
        "levels": levels,
    }


# ------------------------------------------------------------ sentiment/settings
def sentiment_rows(target: str, days: int = 7) -> list:
    rows = _read(
        "SELECT trade_date, limit_up_count, limit_down_count, break_count, "
        "prev_limit_up_count, promotion_count, prev_premium, positive_ratio, "
        "break_rate, promotion_rate, sentiment FROM market_sentiment "
        "WHERE trade_date <= %s ORDER BY trade_date DESC LIMIT %s",
        (target, days),
    )
    result = []
    for row in rows:
        result.append(
            {
                "日期": row["trade_date"],
                "涨停数": int(row["limit_up_count"]),
                "跌停数": int(row["limit_down_count"]),
                "炸板数": int(row["break_count"]),
                "昨日涨停数": int(row["prev_limit_up_count"]),
                "晋级数": int(row["promotion_count"]),
                "昨日涨停溢价": _num(row["prev_premium"]),
                "正收益占比": _num(row["positive_ratio"]),
                "炸板率": _num(row["break_rate"]),
                "晋级率": _num(row["promotion_rate"]),
                "情绪值": _num(row["sentiment"]),
            }
        )
    return list(reversed(result))


def all_sentiment_rows() -> dict:
    rows = _read("SELECT * FROM market_sentiment ORDER BY trade_date")
    result = {}
    for row in rows:
        result[row["trade_date"]] = {
            "日期": row["trade_date"],
            "涨停数": int(row["limit_up_count"]),
            "跌停数": int(row["limit_down_count"]),
            "炸板数": int(row["break_count"]),
            "昨日涨停数": int(row["prev_limit_up_count"]),
            "晋级数": int(row["promotion_count"]),
            "昨日涨停溢价": _num(row["prev_premium"]),
            "正收益占比": _num(row["positive_ratio"]),
            "炸板率": _num(row["break_rate"]),
            "晋级率": _num(row["promotion_rate"]),
            "情绪值": _num(row["sentiment"]),
        }
    return result


def upsert_sentiment(rows: list) -> None:
    if not rows:
        return
    values = [
        (
            row["日期"],
            _int(row.get("涨停数")),
            _int(row.get("跌停数")),
            _int(row.get("炸板数")),
            _int(row.get("昨日涨停数")),
            _int(row.get("晋级数")),
            _dec(row.get("昨日涨停溢价")),
            _dec(row.get("正收益占比")),
            _dec(row.get("炸板率")),
            _dec(row.get("晋级率")),
            _dec(row.get("情绪值")),
        )
        for row in rows
    ]
    with transaction() as cur:
        cur.executemany(
            "INSERT INTO market_sentiment (trade_date, limit_up_count, "
            "limit_down_count, break_count, prev_limit_up_count, promotion_count, "
            "prev_premium, positive_ratio, break_rate, promotion_rate, sentiment) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
            "ON DUPLICATE KEY UPDATE limit_up_count = VALUES(limit_up_count), "
            "limit_down_count = VALUES(limit_down_count), "
            "break_count = VALUES(break_count), "
            "prev_limit_up_count = VALUES(prev_limit_up_count), "
            "promotion_count = VALUES(promotion_count), "
            "prev_premium = VALUES(prev_premium), "
            "positive_ratio = VALUES(positive_ratio), "
            "break_rate = VALUES(break_rate), "
            "promotion_rate = VALUES(promotion_rate), "
            "sentiment = VALUES(sentiment)",
            values,
        )


def get_setting(key: str) -> str | None:
    row = _read_one("SELECT value FROM app_setting WHERE key_name = %s", (key,))
    return row["value"] if row else None


def get_setting_updated_at(key: str):
    row = _read_one("SELECT updated_at FROM app_setting WHERE key_name = %s", (key,))
    return row["updated_at"] if row else None


def list_settings(prefix: str) -> list[dict]:
    escaped = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return _read(
        "SELECT key_name, value, updated_at FROM app_setting "
        "WHERE key_name LIKE %s ORDER BY key_name",
        (escaped + "%",),
    )


def set_setting(key: str, value: str) -> None:
    with transaction() as cur:
        cur.execute(
            "INSERT INTO app_setting (key_name, value) VALUES (%s, %s) "
            "ON DUPLICATE KEY UPDATE value = VALUES(value)",
            (key, value),
        )


def delete_setting(key: str, value: str | None = None) -> None:
    with transaction() as cur:
        if value is None:
            cur.execute("DELETE FROM app_setting WHERE key_name = %s", (key,))
        else:
            cur.execute(
                "DELETE FROM app_setting WHERE key_name = %s AND value = %s",
                (key, value),
            )


# ------------------------------------------------- quote / keyword caches
def load_prev_closes(date: str) -> dict:
    try:
        rows = _read(
            "SELECT code, name, prev_close, price, change_pct FROM stock_prev_close "
            "WHERE trade_date = %s",
            (date,),
        )
    except pymysql.err.ProgrammingError:
        return {}
    result = {}
    for row in rows:
        result[str(row["code"])] = {
            "name": row["name"] or "",
            "prev_close": None if row["prev_close"] is None else float(row["prev_close"]),
            "price": None if row["price"] is None else float(row["price"]),
            "change_pct": None if row["change_pct"] is None else float(row["change_pct"]),
        }
    return result


def save_prev_closes(date: str, entries: dict) -> bool:
    if not entries:
        return True
    rows = [
        (
            date,
            str(code),
            str(item.get("name") or "")[:64],
            item.get("prev_close"),
            item.get("price"),
            item.get("change_pct"),
        )
        for code, item in entries.items()
    ]
    try:
        with transaction() as cur:
            cur.executemany(
                "INSERT INTO stock_prev_close "
                "(trade_date, code, name, prev_close, price, change_pct) "
                "VALUES (%s, %s, %s, %s, %s, %s) ON DUPLICATE KEY UPDATE "
                "name = VALUES(name), prev_close = VALUES(prev_close), "
                "price = VALUES(price), change_pct = VALUES(change_pct), "
                "fetched_at = CURRENT_TIMESTAMP",
                rows,
            )
    except pymysql.err.ProgrammingError:
        print("WARN stock_prev_close 表不存在，昨收未落库")
        return False
    return True


def cleanup_prev_close(before_date: str) -> int:
    try:
        with transaction() as cur:
            return cur.execute(
                "DELETE FROM stock_prev_close WHERE trade_date < %s", (before_date,)
            )
    except pymysql.err.ProgrammingError:
        return 0


def load_pool_cache(date: str, kind: str) -> dict | None:
    """读取东财池子缓存，附带缓存年龄（秒）。表不存在时返回 None。"""
    try:
        row = _read_one(
            "SELECT payload, TIMESTAMPDIFF(SECOND, fetched_at, NOW()) AS age "
            "FROM stock_pool_cache WHERE trade_date = %s AND kind = %s",
            (date, kind),
        )
    except pymysql.err.ProgrammingError:
        return None
    if not row:
        return None
    try:
        payload = json.loads(row["payload"])
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    payload["age"] = max(int(row.get("age") or 0), 0)
    return payload


def save_pool_cache(date: str, kind: str, payload: dict) -> bool:
    try:
        with transaction() as cur:
            cur.execute(
                "INSERT INTO stock_pool_cache (trade_date, kind, payload) "
                "VALUES (%s, %s, %s) ON DUPLICATE KEY UPDATE "
                "payload = VALUES(payload), fetched_at = CURRENT_TIMESTAMP",
                (date, kind, json.dumps(payload, ensure_ascii=False)),
            )
    except pymysql.err.ProgrammingError:
        print("WARN stock_pool_cache 表不存在，池子缓存未落库")
        return False
    return True


def load_ths_map(date: str) -> dict:
    """当日同花顺概念缓存：{code: [概念名]}；无缓存或表缺失返回 {}。"""
    payload = load_pool_cache(date, "ths")
    if not payload:
        return {}
    concepts = payload.get("concepts")
    if not isinstance(concepts, dict):
        return {}
    return {
        str(code): [str(name) for name in names if name]
        for code, names in concepts.items()
        if isinstance(names, list)
    }


def cleanup_pool_cache(before_date: str) -> int:
    try:
        with transaction() as cur:
            return cur.execute(
                "DELETE FROM stock_pool_cache WHERE trade_date < %s", (before_date,)
            )
    except pymysql.err.ProgrammingError:
        return 0


def load_keyword_cache(date: str) -> dict:
    try:
        rows = _read(
            "SELECT code, name, concepts FROM stock_keyword_cache "
            "WHERE trade_date = %s",
            (date,),
        )
    except pymysql.err.ProgrammingError:
        return {}
    result = {}
    for row in rows:
        raw = row["concepts"]
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except ValueError:
                raw = []
        concepts = []
        if isinstance(raw, list):
            for item in raw:
                try:
                    concept, heat = item
                except (TypeError, ValueError):
                    continue
                concepts.append((str(concept), int(heat)))
        result[str(row["code"])] = concepts
    return result


def save_keyword_cache(date: str, entries: dict, names: dict | None = None) -> bool:
    if not entries:
        return True
    names = names or {}
    rows = [
        (
            date,
            str(code),
            str(names.get(str(code)) or "")[:64],
            json.dumps(
                [[str(concept), int(heat)] for concept, heat in concepts],
                ensure_ascii=False,
            ),
        )
        for code, concepts in entries.items()
    ]
    try:
        with transaction() as cur:
            cur.executemany(
                "INSERT INTO stock_keyword_cache (trade_date, code, name, concepts) "
                "VALUES (%s, %s, %s, %s) ON DUPLICATE KEY UPDATE "
                "name = VALUES(name), concepts = VALUES(concepts), "
                "fetched_at = CURRENT_TIMESTAMP",
                rows,
            )
    except pymysql.err.ProgrammingError:
        print("WARN stock_keyword_cache 表不存在，概念热度未落库")
        return False
    return True


def cleanup_keyword_cache(before_date: str) -> int:
    try:
        with transaction() as cur:
            return cur.execute(
                "DELETE FROM stock_keyword_cache WHERE trade_date < %s",
                (before_date,),
            )
    except pymysql.err.ProgrammingError:
        return 0


# ------------------------------------------------------------- daily writes
def _dec(value):
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _num(value):
    return None if value is None else float(value)


def _int(value, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _opt_int(value):
    if value is None or value == "" or value == "—":
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _text(value):
    text = str(value or "").strip()
    return text or None


def _stock_values(date: str, row: dict) -> tuple:
    limit_stat = str(row.get("涨停统计") or "").strip()
    stat_days, stat_boards = _parse_limit_stat(limit_stat)
    return (
        date,
        str(row["代码"]),
        str(row.get("名称") or ""),
        _int(row.get("连板数"), 1),
        str(row.get("所属行业") or ""),
        _dec(row.get("涨跌幅")),
        _dec(row.get("最新价")),
        _dec(row.get("成交额")),
        _dec(row.get("流通市值")),
        _dec(row.get("总市值")),
        _dec(row.get("换手率")),
        _dec(row.get("封板资金")),
        str(row.get("首次封板时间") or "")[:8],
        str(row.get("最后封板时间") or "")[:8],
        _int(row.get("炸板次数")),
        limit_stat,
        stat_days,
        stat_boards,
    )


def _broken_stock_values(date: str, row: dict) -> tuple:
    return (
        date,
        str(row["代码"]),
        str(row.get("名称") or ""),
        str(row.get("所属行业") or ""),
        _dec(row.get("涨跌幅")),
        _dec(row.get("最新价")),
        _dec(row.get("成交额")),
        _dec(row.get("流通市值")),
        _dec(row.get("总市值")),
        _dec(row.get("换手率")),
        str(row.get("首次封板时间") or "")[:8],
        _int(row.get("炸板次数")),
        str(row.get("涨停统计") or ""),
    )


def _parse_limit_stat(value) -> tuple:
    match = re.fullmatch(r"\s*(\d+)\s*/\s*(\d+)\s*", str(value or ""))
    return (int(match.group(1)), int(match.group(2))) if match else (0, 0)


def _match_values(date: str, row: dict) -> tuple:
    return (
        date,
        str(row["代码"]),
        str(row.get("名称") or ""),
        str(row["题材"]),
        str(row.get("角色") or ""),
        _text(row.get("匹配概念")),
        _int(row.get("热度")),
        str(row.get("来源") or ""),
    )


def _ranking_values(date: str, row: dict) -> tuple:
    return (
        date,
        str(row["题材"]),
        _opt_int(row.get("排名")),
        _int(row.get("涨停数")),
        _int(row.get("连板高度和")),
        _int(row.get("最高板")),
        _int(row.get("合计热度")),
        _dec(row.get("评分")),
        _text(row.get("龙头")),
        _text(row.get("历史龙头")),
        _text(row.get("近三日涨停表现")),
        _text(row.get("中军")),
        _text(row.get("跟风")),
        _text(row.get("成分股")),
    )


def _history_values(date: str, row: dict, order: int) -> tuple:
    return (
        date,
        str(row["题材"]),
        str(row["代码"]),
        str(row.get("名称") or ""),
        str(row["龙头日期"]),
        _int(row.get("连板数")),
        _dec(row.get("涨跌幅")),
        _dec(row.get("收盘价")),
        order,
    )


def _yesterday_values(date: str, row: dict, order: int) -> tuple:
    return (
        date,
        str(row["题材"]),
        str(row["代码"]),
        str(row.get("名称") or ""),
        str(row["涨停日期"]),
        _int(row.get("连板数")),
        _dec(row.get("涨跌幅")),
        _dec(row.get("收盘价")),
        order,
    )


def _broken_theme_values(date: str, row: dict, order: int) -> tuple:
    return (
        date,
        str(row["题材"]),
        str(row["代码"]),
        str(row.get("名称") or ""),
        _int(row.get("炸板次数")),
        _dec(row.get("涨跌幅")),
        order,
    )


def _insert_match(cur, rows: list) -> None:
    if rows:
        cur.executemany(
            "INSERT INTO daily_stock_theme "
            "(trade_date, code, name, theme, role_name, matched_concepts, heat, source_name) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            rows,
        )


def _insert_ranking(cur, rows: list) -> None:
    if rows:
        cur.executemany(
            "INSERT INTO daily_theme_ranking (trade_date, theme, rank_no, board_count, "
            "height_sum, max_board, heat_sum, score, leaders, history_leaders, "
            "yesterday_perf, mids, followers, members) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            rows,
        )


def replace_derived(
    date: str,
    match_rows: list,
    ranking_rows: list,
    config_version: str | None = None,
    stats: dict | None = None,
    broken_theme_rows: list | None = None,
) -> None:
    """Rewrite only the derived theme tables (used by recompute)."""
    match_values = [_match_values(date, row) for row in match_rows]
    ranking_values = [_ranking_values(date, row) for row in ranking_rows]
    with transaction() as cur:
        cur.execute("DELETE FROM daily_stock_theme WHERE trade_date = %s", (date,))
        cur.execute("DELETE FROM daily_theme_ranking WHERE trade_date = %s", (date,))
        _insert_match(cur, match_values)
        _insert_ranking(cur, ranking_values)
        if broken_theme_rows is not None:
            cur.execute(
                "DELETE FROM daily_theme_broken_stock WHERE trade_date = %s", (date,)
            )
            broken_values = [
                _broken_theme_values(date, row, order)
                for order, row in enumerate(broken_theme_rows)
            ]
            if broken_values:
                cur.executemany(
                    "INSERT INTO daily_theme_broken_stock (trade_date, theme, code, "
                    "name, break_count, change_pct, item_order) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                    broken_values,
                )
        if config_version is not None:
            cur.execute(
                "UPDATE data_batch SET config_version = %s WHERE trade_date = %s",
                (config_version, date),
            )
        if stats is not None:
            cur.execute(
                "UPDATE data_batch SET stats = %s WHERE trade_date = %s",
                (json.dumps(stats, ensure_ascii=False), date),
            )


def replace_daily_batch(
    date: str,
    config_version: str,
    source: str,
    stats: dict,
    stock_rows: list,
    match_rows: list,
    ranking_rows: list,
    history_rows: list,
    yesterday_rows: list,
    broken_rows: list | None = None,
    broken_theme_rows: list | None = None,
) -> None:
    stocks, concepts = {}, []
    for order, row in enumerate(stock_rows):
        code = str(row["代码"])
        if code not in stocks:
            stocks[code] = _stock_values(date, row)
        concept = str(row.get("概念名称") or "").strip()
        if concept:
            concepts.append(
                (date, code, concept, _int(row.get("热度")), order)
            )
    broken, broken_concepts = {}, []
    if broken_rows is not None:
        for order, row in enumerate(broken_rows):
            code = str(row["代码"])
            if code not in broken:
                broken[code] = _broken_stock_values(date, row)
            concept = str(row.get("概念名称") or "").strip()
            if concept:
                broken_concepts.append(
                    (date, code, concept, _int(row.get("热度")), order)
                )
    match_values = [_match_values(date, row) for row in match_rows]
    ranking_values = [_ranking_values(date, row) for row in ranking_rows]
    history_values = [
        _history_values(date, row, order) for order, row in enumerate(history_rows)
    ]
    yesterday_values = [
        _yesterday_values(date, row, order) for order, row in enumerate(yesterday_rows)
    ]
    broken_theme_values = (
        [
            _broken_theme_values(date, row, order)
            for order, row in enumerate(broken_theme_rows)
        ]
        if broken_theme_rows is not None
        else None
    )

    with transaction() as cur:
        tables = (
            DAILY_TABLES
            if broken_rows is not None and broken_theme_values is not None
            else [table for table in DAILY_TABLES if table not in BROKEN_TABLES]
        )
        for table in tables:
            cur.execute(f"DELETE FROM {table} WHERE trade_date = %s", (date,))
        if stocks:
            cur.executemany(
                "INSERT INTO daily_stock (trade_date, code, name, board, industry, "
                "change_pct, price, amount, float_cap, total_cap, turnover, seal_fund, "
                "first_seal, last_seal, break_count, limit_stat, stat_days, stat_boards) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                list(stocks.values()),
            )
        if concepts:
            cur.executemany(
                "INSERT INTO daily_stock_concept "
                "(trade_date, code, concept, heat, item_order) "
                "VALUES (%s, %s, %s, %s, %s)",
                concepts,
            )
        if broken:
            cur.executemany(
                "INSERT INTO daily_broken_stock (trade_date, code, name, industry, "
                "change_pct, price, amount, float_cap, total_cap, turnover, "
                "first_seal, break_count, limit_stat) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                list(broken.values()),
            )
        if broken_concepts:
            cur.executemany(
                "INSERT INTO daily_broken_concept "
                "(trade_date, code, concept, heat, item_order) "
                "VALUES (%s, %s, %s, %s, %s)",
                broken_concepts,
            )
        if broken_theme_values:
            cur.executemany(
                "INSERT INTO daily_theme_broken_stock (trade_date, theme, code, name, "
                "break_count, change_pct, item_order) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                broken_theme_values,
            )
        _insert_match(cur, match_values)
        _insert_ranking(cur, ranking_values)
        if history_values:
            cur.executemany(
                "INSERT INTO daily_theme_history (trade_date, theme, code, name, "
                "leader_date, board, change_pct, close_price, item_order) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                history_values,
            )
        if yesterday_values:
            cur.executemany(
                "INSERT INTO daily_theme_yesterday (trade_date, theme, code, name, "
                "limit_date, board, change_pct, close_price, item_order) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                yesterday_values,
            )
        cur.execute(
            "INSERT INTO data_batch "
            "(trade_date, status, source, config_version, generated_at, stats) "
            "VALUES (%s, %s, %s, %s, %s, %s) ON DUPLICATE KEY UPDATE "
            "status = VALUES(status), source = VALUES(source), "
            "config_version = VALUES(config_version), "
            "generated_at = VALUES(generated_at), stats = VALUES(stats)",
            (
                date,
                "ready",
                source,
                config_version,
                datetime.now(),
                json.dumps(stats, ensure_ascii=False),
            ),
        )


# ---------------------------------------------------------- intraday reads
def latest_intraday_trade_date() -> str | None:
    row = _read_one("SELECT MAX(trade_date) AS date FROM intraday_theme_snapshot")
    return row["date"] if row and row["date"] else None


def latest_intraday_snapshot_ts(date: str):
    row = _read_one(
        "SELECT MAX(snapshot_ts) AS ts FROM intraday_theme_snapshot WHERE trade_date = %s",
        (date,),
    )
    return row["ts"] if row and row["ts"] else None


def latest_intraday_meta(date: str) -> dict | None:
    return _read_one(
        "SELECT * FROM intraday_snapshot_meta WHERE trade_date = %s "
        "ORDER BY snapshot_ts DESC LIMIT 1",
        (date,),
    )


def intraday_meta_at(date: str, snapshot_ts) -> dict | None:
    return _read_one(
        "SELECT * FROM intraday_snapshot_meta WHERE trade_date = %s AND snapshot_ts = %s",
        (date, snapshot_ts),
    )


def intraday_snapshot_count(date: str) -> int:
    row = _read_one(
        "SELECT COUNT(*) AS n FROM intraday_snapshot_meta WHERE trade_date = %s",
        (date,),
    )
    return int(row["n"]) if row else 0


def intraday_snapshot_exists(date: str, snapshot_ts) -> bool:
    return (
        _read_one(
            "SELECT 1 AS ok FROM intraday_snapshot_meta "
            "WHERE trade_date = %s AND snapshot_ts = %s",
            (date, snapshot_ts),
        )
        is not None
    )


def load_intraday_theme_heat(
    date: str, snapshot_ts, member_cap: int = 1000
) -> dict:
    """盘中快照的题材热度：原始合计（展示）与逐成员封顶后的合计（评分）。"""
    rows = _read(
        "SELECT m.theme, SUM(m.heat) AS heat, SUM(LEAST(m.heat, %s)) AS score_heat "
        "FROM intraday_stock_theme_snapshot m "
        "JOIN intraday_stock_snapshot s "
        "ON s.trade_date = m.trade_date AND s.snapshot_ts = m.snapshot_ts "
        "AND s.code = m.code "
        "WHERE m.trade_date = %s AND m.snapshot_ts = %s AND s.status = 1 "
        "GROUP BY m.theme",
        (int(member_cap), date, snapshot_ts),
    )
    return {
        row["theme"]: {
            "heat": int(row["heat"] or 0),
            "score_heat": int(row["score_heat"] or 0),
        }
        for row in rows
    }


def load_intraday_theme_history(date: str) -> list:
    return _read(
        "SELECT snapshot_ts, theme, attack_score, rank_no FROM intraday_theme_snapshot "
        "WHERE trade_date = %s ORDER BY snapshot_ts, theme",
        (date,),
    )


def load_intraday_themes(date: str, snapshot_ts) -> list:
    rows = _read(
        "SELECT * FROM intraday_theme_snapshot "
        "WHERE trade_date = %s AND snapshot_ts = %s ORDER BY rank_no",
        (date, snapshot_ts),
    )
    for row in rows:
        leaders = row.get("leaders")
        if isinstance(leaders, str) and leaders:
            try:
                row["leaders"] = json.loads(leaders)
            except ValueError:
                row["leaders"] = []
        else:
            row["leaders"] = []
    return rows


def load_theme_codes_by_theme(date: str) -> dict:
    rows = _read(
        "SELECT theme, code FROM daily_stock_theme "
        "WHERE trade_date = %s AND theme <> '其它'",
        (date,),
    )
    result = {}
    for row in rows:
        result.setdefault(row["theme"], set()).add(str(row["code"]))
    return result


# --------------------------------------------------------- intraday writes
def write_intraday_meta(meta: dict) -> None:
    with transaction() as cur:
        _insert_intraday_meta(cur, meta)


def upsert_intraday_snapshot(
    meta: dict,
    themes: list,
    stocks: list,
    memberships: list | None = None,
    quotes: list | None = None,
) -> None:
    with transaction() as cur:
        if stocks:
            cur.executemany(
                "INSERT INTO intraday_stock_snapshot "
                "(trade_date, snapshot_ts, code, name, status, price, change_pct, "
                "amount, float_cap, turnover, seal_fund, first_seal, last_seal, "
                "break_count, board, limit_stat, industry) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                "ON DUPLICATE KEY UPDATE name = VALUES(name), status = VALUES(status), "
                "price = VALUES(price), change_pct = VALUES(change_pct), "
                "amount = VALUES(amount), float_cap = VALUES(float_cap), "
                "turnover = VALUES(turnover), seal_fund = VALUES(seal_fund), "
                "first_seal = VALUES(first_seal), last_seal = VALUES(last_seal), "
                "break_count = VALUES(break_count), board = VALUES(board), "
                "limit_stat = VALUES(limit_stat), industry = VALUES(industry)",
                [
                    (
                        row["trade_date"],
                        row["snapshot_ts"],
                        row["code"],
                        row["name"],
                        row["status"],
                        row.get("price"),
                        row.get("change_pct"),
                        row.get("amount"),
                        row.get("float_cap"),
                        row.get("turnover"),
                        row.get("seal_fund"),
                        row.get("first_seal", ""),
                        row.get("last_seal", ""),
                        row.get("break_count", 0),
                        row.get("board", 1),
                        row.get("limit_stat", ""),
                        row.get("industry", ""),
                    )
                    for row in stocks
                ],
            )
        if themes:
            cur.executemany(
                "INSERT INTO intraday_theme_snapshot "
                "(trade_date, snapshot_ts, theme, attack_score, rank_no, "
                "limit_up_count, new_5m, broken_count, break_rate, max_board, "
                "height_sum, seal_fund_sum, seal_ratio, amount_sum, amount_share, "
                "prev_premium, prev_positive, leaders) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                "ON DUPLICATE KEY UPDATE attack_score = VALUES(attack_score), "
                "rank_no = VALUES(rank_no), limit_up_count = VALUES(limit_up_count), "
                "new_5m = VALUES(new_5m), broken_count = VALUES(broken_count), "
                "break_rate = VALUES(break_rate), max_board = VALUES(max_board), "
                "height_sum = VALUES(height_sum), seal_fund_sum = VALUES(seal_fund_sum), "
                "seal_ratio = VALUES(seal_ratio), amount_sum = VALUES(amount_sum), "
                "amount_share = VALUES(amount_share), prev_premium = VALUES(prev_premium), "
                "prev_positive = VALUES(prev_positive), leaders = VALUES(leaders)",
                [
                    (
                        row["trade_date"],
                        row["snapshot_ts"],
                        row["theme"],
                        row["attack_score"],
                        row["rank_no"],
                        row["limit_up_count"],
                        row["new_5m"],
                        row["broken_count"],
                        row.get("break_rate"),
                        row["max_board"],
                        row["height_sum"],
                        row["seal_fund_sum"],
                        row.get("seal_ratio"),
                        row["amount_sum"],
                        row.get("amount_share"),
                        row.get("prev_premium"),
                        row.get("prev_positive"),
                        json.dumps(row.get("leaders", []), ensure_ascii=False),
                    )
                    for row in themes
                ],
            )
        if memberships:
            cur.executemany(
                "INSERT INTO intraday_stock_theme_snapshot "
                "(trade_date, snapshot_ts, code, theme, heat) "
                "VALUES (%s, %s, %s, %s, %s) "
                "ON DUPLICATE KEY UPDATE heat = VALUES(heat)",
                [
                    (
                        row["trade_date"],
                        row["snapshot_ts"],
                        row["code"],
                        row["theme"],
                        row["heat"],
                    )
                    for row in memberships
                ],
            )
        if quotes:
            cur.executemany(
                "INSERT INTO intraday_watch_quote "
                "(trade_date, snapshot_ts, code, change_pct, price) "
                "VALUES (%s, %s, %s, %s, %s) "
                "ON DUPLICATE KEY UPDATE change_pct = VALUES(change_pct), "
                "price = VALUES(price)",
                [
                    (
                        row["trade_date"],
                        row["snapshot_ts"],
                        row["code"],
                        row.get("change_pct"),
                        row.get("price"),
                    )
                    for row in quotes
                ],
            )
        _insert_intraday_meta(cur, meta)


def _insert_intraday_meta(cur, meta: dict) -> None:
    cur.execute(
        "INSERT INTO intraday_snapshot_meta "
        "(trade_date, snapshot_ts, status, stock_count, limit_up, broken, "
        "break_rate, prev_premium, prev_positive, amount_sum, other_count, "
        "used_ms, error) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
        "ON DUPLICATE KEY UPDATE status = VALUES(status), "
        "stock_count = VALUES(stock_count), limit_up = VALUES(limit_up), "
        "broken = VALUES(broken), break_rate = VALUES(break_rate), "
        "prev_premium = VALUES(prev_premium), prev_positive = VALUES(prev_positive), "
        "amount_sum = VALUES(amount_sum), other_count = VALUES(other_count), "
        "used_ms = VALUES(used_ms), error = VALUES(error)",
        (
            meta["trade_date"],
            meta["snapshot_ts"],
            meta["status"],
            meta.get("stock_count", 0),
            meta.get("limit_up", 0),
            meta.get("broken", 0),
            meta.get("break_rate"),
            meta.get("prev_premium"),
            meta.get("prev_positive"),
            meta.get("amount_sum"),
            meta.get("other_count", 0),
            meta.get("used_ms", 0),
            meta.get("error"),
        ),
    )


def cleanup_intraday(before_date: str) -> int:
    tables = (
        "intraday_snapshot_meta",
        "intraday_stock_snapshot",
        "intraday_theme_snapshot",
        "intraday_stock_theme_snapshot",
        "intraday_watch_quote",
    )
    removed = 0
    with transaction() as cur:
        for table in tables:
            removed += cur.execute(
                f"DELETE FROM {table} WHERE trade_date < %s", (before_date,)
            )
    return removed


# --------------------------------------------------------------- watchlist
def _watch_time(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return str(value)


def load_watchlist() -> dict:
    """分组、标的与成员关系；三张表用同一连接读，保证快照一致。

    表不存在（滚动发布）时返回空结构，而不是让整个接口失败。
    """
    try:
        with _dict_cursor() as cur:
            cur.execute(
                "SELECT g.id, g.name, g.sort_order, g.is_default, "
                "COUNT(gs.code) AS stock_count "
                "FROM watch_group g "
                "LEFT JOIN watch_group_stock gs ON gs.group_id = g.id "
                "GROUP BY g.id, g.name, g.sort_order, g.is_default "
                "ORDER BY g.sort_order, g.id"
            )
            group_rows = cur.fetchall()
            try:
                cur.execute(
                    "SELECT code, name, created_at, sort_order FROM watch_stock "
                    "ORDER BY sort_order, created_at DESC, code"
                )
                stock_rows = cur.fetchall()
            except pymysql.err.ProgrammingError:
                # 滚动发布：sort_order 尚未建列时退回创建时间排序
                cur.execute(
                    "SELECT code, name, created_at FROM watch_stock "
                    "ORDER BY created_at DESC, code"
                )
                stock_rows = cur.fetchall()
            try:
                cur.execute(
                    "SELECT group_id, code, sort_order FROM watch_group_stock "
                    "ORDER BY group_id, sort_order, added_at, code"
                )
                membership_rows = cur.fetchall()
                membership_has_order = True
            except pymysql.err.ProgrammingError:
                # 滚动发布：组内 sort_order 尚未建列时前端退回全局顺序
                cur.execute(
                    "SELECT group_id, code FROM watch_group_stock "
                    "ORDER BY group_id, added_at, code"
                )
                membership_rows = cur.fetchall()
                membership_has_order = False
    except pymysql.err.ProgrammingError:
        return {"groups": [], "default_group_id": None, "stocks": []}

    groups = [
        {
            "id": int(row["id"]),
            "name": row["name"],
            "sort_order": int(row["sort_order"] or 0),
            "is_default": bool(row["is_default"]),
            "count": int(row["stock_count"] or 0),
        }
        for row in group_rows
    ]
    group_order = {group["id"]: index for index, group in enumerate(groups)}
    memberships = {}
    group_orders = {}
    for row in membership_rows:
        code = str(row["code"])
        group_id = int(row["group_id"])
        memberships.setdefault(code, []).append(group_id)
        group_orders.setdefault(str(group_id), []).append(code)
    stocks = [
        {
            "code": str(row["code"]),
            "name": row["name"],
            "group_ids": sorted(
                set(memberships.get(str(row["code"]), [])),
                key=lambda gid: group_order.get(gid, 10**9),
            ),
            "added_at": _watch_time(row["created_at"]),
        }
        for row in stock_rows
    ]
    default_group_id = next(
        (group["id"] for group in groups if group["is_default"]), None
    )
    payload = {
        "groups": groups,
        "default_group_id": default_group_id,
        "stocks": stocks,
    }
    if membership_has_order:
        payload["group_orders"] = group_orders
    return payload


def find_watch_group_by_name(name: str, exclude_id: int | None = None) -> dict | None:
    if exclude_id is None:
        row = _read_one(
            "SELECT id, name, sort_order, is_default FROM watch_group WHERE name = %s",
            (name,),
        )
    else:
        row = _read_one(
            "SELECT id, name, sort_order, is_default FROM watch_group "
            "WHERE name = %s AND id <> %s",
            (name, exclude_id),
        )
    return None if not row else {
        "id": int(row["id"]),
        "name": row["name"],
        "sort_order": int(row["sort_order"] or 0),
        "is_default": bool(row["is_default"]),
    }


def load_watch_group_stocks(name: str) -> list[dict]:
    """按分组名取成员（组内顺序），用于「近期」列。表/列缺失时返回空列表。"""
    try:
        try:
            rows = _read(
                "SELECT gs.code, COALESCE(s.name, gs.code) AS name "
                "FROM watch_group g "
                "JOIN watch_group_stock gs ON gs.group_id = g.id "
                "LEFT JOIN watch_stock s ON s.code = gs.code "
                "WHERE g.name = %s "
                "ORDER BY gs.sort_order, gs.added_at, gs.code",
                (name,),
            )
        except pymysql.err.ProgrammingError:
            rows = _read(
                "SELECT gs.code, COALESCE(s.name, gs.code) AS name "
                "FROM watch_group g "
                "JOIN watch_group_stock gs ON gs.group_id = g.id "
                "LEFT JOIN watch_stock s ON s.code = gs.code "
                "WHERE g.name = %s "
                "ORDER BY gs.added_at, gs.code",
                (name,),
            )
    except pymysql.err.ProgrammingError:
        return []
    return [
        {"code": str(row["code"]), "name": str(row["name"])}
        for row in rows
    ]


def get_watch_group(group_id: int) -> dict | None:
    row = _read_one(
        "SELECT id, name, sort_order, is_default FROM watch_group WHERE id = %s",
        (group_id,),
    )
    if not row:
        return None
    return {
        "id": int(row["id"]),
        "name": row["name"],
        "sort_order": int(row["sort_order"] or 0),
        "is_default": bool(row["is_default"]),
    }


def existing_watch_group_ids(group_ids: list) -> set:
    ids = [int(gid) for gid in group_ids]
    if not ids:
        return set()
    placeholders = ",".join(["%s"] * len(ids))
    rows = _read(
        f"SELECT id FROM watch_group WHERE id IN ({placeholders})", tuple(ids)
    )
    return {int(row["id"]) for row in rows}


def create_watch_group(name: str) -> dict:
    with transaction() as cur:
        cur.execute("SELECT COALESCE(MAX(sort_order), 0) + 1 AS next_order FROM watch_group")
        sort_order = int(cur.fetchone()["next_order"] or 0)
        cur.execute(
            "INSERT INTO watch_group (name, sort_order) VALUES (%s, %s)",
            (name, sort_order),
        )
        return {
            "id": int(cur.lastrowid),
            "name": name,
            "sort_order": sort_order,
            "is_default": False,
            "count": 0,
        }


def rename_watch_group(group_id: int, name: str) -> dict | None:
    with transaction() as cur:
        cur.execute(
            "SELECT id, name, sort_order, is_default FROM watch_group WHERE id = %s",
            (group_id,),
        )
        row = cur.fetchone()
        if not row:
            return None
        cur.execute("UPDATE watch_group SET name = %s WHERE id = %s", (name, group_id))
        row["name"] = name
        return {
            "id": int(row["id"]),
            "name": row["name"],
            "sort_order": int(row["sort_order"] or 0),
            "is_default": bool(row["is_default"]),
        }


def delete_watch_group(group_id: int) -> dict | None:
    with transaction() as cur:
        cur.execute("SELECT id FROM watch_group WHERE id = %s", (group_id,))
        if not cur.fetchone():
            return None
        removed = cur.execute(
            "DELETE FROM watch_group_stock WHERE group_id = %s", (group_id,)
        )
        cur.execute("DELETE FROM watch_group WHERE id = %s", (group_id,))
        return {"id": int(group_id), "removed_memberships": int(removed)}


def ensure_default_watch_group() -> int:
    with transaction() as cur:
        cur.execute("SELECT id FROM watch_group WHERE is_default = 1 LIMIT 1")
        row = cur.fetchone()
        if row:
            return int(row["id"])
        cur.execute("SELECT COALESCE(MAX(sort_order), 0) + 1 AS next_order FROM watch_group")
        sort_order = int(cur.fetchone()["next_order"] or 0)
        try:
            cur.execute(
                "INSERT INTO watch_group (name, sort_order, is_default) "
                "VALUES (%s, %s, 1)",
                ("默认分组", sort_order),
            )
            return int(cur.lastrowid)
        except pymysql.err.IntegrityError:
            cur.execute("SELECT id FROM watch_group WHERE name = %s", ("默认分组",))
            row = cur.fetchone()
            if not row:
                raise
            cur.execute(
                "UPDATE watch_group SET is_default = 1 WHERE id = %s",
                (int(row["id"]),),
            )
            return int(row["id"])


def watch_stock_exists(code: str) -> bool:
    return _read_one("SELECT 1 AS ok FROM watch_stock WHERE code = %s", (code,)) is not None


def _watch_group_stock_has_order(cur) -> bool:
    try:
        cur.execute("SELECT sort_order FROM watch_group_stock LIMIT 1")
        cur.fetchall()
        return True
    except pymysql.err.ProgrammingError:
        return False


def upsert_watch_stock(code: str, name: str, group_ids: list) -> dict:
    ids = [int(gid) for gid in group_ids]
    with transaction() as cur:
        cur.execute("SELECT code FROM watch_stock WHERE code = %s", (code,))
        created = cur.fetchone() is None
        if created:
            cur.execute(
                "SELECT COALESCE(MIN(sort_order), 0) - 1 AS next_order FROM watch_stock"
            )
            sort_order = int(cur.fetchone()["next_order"])
            cur.execute(
                "INSERT INTO watch_stock (code, name, sort_order) VALUES (%s, %s, %s)",
                (code, name, sort_order),
            )
        else:
            cur.execute(
                "UPDATE watch_stock SET name = %s WHERE code = %s", (name, code)
            )
        if ids:
            placeholders = ",".join(["%s"] * len(ids))
            cur.execute(
                f"DELETE FROM watch_group_stock WHERE code = %s "
                f"AND group_id NOT IN ({placeholders})",
                (code, *ids),
            )
            has_order = _watch_group_stock_has_order(cur)
            if has_order:
                cur.execute(
                    "SELECT group_id FROM watch_group_stock WHERE code = %s", (code,)
                )
                present = {int(row["group_id"]) for row in cur.fetchall()}
            else:
                present = set()
            for group_id in ids:
                if group_id in present:
                    continue
                if has_order:
                    # 新加入的分组置顶（组内 sort_order 最小值 - 1）
                    cur.execute(
                        "SELECT COALESCE(MIN(sort_order), 0) - 1 AS next_order "
                        "FROM watch_group_stock WHERE group_id = %s",
                        (group_id,),
                    )
                    next_order = int(cur.fetchone()["next_order"])
                    cur.execute(
                        "INSERT IGNORE INTO watch_group_stock "
                        "(group_id, code, sort_order) VALUES (%s, %s, %s)",
                        (group_id, code, next_order),
                    )
                else:
                    cur.execute(
                        "INSERT IGNORE INTO watch_group_stock (group_id, code) "
                        "VALUES (%s, %s)",
                        (group_id, code),
                    )
        else:
            cur.execute(
                "DELETE FROM watch_group_stock WHERE code = %s", (code,)
            )
        return {
            "code": code,
            "name": name,
            "group_ids": ids,
            "created": created,
        }


def delete_watch_stock(code: str) -> bool:
    with transaction() as cur:
        cur.execute("SELECT code FROM watch_stock WHERE code = %s", (code,))
        if not cur.fetchone():
            return False
        cur.execute("DELETE FROM watch_group_stock WHERE code = %s", (code,))
        cur.execute("DELETE FROM watch_stock WHERE code = %s", (code,))
        return True


def reorder_watch_stocks(codes: list) -> dict | None:
    """按传入顺序重写 sort_order；代码集合与库中不一致时返回 None（需刷新）。"""
    ordered = [str(code) for code in codes]
    with transaction() as cur:
        cur.execute("SELECT code FROM watch_stock")
        existing = {str(row["code"]) for row in cur.fetchall()}
        if set(ordered) != existing:
            return None
        cur.executemany(
            "UPDATE watch_stock SET sort_order = %s WHERE code = %s",
            [(index, code) for index, code in enumerate(ordered)],
        )
        return {"count": len(ordered)}


def reorder_watch_group_stocks(group_id: int, codes: list) -> dict | None:
    """按传入顺序重写该分组的组内 sort_order；代码集合与库中不一致时返回 None。"""
    ordered = [str(code) for code in codes]
    with transaction() as cur:
        cur.execute(
            "SELECT code FROM watch_group_stock WHERE group_id = %s", (group_id,)
        )
        existing = {str(row["code"]) for row in cur.fetchall()}
        if set(ordered) != existing or len(ordered) != len(existing):
            return None
        cur.executemany(
            "UPDATE watch_group_stock SET sort_order = %s "
            "WHERE group_id = %s AND code = %s",
            [(index, group_id, code) for index, code in enumerate(ordered)],
        )
        return {"count": len(ordered)}


def find_stock_name(code: str) -> str | None:
    row = _read_one(
        "SELECT name FROM daily_stock WHERE code = %s "
        "ORDER BY trade_date DESC LIMIT 1",
        (code,),
    )
    return row["name"] if row else None
