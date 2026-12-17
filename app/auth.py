"""Red-Team Hardened Multi-User Auth, Team Invite Codes & 3-Tier Visibility Engine.

Supports 40+ concurrent team members across fixed business groups:
- creative   : 创意组
- design     : 设计组
- ua_toutiao : 投放（头条）
- ua_tencent : 投放（腾讯）
- management : 管理/其他

Security guarantees:
- PBKDF2-HMAC-SHA256 (260k iterations) + constant-time compare + dummy hash on unknown users.
- Per-IP rate limiting on BOTH login and register (with periodic stale-key pruning).
- Team-bound Invite Codes OR Admin Approval (`is_active=0` pending) prevent cross-team self-registration spoofing.
- First-admin bootstrap restricted to loopback OR host-generated `admin_bootstrap_token.txt` / `XIANJIAN_INIT_ADMIN_TOKEN`.
- Revocable `ext_token` (`uid.token_version.exp.sig`) invalidated immediately on logout / password change / disable.
- Transitive batch record sharing ONLY expands visibility for records owned by the SAME batch owner (or legacy shared),
  preventing permanent declassification/revocation bypasses by non-owners.
- `can_edit_entity` strictly requires `can_view_entity` for admins (never edits another team's exclusive batch or any private draft).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
import uuid
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from .db import (
    DATA_DIR,
    db_list_batches,
    db_log_audit,
    db_write_tx,
    get_conn,
    harden_sensitive_path,
    init_db,
)

SESSION_COOKIE_NAME = "cw_session"
SESSION_TTL_SECONDS = 30 * 86400  # 30 days
EXT_TOKEN_TTL_SECONDS = 2 * 3600  # 2 hours for Chrome extension uploads

TEAM_GROUPS: List[Dict[str, str]] = [
    {"code": "creative", "label": "创意组"},
    {"code": "design", "label": "设计组"},
    {"code": "ua_toutiao", "label": "投放（头条）"},
    {"code": "ua_tencent", "label": "投放（腾讯）"},
    {"code": "management", "label": "管理/其他"},
]
TEAM_PREFIX_MAP: Dict[str, str] = {
    "creative": "CY",
    "design": "SJ",
    "ua_toutiao": "TT",
    "ua_tencent": "TX",
    "management": "GL",
}
TEAM_LABEL_MAP: Dict[str, str] = {t["code"]: t["label"] for t in TEAM_GROUPS}
VALID_TEAM_CODES: Set[str] = set(TEAM_LABEL_MAP.keys())
VALID_VISIBILITIES: Set[str] = {"public", "team", "private"}

_LOGGER = logging.getLogger("xianjian.auth")
_RATE_LOCK = threading.Lock()
_LOGIN_FAILS: Dict[str, List[float]] = {}
_REGISTER_ATTEMPTS: Dict[str, List[float]] = {}
_RATE_WINDOW_SEC = 300.0
_LOGIN_FAIL_MAX = 10
_LOGIN_IP_FAIL_MAX = 120
_REGISTER_MAX = 10
_DUMMY_SALT = b"cw_dummy_salt_01"


class RateLimitError(Exception):
    """Raised when login/registration attempts exceed the rate limit (maps to HTTP 429)."""


class AccountDisabledError(Exception):
    """Raised when an account is pending admin approval or disabled (maps to HTTP 403)."""


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def get_team_label(code: str) -> str:
    return TEAM_LABEL_MAP.get(str(code or "").strip(), str(code or "未分组"))


def _hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    iters = 260000
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iters, dklen=32)
    return f"pbkdf2_sha256${iters}${base64.b64encode(salt).decode('ascii')}${base64.b64encode(dk).decode('ascii')}"


def _verify_password(password: str, stored: str) -> bool:
    try:
        parts = str(stored or "").split("$")
        if len(parts) == 4 and parts[0] == "pbkdf2_sha256":
            iters = int(parts[1])
            salt = base64.b64decode(parts[2].encode("ascii"))
            expected = base64.b64decode(parts[3].encode("ascii"))
            dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iters, dklen=len(expected))
            return hmac.compare_digest(dk, expected)
        if len(parts) == 6 and parts[0] == "scrypt" and hasattr(hashlib, "scrypt"):
            n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
            salt = base64.b64decode(parts[4].encode("ascii"))
            expected = base64.b64decode(parts[5].encode("ascii"))
            dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=len(expected))
            return hmac.compare_digest(dk, expected)
        return False
    except Exception:
        return False


def _dummy_password_work(password: str) -> None:
    """Equalize login timing when username is not found."""
    try:
        hashlib.pbkdf2_hmac("sha256", str(password or "").encode("utf-8"), _DUMMY_SALT, 260000, dklen=32)
    except Exception:
        pass


def _hash_session_token(raw_token: str) -> str:
    return hashlib.sha256(str(raw_token or "").encode("utf-8")).hexdigest()


def _get_ext_hmac_secret() -> bytes:
    init_db()
    conn = get_conn()
    row = conn.execute("SELECT v FROM kv_meta WHERE k = 'ext_hmac_secret'").fetchone()
    if row and row["v"]:
        return row["v"].encode("ascii")
    with db_write_tx() as tx:
        row2 = tx.execute("SELECT v FROM kv_meta WHERE k = 'ext_hmac_secret'").fetchone()
        if row2 and row2["v"]:
            return row2["v"].encode("ascii")
        sec = secrets.token_hex(32)
        tx.execute("INSERT OR REPLACE INTO kv_meta (k, v) VALUES ('ext_hmac_secret', ?)", (sec,))
        return sec.encode("ascii")


def _generate_team_code(team_code: str) -> str:
    prefix = TEAM_PREFIX_MAP.get(team_code, "TM")
    alphabet = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
    body = "".join(secrets.choice(alphabet) for _ in range(5))
    return f"{prefix}-{body}"


def get_team_invite_codes() -> Dict[str, str]:
    """Ensure every team group has a random invite code stored in kv_meta and return {team_code: code}."""
    init_db()
    conn = get_conn()
    row = conn.execute("SELECT v FROM kv_meta WHERE k = 'team_invite_codes'").fetchone()
    codes: Dict[str, str] = {}
    if row and row["v"]:
        try:
            loaded = json.loads(row["v"])
            if isinstance(loaded, dict):
                codes = {str(k): str(v) for k, v in loaded.items() if str(k) in VALID_TEAM_CODES and str(v).strip()}
        except Exception:
            codes = {}
    missing = [tc for tc in VALID_TEAM_CODES if tc not in codes]
    if missing:
        with db_write_tx() as tx:
            row2 = tx.execute("SELECT v FROM kv_meta WHERE k = 'team_invite_codes'").fetchone()
            if row2 and row2["v"]:
                try:
                    loaded = json.loads(row2["v"])
                    if isinstance(loaded, dict):
                        codes = {str(k): str(v) for k, v in loaded.items() if str(k) in VALID_TEAM_CODES and str(v).strip()}
                except Exception:
                    pass
            changed = False
            for tc in VALID_TEAM_CODES:
                if tc not in codes:
                    codes[tc] = _generate_team_code(tc)
                    changed = True
            if changed:
                tx.execute(
                    "INSERT OR REPLACE INTO kv_meta (k, v) VALUES ('team_invite_codes', ?)",
                    (json.dumps(codes, ensure_ascii=False),),
                )
    return codes


def rotate_team_invite_code(actor_user_id: str, team_code: str) -> Dict[str, str]:
    tc = str(team_code or "").strip()
    if tc not in VALID_TEAM_CODES:
        raise ValueError("非法的小组编号。")
    init_db()
    with db_write_tx() as tx:
        codes: Dict[str, str] = {}
        row = tx.execute("SELECT v FROM kv_meta WHERE k = 'team_invite_codes'").fetchone()
        if row and row["v"]:
            try:
                loaded = json.loads(row["v"])
                if isinstance(loaded, dict):
                    codes = {
                        str(k): str(v)
                        for k, v in loaded.items()
                        if str(k) in VALID_TEAM_CODES and str(v).strip()
                    }
            except Exception:
                codes = {}
        for k_tc in VALID_TEAM_CODES:
            if k_tc not in codes:
                codes[k_tc] = _generate_team_code(k_tc)
        codes[tc] = _generate_team_code(tc)
        tx.execute(
            "INSERT OR REPLACE INTO kv_meta (k, v) VALUES ('team_invite_codes', ?)",
            (json.dumps(codes, ensure_ascii=False),),
        )
    db_log_audit(actor_user_id, "rotate_invite_code", tc)
    return codes


def resolve_team_by_invite_code(raw_code: str) -> Optional[str]:
    cand = re.sub(r"\s+", "", str(raw_code or "")).upper()
    if not cand:
        return None
    codes = get_team_invite_codes()
    for tc, expected in codes.items():
        if hmac.compare_digest(cand, expected.upper()):
            return tc
    return None


def get_or_create_admin_bootstrap_token() -> str:
    """Return host bootstrap token for initial LAN admin setup (env override or data/admin_bootstrap_token.txt)."""
    env_tok = str(os.environ.get("XIANJIAN_INIT_ADMIN_TOKEN") or "").strip()
    if env_tok:
        return env_tok
    init_db()
    conn = get_conn()
    row = conn.execute("SELECT v FROM kv_meta WHERE k = 'admin_bootstrap_token'").fetchone()
    if row and row["v"]:
        tok = str(row["v"])
    else:
        with db_write_tx() as tx:
            row2 = tx.execute("SELECT v FROM kv_meta WHERE k = 'admin_bootstrap_token'").fetchone()
            if row2 and row2["v"]:
                tok = str(row2["v"])
            else:
                tok = "ADM-" + secrets.token_hex(6).upper()
                tx.execute("INSERT OR REPLACE INTO kv_meta (k, v) VALUES ('admin_bootstrap_token', ?)", (tok,))
    if not has_any_admin():
        tok_file = DATA_DIR / "admin_bootstrap_token.txt"
        try:
            tok_file.write_text(tok + "\n", encoding="utf-8")
            harden_sensitive_path(tok_file)
        except Exception as exc:
            _LOGGER.warning("Failed to write admin bootstrap token file %s: %s", tok_file, exc)
    return tok


def _clear_admin_bootstrap_token_file() -> None:
    try:
        (DATA_DIR / "admin_bootstrap_token.txt").unlink(missing_ok=True)
    except OSError:
        pass


def _get_user_token_version(user_id: str) -> int:
    init_db()
    conn = get_conn()
    row = conn.execute("SELECT token_version FROM users WHERE id = ?", (user_id,)).fetchone()
    return int(row["token_version"]) if row else 0


def bump_user_token_version(user_id: str) -> None:
    """Immediately revoke all previously issued ext_tokens for `user_id`."""
    init_db()
    with db_write_tx() as tx:
        tx.execute("UPDATE users SET token_version = COALESCE(token_version, 1) + 1 WHERE id = ?", (user_id,))


def issue_ext_token(user_id: str) -> Dict[str, Any]:
    """Issue a short-lived, revocable HMAC-signed token scoped ONLY to Chrome extension uploads."""
    uid = str(user_id or "").strip()
    if not uid:
        raise ValueError("Missing user_id")
    tver = _get_user_token_version(uid)
    if tver <= 0:
        raise ValueError("User not found")
    exp = int(time.time()) + EXT_TOKEN_TTL_SECONDS
    msg = f"{uid}.{tver}.{exp}".encode("ascii")
    sig = hmac.new(_get_ext_hmac_secret(), msg, hashlib.sha256).hexdigest()
    return {
        "ext_token": f"{uid}.{tver}.{exp}.{sig}",
        "expires_at": exp,
    }


def verify_ext_token(token: str) -> Optional[Dict[str, Any]]:
    raw = str(token or "").strip()
    if not raw:
        return None
    parts = raw.split(".")
    if len(parts) != 4:
        return None
    uid, tver_s, exp_s, sig = parts
    try:
        tver = int(tver_s)
        exp = int(exp_s)
    except ValueError:
        return None
    if exp < int(time.time()):
        return None
    expected = hmac.new(_get_ext_hmac_secret(), f"{uid}.{tver}.{exp}".encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    init_db()
    conn = get_conn()
    row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    if not row or not row["is_active"]:
        return None
    if int(row["token_version"] or 1) != tver:
        return None
    return _public_user(row)


def _public_user(row: Any) -> Dict[str, Any]:
    team = str(row["team_group"] or "")
    return {
        "id": str(row["id"]),
        "username": str(row["username"]),
        "display_name": str(row["display_name"]),
        "team_group": team,
        "team_label": get_team_label(team),
        "role": str(row["role"] or "member"),
        "is_active": bool(row["is_active"]),
        "created_at": str(row["created_at"] or ""),
        "last_login_at": str(row["last_login_at"] or ""),
    }


def has_any_user() -> bool:
    init_db()
    conn = get_conn()
    r = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()
    return bool(r and int(r["c"]) > 0)


def has_any_admin() -> bool:
    init_db()
    conn = get_conn()
    r = conn.execute("SELECT COUNT(*) AS c FROM users WHERE role = 'admin' AND is_active = 1").fetchone()
    return bool(r and int(r["c"]) > 0)


def get_user_by_id(user_id: str) -> Optional[Dict[str, Any]]:
    uid = str(user_id or "").strip()
    if not uid:
        return None
    init_db()
    conn = get_conn()
    row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    return _public_user(row) if row else None


def get_user_by_username(username: str) -> Optional[Dict[str, Any]]:
    uname = str(username or "").strip()
    if not uname:
        return None
    init_db()
    conn = get_conn()
    row = conn.execute("SELECT * FROM users WHERE username = ? COLLATE NOCASE", (uname,)).fetchone()
    return _public_user(row) if row else None


def _prune_rate_map_locked(m: Dict[str, List[float]], now: float) -> None:
    if len(m) > 256:
        stale = [k for k, arr in m.items() if not arr or (now - arr[-1]) >= _RATE_WINDOW_SEC]
        for k in stale:
            m.pop(k, None)


def _check_login_rate_limit(key: str, *, max_attempts: int = _LOGIN_FAIL_MAX) -> bool:
    now = time.time()
    with _RATE_LOCK:
        _prune_rate_map_locked(_LOGIN_FAILS, now)
        arr = [ts for ts in _LOGIN_FAILS.get(key, []) if now - ts < _RATE_WINDOW_SEC]
        if arr:
            _LOGIN_FAILS[key] = arr
        else:
            _LOGIN_FAILS.pop(key, None)
        return len(arr) >= max_attempts


def _record_login_failure(key: str) -> None:
    now = time.time()
    with _RATE_LOCK:
        _prune_rate_map_locked(_LOGIN_FAILS, now)
        arr = [ts for ts in _LOGIN_FAILS.get(key, []) if now - ts < _RATE_WINDOW_SEC]
        arr.append(now)
        _LOGIN_FAILS[key] = arr


def _clear_login_failures(key: str, *, ip_key: str = "") -> None:
    now = time.time()
    with _RATE_LOCK:
        prev_user_fails = [ts for ts in _LOGIN_FAILS.pop(key, []) if now - ts < _RATE_WINDOW_SEC]
        if ip_key and prev_user_fails and ip_key in _LOGIN_FAILS:
            ip_arr = [ts for ts in _LOGIN_FAILS.get(ip_key, []) if now - ts < _RATE_WINDOW_SEC]
            decay = min(len(prev_user_fails), len(ip_arr))
            if decay > 0:
                ip_arr = ip_arr[decay:]
            if ip_arr:
                _LOGIN_FAILS[ip_key] = ip_arr
            else:
                _LOGIN_FAILS.pop(ip_key, None)


def _consume_register_rate_limit(client_key: str) -> None:
    now = time.time()
    key = str(client_key or "unknown")
    with _RATE_LOCK:
        _prune_rate_map_locked(_REGISTER_ATTEMPTS, now)
        arr = [ts for ts in _REGISTER_ATTEMPTS.get(key, []) if now - ts < _RATE_WINDOW_SEC]
        if len(arr) >= _REGISTER_MAX:
            raise RateLimitError("注册请求过于频繁，请 5 分钟后再试。")
        arr.append(now)
        _REGISTER_ATTEMPTS[key] = arr


def register_user(
    *,
    username: str,
    team_group: str,
    password: str,
    display_name: str = "",
    invite_code: str = "",
    bootstrap_token: str = "",
    is_loopback: bool = False,
    client_key: str = "",
) -> Tuple[Dict[str, Any], bool]:
    """Register a user and return (user_dict, is_immediately_active).

    Anti-spoofing & anti-takeover rules:
    1. First-admin bootstrap ONLY succeeds if `is_loopback=True` OR `bootstrap_token` matches the host-generated
       admin bootstrap token (`data/admin_bootstrap_token.txt` / `XIANJIAN_INIT_ADMIN_TOKEN`).
    2. For normal members:
       - If a valid team `invite_code` is provided: the user is bound to THAT invite code's team and activated immediately.
       - If no invite code is provided: the account is created with `is_active=0` (pending Admin approval) so nobody can
         self-assign into another team (`ua_toutiao` vs `ua_tencent`) to read team-private shares.
    """
    _consume_register_rate_limit(client_key)
    uname = re.sub(r"[\r\n\t]+", " ", str(username or "")).strip()
    if len(uname) < 2 or len(uname) > 32:
        raise ValueError("姓名/账号长度需在 2~32 个字符之间。")
    if any(ord(ch) < 32 for ch in uname):
        raise ValueError("姓名/账号包含非法控制字符。")
    pwd = str(password or "")
    if len(pwd) < 6 or len(pwd) > 128:
        raise ValueError("密码长度需在 6~128 位之间。")
    dname = re.sub(r"[\r\n\t]+", " ", str(display_name or "")).strip() or uname
    if len(dname) > 32:
        dname = dname[:32]

    init_db()
    need_admin_bootstrap = not has_any_admin()
    role = "member"
    is_active = 0
    resolved_team = str(team_group or "").strip()

    if need_admin_bootstrap:
        expected_bt = get_or_create_admin_bootstrap_token()
        supplied_bt = str(bootstrap_token or "").strip()
        if not is_loopback and not (supplied_bt and hmac.compare_digest(supplied_bt.upper(), expected_bt.upper())):
            raise PermissionError(
                "首次创建管理员账号需在本机操作，或填写管理员初始化口令（见主机 data/admin_bootstrap_token.txt）。"
            )
        if resolved_team not in VALID_TEAM_CODES:
            raise ValueError("请选择所属业务小组。")
        role = "admin"
        is_active = 1
    else:
        inv_raw = str(invite_code or "").strip()
        if inv_raw:
            inv_team = resolve_team_by_invite_code(inv_raw)
            if not inv_team:
                raise ValueError("小组邀请码无效，请向组长/管理员索取对应小组的邀请码，或留空提交等待管理员审批。")
            # Invite code authoritatively determines team membership (cannot spoof into another team!)
            resolved_team = inv_team
            is_active = 1
        else:
            if resolved_team not in VALID_TEAM_CODES:
                raise ValueError("请选择所属业务小组（创意组 / 设计组 / 投放（头条） / 投放（腾讯） / 管理/其他）。")
            # Pending admin approval until activated
            is_active = 0

    pw_hash = _hash_password(pwd)
    now_s = _now_str()
    uid = "u_" + uuid.uuid4().hex[:10]

    with db_write_tx() as tx:
        dup = tx.execute("SELECT id FROM users WHERE username = ? COLLATE NOCASE", (uname,)).fetchone()
        if dup:
            raise ValueError(f"账号「{uname}」已注册，请直接登录或联系管理员重置密码。")
        # Re-check active admin count inside write lock to prevent concurrent first-admin race!
        adm_cnt = tx.execute("SELECT COUNT(*) AS c FROM users WHERE role = 'admin' AND is_active = 1").fetchone()
        if role == "admin" and adm_cnt and int(adm_cnt["c"]) > 0:
            role = "member"
            is_active = 0
        tx.execute(
            """
            INSERT INTO users (id, username, display_name, team_group, role, password_hash, is_active, token_version, created_at, last_login_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
            """,
            (uid, uname, dname, resolved_team, role, pw_hash, is_active, now_s, now_s if is_active else ""),
        )
    if role == "admin":
        _clear_admin_bootstrap_token_file()
        get_team_invite_codes()  # Pre-generate team invite codes immediately for the new admin
    db_log_audit(uid, "user_register", uid, f"team={resolved_team}, role={role}, active={is_active}")
    conn = get_conn()
    row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    return _public_user(row), bool(is_active)


def authenticate_user(username: str, password: str, *, client_key: str = "") -> Dict[str, Any]:
    uname = str(username or "").strip()
    pwd = str(password or "")
    rl_key = f"{client_key}:{uname.lower()}"
    ip_rl_key = f"ip:{client_key}" if client_key else ""
    if _check_login_rate_limit(rl_key) or (ip_rl_key and _check_login_rate_limit(ip_rl_key, max_attempts=_LOGIN_IP_FAIL_MAX)):
        raise RateLimitError("登录失败次数过多，请 5 分钟后再试或联系管理员重置密码。")
    if not uname or not pwd:
        _record_login_failure(rl_key)
        if ip_rl_key:
            _record_login_failure(ip_rl_key)
        raise ValueError("请输入姓名/账号和密码。")

    init_db()
    conn = get_conn()
    row = conn.execute("SELECT * FROM users WHERE username = ? COLLATE NOCASE", (uname,)).fetchone()
    if not row:
        _dummy_password_work(pwd)
        _record_login_failure(rl_key)
        if ip_rl_key:
            _record_login_failure(ip_rl_key)
        raise ValueError("账号或密码不正确。")
    if not _verify_password(pwd, str(row["password_hash"] or "")):
        _record_login_failure(rl_key)
        if ip_rl_key:
            _record_login_failure(ip_rl_key)
        raise ValueError("账号或密码不正确。")
    if not row["is_active"]:
        if not row["last_login_at"]:
            raise AccountDisabledError("账号已提交注册，正等待管理员在「成员与存储管理」中一键启用（或向管理员索取本组邀请码）。")
        raise AccountDisabledError("该账号已被管理员停用，请联系管理员。")

    _clear_login_failures(rl_key, ip_key=ip_rl_key)
    now_s = _now_str()
    with db_write_tx() as tx:
        tx.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (now_s, row["id"]))
    row2 = conn.execute("SELECT * FROM users WHERE id = ?", (row["id"],)).fetchone()
    return _public_user(row2)


def create_session(user_id: str, *, user_agent: str = "") -> str:
    init_db()
    raw_token = secrets.token_urlsafe(32)
    t_hash = _hash_session_token(raw_token)
    now = time.time()
    exp = now + SESSION_TTL_SECONDS
    with db_write_tx() as tx:
        tx.execute("DELETE FROM sessions WHERE expires_at < ?", (now,))
        tx.execute(
            """
            INSERT INTO sessions (token_hash, user_id, created_at, expires_at, last_seen_at, user_agent)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (t_hash, user_id, now, exp, now, str(user_agent or "")[:200]),
        )
    return raw_token


