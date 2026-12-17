"""SQLite WAL Persistence Layer for 40-Person Multi-Team Creative Workbench (Red-Team Hardened).

Hardened guarantees:
- Explicit `db_write_tx()` with `BEGIN IMMEDIATE` and guaranteed `conn.rollback()` on any exception (zero transaction leaks).
- Indexed lookups by `file_sha256`, `design_id`, `material_id`, `local_upload_name`, `frames_dir_id`, and `owner_user_id`.
- Targeted `db_upsert_batch` / `db_delete_batch` (never clobbers concurrently created batches).
- Strict lossless JSON migration (never marks migrated if an import error occurs; extracts embedded `perf_raw_rows`).
- Thread-safe background online daily backups (`sqlite3.Connection.backup()`) + `0o600`/NTFS ACL hardening on DB & backups.
- Safe cold/hot MP4 retention cleanup respecting active jobs, starred records, public/team/pinned batches, and recent record age.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional, Set, Tuple

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = (
    Path(os.environ.get("XIANJIAN_DATA_DIR") or "").expanduser()
    if os.environ.get("XIANJIAN_DATA_DIR")
    else (BASE_DIR / "data")
)
UPLOADS_DIR = DATA_DIR / "uploads"
FRAMES_DIR = DATA_DIR / "frames"
BACKUPS_DIR = DATA_DIR / "backups"
DB_PATH = DATA_DIR / "workbench.db"
LEGACY_HISTORY_FILE = DATA_DIR / "history.json"
LEGACY_BATCHES_FILE = DATA_DIR / "batches.json"
LEGACY_BATCH_METRICS_DIR = DATA_DIR / "batch_metrics"

_LOGGER = logging.getLogger("xianjian.db")
_DB_INIT_LOCK = threading.RLock()
_DB_WRITE_LOCK = threading.RLock()
_BACKUP_LOCK = threading.Lock()
_INITIALIZED_PATH: Optional[str] = None
_THREAD_LOCAL = threading.local()
_LAST_BACKUP_DAY: str = ""


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def harden_sensitive_path(path: Path) -> None:
    """Restrict sensitive SQLite DB / backup files to current OS user (POSIX 0o600 + Windows NTFS icacls)."""
    try:
        if not path.exists():
            return
        if os.name == "nt":
            user = (os.environ.get("USERNAME") or "").strip()
            if user:
                subprocess.run(
                    ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:(R,W)"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                )
        else:
            os.chmod(path, 0o600)
    except Exception as exc:
        _LOGGER.warning("Failed to harden sensitive path %s: %s", path, exc)


def get_db_path() -> Path:
    return DB_PATH


def get_conn() -> sqlite3.Connection:
    """Return a thread-local SQLite connection configured with WAL mode and autocommit (`isolation_level=None`)."""
    target = str(DB_PATH)
    conn: Optional[sqlite3.Connection] = getattr(_THREAD_LOCAL, "conn", None)
    conn_path: Optional[str] = getattr(_THREAD_LOCAL, "conn_path", None)
    tx_depth: int = int(getattr(_THREAD_LOCAL, "tx_depth", 0) or 0)
    if conn is not None and conn_path == target:
        try:
            if conn.in_transaction and tx_depth <= 0:
                conn.rollback()
            conn.execute("SELECT 1")
            return conn
        except sqlite3.Error:
            try:
                conn.close()
            except Exception:
                pass
            _THREAD_LOCAL.conn = None
            _THREAD_LOCAL.tx_depth = 0

    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    # isolation_level=None gives explicit, deterministic transaction control via db_write_tx()
    conn = sqlite3.connect(target, timeout=30.0, check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA busy_timeout=15000;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA temp_store=MEMORY;")
    conn.execute("PRAGMA cache_size=-32000;")
    _THREAD_LOCAL.conn = conn
    _THREAD_LOCAL.conn_path = target
    _THREAD_LOCAL.tx_depth = 0
    return conn


@contextmanager
def db_write_tx() -> Iterator[sqlite3.Connection]:
    """Acquire process write lock + SQLite BEGIN IMMEDIATE (or nested SAVEPOINT) with guaranteed rollback."""
    with _DB_WRITE_LOCK:
        conn = get_conn()
        depth = int(getattr(_THREAD_LOCAL, "tx_depth", 0) or 0)
        if depth <= 0:
            conn.execute("BEGIN IMMEDIATE")
            _THREAD_LOCAL.tx_depth = 1
            try:
                yield conn
                conn.execute("COMMIT")
            except BaseException:
                try:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise
            finally:
                _THREAD_LOCAL.tx_depth = 0
        else:
            sp_name = f"sp_tx_{depth}"
            conn.execute(f"SAVEPOINT {sp_name}")
            _THREAD_LOCAL.tx_depth = depth + 1
            try:
                yield conn
                conn.execute(f"RELEASE SAVEPOINT {sp_name}")
            except BaseException:
                try:
                    if conn.in_transaction:
                        conn.execute(f"ROLLBACK TO SAVEPOINT {sp_name}")
                        conn.execute(f"RELEASE SAVEPOINT {sp_name}")
                except Exception:
                    pass
                raise
            finally:
                _THREAD_LOCAL.tx_depth = depth


def close_thread_conn() -> None:
    conn = getattr(_THREAD_LOCAL, "conn", None)
    if conn is not None:
        try:
            if conn.in_transaction:
                conn.rollback()
            conn.close()
        except Exception:
            pass
    _THREAD_LOCAL.conn = None
    _THREAD_LOCAL.conn_path = None
    _THREAD_LOCAL.tx_depth = 0


def init_db(*, auto_migrate: bool = True) -> None:
    """Create schema idempotently, apply lightweight column upgrades, and migrate legacy JSON files losslessly."""
    global _INITIALIZED_PATH
    target = str(DB_PATH)
    with _DB_INIT_LOCK:
        if _INITIALIZED_PATH == target and DB_PATH.exists():
            return
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
        FRAMES_DIR.mkdir(parents=True, exist_ok=True)
        conn = get_conn()
        with _DB_WRITE_LOCK:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS kv_meta (
                    k TEXT PRIMARY KEY,
                    v TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    username TEXT UNIQUE NOT NULL COLLATE NOCASE,
                    display_name TEXT NOT NULL,
                    team_group TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'member',
                    password_hash TEXT NOT NULL,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    token_version INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    last_login_at TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    last_seen_at REAL NOT NULL,
                    user_agent TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
                CREATE INDEX IF NOT EXISTS idx_sessions_exp ON sessions(expires_at);

                CREATE TABLE IF NOT EXISTS records (
                    id TEXT PRIMARY KEY,
                    owner_user_id TEXT NOT NULL DEFAULT '',
                    owner_name TEXT NOT NULL DEFAULT '',
                    owner_team TEXT NOT NULL DEFAULT '',
                    visibility TEXT NOT NULL DEFAULT 'public',
                    visible_teams_json TEXT NOT NULL DEFAULT '[]',
                    design_id TEXT NOT NULL DEFAULT '',
                    material_id TEXT NOT NULL DEFAULT '',
                    file_sha256 TEXT NOT NULL DEFAULT '',
                    source_platform TEXT NOT NULL DEFAULT '',
                    analysis_type TEXT NOT NULL DEFAULT 'buying_ad',
                    title TEXT NOT NULL DEFAULT '',
                    starred INTEGER NOT NULL DEFAULT 0,
                    archive_category TEXT NOT NULL DEFAULT '',
                    local_upload_name TEXT NOT NULL DEFAULT '',
                    frames_dir_id TEXT NOT NULL DEFAULT '',
                    media_purged INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_records_created ON records(created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_records_design ON records(design_id);
                CREATE INDEX IF NOT EXISTS idx_records_material ON records(material_id);
                CREATE INDEX IF NOT EXISTS idx_records_sha ON records(file_sha256);
                CREATE INDEX IF NOT EXISTS idx_records_owner ON records(owner_user_id);
                CREATE INDEX IF NOT EXISTS idx_records_vis ON records(visibility);
                CREATE INDEX IF NOT EXISTS idx_records_upload ON records(local_upload_name);
                CREATE INDEX IF NOT EXISTS idx_records_frames ON records(frames_dir_id);

                CREATE TABLE IF NOT EXISTS batches (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    owner_user_id TEXT NOT NULL DEFAULT '',
                    owner_name TEXT NOT NULL DEFAULT '',
                    owner_team TEXT NOT NULL DEFAULT '',
                    visibility TEXT NOT NULL DEFAULT 'public',
                    visible_teams_json TEXT NOT NULL DEFAULT '[]',
                    category TEXT NOT NULL DEFAULT '周会复盘',
                    pinned INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_batches_updated ON batches(pinned DESC, updated_at DESC);
                CREATE INDEX IF NOT EXISTS idx_batches_owner ON batches(owner_user_id);
                CREATE INDEX IF NOT EXISTS idx_batches_vis ON batches(visibility);

                CREATE TABLE IF NOT EXISTS batch_metrics_store (
                    batch_id TEXT PRIMARY KEY REFERENCES batches(id) ON DELETE CASCADE,
                    filename TEXT NOT NULL DEFAULT '',
                    uploaded_at TEXT NOT NULL DEFAULT '',
                    rows_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    user_id TEXT NOT NULL DEFAULT '',
                    action TEXT NOT NULL,
                    target_id TEXT NOT NULL DEFAULT '',
                    detail TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_log(ts DESC);

                CREATE TABLE IF NOT EXISTS material_tags (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    record_id TEXT NOT NULL,
                    tag TEXT NOT NULL,
                    color TEXT NOT NULL DEFAULT 'blue',
                    created_by_user_id TEXT NOT NULL DEFAULT '',
                    created_by_name TEXT NOT NULL DEFAULT '',
                    created_by_team TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    UNIQUE(record_id, tag)
                );
                CREATE INDEX IF NOT EXISTS idx_mat_tags_rec ON material_tags(record_id);

                CREATE TABLE IF NOT EXISTS material_comments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    record_id TEXT NOT NULL,
                    user_id TEXT NOT NULL DEFAULT '',
                    user_name TEXT NOT NULL DEFAULT '',
                    user_team TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL,
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    timecode_sec REAL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_mat_comments_rec ON material_comments(record_id, created_at DESC);
                """
            )
            # Idempotent column upgrade for existing DBs created before token_version existed
            user_cols = {r["name"] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
            if "token_version" not in user_cols:
                conn.execute("ALTER TABLE users ADD COLUMN token_version INTEGER NOT NULL DEFAULT 1")

        # Harden permissions on DB & WAL/SHM sidecars
        for p in (DB_PATH, Path(str(DB_PATH) + "-wal"), Path(str(DB_PATH) + "-shm")):
            harden_sensitive_path(p)

        if auto_migrate:
            migrate_legacy_json_to_sqlite()
            _reconcile_record_indexes_v2()
        _INITIALIZED_PATH = target


def _extract_frames_dir_id(rec: Dict[str, Any]) -> str:
    explicit = str(rec.get("frames_dir_id") or "").strip()
    if explicit and re.fullmatch(r"[A-Za-z0-9_\-]+", explicit):
        return explicit
    media_frames = (rec.get("media_info") or {}).get("frames") if isinstance(rec.get("media_info"), dict) else None
    frames_list = media_frames if isinstance(media_frames, list) and media_frames else (rec.get("frames") or [])
    for fr in frames_list:
        url = str((fr or {}).get("url") or "")
        m = re.search(r"/media/frames/([A-Za-z0-9_\-]+)/", url)
        if m:
            return m.group(1)
    rid = str(rec.get("id") or "").strip()
    return rid if re.fullmatch(r"[A-Za-z0-9_\-]+", rid) else ""


def _extract_local_upload_name(rec: Dict[str, Any]) -> str:
    raw = str(rec.get("local_upload_name") or "").strip()
    if raw:
        return Path(raw).name
    mi = rec.get("media_info") if isinstance(rec.get("media_info"), dict) else {}
    vurl = str(mi.get("video_url") or "").strip()
    if "/media/uploads/" in vurl:
        return Path(vurl.split("/media/uploads/", 1)[1].split("?", 1)[0]).name
    return ""


def _extract_source_platform(rec: Dict[str, Any]) -> str:
    sp = str(rec.get("source_platform") or "").strip().lower()
    if sp in ("zeus", "mkt", "douyin", "local", "upload"):
        return sp
    ing = rec.get("ingest_info") if isinstance(rec.get("ingest_info"), dict) else {}
    ing_sp = str(ing.get("source_platform") or "").strip().lower()
    if ing_sp in ("zeus", "mkt", "douyin", "local", "upload"):
        return ing_sp
    mi = rec.get("media_info") if isinstance(rec.get("media_info"), dict) else {}
    s_url = " ".join([
        str(ing.get("source_url") or ""),
        str(rec.get("source_url") or ""),
        str(mi.get("source_url") or ""),
        str(rec.get("raw_query") or ""),
    ]).lower()
    if "zeus.example.com" in s_url or "cdn.example.com" in s_url or rec.get("zeus_meta"):
        return "zeus"
    if "mkt.example.com" in s_url or rec.get("mkt_meta"):
        return "mkt"
    if "douyin.com" in s_url or "iesdouyin.com" in s_url or rec.get("douyin_meta"):
        return "douyin"
    return "local"


def _record_row_tuple(rec: Dict[str, Any]) -> Tuple[Any, ...]:
    rid = str(rec.get("id") or "").strip()
    now_s = _now_str()
    created_at = str(rec.get("created_at") or now_s)
    updated_at = str(rec.get("updated_at") or created_at)
    owner_user_id = str(rec.get("owner_user_id") or "").strip()
    owner_name = str(rec.get("owner_name") or "").strip()
    owner_team = str(rec.get("owner_team") or "").strip()
    vis = str(rec.get("visibility") or "public").strip().lower()
    if vis not in ("public", "team", "private"):
        vis = "public"
    v_teams = rec.get("visible_teams")
    if not isinstance(v_teams, list):
        v_teams = []
    v_teams_clean = [str(x).strip() for x in v_teams if str(x).strip()]

    design_id = str(rec.get("design_id") or "").strip()
    material_id = str(rec.get("material_id") or "").strip()
    file_sha256 = str(rec.get("file_sha256") or "").strip().lower()
    src_plat = _extract_source_platform(rec)
    atype = str(rec.get("analysis_type") or (rec.get("report") or {}).get("analysis_type") or "buying_ad").strip()
    title = str(rec.get("title") or "").strip()
    starred = 1 if rec.get("starred") else 0
    archive_cat = str(rec.get("archive_category") or "").strip()
    local_up = _extract_local_upload_name(rec)
    frames_dir_id = _extract_frames_dir_id(rec)
    media_purged = 1 if rec.get("media_purged") else 0

    payload_copy = dict(rec)
    payload_copy["owner_user_id"] = owner_user_id
    payload_copy["owner_name"] = owner_name
    payload_copy["owner_team"] = owner_team
    payload_copy["visibility"] = vis
    payload_copy["visible_teams"] = v_teams_clean
    payload_copy["source_platform"] = src_plat
    payload_copy["local_upload_name"] = local_up
    payload_copy["frames_dir_id"] = frames_dir_id
    payload_copy["media_purged"] = bool(media_purged)
    payload_copy["updated_at"] = updated_at
    payload_json = json.dumps(payload_copy, ensure_ascii=False)

    return (
        rid,
        owner_user_id,
        owner_name,
        owner_team,
        vis,
        json.dumps(v_teams_clean, ensure_ascii=False),
        design_id,
        material_id,
        file_sha256,
        src_plat,
        atype,
        title,
        starred,
        archive_cat,
        local_up,
        frames_dir_id,
        media_purged,
        created_at,
        updated_at,
        payload_json,
    )


def _batch_row_tuple(b: Dict[str, Any]) -> Tuple[Any, ...]:
    bid = str(b.get("id") or "").strip()
    now_s = _now_str()
    name = str(b.get("name") or "未命名合集").strip()
    owner_user_id = str(b.get("owner_user_id") or "").strip()
    owner_name = str(b.get("owner_name") or "").strip()
    owner_team = str(b.get("owner_team") or "").strip()
    vis = str(b.get("visibility") or "public").strip().lower()
    if vis not in ("public", "team", "private"):
        vis = "public"
    v_teams = b.get("visible_teams")
    if not isinstance(v_teams, list):
        v_teams = []
    v_teams_clean = [str(x).strip() for x in v_teams if str(x).strip()]
    cat = str(b.get("category") or "周会复盘").strip()
    pinned = 1 if b.get("pinned") else 0
    created_at = str(b.get("created_at") or now_s)
    updated_at = str(b.get("updated_at") or created_at)

    payload_copy = dict(b)
    payload_copy.pop("perf_raw_rows", None)
    payload_copy["owner_user_id"] = owner_user_id
    payload_copy["owner_name"] = owner_name
    payload_copy["owner_team"] = owner_team
    payload_copy["visibility"] = vis
    payload_copy["visible_teams"] = v_teams_clean
    payload_copy["category"] = cat
    payload_copy["pinned"] = bool(pinned)
    payload_copy["updated_at"] = updated_at
    payload_json = json.dumps(payload_copy, ensure_ascii=False)
    return (
        bid,
        name,
        owner_user_id,
        owner_name,
        owner_team,
        vis,
        json.dumps(v_teams_clean, ensure_ascii=False),
        cat,
        pinned,
        created_at,
        updated_at,
        payload_json,
    )


def migrate_legacy_json_to_sqlite() -> Dict[str, int]:
    """One-time lossless migration from legacy history.json / batches.json / batch_metrics/*.json.

    Never sets migrated_json_v1='1' if any legacy file fails to read or parse.
    """
    conn = get_conn()
    row = conn.execute("SELECT v FROM kv_meta WHERE k = 'migrated_json_v1'").fetchone()
    if row and row["v"] == "1":
        return {"records": 0, "batches": 0, "metrics": 0}

    rec_cnt = 0
    bat_cnt = 0
    met_cnt = 0

    with db_write_tx() as tx:
        row2 = tx.execute("SELECT v FROM kv_meta WHERE k = 'migrated_json_v1'").fetchone()
        if row2 and row2["v"] == "1":
            return {"records": 0, "batches": 0, "metrics": 0}

        if LEGACY_HISTORY_FILE.exists():
            raw_h = json.loads(LEGACY_HISTORY_FILE.read_text(encoding="utf-8"))
            if not isinstance(raw_h, list):
                raise ValueError("Legacy history.json root is not a list")
            for rec in raw_h:
                if not isinstance(rec, dict) or not rec.get("id"):
                    continue
                rec.setdefault("owner_user_id", "")
                rec.setdefault("owner_name", "历史共享库")
                rec.setdefault("owner_team", "")
                rec.setdefault("visibility", "public")
                rec.setdefault("visible_teams", [])
                tx.execute(
                    """
                    INSERT OR IGNORE INTO records (
                        id, owner_user_id, owner_name, owner_team, visibility, visible_teams_json,
                        design_id, material_id, file_sha256, source_platform, analysis_type, title,
                        starred, archive_category, local_upload_name, frames_dir_id, media_purged,
                        created_at, updated_at, payload_json
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    _record_row_tuple(rec),
                )
                rec_cnt += 1

        if LEGACY_BATCHES_FILE.exists():
            raw_b = json.loads(LEGACY_BATCHES_FILE.read_text(encoding="utf-8"))
            if not isinstance(raw_b, list):
                raise ValueError("Legacy batches.json root is not a list")
            for b in raw_b:
                if not isinstance(b, dict) or not b.get("id"):
                    continue
                b = dict(b)
                b.setdefault("owner_user_id", "")
                b.setdefault("owner_name", "历史共享库")
                b.setdefault("owner_team", "")
                b.setdefault("visibility", "public")
                b.setdefault("visible_teams", [])
                embedded_perf = b.pop("perf_raw_rows", None)
                tx.execute(
                    """
                    INSERT OR IGNORE INTO batches (
                        id, name, owner_user_id, owner_name, owner_team, visibility, visible_teams_json,
                        category, pinned, created_at, updated_at, payload_json
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    _batch_row_tuple(b),
                )
                bat_cnt += 1
                if isinstance(embedded_perf, list) and embedded_perf:
                    pm = b.get("perf_meta") if isinstance(b.get("perf_meta"), dict) else {}
                    tx.execute(
                        """
                        INSERT OR IGNORE INTO batch_metrics_store (batch_id, filename, uploaded_at, rows_json)
                        VALUES (?, ?, ?, ?)
                        """,
                        (
                            b["id"],
                            str(pm.get("filename") or "投放数据表"),
                            str(pm.get("uploaded_at") or _now_str()[:16]),
                            json.dumps(embedded_perf, ensure_ascii=False),
                        ),
                    )
                    met_cnt += 1

        if LEGACY_BATCH_METRICS_DIR.exists() and LEGACY_BATCH_METRICS_DIR.is_dir():
            for mf in LEGACY_BATCH_METRICS_DIR.glob("*.json"):
                bid = mf.stem
                rows = json.loads(mf.read_text(encoding="utf-8"))
                if not isinstance(rows, list):
                    continue
                b_row = tx.execute("SELECT payload_json FROM batches WHERE id = ?", (bid,)).fetchone()
                if not b_row:
                    continue
                pm = {}
                try:
                    pm = (json.loads(b_row["payload_json"]) or {}).get("perf_meta") or {}
                except Exception:
                    pm = {}
                tx.execute(
                    """
                    INSERT OR IGNORE INTO batch_metrics_store (batch_id, filename, uploaded_at, rows_json)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        bid,
                        str(pm.get("filename") or "投放数据表"),
                        str(pm.get("uploaded_at") or _now_str()[:16]),
                        json.dumps(rows, ensure_ascii=False),
                    ),
                )
                met_cnt += 1

        tx.execute("INSERT OR REPLACE INTO kv_meta (k, v) VALUES ('migrated_json_v1', '1')")
    return {"records": rec_cnt, "batches": bat_cnt, "metrics": met_cnt}


def _reconcile_record_indexes_v2() -> None:
    """One-time index backfill fixing frames_dir_id, source_platform, local_upload_name & embedded perf_raw_rows."""
    conn = get_conn()
    row = conn.execute("SELECT v FROM kv_meta WHERE k = 'reconciled_idx_v2'").fetchone()
    if row and row["v"] == "1":
        return
    with db_write_tx() as tx:
        row2 = tx.execute("SELECT v FROM kv_meta WHERE k = 'reconciled_idx_v2'").fetchone()
        if row2 and row2["v"] == "1":
            return
        for r in tx.execute("SELECT id, payload_json FROM records").fetchall():
            try:
                rec = json.loads(r["payload_json"])
                if not isinstance(rec, dict) or not rec.get("id"):
                    continue
                tup = _record_row_tuple(rec)
                tx.execute(
                    """
                    UPDATE records SET
                        source_platform=?, local_upload_name=?, frames_dir_id=?, payload_json=?
                    WHERE id=?
                    """,
                    (tup[9], tup[14], tup[15], tup[19], r["id"]),
                )
            except Exception as exc:
                _LOGGER.warning("reconcile record %s skipped: %s", r["id"], exc)
        for b_row in tx.execute("SELECT id, payload_json FROM batches").fetchall():
            try:
                b = json.loads(b_row["payload_json"])
                if not isinstance(b, dict):
                    continue
                embedded = b.pop("perf_raw_rows", None)
                if isinstance(embedded, list) and embedded:
                    pm = b.get("perf_meta") if isinstance(b.get("perf_meta"), dict) else {}
                    tx.execute(
                        """
                        INSERT OR IGNORE INTO batch_metrics_store (batch_id, filename, uploaded_at, rows_json)
                        VALUES (?, ?, ?, ?)
                        """,
                        (
                            b_row["id"],
                            str(pm.get("filename") or "投放数据表"),
                            str(pm.get("uploaded_at") or _now_str()[:16]),
                            json.dumps(embedded, ensure_ascii=False),
                        ),
                    )
                    tx.execute(
                        "UPDATE batches SET payload_json=? WHERE id=?",
                        (json.dumps(b, ensure_ascii=False), b_row["id"]),
                    )
            except Exception as exc:
                _LOGGER.warning("reconcile batch %s skipped: %s", b_row["id"], exc)
        tx.execute("INSERT OR REPLACE INTO kv_meta (k, v) VALUES ('reconciled_idx_v2', '1')")


def maybe_daily_backup_db() -> None:
    """Thread-safe non-blocking daily online SQLite backup (rolling 14 days, hardened ACL)."""
    global _LAST_BACKUP_DAY
    today = datetime.now().strftime("%Y-%m-%d")
    if _LAST_BACKUP_DAY == today:
        return
    if not _BACKUP_LOCK.acquire(blocking=False):
        return

    def _run_backup() -> None:
        global _LAST_BACKUP_DAY
        try:
            if not DB_PATH.exists():
                return
            day_dir = BACKUPS_DIR / today
            dst = day_dir / "workbench.db"
            if dst.exists():
                _LAST_BACKUP_DAY = today
                return
            day_dir.mkdir(parents=True, exist_ok=True)
            if os.name != "nt":
                try:
                    os.chmod(BACKUPS_DIR, 0o700)
                    os.chmod(day_dir, 0o700)
                except OSError:
                    pass
            tmp = day_dir / f".workbench.db.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp"
            # Pre-create temp backup with restricted 0o600 permissions BEFORE copying user hashes/sessions
            fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            os.close(fd)
            harden_sensitive_path(tmp)
            src_conn = sqlite3.connect(str(DB_PATH), timeout=15.0)
            dst_conn = sqlite3.connect(str(tmp), timeout=15.0)
            try:
                src_conn.backup(dst_conn)
            finally:
                dst_conn.close()
                src_conn.close()
            os.replace(str(tmp), str(dst))
            harden_sensitive_path(dst)
            _LAST_BACKUP_DAY = today
            dirs = sorted([
                d for d in BACKUPS_DIR.iterdir()
                if d.is_dir() and re.fullmatch(r"\d{4}-\d{2}-\d{2}", d.name)
            ])
            for old in dirs[:-14]:
                shutil.rmtree(old, ignore_errors=True)
        except Exception as exc:
            _LOGGER.warning("daily sqlite backup skipped: %s", exc)
        finally:
            _BACKUP_LOCK.release()

    try:
        threading.Thread(target=_run_backup, daemon=True, name="sqlite-daily-backup").start()
    except Exception:
        _BACKUP_LOCK.release()


# ============================================================
# Records CRUD & Indexed Queries
# ============================================================
def db_list_records(*, limit: Optional[int] = None) -> List[Dict[str, Any]]:
    init_db()
    conn = get_conn()
    sql = "SELECT payload_json FROM records ORDER BY created_at DESC"
    params: Tuple[Any, ...] = ()
    if limit is not None and limit > 0:
        sql += " LIMIT ?"
        params = (int(limit),)
    rows = conn.execute(sql, params).fetchall()
    out: List[Dict[str, Any]] = []
    for r in rows:
        try:
            obj = json.loads(r["payload_json"])
            if isinstance(obj, dict):
                out.append(obj)
        except Exception:
            continue
    return out


def db_find_records_by_tokens(
    *,
    file_sha256: str = "",
    design_ids: Optional[Iterable[str]] = None,
    material_ids: Optional[Iterable[str]] = None,
) -> List[Dict[str, Any]]:
    """Fast indexed lookup avoiding full-table JSON scan for high-frequency precheck/cache lookups."""
    init_db()
    conn = get_conn()
    clauses: List[str] = []
    params: List[Any] = []
    sha = str(file_sha256 or "").strip().lower()
    if sha:
        clauses.append("file_sha256 = ?")
        params.append(sha)
    dids = [str(x).strip() for x in (design_ids or []) if str(x).strip()]
    if dids:
        placeholders = ",".join("?" for _ in dids)
        clauses.append(f"design_id IN ({placeholders})")
        params.extend(dids)
    mids = [str(x).strip() for x in (material_ids or []) if str(x).strip()]
    if mids:
        placeholders = ",".join("?" for _ in mids)
        clauses.append(f"material_id IN ({placeholders})")
        params.extend(mids)
    if not clauses:
        return []
    sql = f"SELECT payload_json FROM records WHERE {' OR '.join(clauses)} ORDER BY created_at DESC"
    rows = conn.execute(sql, tuple(params)).fetchall()
    out: List[Dict[str, Any]] = []
    for r in rows:
        try:
            obj = json.loads(r["payload_json"])
            if isinstance(obj, dict):
                out.append(obj)
        except Exception:
            continue
    return out


def db_list_records_by_owner(owner_user_id: str) -> List[Dict[str, Any]]:
    init_db()
    conn = get_conn()
    rows = conn.execute(
        "SELECT payload_json FROM records WHERE owner_user_id = ? ORDER BY created_at DESC",
        (str(owner_user_id or ""),),
    ).fetchall()
    out: List[Dict[str, Any]] = []
    for r in rows:
        try:
            obj = json.loads(r["payload_json"])
            if isinstance(obj, dict):
                out.append(obj)
        except Exception:
            continue
    return out


def db_get_record(record_id: str) -> Optional[Dict[str, Any]]:
    rid = str(record_id or "").strip()
    if not rid:
        return None
    init_db()
    conn = get_conn()
    row = conn.execute("SELECT payload_json FROM records WHERE id = ?", (rid,)).fetchone()
    if not row:
        return None
    try:
        obj = json.loads(row["payload_json"])
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def db_upsert_record(entry: Dict[str, Any]) -> None:
    init_db()
    tup = _record_row_tuple(entry)
    with db_write_tx() as tx:
        tx.execute(
            """
            INSERT INTO records (
                id, owner_user_id, owner_name, owner_team, visibility, visible_teams_json,
                design_id, material_id, file_sha256, source_platform, analysis_type, title,
                starred, archive_category, local_upload_name, frames_dir_id, media_purged,
                created_at, updated_at, payload_json
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET
                owner_user_id=excluded.owner_user_id,
                owner_name=excluded.owner_name,
                owner_team=excluded.owner_team,
                visibility=excluded.visibility,
                visible_teams_json=excluded.visible_teams_json,
                design_id=excluded.design_id,
                material_id=excluded.material_id,
                file_sha256=excluded.file_sha256,
                source_platform=excluded.source_platform,
                analysis_type=excluded.analysis_type,
                title=excluded.title,
                starred=excluded.starred,
                archive_category=excluded.archive_category,
                local_upload_name=excluded.local_upload_name,
                frames_dir_id=excluded.frames_dir_id,
                media_purged=excluded.media_purged,
                created_at=excluded.created_at,
                updated_at=excluded.updated_at,
                payload_json=excluded.payload_json
            """,
            tup,
        )
    maybe_daily_backup_db()


def db_delete_record_by_id(record_id: str) -> Optional[Dict[str, Any]]:
    init_db()
    with db_write_tx() as tx:
        row = tx.execute("SELECT payload_json FROM records WHERE id = ?", (record_id,)).fetchone()
        if not row:
            return None
        tx.execute("DELETE FROM records WHERE id = ?", (record_id,))
    try:
        return json.loads(row["payload_json"])
    except Exception:
        return None


def db_count_asset_refs(*, upload_name: str = "", frames_dir_id: str = "") -> Tuple[int, int]:
    """Reference count how many SQLite records still point to a local MP4 or frames directory."""
    init_db()
    conn = get_conn()
    up_refs = 0
    fr_refs = 0
    if upload_name:
        r = conn.execute("SELECT COUNT(*) AS c FROM records WHERE local_upload_name = ?", (upload_name,)).fetchone()
        up_refs = int(r["c"]) if r else 0
    if frames_dir_id:
        r = conn.execute(
            "SELECT COUNT(*) AS c FROM records WHERE frames_dir_id = ? OR id = ?",
            (frames_dir_id, frames_dir_id),
        ).fetchone()
        fr_refs = int(r["c"]) if r else 0
    return up_refs, fr_refs


def db_find_records_by_upload_or_frames(*, upload_name: str = "", frames_dir_id: str = "") -> List[Dict[str, Any]]:
    """Fast indexed lookup for media authorization checks."""
    init_db()
    conn = get_conn()
    rows: List[sqlite3.Row] = []
    if upload_name:
        rows = conn.execute(
            "SELECT payload_json FROM records WHERE local_upload_name = ?",
            (upload_name,),
        ).fetchall()
    elif frames_dir_id:
        rows = conn.execute(
            "SELECT payload_json FROM records WHERE frames_dir_id = ? OR id = ?",
            (frames_dir_id, frames_dir_id),
        ).fetchall()
    out: List[Dict[str, Any]] = []
    for r in rows:
        try:
            obj = json.loads(r["payload_json"])
            if isinstance(obj, dict):
                out.append(obj)
        except Exception:
            continue
    return out


# ============================================================
# Batches + Isolated Batch Metrics CRUD (Targeted Upsert/Delete)
# ============================================================
def db_list_batches() -> List[Dict[str, Any]]:
    init_db()
    conn = get_conn()
    rows = conn.execute(
        "SELECT payload_json FROM batches ORDER BY pinned DESC, updated_at DESC, created_at DESC"
    ).fetchall()
    out: List[Dict[str, Any]] = []
    for r in rows:
        try:
            obj = json.loads(r["payload_json"])
            if isinstance(obj, dict):
                out.append(obj)
        except Exception:
            continue
    return out


def db_get_batch(batch_id: str) -> Optional[Dict[str, Any]]:
    bid = str(batch_id or "").strip()
    if not bid:
        return None
    init_db()
    conn = get_conn()
    row = conn.execute("SELECT payload_json FROM batches WHERE id = ?", (bid,)).fetchone()
    if not row:
        return None
    try:
        obj = json.loads(row["payload_json"])
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def db_upsert_batch(b: Dict[str, Any]) -> None:
    init_db()
    tup = _batch_row_tuple(b)
    with db_write_tx() as tx:
        tx.execute(
            """
            INSERT INTO batches (
                id, name, owner_user_id, owner_name, owner_team, visibility, visible_teams_json,
                category, pinned, created_at, updated_at, payload_json
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET
                name=excluded.name,
                owner_user_id=excluded.owner_user_id,
                owner_name=excluded.owner_name,
                owner_team=excluded.owner_team,
                visibility=excluded.visibility,
                visible_teams_json=excluded.visible_teams_json,
                category=excluded.category,
                pinned=excluded.pinned,
                created_at=excluded.created_at,
                updated_at=excluded.updated_at,
                payload_json=excluded.payload_json
            """,
            tup,
        )
    maybe_daily_backup_db()


def db_replace_all_batches(batches: List[Dict[str, Any]]) -> None:
    """Transactional batch-list sync (kept for legacy callers; single-batch paths prefer db_upsert_batch)."""
    init_db()
    keep_ids = {str(b.get("id") or "").strip() for b in batches if isinstance(b, dict) and b.get("id")}
    with db_write_tx() as tx:
        existing_ids = {r["id"] for r in tx.execute("SELECT id FROM batches").fetchall()}
        for stale_id in existing_ids - keep_ids:
            tx.execute("DELETE FROM batches WHERE id = ?", (stale_id,))
        for b in batches:
            if not isinstance(b, dict) or not b.get("id"):
                continue
            tup = _batch_row_tuple(b)
            tx.execute(
                """
                INSERT INTO batches (
                    id, name, owner_user_id, owner_name, owner_team, visibility, visible_teams_json,
                    category, pinned, created_at, updated_at, payload_json
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET
                    name=excluded.name,
                    owner_user_id=excluded.owner_user_id,
                    owner_name=excluded.owner_name,
                    owner_team=excluded.owner_team,
                    visibility=excluded.visibility,
                    visible_teams_json=excluded.visible_teams_json,
                    category=excluded.category,
                    pinned=excluded.pinned,
                    created_at=excluded.created_at,
                    updated_at=excluded.updated_at,
                    payload_json=excluded.payload_json
                """,
                tup,
            )
    maybe_daily_backup_db()


def db_delete_batch(batch_id: str) -> bool:
    init_db()
    with db_write_tx() as tx:
        cur = tx.execute("DELETE FROM batches WHERE id = ?", (batch_id,))
        return cur.rowcount > 0


def db_save_batch_metrics(batch_id: str, rows: List[Dict[str, Any]], *, filename: str = "", uploaded_at: str = "") -> None:
    init_db()
    rows_json = json.dumps(rows, ensure_ascii=False, allow_nan=False)
    with db_write_tx() as tx:
        tx.execute(
            """
            INSERT INTO batch_metrics_store (batch_id, filename, uploaded_at, rows_json)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(batch_id) DO UPDATE SET
                filename=excluded.filename,
                uploaded_at=excluded.uploaded_at,
                rows_json=excluded.rows_json
            """,
            (batch_id, filename, uploaded_at or _now_str()[:16], rows_json),
        )


def db_load_batch_metrics(batch_id: str) -> Optional[List[Dict[str, Any]]]:
    init_db()
    conn = get_conn()
    row = conn.execute("SELECT rows_json FROM batch_metrics_store WHERE batch_id = ?", (batch_id,)).fetchone()
    if not row:
        return None
    try:
        data = json.loads(row["rows_json"])
        return data if isinstance(data, list) else None
    except Exception:
        return None


def db_delete_batch_metrics(batch_id: str) -> None:
    init_db()
    with db_write_tx() as tx:
        tx.execute("DELETE FROM batch_metrics_store WHERE batch_id = ?", (batch_id,))


def db_log_audit(user_id: str, action: str, target_id: str = "", detail: str = "") -> None:
    try:
        init_db()
        with db_write_tx() as tx:
            tx.execute(
                "INSERT INTO audit_log (ts, user_id, action, target_id, detail) VALUES (?, ?, ?, ?, ?)",
                (_now_str(), str(user_id or ""), str(action or ""), str(target_id or ""), str(detail or "")[:400]),
            )
    except Exception as exc:
        _LOGGER.warning("Failed to write audit log (%s/%s): %s", action, target_id, exc)


# ============================================================
# Cold/Hot MP4 Retention & Storage Telemetry (Race-Safe)
# ============================================================
def get_storage_stats() -> Dict[str, Any]:
    init_db()
    conn = get_conn()
    rec_cnt = int((conn.execute("SELECT COUNT(*) AS c FROM records").fetchone() or {"c": 0})["c"])
    bat_cnt = int((conn.execute("SELECT COUNT(*) AS c FROM batches").fetchone() or {"c": 0})["c"])
    usr_cnt = int((conn.execute("SELECT COUNT(*) AS c FROM users WHERE is_active = 1").fetchone() or {"c": 0})["c"])
    pending_cnt = int((conn.execute("SELECT COUNT(*) AS c FROM users WHERE is_active = 0").fetchone() or {"c": 0})["c"])
    purged_cnt = int((conn.execute("SELECT COUNT(*) AS c FROM records WHERE media_purged = 1").fetchone() or {"c": 0})["c"])

    def _dir_size_and_count(p: Path) -> Tuple[int, int]:
        if not p.exists():
            return 0, 0
        tot = 0
        cnt = 0
        for fp in p.rglob("*"):
            if fp.is_file():
                try:
                    tot += fp.stat().st_size
                    cnt += 1
                except OSError:
                    pass
        return tot, cnt

    up_bytes, up_files = _dir_size_and_count(UPLOADS_DIR)
    fr_bytes, _ = _dir_size_and_count(FRAMES_DIR)
    db_bytes = DB_PATH.stat().st_size if DB_PATH.exists() else 0
    for ext in ("-wal", "-shm"):
        p_extra = Path(str(DB_PATH) + ext)
        if p_extra.exists():
            try:
                db_bytes += p_extra.stat().st_size
            except OSError:
                pass
    try:
        du = shutil.disk_usage(str(DATA_DIR))
        disk_free_gb = round(du.free / (1024 ** 3), 1)
        disk_total_gb = round(du.total / (1024 ** 3), 1)
    except OSError:
        disk_free_gb = 0.0
        disk_total_gb = 0.0

    retention_days = int(os.environ.get("XIANJIAN_MP4_RETENTION_DAYS", "30") or "30")
    return {
        "data_dir": str(DATA_DIR),
        "records_count": rec_cnt,
        "batches_count": bat_cnt,
        "active_users_count": usr_cnt,
        "pending_users_count": pending_cnt,
        "media_purged_records": purged_cnt,
        "uploads_files_count": up_files,
        "uploads_mb": round(up_bytes / (1024 * 1024), 1),
        "frames_mb": round(fr_bytes / (1024 * 1024), 1),
        "db_mb": round(db_bytes / (1024 * 1024), 2),
        "disk_free_gb": disk_free_gb,
        "disk_total_gb": disk_total_gb,
        "mp4_retention_days": retention_days,
    }


def _is_direct_playable_mp4_url(url: str) -> bool:
    u = str(url or "").strip().lower()
    if not u.startswith("https://"):
        return False
    if "cdn.example.com/" in u:
        return True
    path_part = u.split("?", 1)[0]
    return path_part.endswith((".mp4", ".mov", ".webm"))


def _parse_iso_ts(s: str) -> float:
    try:
        return datetime.strptime(str(s or "")[:19], "%Y-%m-%d %H:%M:%S").timestamp()
    except Exception:
        return 0.0


def run_mp4_retention_cleanup(
    *,
    retention_days: int = 30,
    protected_filenames: Optional[Iterable[str]] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Purge local MP4 cache older than `retention_days` safely.

    Protects:
    - explicit `protected_filenames` (demo MP4 + active/queued/retryable job uploads)
    - MP4s referenced by starred records
    - MP4s referenced by pinned, public, OR team batches
    - MP4s referenced by any record created or updated within `retention_days`
    Updates fresh SQLite rows atomically inside `db_write_tx()` so concurrent edits are NEVER clobbered.
    """
    init_db()
    days = max(1, int(retention_days or 30))
    cutoff_ts = time.time() - days * 86400
    protected: Set[str] = {Path(str(x)).name for x in (protected_filenames or []) if x}

    # Protect MP4s in pinned, public, OR team-shared batches
    protected_record_ids: Set[str] = set()
    for b in db_list_batches():
        vis = str(b.get("visibility") or "").lower()
        if b.get("pinned") or vis in ("public", "team"):
            for it in b.get("items") or []:
                rid = str(it.get("record_id") or "").strip()
                if rid:
                    protected_record_ids.add(rid)

    all_recs = db_list_records()
    upload_to_rids: Dict[str, List[str]] = {}
    for rec in all_recs:
        up = _extract_local_upload_name(rec)
        if not up:
            continue
        rid = str(rec.get("id") or "")
        upload_to_rids.setdefault(up, []).append(rid)
        rec_ts = max(_parse_iso_ts(rec.get("updated_at") or ""), _parse_iso_ts(rec.get("created_at") or ""))
        if rec.get("starred") or rid in protected_record_ids or rec_ts >= cutoff_ts:
            protected.add(up)

    purged_files = 0
    freed_bytes = 0
    updated_records = 0

    if UPLOADS_DIR.exists():
        for fp in UPLOADS_DIR.iterdir():
            if not fp.is_file():
                continue
            fname = fp.name
            if fname in protected:
                continue
            try:
                st = fp.stat()
            except OSError:
                continue
            if st.st_mtime >= cutoff_ts:
                continue
            freed_bytes += st.st_size
            purged_files += 1
            if not dry_run:
                # Re-verify under DB write lock before unlinking so freshly starred/cloned records are never broken
                rids_to_patch: List[str] = []
                still_protected = False
                with db_write_tx() as tx:
                    rows = tx.execute(
                        "SELECT id, starred, updated_at, payload_json FROM records WHERE local_upload_name = ?",
                        (fname,),
                    ).fetchall()
                    for r in rows:
                        if r["starred"] or r["id"] in protected_record_ids or _parse_iso_ts(r["updated_at"]) >= cutoff_ts:
                            still_protected = True
                            break
                        rids_to_patch.append(r["id"])
                    if still_protected:
                        purged_files -= 1
                        freed_bytes -= st.st_size
                        continue
                    try:
                        fp.unlink(missing_ok=True)
                    except OSError:
                        purged_files -= 1
                        freed_bytes -= st.st_size
                        continue
                    for r in rows:
                        try:
                            fresh = json.loads(r["payload_json"])
                            if not isinstance(fresh, dict):
                                continue
                            fresh["media_purged"] = True
                            fresh["local_upload_name"] = ""
                            mi = fresh.get("media_info")
                            if isinstance(mi, dict):
                                v_u = str(mi.get("video_url") or "")
                                if v_u.startswith("/media/uploads/"):
                                    ing = fresh.get("ingest_info") if isinstance(fresh.get("ingest_info"), dict) else {}
                                    cand = str(ing.get("source_url") or mi.get("source_url") or "")
                                    mi["video_url"] = cand if _is_direct_playable_mp4_url(cand) else ""
                            tup = _record_row_tuple(fresh)
                            tx.execute(
                                "UPDATE records SET local_upload_name=?, media_purged=?, updated_at=?, payload_json=? WHERE id=?",
                                (tup[14], tup[16], tup[18], tup[19], r["id"]),
                            )
                            updated_records += 1
                        except Exception as exc:
                            _LOGGER.warning("Retention cleanup failed updating record %s: %s", r["id"], exc)

    return {
        "retention_days": days,
        "dry_run": dry_run,
        "purged_files": purged_files,
        "freed_mb": round(freed_bytes / (1024 * 1024), 1),
        "updated_records": updated_records,
    }


DEFAULT_PRODUCTS: Tuple[str, ...] = ("仙侠Demo", "武侠Demo")
_MAX_CUSTOM_PRODUCTS = 80
_BLOCKED_PRODUCT_NAMES = frozenset({"示例旧版"})
_GENERIC_PRODUCT_RE = re.compile(r"^(?:\d{1,2}月|周会|月度|素材|复盘|好素材|合集|未命名)")


def sanitize_product_name(raw: Any, *, allow_any_explicit: bool = False) -> str:
    """Normalize a user-entered game/product name for batch naming and team reuse."""
    s = str(raw or "").strip()
    if not s:
        return ""
    s = re.sub(r"[\r\n\t\x00-\x1f\x7f]+", "", s)
    s = re.sub(r"^-+|-+$", "", s)
    s = re.sub(r"[-—–]+", "·", s)
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > 20:
        s = s[:20].strip()
    if not s or s in _BLOCKED_PRODUCT_NAMES:
        return ""
    if not allow_any_explicit and (s.isdigit() or _GENERIC_PRODUCT_RE.search(s)):
        return ""
    return s


def db_list_products() -> List[str]:
    """Return canonical default products plus team-accumulated custom game names."""
    init_db()
    conn = get_conn()
    ordered: List[str] = list(DEFAULT_PRODUCTS)
    seen: Set[str] = set(ordered)

    row = conn.execute("SELECT v FROM kv_meta WHERE k = 'custom_products'").fetchone()
    if row and row["v"]:
        try:
            saved = json.loads(row["v"])
            if isinstance(saved, list):
                for item in saved:
                    clean = sanitize_product_name(item)
                    if clean and clean not in seen:
                        seen.add(clean)
                        ordered.append(clean)
        except Exception:
            pass

    # Also harvest any existing batch first-segment products so historical batches auto-appear
    try:
        for brow in conn.execute("SELECT name FROM batches ORDER BY updated_at DESC LIMIT 300").fetchall():
            bname = str(brow["name"] or "").strip()
            if "-" in bname:
                seg1 = sanitize_product_name(bname.split("-", 1)[0])
                if seg1 and seg1 not in seen:
                    seen.add(seg1)
                    ordered.append(seg1)
                    if len(ordered) >= len(DEFAULT_PRODUCTS) + _MAX_CUSTOM_PRODUCTS:
                        break
    except Exception:
        pass

    return ordered


def db_register_product(raw: Any) -> List[str]:
    """Persist a newly entered custom game/product name for all teammates to pick later."""
    init_db()
    clean = sanitize_product_name(raw, allow_any_explicit=True)
    if not clean or clean in DEFAULT_PRODUCTS:
        return db_list_products()

    with db_write_tx() as tx:
        row = tx.execute("SELECT v FROM kv_meta WHERE k = 'custom_products'").fetchone()
        existing: List[str] = []
        if row and row["v"]:
            try:
                parsed = json.loads(row["v"])
                if isinstance(parsed, list):
                    for item in parsed:
                        c = sanitize_product_name(item, allow_any_explicit=True)
                        if c and c not in DEFAULT_PRODUCTS and c not in existing:
                            existing.append(c)
            except Exception:
                existing = []
        if clean not in existing:
            existing.append(clean)
            if len(existing) > _MAX_CUSTOM_PRODUCTS:
                existing = existing[-_MAX_CUSTOM_PRODUCTS:]
            tx.execute(
                "INSERT OR REPLACE INTO kv_meta (k, v) VALUES ('custom_products', ?)",
                (json.dumps(existing, ensure_ascii=False),),
            )
    return db_list_products()

