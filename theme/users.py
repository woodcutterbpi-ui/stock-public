#!/usr/bin/env python3
"""本地页面账号与登录会话（MySQL，无外键）。

密码以 PBKDF2-SHA256 加盐存储；登录令牌只在库里保存 SHA-256 摘要。
"""
import argparse
import getpass
import hashlib
import hmac
import secrets
import sys
import threading
import time
from datetime import datetime, timedelta

import pymysql

import db_store

SESSION_COOKIE = "local_session"
SESSION_TTL_DAYS = 7
PBKDF2_ITERATIONS = 210_000
MAX_LOGIN_FAILURES = 5
LOGIN_WINDOW_SECONDS = 300

SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS app_user (
      id INT UNSIGNED NOT NULL AUTO_INCREMENT,
      username VARCHAR(64) NOT NULL,
      password_hash VARCHAR(255) NOT NULL,
      is_active TINYINT(1) NOT NULL DEFAULT 1,
      is_admin TINYINT(1) NOT NULL DEFAULT 0,
      created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
      last_login_at DATETIME NULL,
      PRIMARY KEY (id),
      UNIQUE KEY uk_app_user_username (username)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
    """
    CREATE TABLE IF NOT EXISTS app_session (
      token_hash CHAR(64) NOT NULL,
      user_id INT UNSIGNED NOT NULL,
      created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
      expires_at DATETIME NOT NULL,
      PRIMARY KEY (token_hash),
      KEY idx_app_session_user (user_id),
      KEY idx_app_session_expires (expires_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
)

_failures: dict[str, list[float]] = {}
_fail_lock = threading.Lock()


class UserNotFoundError(ValueError):
    pass


class DuplicateUserError(ValueError):
    pass


class LastAdminError(ValueError):
    pass


def _user_dict(row) -> dict:
    user = {
        "id": row["id"],
        "username": row["username"],
        "is_admin": bool(row.get("is_admin")),
        "is_active": bool(row.get("is_active", 1)),
        "role": "admin" if row.get("is_admin") else "member",
    }
    for key in ("created_at", "last_login_at"):
        if key in row:
            user[key] = row[key]
    return user


def init_schema() -> None:
    conn = db_store.connection()
    try:
        with conn.cursor() as cur:
            for ddl in SCHEMA:
                cur.execute(ddl)
    finally:
        conn.close()


def migrate() -> bool:
    """Add app_user.is_admin on an existing database. Returns True when altered."""
    conn = db_store.connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM information_schema.TABLES "
                "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='app_user'"
            )
            table_exists = cur.fetchone()[0]
            if not table_exists:
                init_schema()
                return True
            cur.execute(
                "SELECT COUNT(*) FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='app_user' "
                "AND COLUMN_NAME='is_admin'"
            )
            if cur.fetchone()[0]:
                return False
            cur.execute(
                "ALTER TABLE app_user ADD COLUMN is_admin TINYINT(1) "
                "NOT NULL DEFAULT 0 AFTER is_active"
            )
            return True
    finally:
        conn.close()


def normalize_username(value) -> str:
    text = str(value or "").strip()
    if not 2 <= len(text) <= 64:
        raise ValueError("用户名长度需为 2–64 个字符")
    if any(ch.isspace() for ch in text):
        raise ValueError("用户名不能包含空白字符")
    return text


def validate_password(password: str) -> None:
    if not 8 <= len(password) <= 128:
        raise ValueError("密码长度需为 8–128 个字符")


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt), PBKDF2_ITERATIONS
    )
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iterations, salt, expected = stored.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt), int(iterations)
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest.hex(), expected)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_user(username, password: str, is_admin: bool = False) -> dict:
    name = normalize_username(username)
    validate_password(password)
    conn = db_store.connection()
    try:
        with conn.cursor() as cur:
            try:
                cur.execute(
                    "INSERT INTO app_user (username, password_hash, is_admin) "
                    "VALUES (%s, %s, %s)",
                    (name, hash_password(password), 1 if is_admin else 0),
                )
            except pymysql.err.IntegrityError as exc:
                raise DuplicateUserError("用户名已存在") from exc
            user_id = cur.lastrowid
    finally:
        conn.close()
    return {
        "id": user_id,
        "username": name,
        "is_admin": bool(is_admin),
        "is_active": True,
        "role": "admin" if is_admin else "member",
    }


def get_user(user_id) -> dict | None:
    conn = db_store.connection()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(
                "SELECT id, username, is_admin, is_active, created_at, last_login_at "
                "FROM app_user WHERE id=%s",
                (user_id,),
            )
            row = cur.fetchone()
    finally:
        conn.close()
    return _user_dict(row) if row else None


def _user_id_by_username(cur, username) -> int:
    name = normalize_username(username)
    cur.execute("SELECT id FROM app_user WHERE username=%s", (name,))
    row = cur.fetchone()
    if not row:
        raise UserNotFoundError("用户不存在")
    return row["id"]


def _user_for_update(cur, user_id) -> dict:
    cur.execute(
        "SELECT id, username, is_admin, is_active FROM app_user WHERE id=%s FOR UPDATE",
        (user_id,),
    )
    row = cur.fetchone()
    if not row:
        raise UserNotFoundError("用户不存在")
    return row


def _assert_not_last_admin(cur, row) -> None:
    if not (row["is_admin"] and row["is_active"]):
        return
    cur.execute(
        "SELECT id FROM app_user WHERE is_admin=1 AND is_active=1 FOR UPDATE"
    )
    if len(cur.fetchall()) <= 1:
        raise LastAdminError("至少保留一名启用中的管理员")


def revoke_sessions(user_id) -> int:
    with db_store.transaction() as cur:
        cur.execute("DELETE FROM app_session WHERE user_id=%s", (user_id,))
        return cur.rowcount


def reset_password(username, password: str) -> dict:
    with db_store.transaction() as cur:
        user_id = _user_id_by_username(cur, username)
    return reset_password_by_id(user_id, password)


def reset_password_by_id(user_id, password: str) -> dict:
    validate_password(password)
    with db_store.transaction() as cur:
        row = _user_for_update(cur, user_id)
        cur.execute(
            "UPDATE app_user SET password_hash=%s WHERE id=%s",
            (hash_password(password), user_id),
        )
        cur.execute("DELETE FROM app_session WHERE user_id=%s", (user_id,))
    return {"id": user_id, "username": row["username"], "sessions_revoked": True}


def rename_user(username, new_username) -> dict:
    with db_store.transaction() as cur:
        user_id = _user_id_by_username(cur, username)
    return rename_user_by_id(user_id, new_username)


def rename_user_by_id(user_id, new_username) -> dict:
    new_name = normalize_username(new_username)
    with db_store.transaction() as cur:
        row = _user_for_update(cur, user_id)
        if new_name != row["username"]:
            try:
                cur.execute(
                    "UPDATE app_user SET username=%s WHERE id=%s",
                    (new_name, user_id),
                )
            except pymysql.err.IntegrityError as exc:
                raise DuplicateUserError("用户名已存在") from exc
    return {"id": user_id, "username": new_name, "previous": row["username"]}


def set_active(user_id, is_active: bool) -> dict:
    active = bool(is_active)
    with db_store.transaction() as cur:
        row = _user_for_update(cur, user_id)
        if not active:
            _assert_not_last_admin(cur, row)
            cur.execute("DELETE FROM app_session WHERE user_id=%s", (user_id,))
        cur.execute(
            "UPDATE app_user SET is_active=%s WHERE id=%s",
            (1 if active else 0, user_id),
        )
        row["is_active"] = 1 if active else 0
    return _user_dict(row)


def set_admin(user_id, is_admin: bool) -> dict:
    admin = bool(is_admin)
    with db_store.transaction() as cur:
        row = _user_for_update(cur, user_id)
        if not admin:
            _assert_not_last_admin(cur, row)
        cur.execute(
            "UPDATE app_user SET is_admin=%s WHERE id=%s",
            (1 if admin else 0, user_id),
        )
        row["is_admin"] = 1 if admin else 0
    return _user_dict(row)


def set_admin_by_username(username, is_admin: bool) -> dict:
    with db_store.transaction() as cur:
        user_id = _user_id_by_username(cur, username)
    return set_admin(user_id, is_admin)


def delete_user(username) -> dict:
    with db_store.transaction() as cur:
        user_id = _user_id_by_username(cur, username)
    return delete_user_by_id(user_id)


def delete_user_by_id(user_id) -> dict:
    with db_store.transaction() as cur:
        row = _user_for_update(cur, user_id)
        _assert_not_last_admin(cur, row)
        cur.execute("DELETE FROM app_session WHERE user_id=%s", (user_id,))
        cur.execute("DELETE FROM app_user WHERE id=%s", (user_id,))
    return {"id": user_id, "username": row["username"]}


def list_users() -> list:
    conn = db_store.connection()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(
                "SELECT id, username, is_admin, is_active, created_at, last_login_at "
                "FROM app_user ORDER BY id"
            )
            return [_user_dict(row) for row in cur.fetchall()]
    finally:
        conn.close()


def authenticate(username, password: str):
    name = str(username or "").strip()
    if not name or not password:
        return None
    with db_store.transaction() as cur:
        cur.execute(
            "SELECT id, username, password_hash, is_active, is_admin "
            "FROM app_user WHERE username=%s",
            (name,),
        )
        row = cur.fetchone()
        if not row or not row["is_active"]:
            return None
        if not verify_password(password, row["password_hash"]):
            return None
        cur.execute("UPDATE app_user SET last_login_at=NOW() WHERE id=%s", (row["id"],))
    return _user_dict(row)


def create_session(user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    expires = datetime.now() + timedelta(days=SESSION_TTL_DAYS)
    with db_store.transaction() as cur:
        cur.execute("DELETE FROM app_session WHERE expires_at <= NOW()")
        cur.execute(
            "INSERT INTO app_session (token_hash, user_id, expires_at) VALUES (%s, %s, %s)",
            (_token_hash(token), user_id, expires),
        )
    return token


def session_user(token):
    if not token:
        return None
    conn = db_store.connection()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(
                "SELECT u.id, u.username, u.is_active, u.is_admin FROM app_session s "
                "JOIN app_user u ON u.id = s.user_id "
                "WHERE s.token_hash=%s AND s.expires_at > NOW()",
                (_token_hash(token),),
            )
            row = cur.fetchone()
    finally:
        conn.close()
    if not row or not row["is_active"]:
        return None
    return _user_dict(row)


def delete_session(token) -> None:
    if not token:
        return
    conn = db_store.connection()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM app_session WHERE token_hash=%s", (_token_hash(token),))
    finally:
        conn.close()


def login_throttle_remaining(key: str) -> int:
    now = time.time()
    with _fail_lock:
        entries = [
            stamp
            for stamp in _failures.get(key, [])
            if now - stamp < LOGIN_WINDOW_SECONDS
        ]
        if entries:
            _failures[key] = entries
        else:
            _failures.pop(key, None)
    if len(entries) < MAX_LOGIN_FAILURES:
        return 0
    return int(LOGIN_WINDOW_SECONDS - (now - entries[0])) + 1


def record_login_failure(key: str) -> None:
    with _fail_lock:
        _failures.setdefault(key, []).append(time.time())


def clear_login_failures(key: str) -> None:
    with _fail_lock:
        _failures.pop(key, None)


def _read_password(value):
    if value:
        return value
    first = getpass.getpass("密码: ")
    second = getpass.getpass("再次输入密码: ")
    if first != second:
        raise SystemExit("两次输入的密码不一致")
    return first


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="本地页面账号管理")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="创建 app_user / app_session 表")
    sub.add_parser("migrate", help="为已有库补 app_user.is_admin 列")

    create = sub.add_parser("create-user", help="创建用户")
    create.add_argument("--username", required=True)
    create.add_argument("--password", help="不传则交互输入")
    create.add_argument("--admin", action="store_true", help="创建为管理员")

    grant = sub.add_parser("set-admin", help="授予 / 取消管理员角色")
    grant.add_argument("--username", required=True)
    grant.add_argument("--off", action="store_true", help="取消管理员角色")

    reset = sub.add_parser("reset-password", help="重置密码")
    reset.add_argument("--username", required=True)
    reset.add_argument("--password", help="不传则交互输入")

    rename = sub.add_parser("rename-user", help="修改用户名")
    rename.add_argument("--username", required=True)
    rename.add_argument("--new-username", required=True)

    remove = sub.add_parser("delete-user", help="删除用户及其会话")
    remove.add_argument("--username", required=True)

    sub.add_parser("list", help="列出用户")

    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            init_schema()
            print("用户表已就绪")
        elif args.command == "migrate":
            altered = migrate()
            print("已添加 is_admin 列" if altered else "is_admin 列已存在，无需迁移")
        elif args.command == "create-user":
            user = create_user(
                args.username, _read_password(args.password), args.admin
            )
            print(f"已创建用户 {user['username']} (id={user['id']})")
        elif args.command == "set-admin":
            user = set_admin_by_username(args.username, not args.off)
            action = "取消" if args.off else "授予"
            print(f"已{action} {user['username']} 的管理员角色")
        elif args.command == "reset-password":
            user = reset_password(args.username, _read_password(args.password))
            print(f"已重置 {user['username']} 的密码")
        elif args.command == "rename-user":
            user = rename_user(args.username, args.new_username)
            print(f"已将 {user['previous']} 重命名为 {user['username']}")
        elif args.command == "delete-user":
            user = delete_user(args.username)
            print(f"已删除用户 {user['username']} (id={user['id']})")
        elif args.command == "list":
            rows = list_users()
            if not rows:
                print("暂无用户")
            for row in rows:
                status = "启用" if row["is_active"] else "停用"
                role = "管理员" if row["is_admin"] else "普通"
                print(
                    f"{row['id']}\t{row['username']}\t{role}\t{status}\t"
                    f"创建 {row['created_at']}\t最近登录 {row['last_login_at'] or '—'}"
                )
    except ValueError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