def get_user_from_session_token(raw_token: str) -> Optional[Dict[str, Any]]:
    tok = str(raw_token or "").strip()
    if not tok:
        return None
    init_db()
    conn = get_conn()
    t_hash = _hash_session_token(tok)
    now = time.time()
    row = conn.execute(
        """
        SELECT u.*, s.expires_at, s.last_seen_at
        FROM sessions s
        JOIN users u ON u.id = s.user_id
        WHERE s.token_hash = ?
        """,
        (t_hash,),
    ).fetchone()
    if not row:
        return None
    if float(row["expires_at"]) < now:
        try:
            with db_write_tx() as tx:
                tx.execute("DELETE FROM sessions WHERE token_hash = ?", (t_hash,))
        except Exception as exc:
            _LOGGER.warning("Failed to delete expired session: %s", exc)
        return None
    if not row["is_active"]:
        return None
    if now - float(row["last_seen_at"] or 0) > 600:
        try:
            with db_write_tx() as tx:
                tx.execute(
                    "UPDATE sessions SET last_seen_at = ?, expires_at = ? WHERE token_hash = ?",
                    (now, now + SESSION_TTL_SECONDS, t_hash),
                )
        except Exception as exc:
            _LOGGER.warning("Failed to slide session TTL: %s", exc)
    return _public_user(row)


def revoke_session(raw_token: str, *, revoke_ext_tokens: bool = True) -> None:
    tok = str(raw_token or "").strip()
    if not tok:
        return
    init_db()
    t_hash = _hash_session_token(tok)
    with db_write_tx() as tx:
        row = tx.execute("SELECT user_id FROM sessions WHERE token_hash = ?", (t_hash,)).fetchone()
        tx.execute("DELETE FROM sessions WHERE token_hash = ?", (t_hash,))
        if revoke_ext_tokens and row and row["user_id"]:
            tx.execute(
                "UPDATE users SET token_version = COALESCE(token_version, 1) + 1 WHERE id = ?",
                (row["user_id"],),
            )


def change_own_password(user_id: str, old_password: str, new_password: str, *, keep_session_token: str = "") -> None:
    if len(str(new_password or "")) < 6 or len(str(new_password or "")) > 128:
        raise ValueError("新密码长度需在 6~128 位之间。")
    init_db()
    conn = get_conn()
    row = conn.execute("SELECT password_hash FROM users WHERE id = ?", (user_id,)).fetchone()
    if not row or not _verify_password(old_password, str(row["password_hash"] or "")):
        raise ValueError("当前密码不正确。")
    new_hash = _hash_password(new_password)
    keep_hash = _hash_session_token(keep_session_token) if keep_session_token else ""
    with db_write_tx() as tx:
        tx.execute(
            "UPDATE users SET password_hash = ?, token_version = COALESCE(token_version, 1) + 1 WHERE id = ?",
            (new_hash, user_id),
        )
        if keep_hash:
            tx.execute("DELETE FROM sessions WHERE user_id = ? AND token_hash != ?", (user_id, keep_hash))
        else:
            tx.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
    db_log_audit(user_id, "change_password", user_id)


def list_all_users_with_stats() -> List[Dict[str, Any]]:
    init_db()
    conn = get_conn()
    users = conn.execute("SELECT * FROM users ORDER BY is_active ASC, role ASC, created_at ASC").fetchall()
    rec_counts = {
        r["owner_user_id"]: int(r["c"])
        for r in conn.execute("SELECT owner_user_id, COUNT(*) AS c FROM records GROUP BY owner_user_id").fetchall()
    }
    bat_counts = {
        r["owner_user_id"]: int(r["c"])
        for r in conn.execute("SELECT owner_user_id, COUNT(*) AS c FROM batches GROUP BY owner_user_id").fetchall()
    }
    out: List[Dict[str, Any]] = []
    for u in users:
        pub = _public_user(u)
        pub["records_count"] = rec_counts.get(pub["id"], 0)
        pub["batches_count"] = bat_counts.get(pub["id"], 0)
        out.append(pub)
    return out


def admin_update_user(
    actor_user_id: str,
    target_user_id: str,
    *,
    team_group: Optional[str] = None,
    role: Optional[str] = None,
    is_active: Optional[bool] = None,
    reset_password: Optional[str] = None,
) -> Dict[str, Any]:
    init_db()
    conn = get_conn()
    row = conn.execute("SELECT * FROM users WHERE id = ?", (target_user_id,)).fetchone()
    if not row:
        raise KeyError("未找到该用户。")

    updates: List[str] = []
    params: List[Any] = []
    details: List[str] = []
    invalidate_tokens = False

    if team_group is not None:
        tg = str(team_group).strip()
        if tg not in VALID_TEAM_CODES:
            raise ValueError("非法的小组编号。")
        updates.append("team_group = ?")
        params.append(tg)
        details.append(f"team={tg}")

    if role is not None:
        rl = str(role).strip().lower()
        if rl not in ("admin", "member"):
            raise ValueError("角色仅支持 admin 或 member。")
        if target_user_id == actor_user_id and rl != "admin":
            raise ValueError("不能取消自己的管理员权限，请由其他管理员操作。")
        updates.append("role = ?")
        params.append(rl)
        details.append(f"role={rl}")

    if is_active is not None:
        if target_user_id == actor_user_id and not is_active:
            raise ValueError("不能停用自己的账号。")
        updates.append("is_active = ?")
        params.append(1 if is_active else 0)
        details.append(f"active={int(bool(is_active))}")
        if not is_active:
            invalidate_tokens = True

    if reset_password is not None and str(reset_password) != "":
        rp = str(reset_password)
        if len(rp) < 6 or len(rp) > 128:
            raise ValueError("重置密码长度需在 6~128 位之间。")
        updates.append("password_hash = ?")
        params.append(_hash_password(rp))
        details.append("password_reset")
        invalidate_tokens = True

    if invalidate_tokens:
        updates.append("token_version = COALESCE(token_version, 1) + 1")

    if updates:
        with db_write_tx() as tx:
            # P2-6: Prevent concurrent demotion/deactivation of the last active admin inside write lock
            cur_t = tx.execute("SELECT role, is_active FROM users WHERE id = ?", (target_user_id,)).fetchone()
            if cur_t and str(cur_t["role"] or "") == "admin" and int(cur_t["is_active"] or 0) == 1:
                next_role = str(role).strip().lower() if role is not None else "admin"
                next_active = bool(is_active) if is_active is not None else True
                if next_role != "admin" or not next_active:
                    other_adm = tx.execute(
                        "SELECT COUNT(*) AS c FROM users WHERE role = 'admin' AND is_active = 1 AND id != ?",
                        (target_user_id,),
                    ).fetchone()
                    if not other_adm or int(other_adm["c"]) == 0:
                        raise ValueError("系统至少需要保留 1 位活跃管理员，无法停用或降级最后一位管理员。")
            params.append(target_user_id)
            tx.execute(f"UPDATE users SET {', '.join(updates)} WHERE id = ?", tuple(params))
            if invalidate_tokens:
                tx.execute("DELETE FROM sessions WHERE user_id = ?", (target_user_id,))
        db_log_audit(actor_user_id, "admin_update_user", target_user_id, ", ".join(details))

    updated = conn.execute("SELECT * FROM users WHERE id = ?", (target_user_id,)).fetchone()
    return _public_user(updated)


# ============================================================
# 3-Tier Visibility & Authorization Rules (Zero Escalation)
# ============================================================
def normalize_visibility(
    visibility: Optional[str],
    visible_teams: Optional[Iterable[str]] = None,
    *,
    owner_team: str = "",
    default: str = "private",
) -> Tuple[str, List[str]]:
    vis = str(visibility or default).strip().lower()
    if vis not in VALID_VISIBILITIES:
        vis = default if default in VALID_VISIBILITIES else "private"
    if vis != "team":
        return vis, []
    cleaned: List[str] = []
    seen: Set[str] = set()
    for t in (visible_teams or []):
        code = str(t or "").strip()
        if code in VALID_TEAM_CODES and code not in seen:
            seen.add(code)
            cleaned.append(code)
    if not cleaned and owner_team in VALID_TEAM_CODES:
        cleaned = [owner_team]
    return "team", cleaned


def visibility_label(visibility: str, visible_teams: Optional[List[str]] = None) -> str:
    vis = str(visibility or "public").strip().lower()
    if vis == "private":
        return "仅自己可见"
    if vis == "team":
        teams = [get_team_label(t) for t in (visible_teams or []) if t in VALID_TEAM_CODES]
        if not teams:
            return "组内可见"
        if len(teams) <= 2:
            return "仅 " + " / ".join(teams)
        return f"组内可见 ({len(teams)}组)"
    return "全组公开"


def is_admin_user(user: Optional[Dict[str, Any]]) -> bool:
    return bool(user and str(user.get("role") or "").strip().lower() == "admin")


def can_view_entity(
    user: Optional[Dict[str, Any]],
    entity: Optional[Dict[str, Any]],
    *,
    allow_admin_audit: bool = False,
) -> bool:
    if not user or not entity:
        return False
    if allow_admin_audit and is_admin_user(user):
        return True
    uid = str(user.get("id") or "")
    u_team = str(user.get("team_group") or "")
    owner_id = str(entity.get("owner_user_id") or "")
    if owner_id and owner_id == uid:
        return True
    vis = str(entity.get("visibility") or "public").strip().lower()
    if vis == "public":
        return True
    if vis == "private":
        # Strictly owner-only in normal views; admins only bypass via explicit on-demand audit mode.
        return False
    if vis == "team":
        v_teams = entity.get("visible_teams")
        if isinstance(v_teams, str):
            try:
                v_teams = json.loads(v_teams)
            except Exception:
                v_teams = []
        allowed = [str(x).strip() for x in (v_teams or []) if str(x).strip()]
        if not allowed:
            ot = str(entity.get("owner_team") or "").strip()
            if ot:
                allowed = [ot]
        return bool(u_team and u_team in allowed)
    return False


def can_edit_entity(user: Optional[Dict[str, Any]], entity: Optional[Dict[str, Any]]) -> bool:
    """Owners edit their own items; Admins may edit ONLY public/legacy/own-viewable shared items (NEVER private or other teams' exclusive shares!)."""
    if not user or not entity:
        return False
    uid = str(user.get("id") or "")
    owner_id = str(entity.get("owner_user_id") or "")
    if owner_id and owner_id == uid:
        return True
    if str(user.get("role") or "") == "admin":
        vis = str(entity.get("visibility") or "public").strip().lower()
        if vis == "private":
            return False
        if not owner_id:
            return True
        # Admin can manage public decks or team decks they are actually authorized to view
        return can_view_entity(user, entity)
    return False


def record_visibility_allows_batch(
    rec: Dict[str, Any],
    batch_owner_id: str,
    batch_vis: str,
    batch_vteams: Optional[List[str]] = None,
) -> bool:
    """Prevent non-owners from placing someone else's private/team record into a wider-visibility batch."""
    rec_owner = str(rec.get("owner_user_id") or "")
    if not rec_owner or rec_owner == str(batch_owner_id or ""):
        return True
    rec_vis = str(rec.get("visibility") or "public").strip().lower()
    if rec_vis == "public":
        return True
    if rec_vis == "private":
        return False
    # rec_vis == "team": non-owner can ONLY reference inside a private batch or a team batch whose teams are a subset
    b_vis = str(batch_vis or "private").strip().lower()
    if b_vis == "private":
        return True
    if b_vis == "public":
        return False
    rec_allowed = set(rec.get("visible_teams") or [])
    if not rec_allowed and rec.get("owner_team"):
        rec_allowed.add(str(rec.get("owner_team")))
    b_allowed = set(batch_vteams or [])
    return bool(b_allowed and b_allowed.issubset(rec_allowed))


def get_batch_granted_record_ids(user: Optional[Dict[str, Any]]) -> Set[str]:
    """Return record_ids transitively granted via visible batches — STRICTLY limited to records owned by that batch's owner (or legacy unowned).

    Prevents permanent declassification / revocation bypass if a non-owner copies a record_id into another batch!
    """
    if not user:
        return set()
    init_db()
    conn = get_conn()
    # Map record_id -> owner_user_id via lightweight indexed SQL column (no full JSON parse!)
    rec_owners = {
        str(r["id"]): str(r["owner_user_id"] or "")
        for r in conn.execute("SELECT id, owner_user_id FROM records").fetchall()
    }
    allowed_ids: Set[str] = set()
    for b in db_list_batches():
        if not can_view_entity(user, b):
            continue
        b_owner = str(b.get("owner_user_id") or "")
        for it in b.get("items") or []:
            rid = str(it.get("record_id") or "").strip()
            if not rid or rid not in rec_owners:
                continue
            r_owner = rec_owners[rid]
            # Only the record's own owner (or legacy shared record) may grant transitive access via their batch
            if not r_owner or r_owner == b_owner:
                allowed_ids.add(rid)
    return allowed_ids


def can_view_record(
    user: Optional[Dict[str, Any]],
    rec: Optional[Dict[str, Any]],
    *,
    batch_granted_ids: Optional[Set[str]] = None,
    allow_admin_audit: bool = False,
) -> bool:
    if not user or not rec:
        return False
    if allow_admin_audit and is_admin_user(user):
        return True
    if can_view_entity(user, rec, allow_admin_audit=False):
        return True
    rid = str(rec.get("id") or "").strip()
    if not rid:
        return False
    granted = batch_granted_ids if batch_granted_ids is not None else get_batch_granted_record_ids(user)
    return rid in granted


def filter_by_scope(
    user: Dict[str, Any],
    items: List[Dict[str, Any]],
    scope: str = "all",
    *,
    team_filter: str = "",
    owner_user_id: str = "",
) -> List[Dict[str, Any]]:
    sc = str(scope or "all").strip().lower()
    tf = str(team_filter or "").strip()
    of = str(owner_user_id or "").strip()
    uid = str(user.get("id") or "")
    is_adm = is_admin_user(user)
    is_audit_scope = is_adm and sc == "admin_all"
    out: List[Dict[str, Any]] = []
    for item in items:
        if not can_view_entity(user, item, allow_admin_audit=is_audit_scope):
            continue
        vis = str(item.get("visibility") or "public").strip().lower()
        owner_id = str(item.get("owner_user_id") or "")
        if sc == "admin_all":
            if not is_adm:
                continue
            if of:
                if of == "__legacy__":
                    if owner_id:
                        continue
                elif owner_id != of:
                    continue
        elif sc == "mine":
            if owner_id != uid:
                continue
        elif sc == "private":
            if not (owner_id == uid and vis == "private"):
                continue
        elif sc == "team":
            if vis != "team":
                continue
        elif sc == "public":
            if vis != "public":
                continue
        if tf and tf in VALID_TEAM_CODES:
            item_teams = set(item.get("visible_teams") or [])
            if item.get("owner_team"):
                item_teams.add(str(item.get("owner_team")))
            if tf not in item_teams:
                continue
        out.append(item)
    return out
