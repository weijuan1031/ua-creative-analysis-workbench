from __future__ import annotations

import csv
import hashlib
import io
import ipaddress
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set
from urllib.parse import parse_qs, quote, unquote, urlparse

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers

from .auth import (
    SESSION_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    TEAM_GROUPS,
    AccountDisabledError,
    RateLimitError,
    admin_update_user,
    authenticate_user,
    can_edit_entity,
    can_view_entity,
    can_view_record,
    change_own_password,
    create_session,
    filter_by_scope,
    get_batch_granted_record_ids,
    get_or_create_admin_bootstrap_token,
    get_team_invite_codes,
    get_team_label,
    get_user_by_id,
    get_user_from_session_token,
    has_any_admin,
    has_any_user,
    is_admin_user,
    issue_ext_token,
    list_all_users_with_stats,
    normalize_visibility,
    record_visibility_allows_batch,
    register_user,
    revoke_session,
    rotate_team_invite_code,
    verify_ext_token,
    visibility_label,
)
from .batch_manager import (
    _BATCH_LOCK,
    _compute_record_signature,
    _detect_batch_product_context,
    classify_team_direction,
    compute_local_batch_stats,
    default_batch_name,
    generate_batch_trend_report,
    load_batches,
    parse_batch_inputs,
    save_batches,
)
from .batch_metrics import (
    MAX_METRICS_FILE_BYTES,
    MAX_METRICS_TEXT_BYTES,
    build_batch_perf_dashboard,
    inspect_metrics_source,
    parse_metrics_selection,
)
from .material_notes import (
    build_visible_perf_lookup,
    enrich_batch_items_with_notes_and_fallback_perf,
    get_annotations_summary_map,
    get_record_annotations,
    match_perf_from_lookup,
    register_material_notes_routes,
)
from .browser_fetcher import get_browser_status, start_login_window
from .codex_vision_client import (
    DEFAULT_CODEX_CONFIG,
    _build_douyin_viral_prompt,
    analyze_douyin_viral_with_codex,
    analyze_video_with_codex_vision,
    get_codex_public_summary,
    test_codex_connection,
)
from .db import (
    DATA_DIR,
    DEFAULT_PRODUCTS,
    FRAMES_DIR,
    UPLOADS_DIR,
    close_thread_conn,
    db_count_asset_refs,
    db_delete_batch,
    db_delete_batch_metrics,
    db_delete_record_by_id,
    db_find_records_by_tokens,
    db_find_records_by_upload_or_frames,
    db_get_batch,
    db_get_record,
    db_list_products,
    db_list_records,
    db_list_records_by_owner,
    db_load_batch_metrics,
    db_log_audit,
    db_register_product,
    db_save_batch_metrics,
    db_upsert_batch,
    db_upsert_record,
    get_storage_stats,
    init_db,
    maybe_daily_backup_db,
    run_mp4_retention_cleanup,
    sanitize_product_name,
)
from .gemini_api_reserved import (
    DEFAULT_GEMINI_MODEL,
    GEMINI_WEB_URL,
    GOOGLE_AI_STUDIO_URL,
    analyze_media_with_gemini_api,
    get_reserved_api_info,
    resolve_gemini_key_pool,
    test_gemini_api_connection,
)
from .ingest import (
    IMAGE_EXTS,
    VIDEO_EXTS,
    detect_input_kind,
    extract_first_url,
    extract_zeus_id,
    ingest_direct_media_url,
    ingest_douyin_url,
    ingest_mkt_search_query,
    ingest_mkt_url,
    ingest_zeus_query,
    is_douyin_host,
    is_mkt_host,
    is_mkt_url,
    is_zeus_cdn_url,
    is_zeus_host,
    is_zeus_url,
    normalize_asset_source,
    validate_public_download_url,
)
from .job_queue import SingleTaskQueue
from .knowledge_base import parse_mkt_filename
from .llm_analyzer import (
    attach_nearest_frames,
    build_logic_prompt,
    build_offline_logic_report,
    parse_gemini_report_text,
)
from .media_processor import (
    analyze_audio_dynamics,
    deduplicate_selected_frame_indices,
    extract_smart_keyframes,
    probe_video,
    process_image_file,
    transcribe_audio_asr,
)
from .ollama_client import (
    DEFAULT_OLLAMA_CONFIG,
    analyze_video_with_remote_ollama,
    build_ollama_base_url,
    test_ollama_connection,
)

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"
HISTORY_FILE = DATA_DIR / "history.json"
CONFIG_FILE = DATA_DIR / "config.json"
STORAGE_STATE_FILE = DATA_DIR / "storage_state.json"
EXT_DIR = BASE_DIR / "chrome_extension"

MAX_UPLOAD_BYTES = 200 * 1024 * 1024  # 200 MB upload safety cap
MAX_JSON_BODY_BYTES = 2 * 1024 * 1024  # 2 MB general JSON write body cap
MAX_GEMINI_RAW_TEXT_BYTES = 200 * 1024  # 200 KB cap on GeminiImportPayload.raw_text

_LOGGER = logging.getLogger("xianjian.workbench")
_CONFIG_LOCK = threading.RLock()
_HISTORY_LOCK = threading.RLock()
_DEMO_EXTRACT_LOCK = threading.Lock()
_DEMO_100001_KF_CACHE: Dict[str, Any] = {}
_UPLOAD_SEMAPHORE = threading.BoundedSemaphore(8)

_SERVER_PORT = os.environ.get("XIANJIAN_PORT", "8765").strip() or "8765"
_ALLOW_LAN = os.environ.get("XIANJIAN_ALLOW_LAN", "0").strip().lower() in ("1", "true", "yes")
_BATCH_ENABLED = os.environ.get("XIANJIAN_ENABLE_BATCH", "1").strip().lower() in ("1", "true", "yes")
_MIN_EXTENSION_VERSION = "1.2.6"
_RECOMMENDED_EXTENSION_VERSION = "1.2.7"
_ENV_LABEL = os.environ.get("XIANJIAN_ENV_LABEL", "").strip()
_LAN_IP_RE = r"(?:10(?:\.\d{1,3}){3}|192\.168(?:\.\d{1,3}){2}|172\.(?:1[6-9]|2\d|3[0-1])(?:\.\d{1,3}){2})"
_HOST_ORIGIN_PART = (
    rf"(?:127\.0\.0\.1|localhost|{_LAN_IP_RE})"
    if _ALLOW_LAN
    else r"(?:127\.0\.0\.1|localhost)"
)
_ALLOWED_ORIGIN_PATTERN = rf"^(https?://{_HOST_ORIGIN_PART}:{re.escape(_SERVER_PORT)}|chrome-extension://[a-z]{{32}})$"
_ALLOWED_ORIGIN_RE = re.compile(_ALLOWED_ORIGIN_PATTERN)
_CHROME_EXT_ORIGIN_RE = re.compile(r"^chrome-extension://[a-z]{32}$")
_WRITE_METHODS = {"POST", "PUT", "DELETE", "PATCH"}
_JSON_WRITE_PATHS = {
    "/api/settings",
    "/api/codex/test",
    "/api/gemini/test",
    "/api/ollama/test",
    "/api/analyze/reanalyze",
    "/api/history/lookup",
    "/api/auth/login",
    "/api/auth/register",
    "/api/auth/logout",
    "/api/auth/change-password",
    "/api/auth/ext-token",
    "/api/admin/storage/cleanup",
    "/api/admin/invite-codes/rotate",
}
_HOST_OS_ONLY_PATHS = {
    "/api/open-extension-folder",
    "/api/douyin/login",
    "/api/mkt/login",
    "/api/zeus/login",
}


def _is_allowed_service_host(hostname: str) -> bool:
    h = (hostname or "").strip().lower().strip("[]")
    if h in ("127.0.0.1", "localhost", "::1", "testserver"):
        return True
    if not _ALLOW_LAN:
        return False
    try:
        ip_obj = ipaddress.ip_address(h)
        return bool(ip_obj.is_private or ip_obj.is_loopback)
    except ValueError:
        return False


def _is_loopback_client(scope: Dict[str, Any]) -> bool:
    client = scope.get("client")
    client_ip = str(client[0] if (client and len(client) > 0) else "").strip().strip("[]")
    if not client_ip:
        return False
    if client_ip in ("127.0.0.1", "::1", "localhost", "testclient"):
        return True
    try:
        ip_obj = ipaddress.ip_address(client_ip)
        if ip_obj.is_loopback:
            return True
        if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped and ip_obj.ipv4_mapped.is_loopback:
            return True
        return False
    except ValueError:
        return False


def _is_loopback_origin(origin: str, host_header: str) -> bool:
    try:
        po = urlparse((origin or "").strip())
    except Exception:
        return False
    if (po.scheme or "").lower() not in ("http", "https"):
        return False
    if (po.hostname or "").lower() not in ("127.0.0.1", "localhost"):
        return False
    return _is_same_service_local_origin(origin, host_header)


def _is_same_service_local_origin(origin: str, host_header: str) -> bool:
    """Allow http(s)://127.0.0.1, localhost (and private LAN IP when XIANJIAN_ALLOW_LAN=1) on the exact service port."""
    try:
        po = urlparse((origin or "").strip())
    except Exception:
        return False
    if (po.scheme or "").lower() not in ("http", "https"):
        return False
    o_host = (po.hostname or "").strip().lower()
    if not _is_allowed_service_host(o_host):
        return False
    o_port = po.port or (443 if (po.scheme or "").lower() == "https" else 80)

    try:
        default_port = int(_SERVER_PORT)
    except ValueError:
        default_port = 8765
    h_clean = (host_header or "").strip()
    try:
        ph = urlparse(f"http://{h_clean}") if h_clean else None
        h_host = (ph.hostname or "").strip().lower() if ph else ""
        h_port = ph.port if (ph and ph.port) else default_port
    except Exception:
        h_host = ""
        h_port = default_port
    if o_port != h_port:
        return False
    loopbacks = ("127.0.0.1", "localhost")
    if h_host and h_host != o_host and not (h_host in loopbacks and o_host in loopbacks):
        return False
    return True


def _is_extension_allowed_path(path: str) -> bool:
    return path in ("/api/analyze", "/api/analyze/start") or path.startswith("/api/jobs/")


for d in (DATA_DIR, UPLOADS_DIR, FRAMES_DIR):
    d.mkdir(parents=True, exist_ok=True)


def _harden_windows_ntfs_acl(path: Path) -> None:
    if os.name != "nt" or not path.exists():
        return
    user = (os.environ.get("USERNAME") or "").strip()
    if not user:
        return
    try:
        subprocess.run(
            ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:(R,W)"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
    except Exception:
        pass


def _harden_sensitive_file_permissions() -> None:
    """Ensure local credential/cookie config files are readable only by the current OS user (POSIX 0o600 + Windows icacls)."""
    for sensitive_path in (CONFIG_FILE, STORAGE_STATE_FILE):
        if sensitive_path.exists():
            try:
                os.chmod(sensitive_path, 0o600)
            except OSError:
                pass
            _harden_windows_ntfs_acl(sensitive_path)


_harden_sensitive_file_permissions()


class LocalSecurityMiddleware:
    """Block cross-site/cross-port write CSRF and restrict settings/test endpoints strictly to same-service-port Origin."""

    def __init__(self, app_asgi: Any) -> None:
        self.app = app_asgi

    async def __call__(self, scope: Dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        method = str(scope.get("method") or "GET").upper()
        req_path = str(scope.get("path") or "")
        path = req_path.rstrip("/")
        headers = Headers(scope=scope)
        origin = (headers.get("origin") or "").strip()
        host_header = (headers.get("host") or "").strip()
        sec_fetch_site = (headers.get("sec-fetch-site") or "").strip().lower()
        is_chrome_ext = bool(origin and _CHROME_EXT_ORIGIN_RE.match(origin))
        is_same_local = bool(origin and _is_same_service_local_origin(origin, host_header))

        # Validate Host header against DNS rebinding (allow loopback, plus RFC1918 private LAN IPs when XIANJIAN_ALLOW_LAN=1)
        if host_header:
            try:
                parsed_hh = urlparse(f"http://{host_header}")
                hh_name = (parsed_hh.hostname or "").strip().lower()
            except Exception:
                hh_name = ""
            if not _is_allowed_service_host(hh_name):
                resp = JSONResponse({"detail": "非法的 Host 访问头"}, status_code=400)
                await resp(scope, receive, send)
                return

        is_host_os_only = path in _HOST_OS_ONLY_PATHS or path.endswith("/reveal-mp4")
        if is_host_os_only:
            if not _is_loopback_client(scope):
                resp = JSONResponse(
                    {"detail": "安全保护：打开本机目录与主机登录窗口操作仅限在部署主机本机执行"},
                    status_code=403,
                )
                await resp(scope, receive, send)
                return
            if origin and not _is_loopback_origin(origin, host_header):
                resp = JSONResponse({"detail": "禁止跨站、跨端口或远程执行主机窗口操作"}, status_code=403)
                await resp(scope, receive, send)
                return
            if method in _WRITE_METHODS and sec_fetch_site and sec_fetch_site not in ("same-origin", "none"):
                resp = JSONResponse({"detail": "禁止跨站执行主机窗口操作（Sec-Fetch-Site 未授权）"}, status_code=403)
                await resp(scope, receive, send)
                return

        if not _BATCH_ENABLED and (path.startswith("/api/batches") or path == "/api/library"):
            resp = JSONResponse({"detail": "当前实例未启用批量合集与好素材库功能（XIANJIAN_ENABLE_BATCH=0）"}, status_code=403)
            await resp(scope, receive, send)
            return

        if (method == "DELETE" and (path.startswith("/api/history/") or path.startswith("/api/batches/"))) or (
            method == "POST" and path.startswith("/api/batches/") and path.endswith(("/metrics/import", "/metrics/preview"))
        ):
            if origin and not is_same_local:
                resp = JSONResponse({"detail": "禁止跨站或扩展执行该操作"}, status_code=403)
                await resp(scope, receive, send)
                return
            if sec_fetch_site and sec_fetch_site not in ("same-origin", "none"):
                resp = JSONResponse({"detail": "禁止跨站执行该操作（Sec-Fetch-Site 未授权）"}, status_code=403)
                await resp(scope, receive, send)
                return
            referer = (headers.get("referer") or "").strip()
            ref_origin = ""
            if referer:
                try:
                    rp = urlparse(referer)
                    if rp.scheme and rp.netloc:
                        ref_origin = f"{rp.scheme}://{rp.netloc}"
                except Exception:
                    ref_origin = ""
            x_req_with = (headers.get("x-requested-with") or "").strip().lower()
            has_valid_origin = bool(origin and is_same_local)
            has_valid_referer = bool(ref_origin and _is_same_service_local_origin(ref_origin, host_header))
            if not (has_valid_origin or has_valid_referer or x_req_with == "xmlhttprequest"):
                resp = JSONResponse(
                    {"detail": "安全拦截：该操作需来自工作台同源页面或携带 X-Requested-With 请求头"},
                    status_code=403,
                )
                await resp(scope, receive, send)
                return

        if method in _WRITE_METHODS:
            if origin:
                if not is_same_local and not (is_chrome_ext and _is_extension_allowed_path(path)):
                    resp = JSONResponse({"detail": "禁止跨站写操作（Origin 未授权）"}, status_code=403)
                    await resp(scope, receive, send)
                    return

            if sec_fetch_site and sec_fetch_site not in ("same-origin", "none") and not (
                is_chrome_ext and _is_extension_allowed_path(path)
            ):
                resp = JSONResponse({"detail": "禁止跨站写操作（Sec-Fetch-Site 未授权）"}, status_code=403)
                await resp(scope, receive, send)
                return

            # Cookie-authenticated write requests MUST include a valid same-origin Origin/Referer or X-Requested-With
            cookie_hdr = headers.get("cookie") or ""
            has_session_cookie = f"{SESSION_COOKIE_NAME}=" in cookie_hdr
            has_ext_token = bool((headers.get("x-workbench-token") or "").strip())
            if has_session_cookie and not (is_chrome_ext and has_ext_token and _is_extension_allowed_path(path)):
                referer = (headers.get("referer") or "").strip()
                ref_origin = ""
                if referer:
                    try:
                        rp = urlparse(referer)
                        if rp.scheme and rp.netloc:
                            ref_origin = f"{rp.scheme}://{rp.netloc}"
                    except Exception:
                        ref_origin = ""
                x_req_with = (headers.get("x-requested-with") or "").strip().lower()
                has_valid_origin = bool(origin and is_same_local)
                has_valid_referer = bool(ref_origin and _is_same_service_local_origin(ref_origin, host_header))
                if not (has_valid_origin or has_valid_referer or x_req_with == "xmlhttprequest"):
                    resp = JSONResponse(
                        {"detail": "安全拦截：写操作需来自工作台同源页面或携带 X-Requested-With 请求头"},
                        status_code=403,
                    )
                    await resp(scope, receive, send)
                    return

            ctype = (headers.get("content-type") or "").strip().lower()
            media_type = ctype.split(";", 1)[0].strip()
            is_metrics_json_path = path.endswith(("/metrics/import", "/metrics/preview"))
            if method in ("POST", "PATCH", "PUT") and not is_metrics_json_path and (
                path in _JSON_WRITE_PATHS
                or path.endswith("/import-gemini")
                or path.endswith("/organize")
                or path == "/api/batches"
                or path.startswith("/api/batches/")
                or path.startswith("/api/admin/")
            ):
                if media_type != "application/json":
                    resp = JSONResponse(
                        {"detail": "该接口仅接受 Content-Type: application/json 请求"},
                        status_code=415,
                    )
                    await resp(scope, receive, send)
                    return

            if media_type == "application/json":
                json_limit = MAX_METRICS_TEXT_BYTES if is_metrics_json_path else MAX_JSON_BODY_BYTES
                clen_hdr = (headers.get("content-length") or "").strip()
                if clen_hdr.isdigit() and int(clen_hdr) > json_limit:
                    resp = JSONResponse(
                        {"detail": f"JSON 请求体超过 {json_limit // (1024 * 1024)}MB 安全上限。"},
                        status_code=413,
                    )
                    await resp(scope, receive, send)
                    return
                if not is_metrics_json_path:
                    chunks: List[bytes] = []
                    total_bytes = 0
                    while True:
                        msg = await receive()
                        if msg.get("type") != "http.request":
                            break
                        body_chunk = msg.get("body") or b""
                        total_bytes += len(body_chunk)
                        if total_bytes > json_limit:
                            resp = JSONResponse(
                                {"detail": f"JSON 请求体超过 {json_limit // (1024 * 1024)}MB 安全上限。"},
                                status_code=413,
                            )
                            await resp(scope, receive, send)
                            return
                        if body_chunk:
                            chunks.append(body_chunk)
                        if not msg.get("more_body", False):
                            break
                    buffered_body = b"".join(chunks)
                    body_sent = False
                    orig_receive = receive

                    async def _replay_receive() -> Dict[str, Any]:
                        nonlocal body_sent
                        if not body_sent:
                            body_sent = True
                            return {"type": "http.request", "body": buffered_body, "more_body": False}
                        return await orig_receive()

                    receive = _replay_receive

        async def _send_with_sec_headers(message: Dict[str, Any]) -> None:
            if message.get("type") == "http.response.start":
                raw_hdrs = list(message.get("headers") or [])
                existing_keys = {k.lower() for k, _ in raw_hdrs}
                if req_path.startswith("/static/"):
                    raw_hdrs = [(k, v) for k, v in raw_hdrs if k.lower() != b"cache-control"]
                    raw_hdrs.append((b"cache-control", b"no-store, must-revalidate"))
                if b"x-content-type-options" not in existing_keys:
                    raw_hdrs.append((b"x-content-type-options", b"nosniff"))
                if b"x-frame-options" not in existing_keys:
                    raw_hdrs.append((b"x-frame-options", b"DENY"))
                if b"content-security-policy" not in existing_keys:
                    raw_hdrs.append((b"content-security-policy", b"frame-ancestors 'none'"))
                if b"referrer-policy" not in existing_keys:
                    raw_hdrs.append((b"referrer-policy", b"same-origin"))
                message = {**message, "headers": raw_hdrs}
            await send(message)

        await self.app(scope, receive, _send_with_sec_headers)


app = FastAPI(title="创意买量拉片工作台 · 专业素材拉片与创意分析")
# Middleware registration order: last added runs outermost.
# Request flow: TrustedHostMiddleware -> CORSMiddleware -> LocalSecurityMiddleware -> routes
app.add_middleware(LocalSecurityMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=_ALLOWED_ORIGIN_PATTERN,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=["*"] if _ALLOW_LAN else ["127.0.0.1", "localhost", "testserver"],
)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
init_db()
if not has_any_admin():
    try:
        get_or_create_admin_bootstrap_token()
    except Exception as exc:
        _LOGGER.warning("Failed to initialize admin bootstrap token: %s", exc)


DEFAULT_WORKBENCH_CONFIG: Dict[str, Any] = {
    **DEFAULT_OLLAMA_CONFIG,
    **DEFAULT_CODEX_CONFIG,
    "analysis_mode": "gemini_api",
    "gemini_api_key": "",
    "gemini_api_keys": "",
    "gemini_model": DEFAULT_GEMINI_MODEL,
    "gemini_proxy": "",
}


def _atomic_write_text(path: Path, content: str, mode: Optional[int] = None) -> None:
    """Atomically write UTF-8 text via a same-directory temp file + fsync + Windows-safe retry os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    create_mode = mode if mode is not None else 0o644
    fd = os.open(str(tmp_path), flags, create_mode)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        if mode is not None:
            try:
                os.chmod(tmp_path, mode)
            except OSError:
                pass
        last_exc: Optional[BaseException] = None
        for attempt in range(5):
            try:
                os.replace(str(tmp_path), str(path))
                last_exc = None
                break
            except PermissionError as exc:
                last_exc = exc
                time.sleep(0.05 * (2 ** attempt))
        if last_exc is not None:
            raise last_exc
        if mode is not None:
            try:
                os.chmod(path, mode)
            except OSError:
                pass
            if mode == 0o600:
                _harden_windows_ntfs_acl(path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _read_text_with_retry(path: Path) -> str:
    """Read UTF-8 text with brief backoff retries on Windows transient PermissionError; re-raises OSError on exhaustion."""
    last_exc: Optional[BaseException] = None
    for attempt in range(5):
        try:
            return path.read_text(encoding="utf-8")
        except FileNotFoundError:
            raise
        except OSError as exc:
            last_exc = exc
            time.sleep(0.05 * (2 ** attempt))
    assert last_exc is not None
    raise last_exc


def _backup_corrupt_file(path: Path, mode: Optional[int] = None) -> Optional[Path]:
    """Preserve a corrupted JSON file as `<name>.corrupt.<ts>` so history/config is never silently destroyed."""
    if not path.exists():
        return None
    ts = int(time.time())
    backup = path.parent / f"{path.name}.corrupt.{ts}"
    if backup.exists():
        backup = path.parent / f"{path.name}.corrupt.{ts}.{uuid.uuid4().hex[:6]}"
    try:
        os.replace(str(path), str(backup))
    except OSError:
        try:
            shutil.copy2(str(path), str(backup))
        except OSError:
            return None
    if mode is not None:
        try:
            os.chmod(backup, mode)
        except OSError:
            pass
    _LOGGER.warning("检测到 %s 损坏，已自动备份至 %s", path.name, backup)
    return backup


def _load_config() -> Dict[str, Any]:
    with _CONFIG_LOCK:
        cfg = dict(DEFAULT_WORKBENCH_CONFIG)
        if CONFIG_FILE.exists():
            try:
                raw_text = _read_text_with_retry(CONFIG_FILE)
            except FileNotFoundError:
                return cfg
            except OSError as exc:
                _LOGGER.error("读取 config.json 时文件被占用（%s），拒绝隔离原文件", exc)
                raise RuntimeError(f"无法读取 config.json（文件暂被占用）：{exc}") from exc
            try:
                saved = json.loads(raw_text)
                if not isinstance(saved, dict):
                    raise ValueError("config root is not a JSON object")
                for k in DEFAULT_WORKBENCH_CONFIG:
                    if k in saved and saved[k] is not None:
                        cfg[k] = saved[k]
            except (json.JSONDecodeError, ValueError) as exc:
                _LOGGER.warning("config.json 内容损坏（%s），将备份损坏文件并使用默认配置", exc)
                _backup_corrupt_file(CONFIG_FILE, mode=0o600)
        return cfg


def _save_config(cfg: Dict[str, Any]) -> None:
    with _CONFIG_LOCK:
        clean = {k: cfg.get(k, DEFAULT_WORKBENCH_CONFIG[k]) for k in DEFAULT_WORKBENCH_CONFIG}
        _atomic_write_text(
            CONFIG_FILE,
            json.dumps(clean, ensure_ascii=False, indent=2),
            mode=0o600,
        )


def _load_history() -> List[Dict[str, Any]]:
    with _HISTORY_LOCK:
        return db_list_records()


_DEMO_PROTECTED_MP4 = "20261203_111755_bd8fa2.mp4"


def _compute_file_sha256(path: Optional[Path]) -> str:
    if not path or not path.exists() or not path.is_file():
        return ""
    h = hashlib.sha256()
    try:
        with path.open("rb") as f:
            while True:
                chunk = f.read(1024 * 1024)
                if not chunk:
                    break
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return ""


def _extract_douyin_aweme_ids_from_text(text: str) -> Set[str]:
    out: Set[str] = set()
    if not text:
        return out
    for m in re.finditer(r"(?:video|note)/(\d{15,22})", text):
        out.add(m.group(1))
    for m in re.finditer(r"modal_id=(\d{15,22})", text):
        out.add(m.group(1))
    return out


def _resolve_douyin_short_url_aweme_id(url: str) -> str:
    """Fast redirect inspection (no video download) so different v.douyin.com short links to the same video hit cache."""
    cur = (url or "").strip()
    if not cur:
        return ""
    direct = _extract_douyin_aweme_ids_from_text(cur)
    if direct:
        return next(iter(direct))
    try:
        parsed = urlparse(cur)
        if not is_douyin_host(parsed.hostname or ""):
            return ""
    except Exception:
        return ""

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
            "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
        )
    }
    try:
        with httpx.Client(follow_redirects=False, timeout=2.5, trust_env=False, headers=headers) as client:
            for _ in range(3):
                ok_pub, _ = validate_public_download_url(cur)
                if not ok_pub:
                    return ""
                with client.stream("GET", cur) as resp:
                    loc = (resp.headers.get("location") or "").strip()
                if not loc:
                    break
                if loc.startswith("/"):
                    p0 = urlparse(cur)
                    loc = f"{p0.scheme}://{p0.netloc}{loc}"
                p_next = urlparse(loc)
                if not is_douyin_host(p_next.hostname or ""):
                    break
                found = _extract_douyin_aweme_ids_from_text(loc)
                if found:
                    return next(iter(found))
                cur = loc
    except Exception:
        return ""
    return ""


def _normalize_url_key(url: str) -> str:
    s = (url or "").strip()
    if not s:
        return ""
    try:
        parsed = urlparse(s)
    except Exception:
        return ""
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if scheme not in ("http", "https") or not host:
        return ""
    path = unquote(parsed.path or "").rstrip("/")
    if is_zeus_host(host):
        z_id = extract_zeus_id(s)
        if z_id:
            if re.search(r"[?&](?:materialId|materialIdStr)=", s, re.I):
                return f"zeus_mid:{z_id}"
            return f"zeus_did:{z_id}"
        return f"{host}{path.lower()}"
    if is_mkt_host(host):
        if "/file/video_list" in path:
            qs = parse_qs(parsed.query or "")
            for k in ("video_id", "material_id"):
                vals = [v.strip() for v in (qs.get(k) or []) if v and v.strip().isdigit()]
                if vals:
                    return f"mkt_vid:{vals[0]}"
            for k in ("id", "design_id"):
                vals = [v.strip() for v in (qs.get(k) or []) if v and v.strip().isdigit()]
                if vals:
                    return f"mkt_did:{vals[0]}"
            return ""
        return f"{host}{path.lower()}"
    if is_douyin_host(host):
        dy_ids = _extract_douyin_aweme_ids_from_text(s)
        if dy_ids:
            return f"douyin:{next(iter(dy_ids))}"
        if path:
            return f"{host}{path}"
        return ""
    port_part = ""
    if parsed.port and not ((scheme == "http" and parsed.port == 80) or (scheme == "https" and parsed.port == 443)):
        port_part = f":{parsed.port}"
    # Preserve non-tracking query parameters so distinct direct URLs sharing a path never collide
    q_part = ""
    if parsed.query:
        qs_items = []
        for k, vals in sorted(parse_qs(parsed.query, keep_blank_values=False).items()):
            kl = k.lower()
            if kl in ("utm_source", "utm_medium", "utm_campaign", "t", "_", "ts", "timestamp", "sig", "sign", "signature", "expires", "token"):
                continue
            for v in sorted(vals):
                qs_items.append(f"{k}={v}")
        if qs_items:
            q_part = "?" + "&".join(qs_items)
    return f"{host}{port_part}{path}{q_part}"


def _has_real_mkt_meta(mm: Any) -> bool:
    return isinstance(mm, dict) and bool(mm.get("video_id") or mm.get("design_id") or mm.get("is_standard_mkt_naming"))


def _record_source_platform(rec: Dict[str, Any]) -> str:
    sp = str(rec.get("source_platform") or "").strip().lower()
    if sp in ("zeus", "mkt", "douyin", "local"):
        return sp
    ingest = rec.get("ingest_info") or {}
    isp = str(ingest.get("source_platform") or "").strip().lower()
    if isp in ("zeus", "mkt", "douyin", "local"):
        return isp
    surl = str(ingest.get("source_url") or "").strip()
    skind = str(ingest.get("source_kind") or "").strip().lower()
    if rec.get("zeus_meta") or skind in ("zeus_url", "zeus_search") or is_zeus_url(surl) or is_zeus_cdn_url(surl) or rec.get("source_label") == "宙斯原片":
        return "zeus"
    if rec.get("douyin_meta") or skind == "douyin_url":
        return "douyin"
    if _has_real_mkt_meta(rec.get("mkt_meta")) or skind in ("mkt_url", "mkt_search") or is_mkt_url(surl) or rec.get("source_label") == "MKT 原片":
        return "mkt"
    return ""


def _extract_asset_tokens(
    *,
    query: str = "",
    source_url: str = "",
    orig_name: str = "",
    title: str = "",
    mkt_meta: Optional[Dict[str, Any]] = None,
    zeus_meta: Optional[Dict[str, Any]] = None,
    douyin_meta: Optional[Dict[str, Any]] = None,
    material_id: str = "",
    video_id: str = "",
    design_id: str = "",
    file_sha256: str = "",
    source_platform: str = "",
    asset_source: str = "auto",
    resolve_short_douyin: bool = False,
) -> Dict[str, Any]:
    video_ids: Set[str] = set()
    design_ids: Set[str] = set()
    query_ids: Set[str] = set()
    aweme_ids: Set[str] = set()
    url_keys: Set[str] = set()
    exact_titles: Set[str] = set()

    eff_platform = str(source_platform or "").strip().lower()
    if eff_platform not in ("zeus", "mkt", "douyin", "local"):
        eff_platform = ""
    if not eff_platform:
        norm_src = normalize_asset_source(asset_source, query, source_url)
        if zeus_meta or norm_src == "zeus" or is_zeus_cdn_url(source_url):
            eff_platform = "zeus"
        elif douyin_meta:
            eff_platform = "douyin"
        elif _has_real_mkt_meta(mkt_meta) or norm_src == "mkt":
            eff_platform = "mkt"

    for raw_vid in (video_id, (mkt_meta or {}).get("video_id"), (zeus_meta or {}).get("material_id")):
        s_id = str(raw_vid or "").strip()
        if re.fullmatch(r"\d{4,12}", s_id):
            video_ids.add(s_id)

    for raw_did in (design_id, (mkt_meta or {}).get("design_id"), (zeus_meta or {}).get("design_id")):
        s_id = str(raw_did or "").strip()
        if re.fullmatch(r"\d{4,12}", s_id):
            design_ids.add(s_id)

    mat_s = str(material_id or "").strip()
    if re.fullmatch(r"\d{4,12}", mat_s):
        if mat_s not in design_ids:
            video_ids.add(mat_s)
    elif re.fullmatch(r"\d{15,22}", mat_s):
        aweme_ids.add(mat_s)

    dy_id = str((douyin_meta or {}).get("aweme_id") or "").strip()
    if re.fullmatch(r"\d{15,22}", dy_id):
        aweme_ids.add(dy_id)

    q_clean = (query or "").strip()
    z_q_id = extract_zeus_id(q_clean) if (re.match(r"^(?:zeus|宙斯)\s*[:：]", q_clean, re.I) or is_zeus_url(q_clean)) else None
    if z_q_id:
        query_ids.add(z_q_id)
        design_ids.add(z_q_id)
    elif re.fullmatch(r"\d{4,12}", q_clean):
        query_ids.add(q_clean)
    elif re.fullmatch(r"\d{15,22}", q_clean):
        aweme_ids.add(q_clean)

    for text_cand in (q_clean, source_url, orig_name, title):
        t_str = str(text_cand or "").strip()
        if not t_str:
            continue
        if re.fullmatch(r"\d{4,12}", t_str):
            # Pure numeric string is ambiguous (could be design_id or video_id); keep in query_ids, not video_ids
            query_ids.add(t_str)
            continue
        m_zpref = re.match(r"^(?:zeus|宙斯)\s*[:：]\s*(\d{4,12})\s*$", t_str, re.I)
        if m_zpref:
            zid = m_zpref.group(1)
            query_ids.add(zid)
            design_ids.add(zid)
            continue
        parsed_mkt = parse_mkt_filename(t_str)
        pv = str(parsed_mkt.get("video_id") or "").strip()
        pd = str(parsed_mkt.get("design_id") or "").strip()
        if re.fullmatch(r"\d{4,12}", pv):
            video_ids.add(pv)
        if re.fullmatch(r"\d{4,12}", pd):
            design_ids.add(pd)
        cname = str(parsed_mkt.get("creative_name") or "").strip().lower()
        if len(cname) >= 6:
            exact_titles.add(cname)
        aweme_ids.update(_extract_douyin_aweme_ids_from_text(t_str))

    candidate_urls: List[str] = []
    if source_url and source_url.strip():
        candidate_urls.append(source_url.strip())
    u_in_q = extract_first_url(q_clean)
    if u_in_q:
        candidate_urls.append(u_in_q)

    for u in candidate_urls:
        uk = _normalize_url_key(u)
        if uk:
            if uk.startswith("mkt_vid:") or uk.startswith("zeus_mid:"):
                video_ids.add(uk.split(":", 1)[1])
            elif uk.startswith("mkt_did:") or uk.startswith("zeus_did:"):
                design_ids.add(uk.split(":", 1)[1])
            elif uk.startswith("douyin:"):
                aweme_ids.add(uk.split(":", 1)[1])
            else:
                url_keys.add(uk)
        if is_mkt_url(u):
            try:
                qs = parse_qs(urlparse(u).query or "")
                for k in ("video_id", "material_id"):
                    for val in qs.get(k) or []:
                        v_s = val.strip()
                        if re.fullmatch(r"\d{4,12}", v_s):
                            video_ids.add(v_s)
                for k in ("id", "design_id"):
                    for val in qs.get(k) or []:
                        v_s = val.strip()
                        if re.fullmatch(r"\d{4,12}", v_s):
                            design_ids.add(v_s)
            except Exception:
                pass
        elif resolve_short_douyin and not aweme_ids:
            try:
                if is_douyin_host(urlparse(u).hostname or ""):
                    resolved_aweme = _resolve_douyin_short_url_aweme_id(u)
                    if resolved_aweme:
                        aweme_ids.add(resolved_aweme)
            except Exception:
                pass

    for full_t in (title, q_clean if (not u_in_q and not q_clean.isdigit() and not re.match(r"^(?:zeus|宙斯)\s*[:：]", q_clean, re.I)) else ""):
        ft = str(full_t or "").strip().lower()
        if len(ft) >= 6:
            exact_titles.add(ft)
            # Also index stripped title after `<id> · <name>`
            m_after_dot = re.match(r"^\d{4,12}\s*·\s*(.+)$", ft)
            if m_after_dot and len(m_after_dot.group(1).strip()) >= 6:
                exact_titles.add(m_after_dot.group(1).strip())

    return {
        "sha256": str(file_sha256 or "").strip().lower(),
        "platform": eff_platform,
        "video_ids": video_ids,
        "design_ids": design_ids,
        "query_ids": query_ids,
        "mkt_ids": video_ids | query_ids,
        "aweme_ids": aweme_ids,
        "url_keys": url_keys,
        "exact_titles": exact_titles,
    }


def _record_asset_tokens(rec: Dict[str, Any]) -> Dict[str, Any]:
    ingest = rec.get("ingest_info") or {}
    sha = str(rec.get("file_sha256") or "").strip().lower()
    if not sha:
        mp4_p = _resolve_record_mp4_path(rec)
        if mp4_p and mp4_p.exists():
            sha = _compute_file_sha256(mp4_p)
            rec["file_sha256"] = sha
    tokens = _extract_asset_tokens(
        query=str(rec.get("raw_query") or ""),
        source_url=str(ingest.get("source_url") or ""),
        orig_name=str(ingest.get("original_filename") or ""),
        title=str(rec.get("title") or ""),
        mkt_meta=rec.get("mkt_meta") if isinstance(rec.get("mkt_meta"), dict) else None,
        zeus_meta=rec.get("zeus_meta") if isinstance(rec.get("zeus_meta"), dict) else None,
        douyin_meta=rec.get("douyin_meta") if isinstance(rec.get("douyin_meta"), dict) else None,
        material_id=str(rec.get("material_id") or ""),
        video_id=str(rec.get("video_id") or ""),
        design_id=str(rec.get("design_id") or ""),
        file_sha256=sha,
        source_platform=_record_source_platform(rec),
        resolve_short_douyin=False,
    )
    return tokens


def _enrich_record_ids(rec: Dict[str, Any]) -> Dict[str, Any]:
    """Ensure video_id, design_id, material_id, and source_platform are populated on any record returned to the UI."""
    zmeta = rec.get("zeus_meta") if isinstance(rec.get("zeus_meta"), dict) else {}
    vid = str(rec.get("video_id") or zmeta.get("material_id") or "").strip()
    did = str(rec.get("design_id") or zmeta.get("design_id") or "").strip()
    if not vid or not did:
        ingest = rec.get("ingest_info") or {}
        for src in (
            str(rec.get("raw_query") or ""),
            str(ingest.get("source_url") or ""),
            str(ingest.get("original_filename") or ""),
            str(rec.get("title") or ""),
        ):
            if not src:
                continue
            pm = parse_mkt_filename(src)
            if not vid and pm.get("video_id"):
                vid = str(pm["video_id"])
            if not did and pm.get("design_id"):
                did = str(pm["design_id"])
            if vid and did:
                break
    out = dict(rec)
    if not out.get("material_id"):
        out["material_id"] = str(zmeta.get("material_id") or zmeta.get("design_id") or _extract_material_id(out))
    if vid:
        out["video_id"] = vid
    if did:
        out["design_id"] = did
    sp = _record_source_platform(out)
    if sp:
        out["source_platform"] = sp
    out["starred"] = bool(out.get("starred", False))
    cur_cat = str(out.get("archive_category") or "").strip()
    if cur_cat not in ASSET_CATEGORIES:
        out["archive_category"] = _auto_classify_record_category(out)
    return out


def _tokens_match(
    a: Dict[str, Any],
    b: Dict[str, Any],
    allow_exact_title: bool = False,
    allow_design_lookup: bool = False,
) -> bool:
    # 1. Ground-truth file SHA-256 check: unequal hashes NEVER represent the same video file!
    if a.get("sha256") and b.get("sha256"):
        if a["sha256"] == b["sha256"]:
            return True
        return False

    # 1b. Cross-backend numeric ID isolation: Zeus and MKT 6-digit IDs MUST NOT collide!
    ap = str(a.get("platform") or "").strip().lower()
    bp = str(b.get("platform") or "").strip().lower()
    if ap in ("zeus", "mkt") and bp in ("zeus", "mkt") and ap != bp:
        return False

    # 2. Distinct MKT/Zeus video_ids NEVER represent the same video (even if they share a design_id!)
    a_vids = a.get("video_ids") or set()
    b_vids = b.get("video_ids") or set()
    if a_vids and b_vids:
        if a_vids & b_vids:
            return True
        return False

    # 3. Query-only lookup (user typed a single numeric ID without uploading a file)
    if allow_design_lookup and not a.get("sha256"):
        a_qids = a.get("query_ids") or set()
        if a_qids and (a_qids & (b_vids | (b.get("design_ids") or set()))):
            return True
        if not a_vids and (a.get("design_ids") or set()) and ((a.get("design_ids") or set()) & (b.get("design_ids") or set())):
            return True

    if a.get("aweme_ids") and b.get("aweme_ids") and (a["aweme_ids"] & b["aweme_ids"]):
        return True
    if a.get("url_keys") and b.get("url_keys") and (a["url_keys"] & b["url_keys"]):
        return True
    if allow_exact_title and a.get("exact_titles") and b.get("exact_titles") and (a["exact_titles"] & b["exact_titles"]):
        return True
    return False


def _record_analysis_type(rec: Dict[str, Any]) -> str:
    return str(
        rec.get("analysis_type")
        or ("douyin_viral" if (rec.get("report") or {}).get("report_kind") == "douyin_viral" else "buying_ad")
    )


def _record_satisfies_target_visibility(
    rec: Dict[str, Any],
    target_vis: str,
    target_vteams: Optional[List[str]] = None,
) -> bool:
    """Return True if `rec`'s own visibility already covers `(target_vis, target_vteams)` without transitive batch grant."""
    r_vis = str(rec.get("visibility") or "public").strip().lower()
    t_vis = str(target_vis or "private").strip().lower()
    if r_vis == "public" or t_vis == "private":
        return True
    if r_vis == "private":
        return False
    # r_vis == "team"
    if t_vis == "public":
        return False
    r_teams = set(rec.get("visible_teams") or [])
    if not r_teams and rec.get("owner_team"):
        r_teams.add(str(rec.get("owner_team")))
    t_teams = set(target_vteams or [])
    return bool(t_teams and t_teams.issubset(r_teams))


def _resolve_batch_owner_user(batch: Dict[str, Any], fallback_user: Dict[str, Any]) -> Dict[str, Any]:
    """Return the batch's true owner user dict when owned by another user (e.g. Admin acting on User A's batch)."""
    b_owner_id = str(batch.get("owner_user_id") or "").strip()
    fb_id = str(fallback_user.get("id") or "").strip()
    if b_owner_id and b_owner_id != fb_id:
        owner_u = get_user_by_id(b_owner_id)
        if owner_u:
            return owner_u
        return {
            "id": b_owner_id,
            "username": str(batch.get("owner_name") or b_owner_id),
            "display_name": str(batch.get("owner_name") or ""),
            "team_group": str(batch.get("owner_team") or ""),
            "role": "member",
        }
    return fallback_user


def _find_cached_history_record(
    *,
    query: str = "",
    source_url: str = "",
    orig_name: str = "",
    file_sha256: str = "",
    content_mode: str = "auto",
    asset_source: str = "auto",
    source_platform: str = "",
    zeus_meta: Optional[Dict[str, Any]] = None,
    resolve_short_douyin: bool = False,
    viewer_user: Optional[Dict[str, Any]] = None,
    allow_cross_user_sha_reuse: bool = False,
    for_cloning: bool = False,
    target_visibility: str = "private",
    target_visible_teams: Optional[List[str]] = None,
    target_owner_id: str = "",
) -> Optional[Dict[str, Any]]:
    """Find a cached AI report strictly respecting multi-user privacy & non-declassification boundaries (P0-2).

    - Query/ID/title lookup ONLY matches records `viewer_user` is authorized to view.
    - Cross-user non-viewable SHA reuse ONLY matches `public` automated AI records (`gemini_api`/`codex_api`/`remote_ollama`)
      when caller supplies matching `file_sha256`.
    - When `for_cloning=True` and a candidate belongs to another user, NEVER clone `private` records (even batch-granted),
      NEVER clone manual `gemini_web`/`google_ai_studio` imports, and NEVER widen visibility beyond the source record!
    """
    eff_source = normalize_asset_source(asset_source, query, source_url)
    req_tokens = _extract_asset_tokens(
        query=query,
        source_url=source_url,
        orig_name=orig_name,
        zeus_meta=zeus_meta,
        file_sha256=file_sha256,
        source_platform=source_platform or (eff_source if eff_source in ("zeus", "mkt") else ""),
        asset_source=eff_source,
        resolve_short_douyin=resolve_short_douyin,
    )
    if not (
        req_tokens["sha256"]
        or req_tokens["video_ids"]
        or req_tokens["design_ids"]
        or req_tokens["query_ids"]
        or req_tokens["aweme_ids"]
        or req_tokens["url_keys"]
        or req_tokens["exact_titles"]
    ):
        return None

    mode_norm = (content_mode or "auto").strip().lower()
    req_sha = str(req_tokens.get("sha256") or "").strip().lower()
    uid = str((viewer_user or {}).get("id") or "").strip()
    granted_ids = get_batch_granted_record_ids(viewer_user) if viewer_user else set()
    automated_sources = ("gemini_api", "codex_api", "remote_ollama")

    def _scan_candidates(cands: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if uid:
            cands = sorted(cands, key=lambda r: 0 if str(r.get("owner_user_id") or "") == uid else 1)
        for rec in cands:
            rep = rec.get("report") or {}
            src_kind = str(rep.get("analysis_source") or "")
            if not (rep.get("ai_powered") or src_kind in ("gemini_web", "google_ai_studio")):
                continue
            if mode_norm in ("buying_ad", "douyin_viral") and _record_analysis_type(rec) != mode_norm:
                continue
            rec_plat = _record_source_platform(rec)
            if not req_sha:
                if eff_source == "zeus" and rec_plat == "mkt":
                    continue
                if eff_source == "mkt" and rec_plat == "zeus":
                    continue
            up_name = Path(str(rec.get("local_upload_name") or "")).name
            if up_name and not (UPLOADS_DIR / up_name).exists():
                continue

            rec_owner = str(rec.get("owner_user_id") or "").strip()
            rec_vis = str(rec.get("visibility") or "public").strip().lower()
            eff_target_owner = str(target_owner_id or uid).strip()
            is_other_owner = bool(rec_owner and rec_owner != eff_target_owner)

            # P0-2 / P1-A / B-5: Cross-owner cloning is strictly limited to PUBLIC automated AI records
            # (never clone another user's private OR team-only record — including Admin's private record into User A's batch!)
            if for_cloning and is_other_owner:
                if rec_vis != "public":
                    continue
                if rep.get("ai_powered") is not True or src_kind not in automated_sources:
                    continue

            # P1-BE-1: On cross-submitter jobs (e.g. Admin acting on User A's batch), never match a record
            # whose visibility is narrower than the target batch (prevents declassifying User A's private/team record!)
            if for_cloning and uid and eff_target_owner and uid != eff_target_owner:
                if not _record_satisfies_target_visibility(rec, target_visibility, target_visible_teams):
                    continue

            is_viewable = can_view_record(viewer_user, rec, batch_granted_ids=granted_ids) if viewer_user else False
            if not is_viewable:
                # Cross-user non-viewable SHA reuse strictly requires `public` + automated AI + exact SHA256
                if not (allow_cross_user_sha_reuse and req_sha):
                    continue
                if rec_vis != "public":
                    continue
                if rep.get("ai_powered") is not True or src_kind not in automated_sources:
                    continue
                rec_sha = str(rec.get("file_sha256") or "").strip().lower()
                if not rec_sha or rec_sha != req_sha:
                    continue
                return _enrich_record_ids(rec)

            prev_sha = rec.get("file_sha256")
            rec_tokens = _record_asset_tokens(rec)
            if rec.get("file_sha256") != prev_sha:
                try:
                    db_upsert_record(rec)
                except Exception as exc:
                    _LOGGER.warning("Failed to persist backfilled sha256 for record %s: %s", rec.get("id"), exc)
            if _tokens_match(req_tokens, rec_tokens, allow_exact_title=True, allow_design_lookup=not bool(req_sha)):
                return _enrich_record_ids(rec)
        return None

    with _HISTORY_LOCK:
        indexed_cands = db_find_records_by_tokens(
            file_sha256=req_sha,
            design_ids=req_tokens["design_ids"] | req_tokens["query_ids"],
            material_ids=req_tokens["video_ids"] | req_tokens["query_ids"] | req_tokens["aweme_ids"],
        )
        if indexed_cands:
            hit = _scan_candidates(indexed_cands)
            if hit is not None:
                return hit

        if req_tokens["aweme_ids"] or req_tokens["url_keys"] or req_tokens["exact_titles"] or (not indexed_cands and req_tokens["query_ids"]):
            seen_ids = {str(r.get("id") or "") for r in indexed_cands}
            if uid:
                own_cands = [r for r in db_list_records_by_owner(uid) if str(r.get("id") or "") not in seen_ids]
                hit = _scan_candidates(own_cands)
                if hit is not None:
                    return hit
                seen_ids.update(str(r.get("id") or "") for r in own_cands)
            rest_cands = [
                r for r in _load_history()
                if str(r.get("id") or "") not in seen_ids
                and (
                    (viewer_user is not None and can_view_record(viewer_user, r, batch_granted_ids=granted_ids))
                    or (allow_cross_user_sha_reuse and req_sha and str(r.get("visibility") or "public").lower() == "public")
                )
            ]
            if rest_cands:
                return _scan_candidates(rest_cands)
        return None


def _cleanup_orphaned_record_assets(removed_records: List[Dict[str, Any]], remaining_history: Optional[List[Dict[str, Any]]] = None) -> None:
    """Reference-counted cleanup: only delete local MP4 or frames folder when ZERO records AND ZERO active jobs use them."""
    active_media = _JOB_QUEUE.get_active_local_media_names() if "_JOB_QUEUE" in globals() else set()
    for rem in removed_records:
        f_id = str(rem.get("frames_dir_id") or "").strip()
        if not f_id:
            for fr in ((rem.get("media_info") or {}).get("frames") or []):
                m = re.search(r"/media/frames/([A-Za-z0-9_\-]+)/", str((fr or {}).get("url") or ""))
                if m:
                    f_id = m.group(1)
                    break
        if not f_id:
            f_id = str(rem.get("id") or "").strip()

        up_name = Path(str(rem.get("local_upload_name") or "")).name
        up_refs, fr_refs = db_count_asset_refs(upload_name=up_name, frames_dir_id=f_id)

        if f_id and fr_refs == 0 and re.fullmatch(r"[A-Za-z0-9_\-]+", f_id):
            fdir = FRAMES_DIR / f_id
            if fdir.exists() and fdir.is_dir():
                shutil.rmtree(fdir, ignore_errors=True)
        if up_name and up_name != _DEMO_PROTECTED_MP4 and up_name not in active_media and up_refs == 0:
            up_path = UPLOADS_DIR / up_name
            if up_path.exists() and up_path.is_file():
                try:
                    up_path.unlink(missing_ok=True)
                except OSError:
                    pass


def _cleanup_duplicate_upload(saved_path: str) -> None:
    if not saved_path:
        return
    safe_name = Path(saved_path).name
    if not safe_name or safe_name == _DEMO_PROTECTED_MP4:
        return
    active_media = _JOB_QUEUE.get_active_local_media_names() if "_JOB_QUEUE" in globals() else set()
    if safe_name in active_media:
        return
    with _HISTORY_LOCK:
        up_refs, _ = db_count_asset_refs(upload_name=safe_name)
    if up_refs == 0:
        try:
            (UPLOADS_DIR / safe_name).unlink(missing_ok=True)
        except OSError:
            pass


_MAX_HISTORY_RECORDS = 100000
ASSET_CATEGORIES = ["爆量标杆", "剧情类", "展示类", "玩法类", "解说混剪类", "福利类", "IP/星广类", "热点参考"]
BATCH_CATEGORIES = ["周会复盘", "月度复盘", "爆量好素材", "竞品拆解", "热点参考", "专题归档"]


def _maybe_daily_backup_history() -> None:
    maybe_daily_backup_db()


def _sync_replaced_record_ids_in_batches(replaced_ids: List[str], new_rec: Dict[str, Any]) -> None:
    """When re-analysis replaces old record IDs with a new record ID, update ONLY batches allowed by visibility."""
    old_set = {str(x or "").strip() for x in replaced_ids if str(x or "").strip()}
    new_id = str(new_rec.get("id") or "").strip()
    if not old_set or not new_id:
        return
    old_set.discard(new_id)
    if not old_set:
        return
    try:
        with _BATCH_LOCK:
            batches = load_batches()
            for b in batches:
                b_owner = str(b.get("owner_user_id") or "")
                b_vis = str(b.get("visibility") or "public")
                b_vteams = list(b.get("visible_teams") or [])
                if not record_visibility_allows_batch(new_rec, b_owner, b_vis, b_vteams):
                    continue
                b_changed = False
                for it in b.get("items") or []:
                    if str(it.get("record_id") or "").strip() in old_set:
                        _apply_record_meta_to_batch_item(it, new_rec, cached_hit=bool(it.get("cached_hit")))
                        b_changed = True
                if b_changed:
                    db_upsert_batch(b)
    except Exception as exc:
        _LOGGER.warning("Failed syncing replaced record IDs into batches: %s", exc)


def _auto_classify_record_category(rec: Dict[str, Any], batch_name: str = "") -> str:
    """Map assets automatically into the team's exact 6 creative directions."""
    if _record_analysis_type(rec) == "douyin_viral":
        return "热点参考"
    _, is_xianjian = _detect_batch_product_context(batch_name, [rec])
    direction, _ = classify_team_direction(rec, is_xianjian=is_xianjian)
    return direction


def _clone_reusable_asset_for_user(
    src_rec: Dict[str, Any],
    user: Dict[str, Any],
    *,
    visibility: str = "private",
    visible_teams: Optional[List[str]] = None,
    caller_query: str = "",
    caller_orig_name: str = "",
    cross_submitter: bool = False,
) -> Dict[str, Any]:
    """Clone ONLY objective AI teardown + media refs from a cached asset into an isolated record owned by `user`.

    Strictly strips the original owner's identity, personal notes, stars, archive tags, raw query,
    original upload filename, and manual Gemini import fields so there is ZERO cross-user data leakage.
    """
    uid = str(user.get("id") or "")
    u_name = str(user.get("display_name") or user.get("username") or "")
    u_team = str(user.get("team_group") or "")
    vis, v_teams = normalize_visibility(visibility, visible_teams, owner_team=u_team, default="private")

    # If the user already owns this exact record, return it cleanly without duplicating —
    # EXCEPT on cross-submitter jobs where returning a narrower private/team record would declassify it!
    if str(src_rec.get("owner_user_id") or "") == uid and uid:
        if cross_submitter and not _record_satisfies_target_visibility(src_rec, vis, v_teams):
            raise PermissionError("跨账号批量任务禁止复用目标归属人更窄可见范围的记录")
        return _enrich_record_ids(src_rec)

    frames_dir_id = str(src_rec.get("frames_dir_id") or "").strip()
    if not frames_dir_id:
        for fr in ((src_rec.get("media_info") or {}).get("frames") or []):
            m = re.search(r"/media/frames/([A-Za-z0-9_\-]+)/", str((fr or {}).get("url") or ""))
            if m:
                frames_dir_id = m.group(1)
                break
        if not frames_dir_id:
            frames_dir_id = str(src_rec.get("id") or "")

    now_s = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    new_id = datetime.now().strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:6]
    cloned = json.loads(json.dumps(src_rec, ensure_ascii=False))
    # Strip ALL personal/owner/user-supplied metadata from the source record
    for priv_k in (
        "starred",
        "archive_category",
        "archive_tags",
        "archive_note",
        "gemini_imported_at",
        "gemini_source_platform",
        "gemini_raw_text",
        "gemini_notes",
    ):
        cloned.pop(priv_k, None)
    cloned["raw_query"] = caller_query.strip()
    if isinstance(cloned.get("ingest_info"), dict):
        cloned["ingest_info"] = dict(cloned["ingest_info"])
        if caller_orig_name.strip():
            cloned["ingest_info"]["original_filename"] = caller_orig_name.strip()
        else:
            cloned["ingest_info"].pop("original_filename", None)
    if isinstance(cloned.get("report"), dict):
        for r_priv_k in ("gemini_raw_text", "gemini_notes", "raw_text", "imported_raw_text"):
            cloned["report"].pop(r_priv_k, None)
    # Rebuild copyable_prompt cleanly using caller's query/title so source owner's raw_query is NEVER embedded
    if caller_orig_name.strip() and str(src_rec.get("visibility") or "public").lower() != "public":
        cloned["title"] = Path(caller_orig_name.strip()).stem or cloned.get("title") or new_id
    try:
        cloned["copyable_prompt"] = build_logic_prompt({
            "record_id": new_id,
            "material_id": str(cloned.get("material_id") or ""),
            "title": str(cloned.get("title") or ""),
            "raw_query": cloned["raw_query"],
            "media_info": cloned.get("media_info") or {},
            "audio_info": cloned.get("audio_info") or {},
            "transcript_info": cloned.get("transcript_info") or {},
        })
    except Exception:
        cloned["copyable_prompt"] = ""
    cloned["id"] = new_id
    cloned["created_at"] = now_s
    cloned["updated_at"] = now_s
    cloned["owner_user_id"] = uid
    cloned["owner_name"] = u_name
    cloned["owner_team"] = u_team
    cloned["visibility"] = vis
    cloned["visible_teams"] = v_teams
    cloned["frames_dir_id"] = frames_dir_id
    cloned["reused_from_cache"] = True
    _save_history_entry(cloned, cross_submitter=cross_submitter)
    enriched = _enrich_record_ids(cloned)
    enriched["can_edit"] = True
    enriched["visibility_label"] = visibility_label(vis, v_teams)
    enriched["owner_team_label"] = get_team_label(u_team) if u_team else ""
    return enriched


def _visibility_is_wider(existing_rec: Dict[str, Any], new_vis: str, new_vteams: Set[str]) -> bool:
    """Return True if `existing_rec` has strictly wider visibility than (new_vis, new_vteams)."""
    old_vis = str(existing_rec.get("visibility") or "public").strip().lower()
    old_vteams = set(existing_rec.get("visible_teams") or [])
    if old_vis == "public" and new_vis != "public":
        return True
    if old_vis == "team" and new_vis == "private":
        return True
    if old_vis == "team" and new_vis == "team" and old_vteams and not old_vteams.issubset(new_vteams):
        return True
    return False


def _save_history_entry(entry: Dict[str, Any], *, cross_submitter: bool = False) -> None:
    """Upsert record into SQLite while deduplicating ONLY older reports owned by the SAME user for the same asset."""
    with _HISTORY_LOCK:
        # P1-BE-1: Cross-submitter jobs (e.g. Admin running a job on User A's batch) MUST NEVER
        # delete User A's existing records or copy User A's private archive_note/archive_tags onto a wider record!
        if cross_submitter:
            db_upsert_record(entry)
            return

        new_owner = str(entry.get("owner_user_id") or "").strip()
        new_type = _record_analysis_type(entry)
        new_tokens = _record_asset_tokens(entry)
        new_vis = str(entry.get("visibility") or "private").strip().lower()
        new_vteams = set(entry.get("visible_teams") or [])
        new_vteams_list = list(entry.get("visible_teams") or [])
        own_history = db_list_records_by_owner(new_owner)
        removed: List[Dict[str, Any]] = []
        preserved_meta: Dict[str, Any] = {}
        for item in own_history:
            same_id = item.get("id") == entry.get("id")
            same_owner_asset = (
                str(item.get("owner_user_id") or "").strip() == new_owner
                and _record_analysis_type(item) == new_type
                and _tokens_match(new_tokens, _record_asset_tokens(item), allow_exact_title=False)
            )
            if same_id or same_owner_asset:
                item_is_narrower = (not same_id) and (
                    not _record_satisfies_target_visibility(item, new_vis, new_vteams_list)
                )
                meta_keys = ("starred", "archive_category") if item_is_narrower else ("starred", "archive_category", "archive_tags", "archive_note")
                for mk in meta_keys:
                    if item.get(mk) and mk not in preserved_meta:
                        preserved_meta[mk] = item[mk]
                if not same_id:
                    # B-5 / P2-2: Never delete an existing wider-visibility (public/team) record when saving a narrower (private) re-analysis!
                    if not _visibility_is_wider(item, new_vis, new_vteams):
                        removed.append(item)
        for mk, mv in preserved_meta.items():
            if not entry.get(mk):
                entry[mk] = mv

        db_upsert_record(entry)
        replaced_ids: List[str] = []
        for rem in removed:
            rid = str(rem.get("id") or "")
            if rid and rid != entry.get("id"):
                db_delete_record_by_id(rid)
                replaced_ids.append(rid)
        if removed:
            _cleanup_orphaned_record_assets(removed)
    if replaced_ids:
        _sync_replaced_record_ids_in_batches(replaced_ids, entry)


def _delete_history_entry(analysis_id: str) -> str:
    """Delete a non-starred history entry from SQLite. Returns 'deleted', 'not_found', or 'starred'."""
    with _HISTORY_LOCK:
        existing = db_get_record(analysis_id)
        if not existing:
            return "not_found"
        if existing.get("starred"):
            return "starred"
        removed = db_delete_record_by_id(analysis_id)
        if not removed:
            return "not_found"
        _maybe_daily_backup_history()
        _cleanup_orphaned_record_assets([removed])
        return "deleted"


def _update_history_entry(record_id: str, updater: Callable[[Dict[str, Any]], Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    with _HISTORY_LOCK:
        existing = db_get_record(record_id)
        if not existing:
            return None
        updated = updater(existing)
        updated["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        db_upsert_record(updated)
        return updated


def _extract_material_id(rec_or_title: Any, fallback_id: str = "") -> str:
    if isinstance(rec_or_title, dict):
        if rec_or_title.get("material_id"):
            return str(rec_or_title["material_id"])
        txt = f"{rec_or_title.get('title') or ''} {rec_or_title.get('raw_query') or ''}"
        fallback_id = fallback_id or str(rec_or_title.get("id") or "")
    else:
        txt = str(rec_or_title or "")
    m = re.search(r"(?:^|[/\s\-_])(\d{5,8})(?:\s*·|\s*-|\s|_|$)", txt)
    if m:
        return m.group(1)
    return fallback_id or "未编号"


def _resolve_record_mp4_path(rec: Dict[str, Any]) -> Optional[Path]:
    upload_name = Path(str(rec.get("local_upload_name") or "")).name
    if upload_name:
        p = UPLOADS_DIR / upload_name
        if p.exists():
            return p
    vid_url = str((rec.get("media_info") or {}).get("video_url") or "")
    if "/media/uploads/" in vid_url:
        name = Path(vid_url.split("/media/uploads/", 1)[1]).name
        p = UPLOADS_DIR / name
        if p.exists():
            return p
    return None


def _strip_internal_paths(media_info: Dict[str, Any]) -> Dict[str, Any]:
    safe = {k: v for k, v in media_info.items() if k != "storyboard_path"}
    if "frames" in safe:
        safe["frames"] = [{fk: fv for fk, fv in f.items() if fk != "file_path"} for f in safe["frames"]]
    return safe


def _apply_highlight_frames(
    media_info: Dict[str, Any],
    highlight_frames: List[Dict[str, Any]],
    segments: List[Dict[str, Any]],
) -> None:
    """Bind AI-curated distinct highlight frames + human brief captions onto media_info['frames'] with perceptual dedup guard."""
    frames = media_info.get("frames") or []
    if not frames:
        return

    caption_by_idx: Dict[int, str] = {}
    candidate_indices: List[int] = []
    for item in highlight_frames or []:
        if not isinstance(item, dict):
            continue
        try:
            idx = int(item.get("frame_no", 0)) - 1
        except Exception:
            continue
        cap = str(item.get("caption") or "").strip()
        if 0 <= idx < len(frames) and cap:
            candidate_indices.append(idx)
            caption_by_idx[idx] = cap

    if candidate_indices:
        unique_indices = deduplicate_selected_frame_indices(frames, candidate_indices)
        # Keep chronological order
        unique_indices.sort()
        if unique_indices:
            selected_set = set(unique_indices)
            for i, f in enumerate(frames):
                f["show_in_ui"] = i in selected_set
                if i in caption_by_idx:
                    f["brief_caption"] = caption_by_idx[i]
                elif i in selected_set and not f.get("brief_caption") and segments:
                    ts = float(f.get("timestamp") or 0.0)
                    best_seg = min(segments, key=lambda s: abs(float(s.get("start_sec") or 0.0) - ts))
                    if best_seg.get("headline"):
                        f["brief_caption"] = str(best_seg["headline"])[:14]
            media_info["display_frame_count"] = len(unique_indices)
            return

    # Fallback (for Ollama/offline/demo): fill brief_caption from matching segment headline for already-deduped UI frames
    if segments:
        for f in frames:
            if f.get("brief_caption"):
                continue
            ts = float(f.get("timestamp") or 0.0)
            best_seg = min(segments, key=lambda s: abs(float(s.get("start_sec") or 0.0) - ts))
            if best_seg.get("headline"):
                f["brief_caption"] = str(best_seg["headline"])[:14]
    media_info["display_frame_count"] = sum(1 for f in frames if f.get("show_in_ui", True))


def _resolve_job_ollama_flags(cfg: Optional[Dict[str, Any]] = None, engine_override: str = "") -> Dict[str, Any]:
    """Compute accurate GPU-serialization flags so 4-worker queue never overflows Ollama VRAM."""
    c = cfg if cfg is not None else _load_config()
    eff_ov = (engine_override or "").strip()
    mode = eff_ov or str(c.get("analysis_mode") or "gemini_api").strip().lower()
    needs_ollama = mode == "remote_ollama"
    return {
        "engine_override": eff_ov,
        "require_ollama": needs_ollama,
    }


def _on_job_failed_persist_batch(payload: Dict[str, Any], err_str: str) -> None:
    """Persist failed job outcome into SQLite immediately.

    NOTE (P1-6): Keep `local_media_path` intact on failure so `POST /api/jobs/{id}/retry` can re-run cleanly;
    unused orphaned uploads are reclaimed by the scheduled retention cleanup.
    """
    b_id = str(payload.get("batch_id") or "").strip()
    bi_id = str(payload.get("batch_item_id") or "").strip()
    if b_id and bi_id:
        try:
            _bind_batch_item_state(b_id, bi_id, error=err_str or "分析失败", stage=f"分析失败：{err_str}")
            _maybe_auto_trigger_trend(b_id)
        except Exception as exc:
            _LOGGER.warning("Failed persisting failed batch item state (%s/%s): %s", b_id, bi_id, exc)


def _execute_analysis_job(
    payload: Dict[str, Any],
    progress_cb: Callable[[int, str, Optional[Dict[str, Any]]], None],
) -> Dict[str, Any]:
    """Worker pipeline with cleanup guard so failed jobs never leak orphaned frame directories."""
    t0 = time.time()
    cfg = _load_config()
    analysis_id = datetime.now().strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:6]
    try:
        return _execute_analysis_job_inner(payload, progress_cb, cfg=cfg, analysis_id=analysis_id, t0=t0)
    except Exception:
        # Clean up any freshly extracted frames for this failed analysis_id
        fdir = FRAMES_DIR / analysis_id
        if fdir.exists() and fdir.is_dir():
            shutil.rmtree(fdir, ignore_errors=True)
        raise


def _execute_analysis_job_inner(
    payload: Dict[str, Any],
    progress_cb: Callable[[int, str, Optional[Dict[str, Any]]], None],
    *,
    cfg: Dict[str, Any],
    analysis_id: str,
    t0: float,
) -> Dict[str, Any]:

    demo_key = (payload.get("demo_mode") or "").strip().lower()
    query = (payload.get("query") or "").strip()
    source_url = (payload.get("source_url") or "").strip()
    local_media_str = payload.get("local_media_path") or ""
    orig_name = payload.get("original_filename") or ""
    require_ollama = bool(payload.get("require_ollama", False))
    engine_override = (payload.get("engine_override") or "").strip()
    content_mode_req = (payload.get("content_mode") or "auto").strip().lower()
    force_reanalyze = bool(payload.get("force_reanalyze", False))
    preset_douyin_meta = payload.get("douyin_meta") if isinstance(payload.get("douyin_meta"), dict) else {}
    preset_zeus_meta = payload.get("zeus_meta") if isinstance(payload.get("zeus_meta"), dict) else {}
    preset_source_platform = str(payload.get("source_platform") or "").strip().lower()
    asset_source_req = normalize_asset_source(str(payload.get("asset_source") or "auto"), query, source_url)
    if preset_source_platform == "zeus" and asset_source_req == "auto":
        asset_source_req = "zeus"
    elif preset_source_platform == "mkt" and asset_source_req == "auto":
        asset_source_req = "mkt"

    # Demo mode (instant showcase, optional real cached video for 100001; reuse shared demo folder to prevent disk leak)
    if demo_key in ("100001", "biwuzhaoqin"):
        if local_media_str:
            _cleanup_duplicate_upload(local_media_str)
        progress_cb(30, "正在加载拉片示范素材…", None)
        demo_report = build_offline_logic_report({}, demo_mode=demo_key)
        media_info: Dict[str, Any] = {}
        audio_info: Dict[str, Any] = {}
        transcript_info: Dict[str, Any] = {}
        if demo_key == "100001":
            cached_mp4 = UPLOADS_DIR / "20261203_111755_bd8fa2.mp4"
            if cached_mp4.exists():
                media_info = probe_video(cached_mp4)
                with _DEMO_EXTRACT_LOCK:
                    demo_sb = FRAMES_DIR / "demo_100001" / "storyboard.jpg"
                    cache_key = str(FRAMES_DIR.resolve())
                    cached_kf = _DEMO_100001_KF_CACHE.get(cache_key)
                    if cached_kf is not None and demo_sb.exists():
                        kf = json.loads(json.dumps(cached_kf, ensure_ascii=False))
                    else:
                        kf = extract_smart_keyframes(cached_mp4, FRAMES_DIR, "demo_100001", media_info.get("duration") or 0.0)
                        if demo_sb.exists():
                            _DEMO_100001_KF_CACHE[cache_key] = json.loads(json.dumps(kf, ensure_ascii=False))
                media_info.update(kf)
                media_info["video_url"] = f"/media/uploads/{cached_mp4.name}"
                audio_info = analyze_audio_dynamics(cached_mp4, media_info.get("duration") or 0.0)
                transcript_info = transcribe_audio_asr(cached_mp4, media_info.get("duration") or 0.0)
                demo_report["segments"] = attach_nearest_frames(demo_report["segments"], media_info.get("frames") or [])
        safe_media = _strip_internal_paths(media_info)
        return _enrich_record_ids({
            "id": analysis_id,
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "elapsed_sec": round(time.time() - t0, 2),
            "title": "100001 · 隐藏路线解说（拉片示范）" if demo_key == "100001" else "100002 · 比武招亲 紫衣侠女强冲突（拉片示范）",
            "source_label": "拉片示范",
            "raw_query": query,
            "local_upload_name": "20261203_111755_bd8fa2.mp4" if demo_key == "100001" else "",
            "ingest_info": {"ingest_notice": ""},
            "media_info": safe_media,
            "audio_info": audio_info,
            "transcript_info": transcript_info,
            "report": demo_report,
            "ollama_error": None,
            "copyable_prompt": build_logic_prompt({"raw_query": demo_key, "media_info": safe_media, "audio_info": audio_info, "transcript_info": transcript_info}),
        })

    b_id = str(payload.get("batch_id") or "").strip()
    bi_id = str(payload.get("batch_item_id") or "").strip()
    owner_user_id = str(payload.get("owner_user_id") or "").strip()
    owner_name = str(payload.get("owner_name") or "").strip()
    owner_team = str(payload.get("owner_team") or "").strip()
    owner_role = str(payload.get("owner_role") or "member").strip()
    rec_vis, rec_vteams = normalize_visibility(
        payload.get("visibility"),
        payload.get("visible_teams"),
        owner_team=owner_team,
        default="private" if owner_user_id else "public",
    )
    owner_stub = {
        "id": owner_user_id,
        "display_name": owner_name,
        "team_group": owner_team,
        "role": owner_role,
    }
    submitted_by_id = str(payload.get("submitted_by_user_id") or owner_user_id).strip()
    cross_submitter = bool(submitted_by_id and owner_user_id and submitted_by_id != owner_user_id)
    if cross_submitter:
        cache_viewer: Optional[Dict[str, Any]] = get_user_by_id(submitted_by_id) or {
            "id": submitted_by_id,
            "role": "member",
            "team_group": "",
        }
    else:
        cache_viewer = owner_stub if owner_user_id else None
    local_media_path = Path(local_media_str) if local_media_str else None
    has_file = local_media_path is not None and local_media_path.exists()

    # In-flight coalescing hit: another concurrent colleague just finished analyzing this exact asset!
    coalesced_src = payload.get("_coalesced_source_record")
    if isinstance(coalesced_src, dict) and coalesced_src.get("id"):
        if has_file and local_media_path is not None:
            _cleanup_duplicate_upload(str(local_media_path))
        final_rec = (
            _clone_reusable_asset_for_user(
                coalesced_src,
                owner_stub,
                visibility=rec_vis,
                visible_teams=rec_vteams,
                caller_query=query,
                caller_orig_name=orig_name,
                cross_submitter=cross_submitter,
            )
            if owner_user_id
            else _enrich_record_ids(coalesced_src)
        )
        if b_id and bi_id:
            try:
                _mark_batch_item_completed(b_id, bi_id, final_rec, cached_hit=True)
            except Exception as exc:
                _LOGGER.warning("Failed marking coalesced batch item completed (%s/%s): %s", b_id, bi_id, exc)
        return final_rec

    initial_sha256 = _compute_file_sha256(local_media_path) if has_file else ""
    if not force_reanalyze:
        pre_cached = _find_cached_history_record(
            query=query,
            source_url=source_url,
            orig_name=orig_name,
            file_sha256=initial_sha256,
            content_mode=content_mode_req,
            asset_source=asset_source_req,
            source_platform=preset_source_platform,
            zeus_meta=preset_zeus_meta,
            resolve_short_douyin=not has_file,
            viewer_user=cache_viewer,
            allow_cross_user_sha_reuse=bool(initial_sha256),
            for_cloning=True,
            target_visibility=rec_vis,
            target_visible_teams=rec_vteams,
            target_owner_id=owner_user_id,
        )
        if pre_cached is not None:
            if has_file and local_media_path is not None:
                _cleanup_duplicate_upload(str(local_media_path))
            final_rec = (
                _clone_reusable_asset_for_user(
                    pre_cached,
                    owner_stub,
                    visibility=rec_vis,
                    visible_teams=rec_vteams,
                    caller_query=query,
                    caller_orig_name=orig_name,
                    cross_submitter=cross_submitter,
                )
                if owner_user_id
                else _enrich_record_ids(pre_cached)
            )
            if b_id and bi_id:
                try:
                    _mark_batch_item_completed(b_id, bi_id, final_rec, cached_hit=True)
                except Exception as exc:
                    _LOGGER.warning("Failed marking pre-cached batch item completed (%s/%s): %s", b_id, bi_id, exc)
            return final_rec
    detected = detect_input_kind(
        query,
        has_file,
        orig_name or (local_media_path.name if local_media_path else None),
        asset_source=asset_source_req,
    )
    kind = detected["kind"]

    # Check URL host only for download/source labeling — NEVER hardcode analysis mode by URL host!
    effective_check_url = source_url or detected.get("url") or ""
    url_is_douyin = False
    if effective_check_url:
        try:
            url_is_douyin = is_douyin_host(urlparse(effective_check_url).hostname or "")
        except Exception:
            url_is_douyin = False

    ingest_info: Dict[str, Any] = {
        "source_kind": kind,
        "source_platform": preset_source_platform or (asset_source_req if asset_source_req in ("zeus", "mkt") else ""),
        "source_url": detected.get("url"),
        "ingest_status": "ready",
        "ingest_notice": "",
        "suggested_login_site": None,
    }
    mkt_meta: Dict[str, Any] = {}
    zeus_meta: Dict[str, Any] = dict(preset_zeus_meta)
    douyin_meta: Dict[str, Any] = dict(preset_douyin_meta)
    uploaded_web_url: Optional[str] = None

    progress_cb(
        8,
        "正在拉取抖音无水印原片与基础元数据…"
        if kind == "douyin_url"
        else ("正在从宙斯后台检索无水印原片与元数据…" if kind in ("zeus_url", "zeus_search") else "正在准备视频与命名元数据…"),
        None,
    )
    if has_file and local_media_path is not None:
        uploaded_web_url = f"/media/uploads/{local_media_path.name}"
        effective_url = source_url or (query if query.startswith("http") else "")
        is_uploaded_zeus = bool(
            preset_source_platform == "zeus"
            or zeus_meta
            or asset_source_req == "zeus"
            or (effective_url and (is_zeus_url(effective_url) or is_zeus_cdn_url(effective_url)))
        )
        if is_uploaded_zeus:
            mkt_meta = {}
            detected["label"] = "宙斯原片"
            ingest_info["source_kind"] = "zeus_url"
            ingest_info["source_platform"] = "zeus"
            ingest_info["source_url"] = effective_url or (zeus_meta.get("source_url") if isinstance(zeus_meta, dict) else None)
            if orig_name and not zeus_meta.get("title"):
                zeus_meta["title"] = Path(orig_name).stem
        else:
            mkt_meta = parse_mkt_filename(effective_url or orig_name or local_media_path.name)
            if not mkt_meta.get("video_id") and orig_name:
                mkt_meta = parse_mkt_filename(orig_name)
            if effective_url and is_mkt_url(effective_url):
                detected["label"] = "MKT 原片"
                ingest_info["source_kind"] = "mkt_url"
                ingest_info["source_platform"] = "mkt"
                ingest_info["source_url"] = effective_url
            elif url_is_douyin or preset_douyin_meta:
                detected["label"] = "抖音视频"
                ingest_info["source_kind"] = "douyin_url" if url_is_douyin else "local_video"
                ingest_info["source_platform"] = "douyin"
                ingest_info["source_url"] = effective_url or None
            else:
                detected["label"] = "本地视频"
                if not ingest_info.get("source_platform"):
                    ingest_info["source_platform"] = "local"
        ingest_info["original_filename"] = orig_name or local_media_path.name
    elif kind == "douyin_url":
        ingest_info = ingest_douyin_url(query, detected["url"], analysis_id, UPLOADS_DIR)
        ingest_info["source_platform"] = "douyin"
        douyin_meta = {**douyin_meta, **(ingest_info.get("douyin_meta") or {})}
        detected["label"] = "抖音视频"
        if ingest_info.get("local_media_path"):
            local_media_path = Path(ingest_info["local_media_path"])
            uploaded_web_url = f"/media/uploads/{local_media_path.name}"
        else:
            raise RuntimeError(ingest_info.get("ingest_notice") or "未能拉取该抖音视频，请检查登录状态或直接拖入下载好的 MP4。")
    elif kind in ("zeus_url", "zeus_search"):
        ingest_info = ingest_zeus_query(query or detected.get("url") or "", analysis_id, UPLOADS_DIR)
        zeus_meta = {**zeus_meta, **(ingest_info.get("zeus_meta") or {})}
        if ingest_info.get("local_media_path"):
            local_media_path = Path(ingest_info["local_media_path"])
            uploaded_web_url = f"/media/uploads/{local_media_path.name}"
            detected["label"] = "宙斯原片"
        else:
            raise RuntimeError(
                ingest_info.get("ingest_notice")
                or f"未能直接拉取宙斯原片：请先在 Chrome 打开 https://zeus.example.com 完成登录并升级「浏览器伴侣 v{_MIN_EXTENSION_VERSION}」，或在本机点击「本机登录宙斯」后重试。"
            )
    elif kind == "mkt_url":
        ingest_info = ingest_mkt_url(detected["url"], analysis_id, UPLOADS_DIR, cfg.get("mkt_cookie", ""))
        ingest_info["source_platform"] = "mkt"
        mkt_meta = ingest_info.get("mkt_meta") or {}
        if ingest_info.get("local_media_path"):
            local_media_path = Path(ingest_info["local_media_path"])
            uploaded_web_url = f"/media/uploads/{local_media_path.name}"
    elif kind in ("direct_video_url", "direct_image_url"):
        ingest_info = ingest_direct_media_url(detected["url"], kind, analysis_id, UPLOADS_DIR)
        if is_zeus_cdn_url(detected.get("url") or ""):
            mkt_meta = {}
            ingest_info["source_platform"] = "zeus"
            detected["label"] = "宙斯原片"
        else:
            mkt_meta = ingest_info.get("mkt_meta") or {}
        if ingest_info.get("local_media_path"):
            local_media_path = Path(ingest_info["local_media_path"])
            uploaded_web_url = f"/media/uploads/{local_media_path.name}"
    else:
        mkt_meta = parse_mkt_filename(query)
        if query and len(query) <= 96 and not re.search(r"[。！？\n]", query):
            if asset_source_req == "zeus":
                ingest_info = ingest_zeus_query(query, analysis_id, UPLOADS_DIR)
                zeus_meta = {**zeus_meta, **(ingest_info.get("zeus_meta") or {})}
                if ingest_info.get("local_media_path"):
                    local_media_path = Path(ingest_info["local_media_path"])
                    uploaded_web_url = f"/media/uploads/{local_media_path.name}"
                    detected["label"] = "宙斯原片"
                else:
                    raise RuntimeError(
                        ingest_info.get("ingest_notice")
                        or f"未能直接拉取宙斯原片：请升级「浏览器伴侣 v{_MIN_EXTENSION_VERSION}」并在 Chrome 登录宙斯后台，或在本机点击「本机登录宙斯」后重试。"
                    )
            else:
                ingest_info = ingest_mkt_search_query(query, analysis_id, UPLOADS_DIR, cfg.get("mkt_cookie", ""))
                if ingest_info.get("mkt_meta", {}).get("video_id"):
                    mkt_meta = ingest_info["mkt_meta"]
                if ingest_info.get("local_media_path"):
                    ingest_info["source_platform"] = "mkt"
                    local_media_path = Path(ingest_info["local_media_path"])
                    uploaded_web_url = f"/media/uploads/{local_media_path.name}"
                    detected["label"] = "MKT 原片"
                else:
                    # Auto fallback: when asset_source == "auto" and pure numeric ID missed MKT, automatically query Zeus!
                    z_info: Dict[str, Any] = {}
                    if asset_source_req == "auto" and re.fullmatch(r"\d{4,12}", query):
                        z_info = ingest_zeus_query(query, analysis_id, UPLOADS_DIR)
                        if z_info.get("local_media_path"):
                            ingest_info = z_info
                            mkt_meta = {}
                            zeus_meta = {**zeus_meta, **(z_info.get("zeus_meta") or {})}
                            local_media_path = Path(z_info["local_media_path"])
                            uploaded_web_url = f"/media/uploads/{local_media_path.name}"
                            detected["label"] = "宙斯原片"
                    if not (local_media_path and local_media_path.exists()):
                        mkt_auth_needed = ingest_info.get("ingest_status") == "mkt_auth_needed"
                        zeus_auth_needed = z_info.get("ingest_status") == "zeus_auth_needed"
                        if mkt_auth_needed and (not z_info or zeus_auth_needed):
                            raise RuntimeError(
                                f"未能直接拉取 MKT / 宙斯原片：请在 Chrome 地址栏打开 chrome://extensions 刷新或更新「浏览器伴侣 v{_MIN_EXTENSION_VERSION}」（并确保已登录对应 MKT 或宙斯后台、顶栏变绿显示伴侣已连），即可一键拉片。"
                            )
                        if z_info and z_info.get("ingest_notice"):
                            raise RuntimeError(str(z_info["ingest_notice"]))
                        if ingest_info.get("ingest_notice") and re.fullmatch(r"\d{4,12}", query):
                            raise RuntimeError(str(ingest_info["ingest_notice"]))

    final_file_sha256 = (
        initial_sha256
        if (has_file and initial_sha256)
        else (_compute_file_sha256(local_media_path) if (local_media_path and local_media_path.exists()) else "")
    )
    if not force_reanalyze and not has_file:
        post_ingest_cached = _find_cached_history_record(
            query=query,
            source_url=str(ingest_info.get("source_url") or source_url or ""),
            orig_name=str(ingest_info.get("original_filename") or orig_name or ""),
            file_sha256=final_file_sha256,
            content_mode=content_mode_req,
            asset_source=asset_source_req,
            source_platform=str(ingest_info.get("source_platform") or preset_source_platform or ""),
            zeus_meta=zeus_meta,
            resolve_short_douyin=False,
            viewer_user=cache_viewer,
            allow_cross_user_sha_reuse=bool(final_file_sha256),
            for_cloning=True,
            target_visibility=rec_vis,
            target_visible_teams=rec_vteams,
            target_owner_id=owner_user_id,
        )
        if post_ingest_cached is not None:
            if local_media_path and local_media_path.exists():
                _cleanup_duplicate_upload(str(local_media_path))
            final_rec = (
                _clone_reusable_asset_for_user(
                    post_ingest_cached,
                    owner_stub,
                    visibility=rec_vis,
                    visible_teams=rec_vteams,
                    caller_query=query,
                    caller_orig_name=str(ingest_info.get("original_filename") or orig_name or ""),
                    cross_submitter=cross_submitter,
                )
                if owner_user_id
                else _enrich_record_ids(post_ingest_cached)
            )
            if b_id and bi_id:
                try:
                    _mark_batch_item_completed(b_id, bi_id, final_rec, cached_hit=True)
                except Exception as exc:
                    _LOGGER.warning("Failed marking post-ingest cached batch item completed (%s/%s): %s", b_id, bi_id, exc)
            return final_rec

    # 2. Zero-AI-Cost Deterministic Mode Routing:
    #    - MKT / 宙斯设计 ID、链接、图片 -> 100% 游戏买量素材拉片 (buying_ad)
    #    - 抖音链接：<= 60s (1分钟以内) -> 买量素材拉片；> 90s (超1分30秒) -> 泛娱乐热点拆解；
    #      60~90s 过渡带仅做本地关键词毫秒级匹配（0 次额外 AI 请求）
    media_info: Dict[str, Any] = {}
    audio_info: Dict[str, Any] = {}
    transcript_info: Dict[str, Any] = {}
    is_zeus_asset = bool(
        kind in ("zeus_url", "zeus_search")
        or preset_source_platform == "zeus"
        or ingest_info.get("source_platform") == "zeus"
        or bool(zeus_meta)
        or (effective_check_url and (is_zeus_url(effective_check_url) or is_zeus_cdn_url(effective_check_url)))
    )
    is_mkt_asset = bool(
        (not is_zeus_asset)
        and (
            kind == "mkt_url"
            or mkt_meta.get("video_id")
            or (effective_check_url and is_mkt_url(effective_check_url))
        )
    )
    is_douyin_source = bool(kind == "douyin_url" or url_is_douyin or douyin_meta.get("aweme_id"))

    probed_video = False
    if local_media_path and local_media_path.exists() and local_media_path.suffix.lower() not in IMAGE_EXTS:
        media_info = probe_video(local_media_path)
        probed_video = True
    vid_dur = float(media_info.get("duration") or 0.0)

    text_blob = f"{douyin_meta.get('title', '')} {' '.join(douyin_meta.get('hashtags') or [])} {orig_name} {query}"
    has_ad_kw = bool(
        re.search(
            r"仙侠Demo|新的开始|小游戏|手游|不用下载|点开即玩|\d+\s*连抽|百抽|千抽|礼包码|兑换码|高爆率|传奇|修仙|卡牌|SLG",
            text_blob,
            re.IGNORECASE,
        )
    )
    has_hotspot_kw = bool(
        re.search(
            r"合集|第\s*\d+\s*集|短剧|整活|搞笑|沙雕|吐槽|剧情|动漫|漫剧|鬼畜|影视解说|AI视频",
            text_blob,
            re.IGNORECASE,
        )
    )

    if content_mode_req == "buying_ad":
        is_douyin_mode = False
    elif content_mode_req == "douyin_viral":
        is_douyin_mode = True
    elif is_mkt_asset or is_zeus_asset:
        is_douyin_mode = False
    elif local_media_path and local_media_path.exists() and local_media_path.suffix.lower() in IMAGE_EXTS:
        is_douyin_mode = False
    elif is_douyin_source:
        if vid_dur <= 0.0:
            # Probe-failure fallback: classify via local keywords/engagement instead of falling into the 60~90s band
            dy_likes = int(douyin_meta.get("like_count") or 0) if str(douyin_meta.get("like_count") or "").isdigit() else 0
            is_douyin_mode = (not has_ad_kw) and (has_hotspot_kw or dy_likes >= 10000)
        elif vid_dur <= 60.0:
            is_douyin_mode = False
        elif vid_dur > 90.0:
            is_douyin_mode = True
        else:
            # 60s~90s middle band: pure local regex check (zero AI calls!)
            is_douyin_mode = not has_ad_kw
    else:
        # Local non-Douyin, non-MKT uploads default to buying_ad unless user explicitly selects douyin_viral
        is_douyin_mode = False

    media_mode = "douyin_viral" if is_douyin_mode else "buying_ad"
    if is_douyin_source:
        detected["label"] = "抖音热点视频" if is_douyin_mode else "抖音买量广告"

    # Resolve target AI engine early (Gemini-First Policy: when Gemini API Key is set, ALWAYS use Gemini API first
    # and NEVER consume GPT/Codex quota unless the user explicitly selected codex_api!)
    raw_mode = engine_override or (cfg.get("analysis_mode") or "gemini_api")
    if require_ollama and not engine_override and raw_mode == "gemini_web":
        raw_mode = "remote_ollama"
    has_gem = bool(resolve_gemini_key_pool(cfg))
    if raw_mode in ("smart_dual", "gemini_api"):
        if has_gem:
            effective_mode = "gemini_api"
        elif raw_mode == "smart_dual":
            codex_pub_chk = get_codex_public_summary(cfg)
            has_cdx = bool(codex_pub_chk.get("codex_configured"))
            effective_mode = "codex_api" if has_cdx else "gemini_web"
        else:
            effective_mode = "gemini_web"
    else:
        effective_mode = raw_mode

    z_game_text = " ".join(str(x) for x in ((zeus_meta.get("game_names") or []) if isinstance(zeus_meta, dict) else []))
    z_title_text = str(zeus_meta.get("title") or "") if isinstance(zeus_meta, dict) else ""
    product_probe_blob = f"{query} {orig_name} {z_title_text} {z_game_text} {douyin_meta.get('title', '')} {' '.join(douyin_meta.get('hashtags') or [])}"
    non_xj_product = ""
    for _kp in ("武侠Demo", "问道", "热血江湖", "斗罗", "凡人修仙", "诛仙", "天龙", "大话", "梦幻", "传奇"):
        if _kp in product_probe_blob:
            non_xj_product = _kp
            break
    if not non_xj_product and is_zeus_asset and z_game_text and "仙侠Demo" not in z_game_text:
        non_xj_product = z_game_text.split()[0][:20]

    is_xianjian_hint = bool(
        (not non_xj_product)
        and (
            is_mkt_asset
            or re.search(
                r"仙侠Demo|男主角|女主角|紫衣侠女|灵动少女|剑客导师|景天|雪见|龙葵|重楼|拜月|高塔副本|隐龙窟|比武招亲|擂台|新手村|招牌互动技能",
                product_probe_blob,
            )
        )
    )
    product_context_note = ""
    if non_xj_product and not is_douyin_mode:
        product_context_note = (
            f"【多产品兼容说明】当前分析素材归属游戏产品为《{non_xj_product}》（非仙侠DemoIP）。"
            f"请严格依据原片真实画面、字幕与口播中的游戏角色、神器、场景与玩法如实拆解与打标，"
            f"切勿套用仙侠Demo人物名（如男主角/女主角/紫衣侠女等）。"
        )

    # 3. Extract frames + Apple Vision OCR + SFX peaks + Whisper ASR
    if local_media_path and local_media_path.exists():
        ext = local_media_path.suffix.lower()
        if ext in IMAGE_EXTS:
            progress_cb(16, "正在识别图片并提取画面文字（OCR）…", None)
            media_info = process_image_file(local_media_path, FRAMES_DIR, analysis_id)
            media_info["video_url"] = None
        else:
            engine_tag_map = {
                "gemini_api": "Gemini",
                "codex_api": "GPT",
                "remote_ollama": "Ollama",
                "gemini_web": "本地拉片",
            }
            engine_tag = engine_tag_map.get(effective_mode, effective_mode)
            progress_cb(
                15,
                f"时长 {vid_dur:.1f}s → 已分发至【泛娱乐热点拆解 ({engine_tag})】· 正在执行前 10s + 粗略抽帧…"
                if is_douyin_mode
                else f"时长 {vid_dur:.1f}s → 已分发至【游戏买量素材拉片 ({engine_tag})】· 正在执行黄金前 3s + 切镜精细抽帧…",
                None,
            )
            if not probed_video:
                media_info = probe_video(local_media_path)
                vid_dur = float(media_info.get("duration") or 0.0)
            if media_info.get("has_audio"):
                audio_info = analyze_audio_dynamics(
                    local_media_path,
                    vid_dur,
                    mode=media_mode,
                )
            else:
                audio_info = {"analyzed": False, "reason": "无音轨"}

            kf = extract_smart_keyframes(
                local_media_path,
                FRAMES_DIR,
                analysis_id,
                vid_dur,
                mode=media_mode,
                audio_spikes=audio_info.get("sfx_spikes") if isinstance(audio_info, dict) else None,
            )
            media_info.update(kf)
            media_info["video_url"] = uploaded_web_url
            if media_info.get("has_audio"):
                progress_cb(20, "正在执行离线中文语音分段转写…", None)
                transcript_info = transcribe_audio_asr(
                    local_media_path,
                    vid_dur,
                    mode=media_mode,
                    is_xianjian_hint=is_xianjian_hint,
                )

    display_title = (
        douyin_meta.get("title")
        or (str(zeus_meta.get("title") or "").strip() if isinstance(zeus_meta, dict) else "")
        or (f"{mkt_meta['video_id']} · {mkt_meta['creative_name']}" if mkt_meta.get("video_id") and mkt_meta.get("creative_name") else None)
        or mkt_meta.get("creative_name")
        or ingest_info.get("original_filename")
        or (query[:48] if query else "未命名素材")
    )
    material_id = (
        douyin_meta.get("aweme_id")
        or (str(zeus_meta.get("material_id") or zeus_meta.get("design_id") or "").strip() if isinstance(zeus_meta, dict) else "")
        or mkt_meta.get("video_id")
        or _extract_material_id(display_title, fallback_id=analysis_id)
    )

    ctx_obj = {
        "record_id": analysis_id,
        "material_id": material_id,
        "title": display_title,
        "raw_query": query,
        "mkt_meta": mkt_meta,
        "media_info": media_info,
        "audio_info": audio_info,
        "transcript_info": transcript_info,
    }
    if is_douyin_mode:
        prompt_text = _build_douyin_viral_prompt(
            frames=media_info.get("frames") or [],
            audio_info=audio_info,
            transcript_info=transcript_info,
            douyin_meta=douyin_meta,
            title_hint=display_title,
            duration=float(media_info.get("duration") or 0.0),
        )
    else:
        prompt_text = build_logic_prompt(ctx_obj)

    # 3. Vision Analysis Routing:
    #    - codex_api (default): Auto-syncs local CC Switch / Codex flagship vision model (single holistic call ~12-18s)
    #    - remote_ollama: Optional Windows LAN RTX 3070 Qwen3-VL batched inference
    #    - gemini_web: Fast local workbench + original MP4 export / Gemini report import
    ollama_error: Optional[str] = None
    ollama_meta: Dict[str, Any] = {}
    ollama_url = build_ollama_base_url(cfg.get("ollama_host", ""), cfg.get("ollama_port", 11434))
    has_frames = bool(media_info.get("frames"))

    if effective_mode == "gemini_api" and local_media_path and local_media_path.exists():
        res = analyze_media_with_gemini_api(
            media_path=local_media_path,
            frames=media_info.get("frames") or [],
            audio_info=audio_info,
            transcript_info=transcript_info,
            title_hint=display_title,
            duration=float(media_info.get("duration") or 0.0),
            config=cfg,
            is_douyin_mode=is_douyin_mode,
            douyin_meta=douyin_meta,
            progress_cb=progress_cb,
            product_context_note=product_context_note,
        )
        if res.get("ok"):
            data = res["data"]
            frames_list = media_info.get("frames") or []
            data["segments"] = attach_nearest_frames(data.get("segments") or [], frames_list)
            if data.get("playable_highlights"):
                data["playable_highlights"] = attach_nearest_frames(data.get("playable_highlights") or [], frames_list)
            _apply_highlight_frames(media_info, data.get("highlight_frames") or [], data.get("segments") or [])
            retry_note = f" · 重试{res['retry_count']}次" if res.get("retry_count") else ""
            report = {
                "engine": f"Gemini 原生视频直传 ({res['model']}) · 完整 MP4 音画分析{retry_note}",
                "ai_powered": True,
                "needs_ollama_config": False,
                "analysis_source": "gemini_api",
                **data,
            }
            ollama_meta = {
                "engine": "gemini_api",
                "model": res.get("model"),
                "retry_count": res.get("retry_count"),
            }
        else:
            ollama_error = res.get("error") or "Gemini 原生视频 API 调用失败"
            if engine_override == "gemini_api":
                raise RuntimeError(ollama_error)
            report = build_offline_logic_report(ctx_obj)
            report["engine"] = f"Gemini ({res.get('model') or DEFAULT_GEMINI_MODEL}) 调用异常，已保留本地拉片结果"
            report["needs_ollama_config"] = False
    elif effective_mode == "codex_api" and has_frames:
        if is_douyin_mode:
            res = analyze_douyin_viral_with_codex(
                frames=media_info.get("frames") or [],
                audio_info=audio_info,
                transcript_info=transcript_info,
                douyin_meta=douyin_meta,
                title_hint=display_title,
                duration=float(media_info.get("duration") or 0.0),
                config=cfg,
                progress_cb=progress_cb,
            )
        else:
            res = analyze_video_with_codex_vision(
                frames=media_info.get("frames") or [],
                audio_info=audio_info,
                transcript_info=transcript_info,
                title_hint=display_title,
                duration=float(media_info.get("duration") or 0.0),
                config=cfg,
                progress_cb=progress_cb,
            )
        if res.get("ok"):
            data = res["data"]
            frames_list = media_info.get("frames") or []
            data["segments"] = attach_nearest_frames(data.get("segments") or [], frames_list)
            if data.get("playable_highlights"):
                data["playable_highlights"] = attach_nearest_frames(data.get("playable_highlights") or [], frames_list)
            _apply_highlight_frames(media_info, data.get("highlight_frames") or [], data.get("segments") or [])
            retry_note = f" · 重试{res['retry_count']}次" if res.get("retry_count") else ""
            src_label = "CC Switch 旗舰视觉" if res.get("source") == "ccswitch_auto" else "自定义旗舰视觉"
            report = {
                "engine": f"{src_label} ({res['model']}) · {res['images_sent']}张高清视窗{retry_note}",
                "ai_powered": True,
                "needs_ollama_config": False,
                "analysis_source": "codex_api",
                **data,
            }
            ollama_meta = {
                "engine": "codex_api",
                "model": res.get("model"),
                "images_sent": res.get("images_sent"),
                "retry_count": res.get("retry_count"),
            }
        else:
            ollama_error = res.get("error") or "CC Switch / Codex 旗舰视觉调用失败"
            if engine_override == "codex_api":
                raise RuntimeError(ollama_error)
            report = build_offline_logic_report(ctx_obj)
            report["engine"] = f"旗舰视觉 ({res.get('model') or 'Codex'}) 调用异常，已保留本地拉片结果"
            report["needs_ollama_config"] = False
    elif (effective_mode == "remote_ollama" and (cfg.get("ollama_enabled", False) or require_ollama or engine_override == "remote_ollama")) and ollama_url and has_frames:
        res = analyze_video_with_remote_ollama(
            frames=media_info.get("frames") or [],
            audio_info=audio_info,
            transcript_info=transcript_info,
            title_hint=display_title,
            duration=float(media_info.get("duration") or 0.0),
            config=cfg,
            progress_cb=progress_cb,
        )
        if res.get("ok"):
            data = res["data"]
            frames_list = media_info.get("frames") or []
            data["segments"] = attach_nearest_frames(data.get("segments") or [], frames_list)
            if data.get("playable_highlights"):
                data["playable_highlights"] = attach_nearest_frames(data.get("playable_highlights") or [], frames_list)
            _apply_highlight_frames(media_info, data.get("highlight_frames") or [], data.get("segments") or [])
            retry_note = f" · 重试{res['retry_count']}次" if res.get("retry_count") else ""
            report = {
                "engine": f"远程 Ollama ({res['model']} @ {cfg.get('ollama_host')}:{cfg.get('ollama_port')}) · {res['batches']}批视觉推理{retry_note}",
                "ai_powered": True,
                "needs_ollama_config": False,
                "analysis_source": "remote_ollama",
                **data,
            }
            ollama_meta = {
                "batches": res.get("batches"),
                "failed_batches": res.get("failed_batches"),
                "retry_count": res.get("retry_count"),
                "model": res.get("model"),
            }
        else:
            ollama_error = res.get("error") or "远程 Ollama 调用失败"
            if require_ollama or engine_override == "remote_ollama":
                raise RuntimeError(ollama_error)
            report = build_offline_logic_report(ctx_obj)
            report["engine"] = f"远程 Ollama ({cfg.get('ollama_model')}) 调用异常，已保留本地拉片结果"
            report["needs_ollama_config"] = False
    else:
        if (require_ollama or engine_override == "remote_ollama") and not ollama_url:
            raise RuntimeError("请先在右上角「设置」填写远程 Ollama IP 与端口。")
        progress_cb(90, "拉片台已就绪，正在生成原片 MP4 专属 Gemini 拆解 Prompt…", None)
        report = build_offline_logic_report(ctx_obj)
        _apply_highlight_frames(media_info, [], report.get("segments") or [])

    safe_media = _strip_internal_paths(media_info)
    final_source_platform = (
        "zeus"
        if is_zeus_asset
        else ("mkt" if is_mkt_asset else ("douyin" if is_douyin_source else (ingest_info.get("source_platform") or "local")))
    )
    final_video_id = str(
        (zeus_meta.get("material_id") if isinstance(zeus_meta, dict) else "")
        or ("" if is_zeus_asset else mkt_meta.get("video_id"))
        or ""
    )
    final_design_id = str(
        (zeus_meta.get("design_id") if isinstance(zeus_meta, dict) else "")
        or ("" if is_zeus_asset else mkt_meta.get("design_id"))
        or ""
    )
    if product_context_note and prompt_text and product_context_note not in prompt_text:
        prompt_text = f"{product_context_note}\n\n{prompt_text}"
    record = {
        "id": analysis_id,
        "owner_user_id": owner_user_id,
        "owner_name": owner_name,
        "owner_team": owner_team,
        "visibility": rec_vis,
        "visible_teams": rec_vteams,
        "frames_dir_id": analysis_id,
        "material_id": material_id,
        "video_id": final_video_id,
        "design_id": final_design_id,
        "source_platform": final_source_platform,
        "file_sha256": final_file_sha256,
        "analysis_type": "douyin_viral" if is_douyin_mode else "buying_ad",
        "explicit_content_mode": content_mode_req if content_mode_req in ("buying_ad", "douyin_viral") else "",
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "elapsed_sec": round(time.time() - t0, 2),
        "title": display_title,
        "source_label": detected["label"],
        "raw_query": query,
        "local_upload_name": local_media_path.name if (local_media_path and local_media_path.exists()) else "",
        "mkt_meta": mkt_meta if mkt_meta else {},
        "zeus_meta": zeus_meta if zeus_meta else {},
        "douyin_meta": douyin_meta if douyin_meta else {},
        "ingest_info": {k: v for k, v in ingest_info.items() if k != "local_media_path"},
        "media_info": safe_media,
        "audio_info": audio_info,
        "transcript_info": transcript_info,
        "report": report,
        "ollama_error": ollama_error,
        "ollama_meta": ollama_meta,
        "copyable_prompt": prompt_text,
    }
    _save_history_entry(record, cross_submitter=cross_submitter)
    enriched_record = _enrich_record_ids(record)
    if b_id and bi_id:
        try:
            _mark_batch_item_completed(b_id, bi_id, enriched_record, cached_hit=False)
        except Exception as exc:
            _LOGGER.warning("Failed marking analyzed batch item completed (%s/%s): %s", b_id, bi_id, exc)
    return enriched_record


_JOB_QUEUE = SingleTaskQueue()
_JOB_QUEUE.start(_execute_analysis_job, on_job_failed=_on_job_failed_persist_batch)


class OllamaSettingsPayload(BaseModel):
    analysis_mode: str = "gemini_api"
    gemini_api_key: str = ""
    gemini_api_keys: Optional[str] = None
    gemini_model: str = DEFAULT_GEMINI_MODEL
    gemini_proxy: str = ""
    codex_use_local: bool = True
    codex_base_url: str = ""
    codex_model: str = ""
    codex_wire_api: str = "responses"
    codex_api_key: str = ""
    codex_timeout_sec: int = 210
    ollama_enabled: bool = False
    ollama_host: str = ""
    ollama_port: int = 11434
    ollama_model: str = "qwen3-vl:8b"
    batch_size: int = 2
    image_max_side: int = 768
    num_ctx: int = 4096
    max_retries: int = 2
    timeout_sec: int = 120
    mkt_cookie: str = ""


class AuthRegisterPayload(BaseModel):
    username: str
    team_group: str
    password: str
    display_name: str = ""
    invite_code: str = ""
    bootstrap_token: str = ""


class AdminInviteRotatePayload(BaseModel):
    team_group: str


class AuthLoginPayload(BaseModel):
    username: str
    password: str


class ChangePasswordPayload(BaseModel):
    old_password: str
    new_password: str


class AdminUserUpdatePayload(BaseModel):
    team_group: Optional[str] = None
    role: Optional[str] = None
    is_active: Optional[bool] = None
    reset_password: Optional[str] = None


class StorageCleanupPayload(BaseModel):
    retention_days: int = 30
    dry_run: bool = False


class GeminiTestPayload(BaseModel):
    gemini_api_key: str = ""
    gemini_model: str = DEFAULT_GEMINI_MODEL
    gemini_proxy: str = ""


class CodexTestPayload(BaseModel):
    codex_use_local: bool = True
    codex_base_url: str = ""
    codex_model: str = ""
    codex_wire_api: str = "responses"
    codex_api_key: str = ""


class OllamaTestPayload(BaseModel):
    ollama_host: str = ""
    ollama_port: int = 11434
    ollama_model: str = "qwen3-vl:8b"


class ReanalyzePayload(BaseModel):
    local_upload_name: str
    title: str = ""
    raw_query: str = ""
    engine: str = ""
    content_mode: str = ""


class HistoryLookupPayload(BaseModel):
    query: str = ""
    content_mode: str = "auto"
    asset_source: str = "auto"


class GeminiImportPayload(BaseModel):
    raw_text: str
    source_platform: str = "gemini_web"


def _get_client_ip(request: Request) -> str:
    try:
        return str((request.client.host if request.client else "") or "unknown")
    except Exception:
        return "unknown"


def _get_optional_user(request: Request) -> Optional[Dict[str, Any]]:
    raw_tok = request.cookies.get(SESSION_COOKIE_NAME) or ""
    if not raw_tok:
        return None
    return get_user_from_session_token(raw_tok)


def _require_user(request: Request) -> Dict[str, Any]:
    u = _get_optional_user(request)
    if not u:
        raise HTTPException(status_code=401, detail="请先登录工作台账号后再访问。")
    return u


def _require_user_or_ext(request: Request) -> Dict[str, Any]:
    u = _get_optional_user(request)
    if u:
        return u
    ext_tok = (request.headers.get("x-workbench-token") or "").strip()
    if ext_tok:
        u_ext = verify_ext_token(ext_tok)
        if u_ext:
            return u_ext
    raise HTTPException(status_code=401, detail="请先登录工作台账号（如使用浏览器伴侣，请更新至 v1.2.6 并刷新页面）。")


def _require_admin(request: Request) -> Dict[str, Any]:
    u = _require_user(request)
    if str(u.get("role") or "") != "admin":
        raise HTTPException(status_code=403, detail="该操作仅限管理员执行。")
    return u


def _set_session_cookie(resp: JSONResponse, raw_token: str, request: Request) -> None:
    is_https = str(request.url.scheme or "").lower() == "https"
    resp.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=raw_token,
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        secure=is_https,
        path="/",
    )


def _parse_visible_teams_form(raw: str) -> List[str]:
    s = str(raw or "").strip()
    if not s:
        return []
    if s.startswith("["):
        try:
            arr = json.loads(s)
            if isinstance(arr, list):
                return [str(x).strip() for x in arr if str(x).strip()]
        except Exception:
            pass
    return [x.strip() for x in re.split(r"[,;]+", s) if x.strip()]


@app.get("/")
def serve_index() -> FileResponse:
    return FileResponse(
        str(STATIC_DIR / "index.html"),
        headers={"Cache-Control": "no-store, no-cache, must-revalidate", "Pragma": "no-cache"},
    )


@app.get("/media/uploads/{filename}")
def serve_authorized_upload(filename: str, request: Request) -> FileResponse:
    """Authorized media streaming for uploaded/cached MP4s (supports HTTP Range seeking)."""
    user = _require_user(request)
    safe_name = Path(filename).name
    if safe_name != filename or not re.fullmatch(r"[A-Za-z0-9_.\-]+", safe_name):
        raise HTTPException(status_code=400, detail="非法文件名")
    target = (UPLOADS_DIR / safe_name).resolve()
    try:
        target.relative_to(UPLOADS_DIR.resolve())
    except ValueError:
        raise HTTPException(status_code=400, detail="非法文件路径")
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="视频缓存文件不存在或已过期清理")

    if safe_name != _DEMO_PROTECTED_MP4:
        recs = db_find_records_by_upload_or_frames(upload_name=safe_name)
        # P2-5: Short-circuit fast path before scanning all batches via get_batch_granted_record_ids
        if not recs:
            raise HTTPException(status_code=403, detail="无权限访问该私人或非本组素材原片")
        if not any(can_view_entity(user, r, allow_admin_audit=True) for r in recs):
            granted = get_batch_granted_record_ids(user)
            if not any(can_view_record(user, r, batch_granted_ids=granted, allow_admin_audit=True) for r in recs):
                raise HTTPException(status_code=403, detail="无权限访问该私人或非本组素材原片")
    return FileResponse(str(target), headers={"Cache-Control": "private, max-age=3600"})


@app.get("/media/frames/{dir_id}/{filename}")
def serve_authorized_frame(dir_id: str, filename: str, request: Request) -> FileResponse:
    """Authorized keyframe image endpoint preventing cross-user frame snooping."""
    user = _require_user(request)
    if (
        not re.fullmatch(r"[A-Za-z0-9_\-]+", dir_id)
        or not re.fullmatch(r"[A-Za-z0-9_.\-]+", filename)
        or ".." in filename
        or Path(filename).name != filename
    ):
        raise HTTPException(status_code=400, detail="非法帧路径")
    target = (FRAMES_DIR / dir_id / filename).resolve()
    try:
        target.relative_to(FRAMES_DIR.resolve())
    except ValueError:
        raise HTTPException(status_code=400, detail="非法帧路径")
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="关键帧不存在")

    if not dir_id.startswith("demo_"):
        recs = db_find_records_by_upload_or_frames(frames_dir_id=dir_id)
        # P2-5: Short-circuit fast path before scanning all batches on every keyframe GET
        if not recs:
            raise HTTPException(status_code=403, detail="无权限访问该关键帧")
        if not any(can_view_entity(user, r, allow_admin_audit=True) for r in recs):
            granted = get_batch_granted_record_ids(user)
            if not any(can_view_record(user, r, batch_granted_ids=granted, allow_admin_audit=True) for r in recs):
                raise HTTPException(status_code=403, detail="无权限访问该关键帧")
    return FileResponse(str(target), headers={"Cache-Control": "private, max-age=86400"})


@app.get("/api/auth/me")
def api_auth_me(request: Request) -> JSONResponse:
    user = _get_optional_user(request)
    is_loopback = _is_loopback_client(request.scope)
    has_adm = has_any_admin()
    return JSONResponse({
        "authenticated": bool(user),
        "user": user,
        "teams": TEAM_GROUPS,
        "has_admin": has_adm,
        "has_any_user": has_any_user(),
        "is_loopback": is_loopback,
        "requires_bootstrap_token": (not has_adm) and (not is_loopback),
    })


@app.post("/api/auth/register")
def api_auth_register(payload: AuthRegisterPayload, request: Request) -> JSONResponse:
    try:
        user, is_active = register_user(
            username=payload.username,
            team_group=payload.team_group,
            password=payload.password,
            display_name=payload.display_name,
            invite_code=payload.invite_code,
            bootstrap_token=payload.bootstrap_token,
            is_loopback=_is_loopback_client(request.scope),
            client_key=_get_client_ip(request),
        )
    except RateLimitError as exc:
        raise HTTPException(status_code=429, detail=str(exc))
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if not is_active:
        return JSONResponse({
            "ok": True,
            "pending_approval": True,
            "message": "账号已提交注册，请联系管理员审批启用（或联系组长获取对应小组邀请码直接激活）。",
            "user": user,
        })
    raw_tok = create_session(user["id"], user_agent=request.headers.get("user-agent") or "")
    resp = JSONResponse({"ok": True, "pending_approval": False, "user": user})
    _set_session_cookie(resp, raw_tok, request)
    return resp


@app.post("/api/auth/login")
def api_auth_login(payload: AuthLoginPayload, request: Request) -> JSONResponse:
    try:
        user = authenticate_user(payload.username, payload.password, client_key=_get_client_ip(request))
    except RateLimitError as exc:
        raise HTTPException(status_code=429, detail=str(exc))
    except AccountDisabledError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except PermissionError as exc:
        raise HTTPException(status_code=429, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=401, detail=str(exc))
    raw_tok = create_session(user["id"], user_agent=request.headers.get("user-agent") or "")
    resp = JSONResponse({"ok": True, "user": user})
    _set_session_cookie(resp, raw_tok, request)
    return resp


@app.post("/api/auth/logout")
def api_auth_logout(request: Request) -> JSONResponse:
    raw_tok = request.cookies.get(SESSION_COOKIE_NAME) or ""
    if raw_tok:
        revoke_session(raw_tok)
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return resp


@app.post("/api/auth/change-password")
def api_auth_change_password(payload: ChangePasswordPayload, request: Request) -> JSONResponse:
    user = _require_user(request)
    cur_tok = request.cookies.get(SESSION_COOKIE_NAME) or ""
    try:
        change_own_password(
            user["id"],
            payload.old_password,
            payload.new_password,
            keep_session_token=cur_tok,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return JSONResponse({"ok": True})


@app.post("/api/auth/ext-token")
def api_auth_ext_token(request: Request) -> JSONResponse:
    """Issue a 2-hour revocable HMAC-signed upload token for the Chrome Companion Extension v1.2.6."""
    user = _require_user(request)
    return JSONResponse({"ok": True, **issue_ext_token(user["id"])})


@app.get("/api/admin/users")
def api_admin_list_users(request: Request) -> JSONResponse:
    _require_admin(request)
    return JSONResponse({
        "ok": True,
        "users": list_all_users_with_stats(),
        "teams": TEAM_GROUPS,
        "invite_codes": get_team_invite_codes(),
    })


@app.post("/api/admin/invite-codes/rotate")
def api_admin_rotate_invite_code(payload: AdminInviteRotatePayload, request: Request) -> JSONResponse:
    admin = _require_admin(request)
    try:
        codes = rotate_team_invite_code(admin["id"], payload.team_group)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return JSONResponse({
        "ok": True,
        "team_group": payload.team_group,
        "code": codes.get(payload.team_group, ""),
        "invite_codes": codes,
    })


@app.patch("/api/admin/users/{target_user_id}")
def api_admin_update_user(target_user_id: str, payload: AdminUserUpdatePayload, request: Request) -> JSONResponse:
    admin = _require_admin(request)
    try:
        updated = admin_update_user(
            admin["id"],
            target_user_id,
            team_group=payload.team_group,
            role=payload.role,
            is_active=payload.is_active,
            reset_password=payload.reset_password,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return JSONResponse({"ok": True, "user": updated})


@app.get("/api/admin/storage")
def api_admin_storage_stats(request: Request) -> JSONResponse:
    _require_admin(request)
    return JSONResponse({"ok": True, "storage": get_storage_stats()})


@app.post("/api/admin/storage/cleanup")
def api_admin_storage_cleanup(payload: StorageCleanupPayload, request: Request) -> JSONResponse:
    admin = _require_admin(request)
    protected = [_DEMO_PROTECTED_MP4, *_JOB_QUEUE.get_active_local_media_names()]
    res = run_mp4_retention_cleanup(
        retention_days=max(1, min(365, int(payload.retention_days or 30))),
        protected_filenames=protected,
        dry_run=bool(payload.dry_run),
    )
    if not payload.dry_run:
        db_log_audit(admin["id"], "mp4_retention_cleanup", "", json.dumps(res, ensure_ascii=False))
    return JSONResponse({"ok": True, "result": res, "storage": get_storage_stats()})


def _open_path_in_os(target: Path, reveal_file: bool = False) -> None:
    if sys.platform.startswith("win"):
        if reveal_file:
            subprocess.Popen(["explorer", f"/select,{str(target)}"])
        else:
            os.startfile(str(target))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(target)] if reveal_file else ["open", str(target)])
    else:
        subprocess.Popen(["xdg-open", str(target.parent if reveal_file else target)])


@app.get("/api/meta")
def get_meta(request: Request) -> JSONResponse:
    cfg = _load_config()
    host = (cfg.get("ollama_host") or "").strip()
    mode = cfg.get("analysis_mode") or "gemini_api"
    codex_pub = dict(get_codex_public_summary(cfg))
    gem_info = dict(get_reserved_api_info(cfg))
    b_status = get_browser_status()
    is_loopback = _is_loopback_client(request.scope)
    user = _get_optional_user(request)
    is_admin = bool(user and str(user.get("role") or "") == "admin")
    can_see_ops = is_loopback or is_admin

    if gem_info["configured"] and mode in ("gemini_api", "smart_dual"):
        primary_engine = "gemini_api"
    elif mode == "codex_api" and codex_pub.get("codex_configured"):
        primary_engine = "codex_api"
    elif mode == "remote_ollama" and host and cfg.get("ollama_enabled", False):
        primary_engine = "remote_ollama"
    elif codex_pub.get("codex_configured") and mode == "smart_dual":
        primary_engine = "codex_api"
    else:
        primary_engine = "gemini_web"

    if not can_see_ops:
        gem_info["masked_key"] = ""
        gem_info["masked_extra_keys"] = []
        gem_info["detected_proxy"] = ""
        for priv_k in ("codex_local_base_url", "codex_base_url", "codex_masked_key"):
            if priv_k in codex_pub:
                codex_pub[priv_k] = ""

    return JSONResponse({
        "app_name": "creative_workbench",
        "auth_required": True,
        "authenticated": bool(user),
        "current_user": user,
        "is_admin": is_admin,
        "has_admin": has_any_admin(),
        "has_any_user": has_any_user(),
        "is_loopback": is_loopback,
        "requires_bootstrap_token": (not has_any_admin()) and (not is_loopback),
        "teams": TEAM_GROUPS,
        "products": db_list_products() if user else list(DEFAULT_PRODUCTS),
        "admin_users": list_all_users_with_stats() if is_admin else [],
        "analysis_mode": mode,
        "primary_engine": primary_engine,
        "gemini_priority": True,
        "min_extension_version": _MIN_EXTENSION_VERSION,
        "recommended_extension_version": _RECOMMENDED_EXTENSION_VERSION,
        "is_host_admin": is_loopback,
        "lan_enabled": _ALLOW_LAN,
        "batch_enabled": _BATCH_ENABLED,
        "env_label": _ENV_LABEL,
        "mkt_logged_in": bool(b_status.get("mkt_logged_in") or (cfg.get("mkt_cookie") or "").strip()),
        "zeus_logged_in": bool(b_status.get("zeus_logged_in")),
        "zeus_host_logged_in": bool(b_status.get("zeus_logged_in")),
        "supported_sources": ["auto", "zeus", "mkt"],
        **codex_pub,
        "gemini_configured": gem_info["configured"],
        "gemini_key_pool_count": gem_info.get("key_pool_count", 0),
        "gemini_model": gem_info["model"],
        "gemini_masked_key": gem_info["masked_key"] if can_see_ops else "",
        "ollama_configured": bool(host and cfg.get("ollama_enabled", False) and mode == "remote_ollama"),
        "ollama_host": host if can_see_ops else "",
        "ollama_port": cfg.get("ollama_port", 11434) if can_see_ops else 0,
        "ollama_model": cfg.get("ollama_model", "qwen3-vl:8b"),
        "queue": _JOB_QUEUE.get_queue_summary(owner_user_id=user["id"] if user else None),
        "extension_path": str(EXT_DIR) if is_loopback else "",
        "cloud_api_disabled": False,
        "gemini_web_url": GEMINI_WEB_URL,
        "ai_studio_url": GOOGLE_AI_STUDIO_URL,
        "gemini_api_reserved": gem_info,
    })


@app.post("/api/open-extension-folder")
def api_open_extension_folder(request: Request) -> JSONResponse:
    _require_admin(request)
    if EXT_DIR.exists():
        _open_path_in_os(EXT_DIR, reveal_file=False)
        return JSONResponse({"ok": True, "path": str(EXT_DIR)})
    raise HTTPException(status_code=404, detail="未找到扩展目录")


@app.post("/api/douyin/login")
def api_douyin_login(request: Request) -> JSONResponse:
    """Open visible Chrome window on host for optional Douyin login (admin + loopback only)."""
    _require_admin(request)
    res = start_login_window("douyin")
    return JSONResponse(res)


@app.post("/api/mkt/login")
def api_mkt_login(request: Request) -> JSONResponse:
    """Open visible Chrome window on host for MKT OA login (admin + loopback only)."""
    _require_admin(request)
    res = start_login_window("mkt")
    return JSONResponse(res)


@app.post("/api/zeus/login")
def api_zeus_login(request: Request) -> JSONResponse:
    """Open visible Chrome window on host for Zeus OA login (admin + loopback only)."""
    _require_admin(request)
    res = start_login_window("zeus")
    return JSONResponse(res)


@app.get("/api/settings")
def get_settings(request: Request) -> JSONResponse:
    _require_admin(request)
    cfg = _load_config()
    codex_pub = get_codex_public_summary(cfg)
    gem_info = get_reserved_api_info(cfg)
    return JSONResponse({
        "analysis_mode": cfg.get("analysis_mode", "smart_dual"),
        "gemini_has_key": gem_info["configured"],
        "gemini_masked_key": gem_info["masked_key"],
        "gemini_key_pool_count": gem_info.get("key_pool_count", 0),
        "gemini_masked_extra_keys": gem_info.get("masked_extra_keys", []),
        "gemini_model": gem_info["model"],
        "gemini_proxy": cfg.get("gemini_proxy", ""),
        "gemini_detected_proxy": gem_info["detected_proxy"],
        **codex_pub,
        "codex_timeout_sec": int(cfg.get("codex_timeout_sec", 210)),
        "ollama_enabled": bool(cfg.get("ollama_enabled", False)),
        "ollama_host": cfg.get("ollama_host", ""),
        "ollama_port": int(cfg.get("ollama_port", 11434)),
        "ollama_model": cfg.get("ollama_model", "qwen3-vl:8b"),
        "batch_size": int(cfg.get("batch_size", 2)),
        "image_max_side": int(cfg.get("image_max_side", 768)),
        "num_ctx": int(cfg.get("num_ctx", 4096)),
        "max_retries": int(cfg.get("max_retries", 2)),
        "timeout_sec": int(cfg.get("timeout_sec", 120)),
        "has_mkt_cookie": bool((cfg.get("mkt_cookie") or "").strip()),
        "cloud_api_disabled": False,
        "gemini_api_reserved": gem_info,
        "storage": get_storage_stats(),
    })


@app.post("/api/settings")
def update_settings(payload: OllamaSettingsPayload, request: Request) -> JSONResponse:
    _require_admin(request)
    with _CONFIG_LOCK:
        cfg = _load_config()
        mode = (
            payload.analysis_mode
            if payload.analysis_mode in ("smart_dual", "gemini_api", "codex_api", "gemini_web", "remote_ollama")
            else "smart_dual"
        )
        cfg["analysis_mode"] = mode
        cfg["gemini_model"] = (payload.gemini_model or DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL
        cfg["gemini_proxy"] = payload.gemini_proxy.strip()
        if payload.gemini_api_key == "__CLEAR__":
            cfg["gemini_api_key"] = ""
        elif payload.gemini_api_key.strip():
            cfg["gemini_api_key"] = payload.gemini_api_key.strip()
        if payload.gemini_api_keys is not None:
            if payload.gemini_api_keys == "__CLEAR__":
                cfg["gemini_api_keys"] = ""
            elif payload.gemini_api_keys.strip():
                cfg["gemini_api_keys"] = payload.gemini_api_keys.strip()

        prev_codex_base_url = str(cfg.get("codex_base_url") or "").strip().rstrip("/")
        new_codex_base_url = payload.codex_base_url.strip().rstrip("/")
        cfg["codex_use_local"] = bool(payload.codex_use_local)
        cfg["codex_base_url"] = new_codex_base_url
        cfg["codex_model"] = payload.codex_model.strip()
        cfg["codex_wire_api"] = payload.codex_wire_api.strip().lower() or "responses"
        cfg["codex_timeout_sec"] = max(30, min(240, int(payload.codex_timeout_sec or 210)))
        if payload.codex_api_key == "__CLEAR__":
            cfg["codex_api_key"] = ""
        elif payload.codex_api_key.strip():
            cfg["codex_api_key"] = payload.codex_api_key.strip()
        elif (not cfg["codex_use_local"]) and new_codex_base_url != prev_codex_base_url:
            # Security: never forward a previously stored custom API key to a changed base_url
            cfg["codex_api_key"] = ""

        cfg["ollama_enabled"] = bool(payload.ollama_enabled) if mode == "remote_ollama" else False
        cfg["ollama_host"] = payload.ollama_host.strip()
        cfg["ollama_port"] = max(1, min(65535, int(payload.ollama_port or 11434)))
        cfg["ollama_model"] = (payload.ollama_model or "qwen3-vl:8b").strip()
        cfg["batch_size"] = max(1, min(4, int(payload.batch_size or 2)))
        cfg["image_max_side"] = max(384, min(1024, int(payload.image_max_side or 768)))
        cfg["num_ctx"] = max(2048, min(8192, int(payload.num_ctx or 4096)))
        cfg["max_retries"] = max(0, min(4, int(payload.max_retries)))
        cfg["timeout_sec"] = max(30, min(300, int(payload.timeout_sec or 120)))

        if payload.mkt_cookie == "__CLEAR__":
            cfg["mkt_cookie"] = ""
        elif payload.mkt_cookie.strip():
            cfg["mkt_cookie"] = payload.mkt_cookie.strip()

        _save_config(cfg)
    codex_pub = get_codex_public_summary(cfg)
    return JSONResponse({
        "ok": True,
        "analysis_mode": cfg["analysis_mode"],
        **codex_pub,
        "ollama_configured": bool(cfg["ollama_host"] and cfg["ollama_enabled"]),
    })


@app.post("/api/gemini/test")
def api_test_gemini(payload: GeminiTestPayload, request: Request) -> JSONResponse:
    _require_admin(request)
    cfg = _load_config()
    pool = resolve_gemini_key_pool(cfg)
    eff_key = payload.gemini_api_key.strip() or (pool[0] if pool else "")
    eff_model = payload.gemini_model.strip() or str(cfg.get("gemini_model") or DEFAULT_GEMINI_MODEL).strip()
    eff_proxy = payload.gemini_proxy.strip() or str(cfg.get("gemini_proxy") or "").strip()
    res = test_gemini_api_connection(api_key=eff_key, model=eff_model, proxy_override=eff_proxy)
    return JSONResponse(res)


@app.post("/api/codex/test")
def api_test_codex(payload: CodexTestPayload, request: Request) -> JSONResponse:
    _require_admin(request)
    cfg = _load_config()
    res = test_codex_connection(
        cfg=cfg,
        use_local_override=payload.codex_use_local,
        base_url_override=payload.codex_base_url,
        model_override=payload.codex_model,
        api_key_override=payload.codex_api_key,
        wire_api_override=payload.codex_wire_api,
    )
    return JSONResponse(res)


@app.post("/api/ollama/test")
def api_test_ollama(payload: OllamaTestPayload, request: Request) -> JSONResponse:
    _require_admin(request)
    res = test_ollama_connection(payload.ollama_host, payload.ollama_port, payload.ollama_model)
    return JSONResponse(res)


def _save_upload_file(file: UploadFile) -> tuple:
    orig_name = Path(file.filename or "upload.mp4").name
    ext = Path(orig_name).suffix.lower() or ".mp4"
    if ext not in VIDEO_EXTS and ext not in IMAGE_EXTS:
        raise HTTPException(status_code=400, detail=f"暂不支持格式 {ext}，请拖入 MP4/MOV/WEBM 视频或图片。")
    uid = datetime.now().strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:6]
    dest = UPLOADS_DIR / f"{uid}{ext}"
    total_bytes = 0
    with _UPLOAD_SEMAPHORE:
        try:
            with dest.open("wb") as out_f:
                while True:
                    chunk = file.file.read(65536)
                    if not chunk:
                        break
                    total_bytes += len(chunk)
                    if total_bytes > MAX_UPLOAD_BYTES:
                        out_f.close()
                        dest.unlink(missing_ok=True)
                        raise HTTPException(
                            status_code=413,
                            detail=f"上传文件超过 {MAX_UPLOAD_BYTES // (1024 * 1024)}MB 上限，请压缩或截取后重试。",
                        )
                    out_f.write(chunk)
        except HTTPException:
            raise
        except Exception:
            dest.unlink(missing_ok=True)
            raise
    return str(dest), orig_name


def _compute_job_dedup_key(
    *,
    query: str,
    file_sha256: str,
    content_mode: str,
    asset_source: str,
    zeus_design_id: str = "",
    owner_user_id: str = "",
    visibility: str = "private",
) -> str:
    """Compute in-flight coalescing key strictly preserving privacy boundaries (P0-2).

    - Cross-user coalescing is ONLY permitted when BOTH callers upload the exact same video bytes
      (`file_sha256` present) AND visibility is NOT `private`.
    - Private jobs and query-only jobs are scoped strictly per submitting user (`u:<uid>:...`).
    """
    mode_s = (content_mode or "auto").strip().lower()
    src_s = (asset_source or "auto").strip().lower()
    vis_s = (visibility or "private").strip().lower()
    uid_s = (owner_user_id or "").strip()
    if file_sha256:
        # P0-2: Cross-user coalescing ONLY for `public` SHA256 jobs (never `private` or `team`!)
        if vis_s == "public":
            return f"sha:{mode_s}:{file_sha256}"
        return f"u:{uid_s}:sha:{mode_s}:{file_sha256}" if uid_s else ""
    if not uid_s:
        return ""
    if zeus_design_id and re.fullmatch(r"\d{4,12}", zeus_design_id.strip()):
        return f"u:{uid_s}:zeus:{mode_s}:{zeus_design_id.strip()}"
    q = (query or "").strip()
    if re.fullmatch(r"\d{4,12}", q):
        return f"u:{uid_s}:id:{src_s}:{mode_s}:{q}"
    zid = extract_zeus_id(q)
    if zid:
        return f"u:{uid_s}:zeus:{mode_s}:{zid}"
    return ""


@app.post("/api/history/lookup")
def lookup_cached_history(payload: HistoryLookupPayload, request: Request) -> JSONResponse:
    """Instant pre-flight cache check (strictly scoped to caller-viewable records; zero existence oracle)."""
    user = _require_user(request)
    q = (payload.query or "").strip()
    if not q:
        return JSONResponse({"hit": False})
    cached = _find_cached_history_record(
        query=q,
        content_mode=payload.content_mode or "auto",
        asset_source=payload.asset_source or "auto",
        resolve_short_douyin=True,
        viewer_user=user,
        allow_cross_user_sha_reuse=False,
    )
    if cached is not None:
        enriched_hit = dict(cached)
        enriched_hit["can_edit"] = can_edit_entity(user, enriched_hit)
        enriched_hit["owner_team_label"] = get_team_label(str(enriched_hit.get("owner_team") or "")) if enriched_hit.get("owner_team") else ""
        enriched_hit["visibility"] = str(enriched_hit.get("visibility") or "public")
        enriched_hit["visible_teams"] = list(enriched_hit.get("visible_teams") or [])
        enriched_hit["visibility_label"] = visibility_label(enriched_hit["visibility"], enriched_hit["visible_teams"])
        return JSONResponse({"hit": True, "record": enriched_hit})
    return JSONResponse({"hit": False})


def _parse_zeus_game_names_form(raw: str) -> List[str]:
    s = (raw or "").strip()
    if not s:
        return []
    if s.startswith("["):
        try:
            arr = json.loads(s)
            if isinstance(arr, list):
                return [str(x).strip() for x in arr if str(x).strip()]
        except Exception:
            pass
    return [part.strip() for part in re.split(r"[,，;/|]+", s) if part.strip()]


@app.post("/api/analyze/start")
def start_analyze_job(
    request: Request,
    query: str = Form(""),
    demo_mode: str = Form(""),
    source_url: str = Form(""),
    content_mode: str = Form("auto"),
    asset_source: str = Form("auto"),
    source_platform: str = Form(""),
    zeus_design_id: str = Form(""),
    zeus_material_id: str = Form(""),
    zeus_game_names: str = Form(""),
    title: str = Form(""),
    batch_id: str = Form(""),
    batch_item_id: str = Form(""),
    visibility: str = Form(""),
    visible_teams: str = Form(""),
    file: Optional[UploadFile] = File(None),
) -> JSONResponse:
    """Enqueue an analysis task into the fair 40-user concurrent pool (or instantly clone from cached asset)."""
    user = _require_user_or_ext(request)
    has_file = file is not None and bool(file.filename)
    if not demo_mode.strip() and not has_file and not query.strip():
        raise HTTPException(status_code=400, detail="请粘贴 MKT / 宙斯设计 ID 或网址、抖音分享链接或拖入本地 MP4 视频。")

    b_id = (batch_id or "").strip()
    bi_id = (batch_item_id or "").strip()
    batch_vis = ""
    batch_vteams: List[str] = []
    eff_owner = user
    eff_batch_owner_id = ""
    if b_id:
        with _BATCH_LOCK:
            target_b = db_get_batch(b_id)
        if not target_b or not can_edit_entity(user, target_b):
            raise HTTPException(status_code=403, detail="无权限向该复盘合集提交素材。")
        batch_vis = str(target_b.get("visibility") or "private")
        batch_vteams = list(target_b.get("visible_teams") or [])
        eff_owner = _resolve_batch_owner_user(target_b, user)
        eff_batch_owner_id = str(target_b.get("owner_user_id") or eff_owner.get("id") or "")

    eff_vis, eff_vteams = normalize_visibility(
        (batch_vis if b_id else visibility.strip()) or "private",
        batch_vteams if b_id else (_parse_visible_teams_form(visible_teams) if visible_teams.strip() else []),
        owner_team=str(eff_owner.get("team_group") or ""),
        default="private",
    )

    saved_path = ""
    orig_name = ""
    file_sha256 = ""
    if has_file and file is not None:
        saved_path, orig_name = _save_upload_file(file)
        file_sha256 = _compute_file_sha256(Path(saved_path))

    norm_source = normalize_asset_source(asset_source, query, source_url)
    sp_clean = (source_platform or "").strip().lower()
    if sp_clean == "zeus" and norm_source == "auto":
        norm_source = "zeus"
    zeus_meta_in: Dict[str, Any] = {}
    if zeus_design_id.strip():
        zeus_meta_in["design_id"] = zeus_design_id.strip()
    if zeus_material_id.strip():
        zeus_meta_in["material_id"] = zeus_material_id.strip()
    parsed_zgames = _parse_zeus_game_names_form(zeus_game_names)
    if parsed_zgames:
        zeus_meta_in["game_names"] = parsed_zgames
    if title.strip() and (sp_clean == "zeus" or norm_source == "zeus"):
        zeus_meta_in["title"] = title.strip()
    if source_url.strip() and (sp_clean == "zeus" or norm_source == "zeus"):
        zeus_meta_in["source_url"] = source_url.strip()

    if not demo_mode.strip():
        cached = _find_cached_history_record(
            query=query,
            source_url=source_url,
            orig_name=orig_name,
            file_sha256=file_sha256,
            content_mode=content_mode,
            asset_source=norm_source,
            source_platform=sp_clean,
            zeus_meta=zeus_meta_in or None,
            resolve_short_douyin=not has_file,
            viewer_user=user,
            allow_cross_user_sha_reuse=bool(file_sha256),
            for_cloning=True,
            target_visibility=eff_vis,
            target_visible_teams=eff_vteams,
            target_owner_id=eff_owner["id"],
        )
        if cached is not None:
            is_cross_sub = bool(eff_owner["id"] and eff_owner["id"] != user["id"])
            try:
                user_rec = _clone_reusable_asset_for_user(
                    cached,
                    eff_owner,
                    visibility=eff_vis,
                    visible_teams=eff_vteams,
                    caller_query=query,
                    caller_orig_name=orig_name,
                    cross_submitter=is_cross_sub,
                )
            except PermissionError:
                user_rec = None
            if b_id and not record_visibility_allows_batch(user_rec, eff_batch_owner_id, batch_vis, batch_vteams):
                user_rec = None
            if user_rec is not None:
                if saved_path:
                    _cleanup_duplicate_upload(saved_path)
                if b_id and bi_id:
                    try:
                        _mark_batch_item_completed(b_id, bi_id, user_rec, cached_hit=True)
                    except Exception as exc:
                        _LOGGER.warning("Failed marking cached start_analyze batch item (%s/%s): %s", b_id, bi_id, exc)
                return JSONResponse({
                    "status": "completed",
                    "cached_hit": True,
                    "job_id": "",
                    "record": user_rec,
                })

    ollama_flags = _resolve_job_ollama_flags()
    dedup_key = _compute_job_dedup_key(
        query=query,
        file_sha256=file_sha256,
        content_mode=content_mode,
        asset_source=norm_source,
        zeus_design_id=zeus_design_id,
        owner_user_id=eff_owner["id"],
        visibility=eff_vis,
    )
    state = _JOB_QUEUE.submit({
        "owner_user_id": eff_owner["id"],
        "owner_name": eff_owner["display_name"],
        "owner_team": eff_owner["team_group"],
        "owner_role": str(eff_owner.get("role") or "member"),
        "submitted_by_user_id": user["id"],
        "visibility": eff_vis,
        "visible_teams": eff_vteams,
        "dedup_key": dedup_key,
        "query": query,
        "demo_mode": demo_mode,
        "source_url": source_url,
        "content_mode": content_mode,
        "asset_source": norm_source,
        "source_platform": sp_clean,
        "zeus_meta": zeus_meta_in,
        "local_media_path": saved_path,
        "original_filename": orig_name,
        "batch_id": b_id,
        "batch_item_id": bi_id,
        **ollama_flags,
    })
    if b_id and bi_id and state.get("job_id"):
        try:
            _bind_batch_item_state(b_id, bi_id, job_id=state["job_id"], status="queued", stage="已进入公平并发诊断队列…")
        except Exception as exc:
            _LOGGER.warning("Failed binding queued job to batch item (%s/%s): %s", b_id, bi_id, exc)
    return JSONResponse(state)


@app.post("/api/analyze/reanalyze")
def reanalyze_cached_media(payload: ReanalyzePayload, request: Request) -> JSONResponse:
    """Re-run analysis on an already-uploaded local MP4 that the caller is authorized to view."""
    user = _require_user(request)
    raw_name = str(payload.local_upload_name or "").strip()
    safe_name = Path(raw_name).name
    if not safe_name or safe_name != raw_name or ".." in safe_name or not re.fullmatch(r"[A-Za-z0-9_.\-]+", safe_name):
        raise HTTPException(status_code=400, detail="非法的原片文件名。")
    target = (UPLOADS_DIR / safe_name).resolve()
    try:
        target.relative_to(UPLOADS_DIR.resolve())
    except ValueError:
        raise HTTPException(status_code=400, detail="非法的原片文件路径。")
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="未找到本地缓存的原片文件，请重新拉取或拖入。")

    # P1-B: Only allow reanalyzing cached MP4s that caller can EDIT or that are already PUBLIC
    # (prevents 2-step declassification of a colleague's team-only or batch-shared private MP4!)
    matching_recs = db_find_records_by_upload_or_frames(upload_name=safe_name)
    viewable_recs = [
        r for r in matching_recs
        if can_edit_entity(user, r) or str(r.get("visibility") or "public").strip().lower() == "public"
    ]
    if safe_name != _DEMO_PROTECTED_MP4 and not viewable_recs:
        raise HTTPException(status_code=403, detail="无权限基于他人受限可见范围的原片重新生成个人报告。")

    cfg = _load_config()
    valid_engines = ("smart_dual", "gemini_api", "codex_api", "remote_ollama")
    host_mode = str(cfg.get("analysis_mode") or "gemini_api").strip()
    if host_mode not in valid_engines:
        host_mode = "gemini_api"
    eng = payload.engine.strip() if payload.engine.strip() in valid_engines else ""
    if not eng:
        eng = host_mode
    if str(user.get("role") or "") != "admin" and eng == "codex_api" and host_mode != "codex_api":
        eng = host_mode

    prev_rec = next((r for r in viewable_recs if r.get("owner_user_id") == user["id"]), None) or (
        viewable_recs[0] if viewable_recs else None
    )
    saved_dy_meta = (prev_rec or {}).get("douyin_meta") or {}
    saved_zeus_meta = (prev_rec or {}).get("zeus_meta") or {}
    saved_sp = _record_source_platform(prev_rec) if prev_rec else ""
    saved_surl = (
        (payload.raw_query if payload.raw_query.startswith("http") else "")
        or str(((prev_rec or {}).get("ingest_info") or {}).get("source_url") or "")
    )
    saved_asset_src = saved_sp if saved_sp in ("zeus", "mkt") else "auto"
    saved_mode = payload.content_mode.strip() or ((prev_rec or {}).get("explicit_content_mode") or "auto")
    prev_owned = bool(prev_rec and prev_rec.get("owner_user_id") == user["id"])
    eff_vis, eff_vteams = normalize_visibility(
        (prev_rec or {}).get("visibility") if prev_owned else "private",
        (prev_rec or {}).get("visible_teams") if prev_owned else [],
        owner_team=str(user.get("team_group") or ""),
        default="private",
    )

    state = _JOB_QUEUE.submit({
        "owner_user_id": user["id"],
        "owner_name": user["display_name"],
        "owner_team": user["team_group"],
        "owner_role": str(user.get("role") or "member"),
        "visibility": eff_vis,
        "visible_teams": eff_vteams,
        "query": payload.raw_query or payload.title,
        "source_url": saved_surl,
        "local_media_path": str(target),
        "original_filename": payload.title or safe_name,
        "engine_override": eng,
        "require_ollama": eng == "remote_ollama",
        "content_mode": saved_mode,
        "asset_source": saved_asset_src,
        "source_platform": saved_sp,
        "zeus_meta": saved_zeus_meta,
        "douyin_meta": saved_dy_meta,
        "force_reanalyze": True,
    })
    return JSONResponse(state)


@app.get("/api/jobs/active")
def get_active_job_status(request: Request) -> JSONResponse:
    """Expose global queue load + ONLY the current user's active job progress (never leaks others' titles)."""
    user = _require_user(request)
    summary = _JOB_QUEUE.get_queue_summary(owner_user_id=user["id"])
    aid = summary.get("active_job_id")
    if not aid:
        return JSONResponse({"active": False, "queue": summary})
    st = _JOB_QUEUE.get_public_state(aid)
    if not st:
        return JSONResponse({"active": False, "queue": summary})
    compact = {k: v for k, v in st.items() if k != "record"}
    compact["active"] = True
    compact["queue"] = summary
    return JSONResponse(compact)


@app.get("/api/jobs/{job_id}")
def get_job_status(job_id: str, request: Request) -> JSONResponse:
    user = _require_user_or_ext(request)
    st = _JOB_QUEUE.get_public_state(job_id)
    if not st:
        raise HTTPException(status_code=404, detail="任务不存在或已过期")
    j_owner = str(st.get("owner_user_id") or "")
    # P0-5: Strictly owner-only (even admins cannot snoop another user's private in-flight job)
    if not j_owner or j_owner == "_anon_" or j_owner != user["id"]:
        raise HTTPException(status_code=403, detail="无权限查看他人任务进度")
    if isinstance(st.get("record"), dict):
        st = {**st, "record": _enrich_record_ids(st["record"])}
    return JSONResponse(st)


@app.post("/api/jobs/{job_id}/retry")
def retry_job(job_id: str, request: Request) -> JSONResponse:
    user = _require_user(request)
    j_owner = _JOB_QUEUE.get_job_owner(job_id)
    if j_owner is None:
        raise HTTPException(status_code=404, detail="找不到原任务，无法重试")
    if not j_owner or j_owner == "_anon_" or j_owner != user["id"]:
        raise HTTPException(status_code=403, detail="无权限重试他人任务")
    st = _JOB_QUEUE.retry_job(job_id)
    if not st:
        raise HTTPException(status_code=404, detail="找不到原任务，无法重试")
    return JSONResponse(st)


@app.post("/api/analyze")
def analyze_sync_compat(
    request: Request,
    query: str = Form(""),
    demo_mode: str = Form(""),
    source_url: str = Form(""),
    content_mode: str = Form("auto"),
    asset_source: str = Form("auto"),
    source_platform: str = Form(""),
    zeus_design_id: str = Form(""),
    zeus_material_id: str = Form(""),
    zeus_game_names: str = Form(""),
    title: str = Form(""),
    visibility: str = Form("private"),
    visible_teams: str = Form(""),
    file: Optional[UploadFile] = File(None),
) -> JSONResponse:
    """Backward-compatible synchronous endpoint (serves isolated cloned record if cached)."""
    user = _require_user_or_ext(request)
    has_file = file is not None and bool(file.filename)
    if not demo_mode.strip() and not has_file and not query.strip():
        raise HTTPException(status_code=400, detail="请粘贴 MKT / 宙斯设计 ID 或网址、抖音视频链接或拖入本地 MP4 视频。")

    eff_vis, eff_vteams = normalize_visibility(
        visibility,
        _parse_visible_teams_form(visible_teams),
        owner_team=str(user.get("team_group") or ""),
        default="private",
    )

    saved_path = ""
    orig_name = ""
    file_sha256 = ""
    if has_file and file is not None:
        saved_path, orig_name = _save_upload_file(file)
        file_sha256 = _compute_file_sha256(Path(saved_path))

    norm_source = normalize_asset_source(asset_source, query, source_url)
    sp_clean = (source_platform or "").strip().lower()
    if sp_clean == "zeus" and norm_source == "auto":
        norm_source = "zeus"
    zeus_meta_in: Dict[str, Any] = {}
    if zeus_design_id.strip():
        zeus_meta_in["design_id"] = zeus_design_id.strip()
    if zeus_material_id.strip():
        zeus_meta_in["material_id"] = zeus_material_id.strip()
    parsed_zgames = _parse_zeus_game_names_form(zeus_game_names)
    if parsed_zgames:
        zeus_meta_in["game_names"] = parsed_zgames
    if title.strip() and (sp_clean == "zeus" or norm_source == "zeus"):
        zeus_meta_in["title"] = title.strip()
    if source_url.strip() and (sp_clean == "zeus" or norm_source == "zeus"):
        zeus_meta_in["source_url"] = source_url.strip()

    if not demo_mode.strip():
        cached = _find_cached_history_record(
            query=query,
            source_url=source_url,
            orig_name=orig_name,
            file_sha256=file_sha256,
            content_mode=content_mode,
            asset_source=norm_source,
            source_platform=sp_clean,
            zeus_meta=zeus_meta_in or None,
            resolve_short_douyin=not has_file,
            viewer_user=user,
            allow_cross_user_sha_reuse=bool(file_sha256),
            for_cloning=True,
            target_visibility=eff_vis,
            target_visible_teams=eff_vteams,
        )
        if cached is not None:
            if saved_path:
                _cleanup_duplicate_upload(saved_path)
            user_rec = _clone_reusable_asset_for_user(
                cached,
                user,
                visibility=eff_vis,
                visible_teams=eff_vteams,
                caller_query=query,
                caller_orig_name=orig_name,
            )
            return JSONResponse(user_rec)

    ollama_flags = _resolve_job_ollama_flags()
    dedup_key = _compute_job_dedup_key(
        query=query,
        file_sha256=file_sha256,
        content_mode=content_mode,
        asset_source=norm_source,
        zeus_design_id=zeus_design_id,
        owner_user_id=user["id"],
        visibility=eff_vis,
    )
    job = _JOB_QUEUE.submit({
        "owner_user_id": user["id"],
        "owner_name": user["display_name"],
        "owner_team": user["team_group"],
        "owner_role": str(user.get("role") or "member"),
        "visibility": eff_vis,
        "visible_teams": eff_vteams,
        "dedup_key": dedup_key,
        "query": query,
        "demo_mode": demo_mode,
        "source_url": source_url,
        "content_mode": content_mode,
        "asset_source": norm_source,
        "source_platform": sp_clean,
        "zeus_meta": zeus_meta_in,
        "local_media_path": saved_path,
        "original_filename": orig_name,
        **ollama_flags,
    })
    done = _JOB_QUEUE.wait_for_result(job["job_id"], timeout=360.0)
    if not done or done["status"] != "completed" or not done.get("record"):
        raise HTTPException(status_code=500, detail=(done or {}).get("error") or "分析任务超时或失败")
    return JSONResponse(_enrich_record_ids(done["record"]))


@app.get("/api/history")
def get_history(request: Request, q: str = "", scope: str = "all", team: str = "", owner_user_id: str = "") -> JSONResponse:
    user = _require_user(request)
    if str(scope or "").strip().lower() == "admin_all" and not is_admin_user(user):
        raise HTTPException(status_code=403, detail="仅管理员可使用全员巡检视角")
    raw_hist = [_enrich_record_ids(h) for h in _load_history()]
    history = filter_by_scope(user, raw_hist, scope=scope, team_filter=team, owner_user_id=owner_user_id)
    if q.strip():
        ql = q.strip().lower()
        history = [
            h for h in history
            if ql in (h.get("title") or "").lower()
            or ql in str(h.get("material_id") or "").lower()
            or ql in str(h.get("video_id") or "").lower()
            or ql in str(h.get("design_id") or "").lower()
            or ql in (h.get("raw_query") or "").lower()
            or ql in (h.get("owner_name") or "").lower()
            or ql in " ".join((h.get("report") or {}).get("flow_chain") or []).lower()
        ]
    compact = [
        {
            "id": h["id"],
            "material_id": _extract_material_id(h),
            "video_id": str(h.get("video_id") or ""),
            "design_id": str(h.get("design_id") or ""),
            "analysis_type": _record_analysis_type(h),
            "created_at": h["created_at"],
            "title": h["title"],
            "source_label": h["source_label"],
            "owner_user_id": str(h.get("owner_user_id") or ""),
            "owner_name": str(h.get("owner_name") or "历史共享库"),
            "owner_team": str(h.get("owner_team") or ""),
            "owner_team_label": get_team_label(str(h.get("owner_team") or "")) if h.get("owner_team") else "",
            "visibility": str(h.get("visibility") or "public"),
            "visible_teams": list(h.get("visible_teams") or []),
            "visibility_label": visibility_label(str(h.get("visibility") or "public"), h.get("visible_teams")),
            "can_edit": can_edit_entity(user, h),
            "analysis_source": (h.get("report") or {}).get("analysis_source")
            or ("gemini_web" if "Gemini" in ((h.get("report") or {}).get("engine") or "") else "local_workbench"),
            "has_gemini": (h.get("report") or {}).get("analysis_source") in ("gemini_web", "google_ai_studio"),
            "flow_preview": " → ".join(((h.get("report") or {}).get("flow_chain") or [])[:4]),
            "thumb_url": ((h.get("media_info") or {}).get("frames") or [{}])[0].get("url"),
        }
        for h in history
        if (h.get("report") or {}).get("flow_chain") is not None
    ]
    return JSONResponse({"items": compact})


@app.get("/api/history/{analysis_id}")
def get_history_item(analysis_id: str, request: Request) -> JSONResponse:
    user = _require_user(request)
    h = db_get_record(analysis_id)
    if not h:
        raise HTTPException(status_code=404, detail="未找到该分析记录")
    normal_ok = can_view_record(user, h, allow_admin_audit=False)
    if not normal_ok and not can_view_record(user, h, allow_admin_audit=True):
        raise HTTPException(status_code=403, detail="无权限查看该私人或非本组素材记录")
    is_audit_view = (not normal_ok) and is_admin_user(user)
    if is_audit_view:
        db_log_audit(user["id"], "admin_inspect_record", analysis_id, f"owner={h.get('owner_name') or ''}")
    enriched = _enrich_record_ids(h)
    enriched["starred"] = bool(enriched.get("starred", False))
    enriched["archive_category"] = enriched.get("archive_category") or _auto_classify_record_category(enriched)
    enriched["owner_team_label"] = get_team_label(str(enriched.get("owner_team") or "")) if enriched.get("owner_team") else ""
    enriched["visibility"] = str(enriched.get("visibility") or "public")
    enriched["visible_teams"] = list(enriched.get("visible_teams") or [])
    enriched["visibility_label"] = visibility_label(enriched["visibility"], enriched["visible_teams"])
    enriched["can_edit"] = can_edit_entity(user, enriched)
    enriched["admin_audit_view"] = is_audit_view
    enriched["annotations"] = get_record_annotations(analysis_id, viewer_user=user, record=enriched)
    return JSONResponse(enriched)


@app.delete("/api/history/{analysis_id}")
def delete_history_item(analysis_id: str, request: Request) -> JSONResponse:
    user = _require_user(request)
    existing = db_get_record(analysis_id)
    if not existing:
        raise HTTPException(status_code=404, detail="未找到该分析记录")
    if not can_edit_entity(user, existing):
        raise HTTPException(status_code=403, detail="无权限删除他人的分析记录")
    res = _delete_history_entry(analysis_id)
    if res == "starred":
        raise HTTPException(status_code=409, detail="该素材已标星为好素材，请先取消星标再删除")
    if res != "deleted":
        raise HTTPException(status_code=404, detail="未找到该分析记录")
    db_log_audit(user["id"], "delete_record", analysis_id)
    return JSONResponse({"ok": True, "deleted_id": analysis_id})


@app.get("/api/records/{record_id}/download-mp4")
def download_record_mp4(record_id: str, request: Request) -> FileResponse:
    """Export the exact original MP4 file for authorized viewers."""
    user = _require_user(request)
    rec = db_get_record(record_id)
    if not rec:
        raise HTTPException(status_code=404, detail="未找到该素材记录")
    if not can_view_record(user, rec, allow_admin_audit=True):
        raise HTTPException(status_code=403, detail="无权限下载该私人或非本组素材原片")
    mp4_path = _resolve_record_mp4_path(rec)
    if not mp4_path or not mp4_path.exists():
        raise HTTPException(status_code=404, detail="该记录没有可导出的本地 MP4 原片（或已按 30 天缓存策略自动释放）")
    safe_title = re.sub(r'[\\/:*?"<>|\r\n]+', "_", str(rec.get("title") or record_id)).strip("_")[:80]
    ext = mp4_path.suffix.lower() or ".mp4"
    dl_name = f"{safe_title}{ext}"
    return FileResponse(
        path=str(mp4_path),
        media_type="video/mp4" if ext == ".mp4" else "application/octet-stream",
        headers={
            "Content-Disposition": f"attachment; filename=\"material{ext}\"; filename*=UTF-8''{quote(dl_name)}",
        },
    )


@app.post("/api/records/{record_id}/reveal-mp4")
def reveal_record_mp4(record_id: str, request: Request) -> JSONResponse:
    """Reveal the original cached MP4 in Finder / Explorer on the host machine."""
    user = _require_user(request)
    rec = db_get_record(record_id)
    if not rec:
        raise HTTPException(status_code=404, detail="未找到该素材记录")
    if not can_view_record(user, rec, allow_admin_audit=True):
        raise HTTPException(status_code=403, detail="无权限访问该素材记录")
    mp4_path = _resolve_record_mp4_path(rec)
    if not mp4_path or not mp4_path.exists():
        raise HTTPException(status_code=404, detail="未找到本地原片文件")
    _open_path_in_os(mp4_path, reveal_file=True)
    return JSONResponse({"ok": True, "path": str(mp4_path), "filename": mp4_path.name})


@app.get("/api/records/{record_id}/prompt")
def get_record_pro_prompt(record_id: str, request: Request) -> JSONResponse:
    """Dynamically build the latest pro MP4 multimodal prompt for any authorized material."""
    user = _require_user(request)
    rec = db_get_record(record_id)
    if not rec:
        raise HTTPException(status_code=404, detail="未找到该素材记录")
    if not can_view_record(user, rec, allow_admin_audit=True):
        raise HTTPException(status_code=403, detail="无权限查看该素材提示词")
    mat_id = _extract_material_id(rec)
    is_dy = rec.get("analysis_type") == "douyin_viral" or (rec.get("report") or {}).get("report_kind") == "douyin_viral"
    if is_dy:
        media_info = rec.get("media_info") or {}
        prompt_text = _build_douyin_viral_prompt(
            frames=media_info.get("frames") or [],
            audio_info=rec.get("audio_info") or {},
            transcript_info=rec.get("transcript_info") or {},
            douyin_meta=rec.get("douyin_meta") or {},
            title_hint=str(rec.get("title") or ""),
            duration=float(media_info.get("duration") or 0.0),
        )
    else:
        prompt_text = build_logic_prompt({
            "record_id": rec.get("id"),
            "material_id": mat_id,
            "title": rec.get("title"),
            "raw_query": rec.get("raw_query"),
            "media_info": rec.get("media_info") or {},
            "audio_info": rec.get("audio_info") or {},
            "transcript_info": rec.get("transcript_info") or {},
        })
        rec_zmeta = rec.get("zeus_meta") if isinstance(rec.get("zeus_meta"), dict) else {}
        rec_probe = f"{rec.get('title') or ''} {rec.get('raw_query') or ''} {' '.join(str(x) for x in (rec_zmeta.get('game_names') or []))}"
        rec_non_xj = next((kp for kp in ("武侠Demo", "问道", "热血江湖", "斗罗", "凡人修仙", "诛仙", "天龙", "大话", "梦幻", "传奇") if kp in rec_probe), "")
        if rec_non_xj:
            prompt_text = (
                f"【多产品兼容说明】当前分析素材归属游戏产品为《{rec_non_xj}》（非仙侠DemoIP）。"
                f"请严格依据原片真实画面、字幕与口播中的游戏角色、神器、场景与玩法如实拆解与打标，"
                f"切勿套用仙侠Demo人物名（如男主角/女主角/紫衣侠女等）。\n\n{prompt_text}"
            )
    return JSONResponse({
        "ok": True,
        "record_id": record_id,
        "material_id": mat_id,
        "prompt": prompt_text,
    })


@app.post("/api/records/{record_id}/import-gemini")
def import_gemini_report(record_id: str, payload: GeminiImportPayload, request: Request) -> JSONResponse:
    """Parse Gemini Web / Google AI Studio response and bind it to an editable material record."""
    user = _require_user(request)
    if len((payload.raw_text or "").encode("utf-8", errors="ignore")) > MAX_GEMINI_RAW_TEXT_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"导入的报告文本超过 {MAX_GEMINI_RAW_TEXT_BYTES // 1024}KB 安全上限，请精简后重试。",
        )
    existing = db_get_record(record_id)
    if not existing:
        raise HTTPException(status_code=404, detail="未找到该素材记录")
    if not can_edit_entity(user, existing):
        raise HTTPException(status_code=403, detail="无权限修改他人的素材报告")
    source_platform = payload.source_platform if payload.source_platform in ("gemini_web", "google_ai_studio") else "gemini_web"

    def _apply(item: Dict[str, Any]) -> Dict[str, Any]:
        mat_id = _extract_material_id(item)
        frames = (item.get("media_info") or {}).get("frames") or []
        parsed_report = parse_gemini_report_text(
            raw_text=payload.raw_text,
            frames=frames,
            material_id=mat_id,
            source_platform=source_platform,
        )
        updated = dict(item)
        updated["material_id"] = mat_id
        updated["report"] = parsed_report
        updated["ollama_error"] = None
        updated["gemini_imported_at"] = parsed_report.get("imported_at")
        updated["gemini_source_platform"] = source_platform
        return updated

    try:
        updated_record = _update_history_entry(record_id, _apply)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if not updated_record:
        raise HTTPException(status_code=404, detail=f"未找到记录 {record_id}，无法绑定导入报告。")
    return JSONResponse({"ok": True, "record": _enrich_record_ids(updated_record)})


# ============================================================
# Batch Collections (批量诊断合集 · 分享会模式 & 趋势聚合洞察)
# ============================================================
class BatchCreatePayload(BaseModel):
    name: str = ""
    product: str = ""
    raw_inputs: str = ""
    record_ids: List[str] = []
    content_mode: str = "auto"
    asset_source: str = "auto"
    client_has_ext: bool = False
    note: str = ""
    category: str = "周会复盘"
    visibility: str = "private"
    visible_teams: List[str] = []


class BatchAppendPayload(BaseModel):
    raw_inputs: str = ""
    record_ids: List[str] = []
    content_mode: str = ""
    asset_source: str = ""
    client_has_ext: bool = False


class BatchUpdatePayload(BaseModel):
    name: str = ""
    note: Optional[str] = None
    category: Optional[str] = None
    pinned: Optional[bool] = None
    visibility: Optional[str] = None
    visible_teams: Optional[List[str]] = None


class HistoryOrganizePayload(BaseModel):
    starred: Optional[bool] = None
    archive_category: Optional[str] = None
    archive_tags: Optional[List[str]] = None
    archive_note: Optional[str] = None
    visibility: Optional[str] = None
    visible_teams: Optional[List[str]] = None


class BatchItemBindPayload(BaseModel):
    job_id: str = ""
    record_id: str = ""
    status: str = ""
    stage: str = ""
    error: str = ""
    cached_hit: bool = False


class BatchTrendPayload(BaseModel):
    force: bool = False


class BatchPrecheckPayload(BaseModel):
    raw_inputs: str = ""
    content_mode: str = "auto"
    asset_source: str = "auto"
    batch_id: str = ""


class BatchRetryPayload(BaseModel):
    item_ids: List[str] = []
    asset_source: str = ""
    client_has_ext: bool = False


def _is_batch_query_mkt_candidate(raw_q: str, content_mode: str = "auto", asset_source: str = "auto") -> bool:
    s = (raw_q or "").strip()
    if not s or content_mode == "douyin_viral":
        return False
    if re.match(r"^(?:zeus|宙斯)\s*[:：]\s*\d{4,12}\s*$", s, re.I):
        return True
    u = extract_first_url(s)
    if u:
        try:
            if is_douyin_host(urlparse(u).hostname or ""):
                return False
        except Exception:
            pass
        return is_mkt_url(u) or is_zeus_url(u)
    if re.search(r"douyin\.com|iesdouyin\.com", s, re.I):
        return False
    if re.fullmatch(r"\d{4,12}", s) or re.match(r"^\d{4,10}-\d{4,10}-", s):
        return True
    return len(s) <= 90 and not re.search(r"[。！？\n]", s)


def _apply_record_meta_to_batch_item(item: Dict[str, Any], rec: Dict[str, Any], cached_hit: bool = False) -> None:
    enriched = _enrich_record_ids(rec)
    frames = (enriched.get("media_info") or {}).get("frames") or []
    item["status"] = "completed"
    item["cached_hit"] = bool(cached_hit or item.get("cached_hit"))
    item["record_id"] = enriched.get("id") or ""
    item["title"] = enriched.get("title") or item.get("raw_query") or ""
    item["material_id"] = str(enriched.get("material_id") or "")
    item["design_id"] = str(enriched.get("design_id") or "")
    item["thumb_url"] = frames[0].get("url") if frames else ""
    item["percent"] = 100
    item["error"] = ""
    item["stage"] = "已命中历史库秒调" if item["cached_hit"] else "诊断完成"


def _bind_batch_item_state(
    batch_id: str,
    item_id: str,
    *,
    job_id: str = "",
    record_id: str = "",
    status: str = "",
    stage: str = "",
    error: str = "",
    cached_hit: bool = False,
) -> Optional[Dict[str, Any]]:
    with _BATCH_LOCK:
        target_batch = db_get_batch(batch_id)
        if not target_batch:
            return None
        target_item = next((it for it in (target_batch.get("items") or []) if it.get("item_id") == item_id), None)
        if not target_item:
            return None
        if job_id:
            target_item["job_id"] = job_id
        if record_id:
            rec = db_get_record(record_id)
            if rec:
                _apply_record_meta_to_batch_item(target_item, rec, cached_hit=cached_hit)
            else:
                target_item["record_id"] = record_id
        if status and not record_id:
            target_item["status"] = status
        if stage and not record_id:
            target_item["stage"] = stage
        if error:
            target_item["error"] = error
            target_item["status"] = "failed"
            target_item["percent"] = 0
        target_batch["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        db_upsert_batch(target_batch)
        return target_batch


def _maybe_auto_trigger_trend(batch_id: str) -> None:
    with _BATCH_LOCK:
        b = db_get_batch(batch_id)
        if not b:
            return
        items = b.get("items") or []
        if not items:
            return
        any_active = any(it.get("status") in ("pending_ext", "queued", "processing") for it in items)
        if any_active:
            return
        comp_ids = [str(it.get("record_id") or "") for it in items if it.get("status") == "completed" and it.get("record_id")]
        if len(comp_ids) < 2:
            return
        sig = _compute_record_signature(comp_ids)
        if b.get("trend_status") == "generating":
            return
        if b.get("trend_status") == "ready" and b.get("trend_record_signature") == sig:
            return
    _trigger_batch_trend_async(batch_id, force=False)


def _mark_batch_item_completed(batch_id: str, item_id: str, rec: Dict[str, Any], cached_hit: bool = False) -> None:
    with _BATCH_LOCK:
        b = db_get_batch(batch_id)
        if not b:
            return
        b_owner_eff = str(b.get("owner_user_id") or "")
        b_vis = str(b.get("visibility") or "private")
        b_vteams = list(b.get("visible_teams") or [])
        if not record_visibility_allows_batch(rec, b_owner_eff, b_vis, b_vteams):
            _LOGGER.warning(
                "Blocked cross-owner restricted record %s from binding into batch %s",
                rec.get("id"),
                batch_id,
            )
            return
        it = next((i for i in (b.get("items") or []) if i.get("item_id") == item_id), None)
        if not it:
            return
        _apply_record_meta_to_batch_item(it, rec, cached_hit=cached_hit)
        b["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        db_upsert_batch(b)
    _maybe_auto_trigger_trend(batch_id)


def _trigger_batch_trend_async(batch_id: str, force: bool = False) -> bool:
    with _BATCH_LOCK:
        b = db_get_batch(batch_id)
        if not b:
            return False
        if b.get("trend_status") == "generating" and not force:
            return True
        comp_ids = [
            str(it.get("record_id") or "")
            for it in (b.get("items") or [])
            if it.get("status") == "completed" and it.get("record_id")
        ]
        if not comp_ids:
            return False
        sig = _compute_record_signature(comp_ids)
        if not force and b.get("trend_status") == "ready" and b.get("trend_record_signature") == sig:
            return True
        gen_token = uuid.uuid4().hex
        b["trend_status"] = "generating"
        b["trend_generation_token"] = gen_token
        b["trend_error"] = ""
        b["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        batch_name = str(b.get("name") or "素材复盘合集")
        b_owner_snap = str(b.get("owner_user_id") or "")
        b_vis_snap = str(b.get("visibility") or "public")
        b_vteams_snap = list(b.get("visible_teams") or [])
        db_upsert_batch(b)

    def _bg_trend() -> None:
        try:
            seen_r: Set[str] = set()
            recs: List[Dict[str, Any]] = []
            for rid in comp_ids:
                if rid and rid not in seen_r:
                    rec = db_get_record(rid)
                    # P0-1: Exclude any record whose visibility no longer permits inclusion in this batch!
                    if rec and record_visibility_allows_batch(rec, b_owner_snap, b_vis_snap, b_vteams_snap):
                        seen_r.add(rid)
                        recs.append(_enrich_record_ids(rec))
            if not recs:
                raise ValueError("未找到可用的已完成素材报告")
            cfg = _load_config()
            trend_obj = generate_batch_trend_report(batch_name, recs, cfg)
            with _BATCH_LOCK:
                b2 = db_get_batch(batch_id)
                if b2 and b2.get("trend_generation_token") == gen_token:
                    b2["trend_status"] = "ready"
                    b2["trend_report"] = trend_obj
                    b2["trend_error"] = ""
                    b2["trend_generated_at"] = trend_obj.get("generated_at") or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    b2["trend_record_signature"] = sig
                    b2["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    db_upsert_batch(b2)
        except Exception as exc:
            with _BATCH_LOCK:
                b2 = db_get_batch(batch_id)
                if b2 and b2.get("trend_generation_token") == gen_token:
                    b2["trend_status"] = "error"
                    b2["trend_error"] = str(exc)
                    b2["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    db_upsert_batch(b2)
        finally:
            close_thread_conn()

    threading.Thread(target=_bg_trend, daemon=True, name=f"trend-{batch_id[-6:]}").start()
    return True


def _hydrate_batch_view(
    batch: Dict[str, Any],
    history_map: Dict[str, Dict[str, Any]],
    include_item_details: bool = True,
    viewer_user: Optional[Dict[str, Any]] = None,
    allow_admin_audit: bool = False,
) -> tuple:
    """Sync live job statuses into batch items and return (public_dict, dirty_flag, finished_just_now)."""
    dirty = False
    finished_just_now = False
    items = batch.get("items") or []
    completed_recs: List[Dict[str, Any]] = []
    seen_rec_ids: Set[str] = set()
    public_items: List[Dict[str, Any]] = []

    completed_cnt = 0
    cached_cnt = 0
    running_cnt = 0
    pending_ext_cnt = 0
    failed_cnt = 0
    pct_sum = 0
    has_restricted_items = False

    b_owner_id = str(batch.get("owner_user_id") or "")
    b_id_str = str(batch.get("id") or "")
    viewer_granted_ids = get_batch_granted_record_ids(viewer_user) if viewer_user else set()
    for it in items:
        jid = str(it.get("job_id") or "")
        st_name = str(it.get("status") or "queued")
        if jid and st_name in ("queued", "processing"):
            jmeta = _JOB_QUEUE.get_job_meta(jid)
            jst = _JOB_QUEUE.get_public_state(jid)
            # P0-1: Only hydrate a job that genuinely belongs to this batch or its owner
            job_matches_batch = bool(
                jmeta
                and (
                    (jmeta.get("batch_id") and jmeta.get("batch_id") == b_id_str)
                    or (not jmeta.get("batch_id") and b_owner_id and jmeta.get("owner_user_id") == b_owner_id)
                )
            )
            if jst and job_matches_batch:
                if jst["status"] == "completed" and jst.get("record"):
                    _apply_record_meta_to_batch_item(it, jst["record"], cached_hit=False)
                    rec_id = str(it.get("record_id") or "")
                    if rec_id and rec_id not in history_map:
                        history_map[rec_id] = _enrich_record_ids(jst["record"])
                    dirty = True
                    finished_just_now = True
                elif jst["status"] == "failed":
                    it["status"] = "failed"
                    it["error"] = str(jst.get("error") or jst.get("stage") or "分析失败")
                    it["stage"] = it["error"]
                    it["percent"] = 0
                    dirty = True
                    finished_just_now = True
                else:
                    it["status"] = jst["status"]
                    it["percent"] = int(jst.get("percent") or 5)
                    it["stage"] = str(jst.get("stage") or "并发处理中…")
            else:
                # Job was evicted from in-memory queue (>120 finished) or interrupted by restart — never stick forever
                it["status"] = "failed"
                it["error"] = "后台任务已过期或因服务重启中断，请点击「重试失败项」恢复"
                it["stage"] = it["error"]
                it["percent"] = 0
                dirty = True
                finished_just_now = True

        # Reconcile completed record details from history (P0-1: strictly enforce viewer authorization per item!)
        rec_id = str(it.get("record_id") or "")
        raw_rec = history_map.get(rec_id) if rec_id else None
        item_restricted = False
        if raw_rec is not None and viewer_user is not None:
            if not can_view_record(viewer_user, raw_rec, batch_granted_ids=viewer_granted_ids, allow_admin_audit=allow_admin_audit):
                raw_rec = None
                item_restricted = True
                has_restricted_items = True
        rec = raw_rec
        cur_status = str(it.get("status") or "queued")
        if cur_status == "completed":
            completed_cnt += 1
            if it.get("cached_hit"):
                cached_cnt += 1
            pct_sum += 100
            if rec and rec_id not in seen_rec_ids:
                seen_rec_ids.add(rec_id)
                completed_recs.append(rec)
        elif cur_status == "failed":
            failed_cnt += 1
            pct_sum += 100
        elif cur_status == "pending_ext":
            pending_ext_cnt += 1
            pct_sum += max(5, int(it.get("percent") or 5))
        else:
            running_cnt += 1
            pct_sum += max(5, int(it.get("percent") or 5))

        if include_item_details:
            pub_it = dict(it)
            if item_restricted:
                pub_it["title"] = "无权限查看（原作者已收回可见范围）"
                pub_it["raw_query"] = ""
                pub_it["material_id"] = ""
                pub_it["design_id"] = ""
                pub_it["thumb_url"] = ""
                pub_it["local_video_url"] = ""
                pub_it["flow_preview"] = ""
                pub_it["plot_summary"] = ""
                pub_it["hook_preview"] = ""
                pub_it["restricted"] = True
                pub_it["missing_record"] = True
            elif rec:
                rep = rec.get("report") or {}
                media = rec.get("media_info") or {}
                core = rep.get("core_logic") or {}
                frames = media.get("frames") or []
                pub_it["title"] = rec.get("title") or pub_it.get("title") or pub_it.get("raw_query")
                pub_it["material_id"] = str(rec.get("material_id") or pub_it.get("material_id") or "")
                pub_it["design_id"] = str(rec.get("design_id") or pub_it.get("design_id") or "")
                pub_it["thumb_url"] = (frames[0].get("url") if frames else "") or pub_it.get("thumb_url") or ""
                pub_it["duration"] = media.get("duration")
                pub_it["orientation"] = media.get("orientation") or ""
                pub_it["audio_mode"] = rep.get("audio_mode") or ""
                pub_it["analysis_type"] = _record_analysis_type(rec)
                pub_it["analysis_source"] = rep.get("analysis_source") or "local_workbench"
                pub_it["flow_preview"] = " → ".join((rep.get("flow_chain") or [])[:5])
                pub_it["plot_summary"] = re.sub(r"[\r\n\t]+", " ", str(core.get("overall_flow") or rep.get("video_synopsis") or "").strip())[:140]
                pub_it["hook_preview"] = str(rep.get("hook_10s") or core.get("hook_3s") or "")[:110]
                pub_it["created_at"] = rec.get("created_at") or ""
                pub_it["local_video_url"] = (
                    f"/media/uploads/{rec['local_upload_name']}"
                    if rec.get("local_upload_name")
                    else str(media.get("video_url") or "")
                )
                pub_it["missing_record"] = False
            elif cur_status == "completed":
                pub_it["missing_record"] = True
            public_items.append(pub_it)

    total_cnt = len(items)
    active_cnt = running_cnt + pending_ext_cnt
    if total_cnt == 0:
        overall_status = "empty"
    elif active_cnt > 0:
        overall_status = "running"
    elif failed_cnt == total_cnt:
        overall_status = "failed"
    elif failed_cnt > 0:
        overall_status = "partial_failed"
    else:
        overall_status = "completed"

    progress_pct = round(pct_sum / total_cnt) if total_cnt > 0 else 0
    comp_sig = _compute_record_signature([str(r.get("id") or "") for r in completed_recs])
    trend_stale = bool(
        has_restricted_items
        or (
            completed_recs
            and batch.get("trend_status") == "ready"
            and batch.get("trend_record_signature")
            and batch.get("trend_record_signature") != comp_sig
        )
    )
    raw_trend_report = batch.get("trend_report")
    safe_trend_report: Optional[Dict[str, Any]] = None
    if not has_restricted_items and isinstance(raw_trend_report, dict):
        safe_trend_report = dict(raw_trend_report)
        wb_map = safe_trend_report.get("material_weekly_briefs")
        if isinstance(wb_map, dict):
            allowed_keys: Set[str] = set()
            for r in completed_recs:
                for rk in (r.get("id"), r.get("material_id"), r.get("design_id")):
                    ks = str(rk or "").strip()
                    if ks:
                        allowed_keys.add(ks)
            safe_trend_report["material_weekly_briefs"] = {
                k: v for k, v in wb_map.items() if str(k).strip() in allowed_keys
            }
    thumbs = [
        ((r.get("media_info") or {}).get("frames") or [{}])[0].get("url")
        for r in completed_recs[:4]
    ]
    thumbs = [t for t in thumbs if t]

    created_s = str(batch.get("created_at") or "")
    b_vis = str(batch.get("visibility") or "public").strip().lower()
    b_vteams = list(batch.get("visible_teams") or [])
    b_owner_team = str(batch.get("owner_team") or "")
    stored_perf = db_load_batch_metrics(batch["id"])
    perf_rows = stored_perf if isinstance(stored_perf, list) and stored_perf else batch.get("perf_raw_rows")

    out: Dict[str, Any] = {
        "id": batch["id"],
        "name": batch.get("name") or "未命名合集",
        "note": batch.get("note") or "",
        "category": batch.get("category") or "周会复盘",
        "pinned": bool(batch.get("pinned", False)),
        "owner_user_id": str(batch.get("owner_user_id") or ""),
        "owner_name": str(batch.get("owner_name") or "历史共享库"),
        "owner_team": b_owner_team,
        "owner_team_label": get_team_label(b_owner_team) if b_owner_team else "",
        "visibility": b_vis,
        "visible_teams": b_vteams,
        "visibility_label": visibility_label(b_vis, b_vteams),
        "can_edit": can_edit_entity(viewer_user, batch) if viewer_user else False,
        "month": created_s[:7] if len(created_s) >= 7 else "",
        "content_mode": batch.get("content_mode") or "auto",
        "asset_source": batch.get("asset_source") or "auto",
        "created_at": created_s,
        "updated_at": batch.get("updated_at") or "",
        "total_count": total_cnt,
        "completed_count": completed_cnt,
        "cached_count": cached_cnt,
        "running_count": running_cnt,
        "pending_ext_count": pending_ext_cnt,
        "failed_count": failed_cnt,
        "overall_status": overall_status,
        "progress_pct": progress_pct,
        "trend_status": batch.get("trend_status") or "idle",
        "trend_error": batch.get("trend_error") or "",
        "trend_generated_at": batch.get("trend_generated_at") or "",
        "trend_stale": trend_stale,
        "dominant_trend_tag": "" if has_restricted_items else ((safe_trend_report or {}).get("dominant_trend_tag") or ""),
        "thumbs": thumbs,
        "has_perf_metrics": bool(perf_rows),
        "admin_audit_view": bool(
            allow_admin_audit
            and viewer_user is not None
            and is_admin_user(viewer_user)
            and not can_view_entity(viewer_user, batch, allow_admin_audit=False)
        ),
    }
    if include_item_details:
        out["items"] = public_items
        out["local_stats"] = compute_local_batch_stats(completed_recs)
        out["trend_report"] = None if has_restricted_items else safe_trend_report
        if isinstance(perf_rows, list) and perf_rows:
            # Only enrich sibling-batch videos that the viewer is authorized to see (reuse viewer_granted_ids!)
            extra_by_did: Dict[str, Dict[str, Any]] = {}
            batch_sp = str(batch.get("asset_source") or "auto").strip().lower()
            for h_rec in history_map.values():
                if not isinstance(h_rec, dict):
                    continue
                if viewer_user and not can_view_record(viewer_user, h_rec, batch_granted_ids=viewer_granted_ids, allow_admin_audit=allow_admin_audit):
                    continue
                h_sp = _record_source_platform(h_rec)
                if batch_sp in ("zeus", "mkt") and h_sp in ("zeus", "mkt") and h_sp != batch_sp:
                    continue
                h_did = str(h_rec.get("design_id") or "").strip()
                if not h_did or h_did in extra_by_did:
                    continue
                h_rep = h_rec.get("report") or {}
                h_med = h_rec.get("media_info") or {}
                h_core = h_rep.get("core_logic") or {}
                h_frames = h_med.get("frames") or []
                extra_by_did[h_did] = {
                    "record_id": str(h_rec.get("id") or ""),
                    "title": str(h_rec.get("title") or h_did),
                    "thumb_url": (h_frames[0].get("url") if h_frames else "") or "",
                    "local_video_url": (
                        f"/media/uploads/{h_rec['local_upload_name']}"
                        if h_rec.get("local_upload_name")
                        else str(h_med.get("video_url") or "")
                    ),
                    "plot_summary": re.sub(r"[\r\n\t]+", " ", str(h_core.get("overall_flow") or h_rep.get("video_synopsis") or "").strip())[:140],
                    "flow_preview": " → ".join((h_rep.get("flow_chain") or [])[:5]),
                }
            p_meta = batch.get("perf_meta") or {}
            perf_dash, item_mmap = build_batch_perf_dashboard(
                {"items": public_items},
                perf_rows,
                extra_records_by_did=extra_by_did,
                filename=str(p_meta.get("filename") or "投放数据表"),
                uploaded_at=str(p_meta.get("uploaded_at") or ""),
            )
            for pub_it in public_items:
                for ck in (pub_it.get("design_id"), pub_it.get("material_id"), pub_it.get("raw_query")):
                    ck_s = str(ck or "").strip()
                    if ck_s and ck_s in item_mmap:
                        pub_it["perf_metrics"] = item_mmap[ck_s]
                        break
            out["perf_dashboard"] = perf_dash
        else:
            out["perf_dashboard"] = None
        enrich_batch_items_with_notes_and_fallback_perf(
            public_items,
            batch_id=b_id_str,
            viewer_user=viewer_user,
            allow_admin_audit=allow_admin_audit,
            records_by_id=history_map,
        )
    return out, dirty, finished_just_now


def _reconcile_interrupted_batches_on_startup() -> None:
    """Self-heal any queued/processing items or generating trends left behind by a previous process crash/restart."""
    try:
        with _BATCH_LOCK:
            batches = load_batches()
            changed = False
            now_s = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            for b in batches:
                b_changed = False
                if b.get("trend_status") == "generating":
                    b["trend_status"] = "idle"
                    b["trend_error"] = "上次趋势聚合因服务重启中断，可重新触发生成"
                    b_changed = True
                for it in b.get("items") or []:
                    if it.get("status") in ("queued", "processing"):
                        it["status"] = "failed"
                        it["error"] = "服务重启导致后台任务中断，请点击「重试失败项」恢复"
                        it["stage"] = it["error"]
                        it["percent"] = 0
                        b_changed = True
                if b_changed:
                    b["updated_at"] = now_s
                    changed = True
            if changed:
                save_batches(batches)
    except Exception as exc:
        _LOGGER.warning("启动自愈合集状态时跳过异常：%s", exc)


_reconcile_interrupted_batches_on_startup()


def _enqueue_deferred_batch_jobs(batch_id: str, deferred_jobs: List[Dict[str, Any]]) -> None:
    """Submit batch items to _JOB_QUEUE strictly AFTER batches.json has been persisted, then bind job_ids."""
    if not deferred_jobs:
        return
    ollama_flags = _resolve_job_ollama_flags()
    bound_map: Dict[str, str] = {}
    for dj in deferred_jobs:
        item_id = str(dj.get("item_id") or "")
        payload = {**dj["payload"], **ollama_flags}
        st = _JOB_QUEUE.submit(payload)
        if item_id and st.get("job_id"):
            bound_map[item_id] = str(st["job_id"])
    if bound_map:
        with _BATCH_LOCK:
            b = db_get_batch(batch_id)
            if b:
                for it in b.get("items") or []:
                    iid = str(it.get("item_id") or "")
                    if iid in bound_map and not it.get("job_id") and it.get("status") == "queued":
                        it["job_id"] = bound_map[iid]
                db_upsert_batch(b)


def _build_batch_items_from_inputs(
    batch_id: str,
    raw_inputs: str,
    record_ids: List[str],
    content_mode: str,
    client_has_ext: bool,
    existing_items: Optional[List[Dict[str, Any]]] = None,
    asset_source: str = "auto",
    owner_user: Optional[Dict[str, Any]] = None,
    batch_visibility: str = "private",
    batch_visible_teams: Optional[List[str]] = None,
    batch_owner_id: Optional[str] = None,
) -> tuple:
    """Resolve batch inputs OUTSIDE _BATCH_LOCK and return (new_items, deferred_jobs) so caller saves before enqueueing."""
    norm_batch_src = normalize_asset_source(asset_source)
    history_map = {h.get("id"): _enrich_record_ids(h) for h in _load_history()}
    granted_ids = get_batch_granted_record_ids(owner_user) if owner_user else set()
    existing_rec_ids = {str(it.get("record_id") or "") for it in (existing_items or []) if it.get("record_id")}
    existing_queries = {str(it.get("raw_query") or "").strip().lower() for it in (existing_items or []) if it.get("raw_query")}
    new_items: List[Dict[str, Any]] = []
    deferred_jobs: List[Dict[str, Any]] = []
    u_id = str((owner_user or {}).get("id") or "")
    u_name = str((owner_user or {}).get("display_name") or "")
    u_team = str((owner_user or {}).get("team_group") or "")
    u_role = str((owner_user or {}).get("role") or "member")
    eff_batch_owner = u_id if batch_owner_id is None else str(batch_owner_id or "")
    eff_owner_user = owner_user
    if eff_batch_owner and eff_batch_owner != u_id:
        resolved_owner = get_user_by_id(eff_batch_owner)
        eff_owner_user = resolved_owner or {
            "id": eff_batch_owner,
            "username": eff_batch_owner,
            "display_name": "",
            "team_group": "",
            "role": "member",
        }
    eff_u_id = str((eff_owner_user or {}).get("id") or u_id)
    eff_u_name = str((eff_owner_user or {}).get("display_name") or u_name)
    eff_u_team = str((eff_owner_user or {}).get("team_group") or u_team)
    eff_u_role = str((eff_owner_user or {}).get("role") or u_role)

    # 1. Existing history records explicitly added to collection (P0-1/P0-4: validate against actual batch owner!)
    for rid in (record_ids or [])[:50]:
        rid_s = str(rid or "").strip()
        if not rid_s or rid_s in existing_rec_ids or rid_s not in history_map:
            continue
        rec = history_map[rid_s]
        if owner_user and not can_view_record(owner_user, rec, batch_granted_ids=granted_ids):
            continue
        if owner_user and not record_visibility_allows_batch(
            rec, eff_batch_owner, batch_visibility, list(batch_visible_teams or [])
        ):
            raise HTTPException(
                status_code=403,
                detail="安全拦截：不能将受限可见范围的素材添加到更宽可见范围的合集中。",
            )
        item: Dict[str, Any] = {
            "item_id": "bi_" + uuid.uuid4().hex[:8],
            "raw_query": str(rec.get("material_id") or rec.get("title") or rid_s),
            "asset_source": _record_source_platform(rec) or norm_batch_src,
            "status": "completed",
            "cached_hit": True,
            "job_id": "",
            "record_id": rid_s,
            "title": rec.get("title") or rid_s,
            "material_id": str(rec.get("material_id") or ""),
            "design_id": str(rec.get("design_id") or ""),
            "thumb_url": "",
            "error": "",
            "percent": 100,
            "stage": "已关联历史报告",
        }
        _apply_record_meta_to_batch_item(item, rec, cached_hit=True)
        existing_rec_ids.add(rid_s)
        new_items.append(item)

    # 2. Raw pasted IDs / MKT URLs / Zeus URLs / Douyin links
    parsed_queries = parse_batch_inputs(raw_inputs)
    for q in parsed_queries:
        if q.lower() in existing_queries:
            continue
        item_id = "bi_" + uuid.uuid4().hex[:8]
        item_src = normalize_asset_source(norm_batch_src, q)
        cached = _find_cached_history_record(
            query=q,
            content_mode=content_mode,
            asset_source=item_src,
            resolve_short_douyin=True,
            viewer_user=owner_user,
            allow_cross_user_sha_reuse=False,
            for_cloning=True,
            target_visibility=batch_visibility,
            target_visible_teams=list(batch_visible_teams or []),
            target_owner_id=eff_u_id,
        )
        if cached is not None:
            # Clone an isolated record for the batch's owner if the cached asset belongs to another user
            is_cross_sub = bool(eff_u_id and u_id and eff_u_id != u_id)
            if eff_owner_user and str(cached.get("owner_user_id") or "") != eff_u_id:
                user_cached = _clone_reusable_asset_for_user(
                    cached,
                    eff_owner_user,
                    visibility=batch_visibility,
                    visible_teams=batch_visible_teams,
                    caller_query=q,
                    cross_submitter=is_cross_sub,
                )
            elif is_cross_sub and not _record_satisfies_target_visibility(cached, batch_visibility, list(batch_visible_teams or [])):
                user_cached = None
            else:
                user_cached = cached
            if owner_user and not record_visibility_allows_batch(
                user_cached, eff_batch_owner, batch_visibility, list(batch_visible_teams or [])
            ):
                user_cached = None
            if user_cached is not None:
                cid = str(user_cached.get("id") or "")
                if cid and cid in existing_rec_ids:
                    continue
                item = {
                    "item_id": item_id,
                    "raw_query": q,
                    "asset_source": item_src,
                    "status": "completed",
                    "cached_hit": True,
                    "job_id": "",
                    "record_id": cid,
                    "title": user_cached.get("title") or q,
                    "material_id": str(user_cached.get("material_id") or ""),
                    "design_id": str(user_cached.get("design_id") or ""),
                    "thumb_url": "",
                    "error": "",
                    "percent": 100,
                    "stage": "已命中历史库秒调",
                }
                _apply_record_meta_to_batch_item(item, user_cached, cached_hit=True)
                if cid:
                    existing_rec_ids.add(cid)
                existing_queries.add(q.lower())
                new_items.append(item)
                continue

        existing_queries.add(q.lower())
        if client_has_ext and _is_batch_query_mkt_candidate(q, content_mode=content_mode, asset_source=item_src):
            src_label = "宙斯" if item_src == "zeus" else ("MKT" if item_src == "mkt" else "MKT/宙斯")
            new_items.append({
                "item_id": item_id,
                "raw_query": q,
                "asset_source": item_src,
                "status": "pending_ext",
                "cached_hit": False,
                "job_id": "",
                "record_id": "",
                "title": q,
                "material_id": q if re.fullmatch(r"\d{4,12}", q) else "",
                "design_id": "",
                "thumb_url": "",
                "error": "",
                "percent": 5,
                "stage": f"等待伴侣拉取{src_label}原片…",
            })
        else:
            deferred_jobs.append({
                "item_id": item_id,
                "payload": {
                    "owner_user_id": eff_u_id,
                    "owner_name": eff_u_name,
                    "owner_team": eff_u_team,
                    "owner_role": eff_u_role,
                    "submitted_by_user_id": u_id,
                    "visibility": batch_visibility,
                    "visible_teams": list(batch_visible_teams or []),
                    "dedup_key": _compute_job_dedup_key(
                        query=q,
                        file_sha256="",
                        content_mode=content_mode,
                        asset_source=item_src,
                        owner_user_id=eff_u_id,
                        visibility=batch_visibility,
                    ),
                    "query": q,
                    "demo_mode": "",
                    "source_url": "",
                    "content_mode": content_mode,
                    "asset_source": item_src,
                    "local_media_path": "",
                    "original_filename": "",
                    "batch_id": batch_id,
                    "batch_item_id": item_id,
                },
            })
            new_items.append({
                "item_id": item_id,
                "raw_query": q,
                "asset_source": item_src,
                "status": "queued",
                "cached_hit": False,
                "job_id": "",
                "record_id": "",
                "title": q,
                "material_id": q if re.fullmatch(r"\d{4,12}", q) else "",
                "design_id": "",
                "thumb_url": "",
                "error": "",
                "percent": 5,
                "stage": "已进入公平并发诊断队列…",
            })

    return new_items, deferred_jobs


@app.post("/api/batches/precheck")
def precheck_batch_inputs(payload: BatchPrecheckPayload, request: Request) -> JSONResponse:
    """Preview parsed IDs/links strictly against records the caller is authorized to view (zero oracle)."""
    user = _require_user(request)
    parsed = parse_batch_inputs(payload.raw_inputs)
    content_mode = (payload.content_mode or "auto").strip().lower()
    batch_src = normalize_asset_source(payload.asset_source)
    existing_rec_ids: Set[str] = set()
    existing_queries: Set[str] = set()
    if payload.batch_id.strip():
        with _BATCH_LOCK:
            b = db_get_batch(payload.batch_id.strip())
            if b and can_view_entity(user, b):
                if not payload.asset_source or payload.asset_source == "auto":
                    batch_src = normalize_asset_source(str(b.get("asset_source") or "auto"))
                for it in b.get("items") or []:
                    if it.get("record_id"):
                        existing_rec_ids.add(str(it["record_id"]))
                    if it.get("raw_query"):
                        existing_queries.add(str(it["raw_query"]).strip().lower())

    items: List[Dict[str, Any]] = []
    cached_cnt = 0
    new_cnt = 0
    dup_cnt = 0
    seen_cached_ids: Set[str] = set()

    for q in parsed:
        if q.lower() in existing_queries:
            dup_cnt += 1
            items.append({"raw_query": q, "state": "duplicate", "title": "已在该合集中"})
            continue
        item_src = normalize_asset_source(batch_src, q)
        cached = _find_cached_history_record(
            query=q,
            content_mode=content_mode,
            asset_source=item_src,
            resolve_short_douyin=False,
            viewer_user=user,
            allow_cross_user_sha_reuse=False,
        )
        if cached is not None:
            cid = str(cached.get("id") or "")
            if cid in existing_rec_ids or cid in seen_cached_ids:
                dup_cnt += 1
                items.append({
                    "raw_query": q,
                    "state": "duplicate",
                    "title": "同素材已存在",
                })
                continue
            seen_cached_ids.add(cid)
            cached_cnt += 1
            items.append({
                "raw_query": q,
                "state": "cached",
                "title": cached.get("title") or q,
                "material_id": str(cached.get("material_id") or ""),
                "design_id": str(cached.get("design_id") or ""),
            })
        else:
            new_cnt += 1
            items.append({"raw_query": q, "state": "new", "title": ""})

    return JSONResponse({
        "total": len(parsed),
        "cached_count": cached_cnt,
        "new_count": new_cnt,
        "duplicate_count": dup_cnt,
        "items": items,
    })


@app.get("/api/batches")
def list_batches(request: Request, scope: str = "all", team: str = "", owner_user_id: str = "") -> JSONResponse:
    user = _require_user(request)
    is_audit_scope = str(scope or "").strip().lower() == "admin_all"
    if is_audit_scope and not is_admin_user(user):
        raise HTTPException(status_code=403, detail="仅管理员可使用全员巡检视角")
    history_map = {h.get("id"): _enrich_record_ids(h) for h in _load_history()}
    auto_trend_ids: List[str] = []
    with _BATCH_LOCK:
        batches = load_batches()
        out_list: List[Dict[str, Any]] = []
        visible_raw = filter_by_scope(user, batches, scope=scope, team_filter=team, owner_user_id=owner_user_id)
        for b in visible_raw:
            pub, dirty, finished_now = _hydrate_batch_view(
                b, history_map, include_item_details=False, viewer_user=user, allow_admin_audit=is_audit_scope
            )
            if dirty:
                db_upsert_batch(b)
            if finished_now:
                auto_trend_ids.append(b["id"])
            out_list.append(pub)
    for bid in auto_trend_ids:
        _maybe_auto_trigger_trend(bid)
    pinned_list = [x for x in out_list if x.get("pinned")]
    normal_list = [x for x in out_list if not x.get("pinned")]
    pinned_list.sort(key=lambda x: str(x.get("updated_at") or x.get("created_at") or ""), reverse=True)
    normal_list.sort(key=lambda x: str(x.get("updated_at") or x.get("created_at") or ""), reverse=True)
    return JSONResponse({"items": pinned_list + normal_list})


@app.get("/api/products")
def get_products(request: Request) -> JSONResponse:
    _require_user(request)
    return JSONResponse({"ok": True, "products": db_list_products()})


@app.post("/api/batches")
def create_batch(payload: BatchCreatePayload, request: Request) -> JSONResponse:
    user = _require_user(request)
    raw_mode_in = str(payload.content_mode if payload.content_mode is not None else "auto").strip().lower()
    if raw_mode_in == "":
        raise HTTPException(status_code=400, detail="请先手动选择拆解模式（三选一）。")
    content_mode = raw_mode_in if raw_mode_in in ("auto", "buying_ad", "douyin_viral") else "auto"
    raw_src_in = str(payload.asset_source if payload.asset_source is not None else "auto").strip().lower()
    if raw_src_in == "" and (payload.raw_inputs or "").strip():
        raise HTTPException(status_code=400, detail="请先手动选择素材后台来源（MKT 后台 / 宙斯后台二选一）。")
    asset_source = normalize_asset_source(raw_src_in or "auto")
    vis, v_teams = normalize_visibility(
        payload.visibility,
        payload.visible_teams,
        owner_team=str(user.get("team_group") or ""),
        default="private",
    )
    batch_id = "batch_" + datetime.now().strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:6]
    name = (payload.name or "").strip()[:80] or default_batch_name()
    raw_prod = (payload.product or "").strip()
    is_explicit_prod = bool(raw_prod)
    if not raw_prod and "-" in name:
        raw_prod = name.split("-", 1)[0].strip()
    clean_prod = sanitize_product_name(raw_prod, allow_any_explicit=is_explicit_prod)
    items, deferred_jobs = _build_batch_items_from_inputs(
        batch_id=batch_id,
        raw_inputs=payload.raw_inputs,
        record_ids=payload.record_ids,
        content_mode=content_mode,
        client_has_ext=payload.client_has_ext,
        asset_source=asset_source,
        owner_user=user,
        batch_visibility=vis,
        batch_visible_teams=v_teams,
    )
    if not items:
        raise HTTPException(status_code=400, detail="请至少输入 1 个素材 ID、MKT/宙斯链接、抖音链接或勾选历史记录。")

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cat = (payload.category or "").strip()
    if cat not in BATCH_CATEGORIES:
        cat = "周会复盘"
    batch_obj: Dict[str, Any] = {
        "id": batch_id,
        "name": name,
        "product": clean_prod,
        "owner_user_id": user["id"],
        "owner_name": user["display_name"],
        "owner_team": user["team_group"],
        "visibility": vis,
        "visible_teams": v_teams,
        "note": (payload.note or "").strip()[:240],
        "category": cat,
        "pinned": False,
        "content_mode": content_mode,
        "asset_source": asset_source,
        "created_at": now_str,
        "updated_at": now_str,
        "items": items,
        "trend_status": "idle",
        "trend_report": None,
        "trend_error": "",
        "trend_generated_at": "",
        "trend_record_signature": "",
    }
    with _BATCH_LOCK:
        db_upsert_batch(batch_obj)
    updated_products = db_register_product(clean_prod) if clean_prod else db_list_products()

    _enqueue_deferred_batch_jobs(batch_id, deferred_jobs)
    _maybe_auto_trigger_trend(batch_id)
    history_map = {h.get("id"): _enrich_record_ids(h) for h in _load_history()}
    with _BATCH_LOCK:
        saved_b = db_get_batch(batch_id) or batch_obj
        pub, _, _ = _hydrate_batch_view(saved_b, history_map, include_item_details=True, viewer_user=user)
    return JSONResponse({"ok": True, "batch": pub, "products": updated_products})


@app.get("/api/batches/{batch_id}")
def get_batch_detail(batch_id: str, request: Request) -> JSONResponse:
    user = _require_user(request)
    history_map = {h.get("id"): _enrich_record_ids(h) for h in _load_history()}
    trigger_auto = False
    is_audit_view = False
    owner_name_audit = ""
    with _BATCH_LOCK:
        b = db_get_batch(batch_id)
        if not b:
            raise HTTPException(status_code=404, detail="未找到该素材合集")
        normal_ok = can_view_entity(user, b, allow_admin_audit=False)
        if not normal_ok and not can_view_entity(user, b, allow_admin_audit=True):
            raise HTTPException(status_code=403, detail="无权限查看该私人或非本组复盘合集")
        is_audit_view = (not normal_ok) and is_admin_user(user)
        owner_name_audit = str(b.get("owner_name") or "")
        pub, dirty, finished_now = _hydrate_batch_view(
            b, history_map, include_item_details=True, viewer_user=user, allow_admin_audit=is_audit_view
        )
        if dirty:
            db_upsert_batch(b)
        if finished_now:
            trigger_auto = True
    if is_audit_view:
        db_log_audit(user["id"], "admin_inspect_batch", batch_id, f"owner={owner_name_audit}")
    if trigger_auto:
        _maybe_auto_trigger_trend(batch_id)
    return JSONResponse({"ok": True, "batch": pub})


@app.post("/api/batches/{batch_id}/items")
def append_batch_items(batch_id: str, payload: BatchAppendPayload, request: Request) -> JSONResponse:
    user = _require_user(request)
    with _BATCH_LOCK:
        b = db_get_batch(batch_id)
        if not b:
            raise HTTPException(status_code=404, detail="未找到该素材合集")
        if not can_edit_entity(user, b):
            raise HTTPException(status_code=403, detail="无权限向该合集追加素材")
        mode = payload.content_mode.strip().lower() if payload.content_mode.strip().lower() in ("auto", "buying_ad", "douyin_viral") else (b.get("content_mode") or "auto")
        eff_asset_source = normalize_asset_source(payload.asset_source or str(b.get("asset_source") or "auto"))
        existing_snapshot = list(b.get("items") or [])
        b_vis = str(b.get("visibility") or "private")
        b_vteams = list(b.get("visible_teams") or [])
        b_owner_id = str(b.get("owner_user_id") or "")

    added, deferred_jobs = _build_batch_items_from_inputs(
        batch_id=batch_id,
        raw_inputs=payload.raw_inputs,
        record_ids=payload.record_ids,
        content_mode=mode,
        client_has_ext=payload.client_has_ext,
        existing_items=existing_snapshot,
        asset_source=eff_asset_source,
        owner_user=user,
        batch_visibility=b_vis,
        batch_visible_teams=b_vteams,
        batch_owner_id=b_owner_id,
    )
    if not added:
        raise HTTPException(status_code=400, detail="没有可追加的新素材（可能均已在该合集中）。")

    final_added: List[Dict[str, Any]] = []
    final_added_ids: Set[str] = set()
    with _BATCH_LOCK:
        b = db_get_batch(batch_id)
        if not b:
            raise HTTPException(status_code=404, detail="未找到该素材合集")
        if not can_edit_entity(user, b):
            raise HTTPException(status_code=403, detail="无权限向该合集追加素材")
        cur_items = list(b.get("items") or [])
        cur_rids = {str(it.get("record_id") or "") for it in cur_items if it.get("record_id")}
        cur_qs = {str(it.get("raw_query") or "").strip().lower() for it in cur_items if it.get("raw_query")}
        cur_b_owner = str(b.get("owner_user_id") or "")
        cur_b_vis = str(b.get("visibility") or "private")
        cur_b_vteams = list(b.get("visible_teams") or [])
        for it in added:
            rid_i = str(it.get("record_id") or "")
            q_i = str(it.get("raw_query") or "").strip().lower()
            if (rid_i and rid_i in cur_rids) or (q_i and q_i in cur_qs):
                continue
            # Re-validate visibility under final lock against concurrent PATCH widening (TOCTOU guard)
            if rid_i:
                r_chk = db_get_record(rid_i)
                if r_chk and not record_visibility_allows_batch(r_chk, cur_b_owner, cur_b_vis, cur_b_vteams):
                    raise HTTPException(
                        status_code=403,
                        detail="安全拦截：合集可见范围已变更，无法追加受限可见范围的素材。",
                    )
            final_added.append(it)
            final_added_ids.add(str(it.get("item_id") or ""))
            if rid_i:
                cur_rids.add(rid_i)
            if q_i:
                cur_qs.add(q_i)
        if not final_added:
            raise HTTPException(status_code=400, detail="没有可追加的新素材（可能均已在该合集中）。")
        b["items"] = cur_items + final_added
        b["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        db_upsert_batch(b)

    filtered_deferred = [dj for dj in deferred_jobs if str(dj.get("item_id") or "") in final_added_ids]
    _enqueue_deferred_batch_jobs(batch_id, filtered_deferred)

    _maybe_auto_trigger_trend(batch_id)
    history_map = {h.get("id"): _enrich_record_ids(h) for h in _load_history()}
    with _BATCH_LOCK:
        b2 = db_get_batch(batch_id)
        if not b2:
            raise HTTPException(status_code=404, detail="该素材合集已被删除")
        pub, _, _ = _hydrate_batch_view(b2, history_map, include_item_details=True, viewer_user=user)
    return JSONResponse({"ok": True, "added_count": len(final_added), "batch": pub})


@app.post("/api/batches/{batch_id}/items/{item_id}/bind")
def bind_batch_item(batch_id: str, item_id: str, payload: BatchItemBindPayload, request: Request) -> JSONResponse:
    user = _require_user(request)
    job_id_in = payload.job_id.strip()
    if job_id_in:
        # P0-1 / B-5: Caller may ONLY bind their own job (or a batch-scoped job they submitted for this exact batch)
        jmeta = _JOB_QUEUE.get_job_meta(job_id_in)
        is_owner_job = bool(jmeta and jmeta.get("owner_user_id") == user["id"])
        is_submitter_for_batch = bool(
            jmeta
            and jmeta.get("batch_id") == batch_id
            and jmeta.get("submitted_by_user_id") == user["id"]
        )
        if not (is_owner_job or is_submitter_for_batch):
            raise HTTPException(status_code=403, detail="无权限将他人的后台任务绑定到当前合集")
        if jmeta.get("batch_id") and jmeta.get("batch_id") != batch_id:
            raise HTTPException(status_code=403, detail="该任务归属其他合集，禁止跨合集绑定")

    rec_id_in = payload.record_id.strip()
    target_rec = None
    if rec_id_in:
        target_rec = db_get_record(rec_id_in)
        if not target_rec or not can_view_record(user, target_rec):
            raise HTTPException(status_code=403, detail="无权限绑定该素材记录")

    # Atomically validate edit permission + visibility under _BATCH_LOCK before persisting (zero TOCTOU)
    with _BATCH_LOCK:
        target_b = db_get_batch(batch_id)
        if not target_b:
            raise HTTPException(status_code=404, detail="未找到对应合集")
        if not can_edit_entity(user, target_b):
            raise HTTPException(status_code=403, detail="无权限更新该合集条目状态")
        if target_rec is not None and not record_visibility_allows_batch(
            target_rec,
            str(target_b.get("owner_user_id") or user["id"]),
            str(target_b.get("visibility") or "private"),
            list(target_b.get("visible_teams") or []),
        ):
            raise HTTPException(status_code=403, detail="不能将他人受限可见范围的素材绑定到更宽可见范围的合集中")
        updated = _bind_batch_item_state(
            batch_id,
            item_id,
            job_id=job_id_in,
            record_id=rec_id_in,
            status=payload.status.strip(),
            stage=payload.stage.strip(),
            error=payload.error.strip(),
            cached_hit=payload.cached_hit,
        )
    if not updated:
        raise HTTPException(status_code=404, detail="未找到对应合集或素材条目")
    if rec_id_in:
        _maybe_auto_trigger_trend(batch_id)
    return JSONResponse({"ok": True})


@app.patch("/api/batches/{batch_id}")
def update_batch_meta(batch_id: str, payload: BatchUpdatePayload, request: Request) -> JSONResponse:
    user = _require_user(request)
    with _BATCH_LOCK:
        b = db_get_batch(batch_id)
        if not b:
            raise HTTPException(status_code=404, detail="未找到该素材合集")
        if not can_edit_entity(user, b):
            raise HTTPException(status_code=403, detail="无权限修改该复盘合集")
        if payload.name.strip():
            b["name"] = payload.name.strip()[:80]
        if payload.note is not None:
            b["note"] = payload.note.strip()[:240]
        if payload.category is not None:
            c = payload.category.strip()
            if c in BATCH_CATEGORIES:
                b["category"] = c
        if payload.pinned is not None:
            b["pinned"] = bool(payload.pinned)
        if payload.visibility is not None or payload.visible_teams is not None:
            vis_in = payload.visibility if payload.visibility is not None else str(b.get("visibility") or "private")
            vt_in = payload.visible_teams if payload.visible_teams is not None else list(b.get("visible_teams") or [])
            norm_v, norm_vt = normalize_visibility(
                vis_in,
                vt_in,
                owner_team=str(b.get("owner_team") or user.get("team_group") or ""),
                default="private",
            )
            # P1-7: Claim ownership if narrowing a legacy unowned batch to private/team so admin never locks themselves out
            if norm_v in ("private", "team") and not str(b.get("owner_user_id") or "").strip():
                b["owner_user_id"] = user["id"]
                b["owner_name"] = user["display_name"]
                b["owner_team"] = user["team_group"]
            # P0-1: Prevent widening a batch that contains another user's restricted records!
            b_owner_eff = str(b.get("owner_user_id") or "")
            comp_ids_now: List[str] = []
            for it in b.get("items") or []:
                rid_chk = str(it.get("record_id") or "").strip()
                if not rid_chk:
                    continue
                rec_chk = db_get_record(rid_chk)
                if rec_chk and not record_visibility_allows_batch(rec_chk, b_owner_eff, norm_v, norm_vt):
                    raise HTTPException(
                        status_code=403,
                        detail="无法扩大可见范围：该合集包含他人受限可见范围的素材，请先移出相关条目后再调整权限。",
                    )
                if it.get("status") == "completed":
                    comp_ids_now.append(rid_chk)
            prev_vis = str(b.get("visibility") or "private")
            prev_vteams = set(b.get("visible_teams") or [])
            widened = (prev_vis == "private" and norm_v != "private") or (
                prev_vis == "team" and (norm_v == "public" or not set(norm_vt).issubset(prev_vteams))
            )
            # Clear stale trend_report if widening visibility after removing restricted items
            if widened and b.get("trend_report") and b.get("trend_record_signature") != _compute_record_signature(comp_ids_now):
                b["trend_report"] = None
                b["trend_status"] = "idle"
                b["trend_record_signature"] = ""
            b["visibility"] = norm_v
            b["visible_teams"] = norm_vt
        b["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        db_upsert_batch(b)
    db_log_audit(user["id"], "update_batch", batch_id, f"vis={b.get('visibility')}, teams={b.get('visible_teams')}")
    return JSONResponse({
        "ok": True,
        "id": batch_id,
        "name": b["name"],
        "category": b.get("category") or "周会复盘",
        "pinned": bool(b.get("pinned", False)),
        "visibility": str(b.get("visibility") or "public"),
        "visible_teams": list(b.get("visible_teams") or []),
        "visibility_label": visibility_label(str(b.get("visibility") or "public"), b.get("visible_teams")),
        "owner_user_id": str(b.get("owner_user_id") or ""),
        "owner_name": str(b.get("owner_name") or "历史共享库"),
        "owner_team": str(b.get("owner_team") or ""),
        "owner_team_label": get_team_label(str(b.get("owner_team") or "")) if b.get("owner_team") else "",
    })


def _collect_batch_dids(batch: Dict[str, Any]) -> Set[str]:
    dids: Set[str] = set()
    for it in (batch.get("items") or []):
        for k in (it.get("design_id"), it.get("video_id"), it.get("material_id"), it.get("raw_query")):
            s = str(k or "").strip()
            if s and re.fullmatch(r"\d{4,12}", s):
                dids.add(s)
    return dids


async def _read_bounded_request_json(request: Request, max_bytes: int) -> Dict[str, Any]:
    chunks: List[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(status_code=413, detail=f"粘贴数据超过 {max_bytes // (1024 * 1024)}MB 安全上限，请缩小选区后重试。")
        chunks.append(chunk)
    raw = b"".join(chunks)
    if not raw.strip():
        raise HTTPException(status_code=400, detail="提交的数据为空，请先从飞书表格复制或选择表格文件。")
    try:
        obj = json.loads(raw.decode("utf-8"))
    except Exception:
        raise HTTPException(status_code=400, detail="请求 JSON 格式无效。")
    if not isinstance(obj, dict):
        raise HTTPException(status_code=400, detail="请求体必须为 JSON 对象。")
    return obj


async def _extract_metrics_request_payload(request: Request) -> Dict[str, Any]:
    ctype = (request.headers.get("content-type") or "").lower()
    if "application/json" in ctype:
        body = await _read_bounded_request_json(request, MAX_METRICS_TEXT_BYTES)
        block_ids_raw = body.get("block_ids")
        block_ids = [str(x).strip() for x in block_ids_raw if str(x).strip()] if isinstance(block_ids_raw, list) else []
        return {
            "filename": str(body.get("source_label") or "").strip()[:80],
            "raw_bytes": b"",
            "pasted_text": str(body.get("pasted_text") or ""),
            "pasted_rows": body.get("pasted_rows"),
            "sheet_name": str(body.get("sheet_name") or "").strip(),
            "block_ids": block_ids,
            "source_label": str(body.get("source_label") or "").strip()[:80],
        }
    clen_hdr = (request.headers.get("content-length") or "").strip()
    if clen_hdr.isdigit() and int(clen_hdr) > MAX_METRICS_FILE_BYTES + 256 * 1024:
        raise HTTPException(status_code=413, detail=f"表格文件超过 {MAX_METRICS_FILE_BYTES // (1024 * 1024)}MB 安全上限。")
    try:
        form = await request.form(max_part_size=MAX_METRICS_FILE_BYTES + 65536)
    except TypeError:
        form = await request.form()
    up_file = form.get("file")
    if up_file is None or not hasattr(up_file, "file"):
        raise HTTPException(status_code=400, detail="请上传 .xlsx / .csv 文件，或在「飞书复制粘贴」标签中粘贴表格数据。")
    orig_name = Path(getattr(up_file, "filename", None) or "metrics.xlsx").name
    raw_bytes = await run_in_threadpool(up_file.file.read, MAX_METRICS_FILE_BYTES + 1)
    if len(raw_bytes) > MAX_METRICS_FILE_BYTES:
        raise HTTPException(status_code=413, detail=f"表格文件超过 {MAX_METRICS_FILE_BYTES // (1024 * 1024)}MB 安全上限。")
    sheet_name = str(form.get("sheet_name") or "").strip()
    source_label = str(form.get("source_label") or "").strip()[:80]
    block_ids_s = str(form.get("block_ids") or "").strip()
    block_ids: List[str] = []
    if block_ids_s:
        try:
            parsed_ids = json.loads(block_ids_s)
            if isinstance(parsed_ids, list):
                block_ids = [str(x).strip() for x in parsed_ids if str(x).strip()]
        except Exception:
            block_ids = [x.strip() for x in block_ids_s.split(",") if x.strip()]
    return {
        "filename": orig_name,
        "raw_bytes": raw_bytes,
        "pasted_text": "",
        "pasted_rows": None,
        "sheet_name": sheet_name,
        "block_ids": block_ids,
        "source_label": source_label,
    }


@app.post("/api/batches/{batch_id}/metrics/preview")
async def preview_batch_perf_metrics(batch_id: str, request: Request) -> JSONResponse:
    """Preview sheets and sub-table blocks (e.g. IOS / 小游戏) from pasted Feishu data or uploaded .xlsx/.csv without persisting."""
    user = await run_in_threadpool(_require_user, request)

    def _load_target() -> Optional[Dict[str, Any]]:
        with _BATCH_LOCK:
            return db_get_batch(batch_id)

    target_b = await run_in_threadpool(_load_target)
    if not target_b:
        raise HTTPException(status_code=404, detail="未找到该素材合集")
    if not can_edit_entity(user, target_b):
        raise HTTPException(status_code=403, detail="无权限向该合集导入投放数据")

    req_data = await _extract_metrics_request_payload(request)
    batch_dids = _collect_batch_dids(target_b)
    try:
        info = await run_in_threadpool(
            inspect_metrics_source,
            filename=req_data["filename"],
            raw_bytes=req_data["raw_bytes"],
            pasted_text=req_data["pasted_text"],
            pasted_rows=req_data["pasted_rows"],
            batch_dids=batch_dids,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"预览解析失败：{exc}")
    return JSONResponse({"ok": True, "batch_items_count": len(batch_dids), **info})


@app.post("/api/batches/{batch_id}/metrics/import")
async def import_batch_perf_metrics(
    batch_id: str,
    request: Request,
) -> JSONResponse:
    """Import UA campaign metrics from pasted Feishu/Excel grid (JSON) or uploaded .xlsx/.csv (multipart), strictly isolated under batch visibility."""
    user = await run_in_threadpool(_require_user, request)

    def _load_target() -> Optional[Dict[str, Any]]:
        with _BATCH_LOCK:
            return db_get_batch(batch_id)

    target_b = await run_in_threadpool(_load_target)
    if not target_b:
        raise HTTPException(status_code=404, detail="未找到该素材合集")
    if not can_edit_entity(user, target_b):
        raise HTTPException(status_code=403, detail="无权限向该合集导入投放数据")

    req_data = await _extract_metrics_request_payload(request)
    try:
        parsed_rows, display_label = await run_in_threadpool(
            parse_metrics_selection,
            filename=req_data["filename"],
            raw_bytes=req_data["raw_bytes"],
            pasted_text=req_data["pasted_text"],
            pasted_rows=req_data["pasted_rows"],
            sheet_name=req_data["sheet_name"],
            block_ids=req_data["block_ids"],
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"解析投放数据表失败：{exc}")

    final_label = (req_data["source_label"] or display_label or "投放数据表")[:120]
    now_s = datetime.now().strftime("%Y-%m-%d %H:%M")

    def _commit_metrics() -> Dict[str, Any]:
        history_map = {h.get("id"): _enrich_record_ids(h) for h in _load_history()}
        with _BATCH_LOCK:
            b = db_get_batch(batch_id)
            if not b:
                raise HTTPException(status_code=404, detail="未找到该素材合集")
            if not can_edit_entity(user, b):
                raise HTTPException(status_code=403, detail="无权限向该合集导入投放数据")
            # B-2: Validate strict JSON serialization (allow_nan=False) & dashboard aggregation BEFORE committing to SQLite!
            try:
                json.dumps(parsed_rows, ensure_ascii=False, allow_nan=False)
                build_batch_perf_dashboard(b, parsed_rows, filename=final_label, uploaded_at=now_s)
            except (ValueError, OverflowError, TypeError) as exc:
                raise HTTPException(status_code=400, detail=f"投放数据校验失败（存在非法数值）：{exc}")
            db_save_batch_metrics(batch_id, parsed_rows, filename=final_label, uploaded_at=now_s)
            b.pop("perf_raw_rows", None)
            b["perf_meta"] = {
                "filename": final_label,
                "uploaded_at": now_s,
                "row_count": len(parsed_rows),
            }
            b["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            db_upsert_batch(b)
            db_log_audit(user["id"], "import_batch_metrics", batch_id, f"src={final_label}, rows={len(parsed_rows)}")
            pub, _, _ = _hydrate_batch_view(b, history_map, include_item_details=True, viewer_user=user)
            return pub

    pub = await run_in_threadpool(_commit_metrics)
    return JSONResponse({"ok": True, "batch": pub})


@app.delete("/api/batches/{batch_id}/metrics")
def clear_batch_perf_metrics(batch_id: str, request: Request) -> JSONResponse:
    """Remove imported UA performance data from a batch."""
    user = _require_user(request)
    history_map = {h.get("id"): _enrich_record_ids(h) for h in _load_history()}
    with _BATCH_LOCK:
        b = db_get_batch(batch_id)
        if not b:
            raise HTTPException(status_code=404, detail="未找到该素材合集")
        if not can_edit_entity(user, b):
            raise HTTPException(status_code=403, detail="无权限清除该合集的投放数据")
        db_delete_batch_metrics(batch_id)
        b.pop("perf_raw_rows", None)
        b.pop("perf_meta", None)
        b["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        db_upsert_batch(b)
        pub, _, _ = _hydrate_batch_view(b, history_map, include_item_details=True, viewer_user=user)
    return JSONResponse({"ok": True, "batch": pub})


@app.patch("/api/history/{record_id}/organize")
def organize_history_record(record_id: str, payload: HistoryOrganizePayload, request: Request) -> JSONResponse:
    user = _require_user(request)
    existing = db_get_record(record_id)
    if not existing:
        raise HTTPException(status_code=404, detail="未找到该素材历史记录")
    if not can_edit_entity(user, existing):
        raise HTTPException(status_code=403, detail="无权限修改他人的素材归档或可见范围")

    def _updater(rec: Dict[str, Any]) -> Dict[str, Any]:
        nxt = dict(rec)
        if payload.starred is not None:
            nxt["starred"] = bool(payload.starred)
        if payload.archive_category is not None:
            c = payload.archive_category.strip()
            if c == "" or c == "auto":
                nxt.pop("archive_category", None)
            elif c in ASSET_CATEGORIES:
                nxt["archive_category"] = c
        if payload.archive_tags is not None:
            nxt["archive_tags"] = [str(t).strip()[:20] for t in payload.archive_tags if str(t).strip()][:8]
        if payload.archive_note is not None:
            nxt["archive_note"] = payload.archive_note.strip()[:200]
        if payload.visibility is not None or payload.visible_teams is not None:
            vis_in = payload.visibility if payload.visibility is not None else str(nxt.get("visibility") or "private")
            vt_in = payload.visible_teams if payload.visible_teams is not None else list(nxt.get("visible_teams") or [])
            norm_v, norm_vt = normalize_visibility(
                vis_in,
                vt_in,
                owner_team=str(nxt.get("owner_team") or user.get("team_group") or ""),
                default="private",
            )
            # P1-7 / P2-2: Claim ownership if narrowing a legacy unowned record to private/team so admin never locks themselves out
            if norm_v in ("private", "team") and not str(nxt.get("owner_user_id") or "").strip():
                nxt["owner_user_id"] = user["id"]
                nxt["owner_name"] = user["display_name"]
                nxt["owner_team"] = user["team_group"]
            nxt["visibility"] = norm_v
            nxt["visible_teams"] = norm_vt
        return nxt

    updated = _update_history_entry(record_id, _updater)
    if not updated:
        raise HTTPException(status_code=404, detail="未找到该素材历史记录")
    # B-5 / P2-1: When visibility narrows, invalidate stale cached trend_report on any batch that can no longer include this record
    if payload.visibility is not None or payload.visible_teams is not None:
        try:
            with _BATCH_LOCK:
                for b in load_batches():
                    has_rec = any(str(it.get("record_id") or "").strip() == record_id for it in (b.get("items") or []))
                    if not has_rec:
                        continue
                    b_owner_eff = str(b.get("owner_user_id") or "")
                    b_vis_eff = str(b.get("visibility") or "public")
                    b_vteams_eff = list(b.get("visible_teams") or [])
                    if not record_visibility_allows_batch(updated, b_owner_eff, b_vis_eff, b_vteams_eff):
                        if b.get("trend_report") is not None or b.get("trend_status") == "ready":
                            b["trend_report"] = None
                            b["trend_status"] = "idle"
                            b["trend_record_signature"] = ""
                            b["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                            db_upsert_batch(b)
        except Exception as exc:
            _LOGGER.warning("Failed invalidating stale batch trend_report after visibility change on %s: %s", record_id, exc)
    _maybe_daily_backup_history()
    auto_cat = _auto_classify_record_category(updated)
    return JSONResponse({
        "ok": True,
        "id": record_id,
        "starred": bool(updated.get("starred", False)),
        "archive_category": updated.get("archive_category") or auto_cat,
        "auto_category": auto_cat,
        "archive_tags": updated.get("archive_tags") or [],
        "archive_note": updated.get("archive_note") or "",
        "visibility": str(updated.get("visibility") or "public"),
        "visible_teams": list(updated.get("visible_teams") or []),
        "visibility_label": visibility_label(str(updated.get("visibility") or "public"), updated.get("visible_teams")),
        "owner_user_id": str(updated.get("owner_user_id") or ""),
        "owner_name": str(updated.get("owner_name") or "历史共享库"),
        "owner_team": str(updated.get("owner_team") or ""),
        "owner_team_label": get_team_label(str(updated.get("owner_team") or "")) if updated.get("owner_team") else "",
    })


@app.get("/api/library")
def get_asset_library(request: Request, scope: str = "all", team: str = "", owner_user_id: str = "") -> JSONResponse:
    """Authorized archive view filtered by scope (all | mine | private | team | public | admin_all) and optional team/owner."""
    user = _require_user(request)
    is_audit_scope = str(scope or "").strip().lower() == "admin_all"
    if is_audit_scope and not is_admin_user(user):
        raise HTTPException(status_code=403, detail="仅管理员可使用全员巡检视角")
    all_history = [_enrich_record_ids(h) for h in _load_history()]
    history_map = {h.get("id"): h for h in all_history}
    history = filter_by_scope(user, all_history, scope=scope, team_filter=team, owner_user_id=owner_user_id)

    with _BATCH_LOCK:
        raw_batches = load_batches()
        visible_batches = filter_by_scope(user, raw_batches, scope=scope, team_filter=team, owner_user_id=owner_user_id)
        hydrated_batches: List[Dict[str, Any]] = []
        rec_to_batches: Dict[str, List[Dict[str, str]]] = {}
        for b in visible_batches:
            pub, _, _ = _hydrate_batch_view(
                b, history_map, include_item_details=False, viewer_user=user, allow_admin_audit=is_audit_scope
            )
            hydrated_batches.append(pub)
            b_ref = {"id": b.get("id") or "", "name": b.get("name") or "未命名合集"}
            seen_in_b: Set[str] = set()
            for it in b.get("items") or []:
                rid = str(it.get("record_id") or "")
                if rid and rid not in seen_in_b:
                    seen_in_b.add(rid)
                    rec_to_batches.setdefault(rid, []).append(b_ref)

    pinned_b = sorted([x for x in hydrated_batches if x.get("pinned")], key=lambda x: str(x.get("updated_at") or x.get("created_at") or ""), reverse=True)
    normal_b = sorted([x for x in hydrated_batches if not x.get("pinned")], key=lambda x: str(x.get("updated_at") or x.get("created_at") or ""), reverse=True)
    sorted_batches = pinned_b + normal_b

    assets: List[Dict[str, Any]] = []
    months_set: Set[str] = set()
    cat_counts: Dict[str, int] = {}
    starred_cnt = 0
    lib_rec_ids = [str(r.get("id") or "") for r in history if r.get("id")]
    lib_notes_map = get_annotations_summary_map(lib_rec_ids, viewer_user=user, records_by_id=history_map)

    for rec in history:
        rid = str(rec.get("id") or "")
        rep = rec.get("report") or {}
        media = rec.get("media_info") or {}
        tr_info = rec.get("transcript_info") or {}
        core = rep.get("core_logic") or {}
        frames = media.get("frames") or []
        created_s = str(rec.get("created_at") or "")
        month = created_s[:7] if len(created_s) >= 7 else ""
        if month:
            months_set.add(month)
        auto_cat = _auto_classify_record_category(rec)
        eff_cat = rec.get("archive_category") or auto_cat
        cat_counts[eff_cat] = cat_counts.get(eff_cat, 0) + 1
        is_starred = bool(rec.get("starred", False))
        if is_starred:
            starred_cnt += 1

        amode = str(rep.get("audio_mode") or "")
        is_non_vo = "无口播" in amode or "无连续口播" in amode or (not tr_info.get("has_voiceover") and "口播" not in amode)
        orient = str(media.get("orientation") or "")
        orient_norm = "竖屏" if ("竖" in orient or (media.get("height") and media.get("width") and media["height"] > media["width"])) else ("横屏" if ("横" in orient or (media.get("width") and media.get("height") and media["width"] > media["height"])) else "")

        seg_tags: List[str] = []
        for s in (rep.get("segments") or [])[:2]:
            for t in (s.get("tags") or []):
                ts = str(t).strip()
                if ts and ts not in seg_tags:
                    seg_tags.append(ts)

        r_vis = str(rec.get("visibility") or "public")
        r_vteams = list(rec.get("visible_teams") or [])
        assets.append({
            "id": rid,
            "title": rec.get("title") or rid,
            "material_id": str(rec.get("material_id") or ""),
            "design_id": str(rec.get("design_id") or ""),
            "owner_user_id": str(rec.get("owner_user_id") or ""),
            "owner_name": str(rec.get("owner_name") or "历史共享库"),
            "owner_team": str(rec.get("owner_team") or ""),
            "owner_team_label": get_team_label(str(rec.get("owner_team") or "")) if rec.get("owner_team") else "",
            "visibility": r_vis,
            "visible_teams": r_vteams,
            "visibility_label": visibility_label(r_vis, r_vteams),
            "can_edit": can_edit_entity(user, rec),
            "thumb_url": frames[0].get("url") if frames else "",
            "created_at": created_s,
            "month": month,
            "duration": media.get("duration"),
            "orientation": orient_norm,
            "audio_mode": amode,
            "is_non_vo": is_non_vo,
            "analysis_type": _record_analysis_type(rec),
            "starred": is_starred,
            "archive_category": eff_cat,
            "auto_category": auto_cat,
            "archive_tags": rec.get("archive_tags") or [],
            "archive_note": rec.get("archive_note") or "",
            "hook_preview": str(rep.get("hook_10s") or core.get("hook_3s") or "")[:110],
            "plot_summary": str(core.get("overall_flow") or rep.get("video_synopsis") or "").strip()[:120],
            "flow_preview": " → ".join((rep.get("flow_chain") or [])[:5]),
            "tags": seg_tags[:4],
            "batches": rec_to_batches.get(rid, []),
            "annotations": lib_notes_map.get(rid) or {"tags": [], "comment_count": 0, "latest_comment": None, "recent_comments": []},
        })

    for b in sorted_batches:
        if b.get("month"):
            months_set.add(b["month"])

    return JSONResponse({
        "summary": {
            "total_assets": len(assets),
            "starred_count": starred_cnt,
            "total_batches": len(sorted_batches),
            "months": sorted(months_set, reverse=True),
            "categories": [{"name": c, "count": cat_counts.get(c, 0)} for c in ASSET_CATEGORIES if cat_counts.get(c, 0) > 0],
            "all_asset_categories": ASSET_CATEGORIES,
            "all_batch_categories": BATCH_CATEGORIES,
        },
        "assets": assets,
        "batches": sorted_batches,
        "admin_users": list_all_users_with_stats() if is_admin_user(user) else [],
    })


@app.delete("/api/batches/{batch_id}")
def delete_batch(batch_id: str, request: Request) -> JSONResponse:
    user = _require_user(request)
    with _BATCH_LOCK:
        target = db_get_batch(batch_id)
        if not target:
            raise HTTPException(status_code=404, detail="未找到该素材合集")
        if not can_edit_entity(user, target):
            raise HTTPException(status_code=403, detail="无权限删除该复盘合集")
        if target.get("pinned"):
            raise HTTPException(status_code=409, detail="该合集已置顶保护，请先取消置顶再删除")
        db_delete_batch(batch_id)
    db_log_audit(user["id"], "delete_batch", batch_id)
    return JSONResponse({"ok": True, "deleted_id": batch_id})


@app.delete("/api/batches/{batch_id}/items/{item_id}")
def delete_batch_item(batch_id: str, item_id: str, request: Request) -> JSONResponse:
    user = _require_user(request)
    with _BATCH_LOCK:
        b = db_get_batch(batch_id)
        if not b:
            raise HTTPException(status_code=404, detail="未找到该素材合集")
        if not can_edit_entity(user, b):
            raise HTTPException(status_code=403, detail="无权限编辑该合集条目")
        before = len(b.get("items") or [])
        b["items"] = [it for it in (b.get("items") or []) if it.get("item_id") != item_id]
        if len(b["items"]) == before:
            raise HTTPException(status_code=404, detail="未找到该条目")
        b["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        db_upsert_batch(b)
    return JSONResponse({"ok": True})


@app.post("/api/batches/{batch_id}/retry-failed")
def retry_batch_failed_items(batch_id: str, payload: BatchRetryPayload, request: Request) -> JSONResponse:
    user = _require_user(request)
    target_ids = {str(x).strip() for x in (payload.item_ids or []) if str(x).strip()}
    with _BATCH_LOCK:
        b = db_get_batch(batch_id)
        if not b:
            raise HTTPException(status_code=404, detail="未找到该素材合集")
        if not can_edit_entity(user, b):
            raise HTTPException(status_code=403, detail="无权限重试该合集的失败项")
        content_mode = str(b.get("content_mode") or "auto")
        b_vis = str(b.get("visibility") or "private")
        b_vteams = list(b.get("visible_teams") or [])
        b_owner_id = str(b.get("owner_user_id") or "")
        eff_owner = _resolve_batch_owner_user(b, user)
        eff_batch_owner_id = b_owner_id or eff_owner["id"]
        explicit_override = normalize_asset_source(payload.asset_source) if (payload.asset_source or "").strip() else ""
        batch_asset_source = explicit_override or normalize_asset_source(str(b.get("asset_source") or "auto"))
        retry_candidates: List[tuple] = []
        for it in b.get("items") or []:
            if it.get("status") != "failed":
                continue
            iid = str(it.get("item_id") or "")
            if target_ids and iid not in target_ids:
                continue
            q = str(it.get("raw_query") or "").strip()
            if q:
                it_src = normalize_asset_source(explicit_override or str(it.get("asset_source") or batch_asset_source), q)
                retry_candidates.append((iid, q, it_src))

    if not retry_candidates:
        raise HTTPException(status_code=400, detail="当前合集没有需要重试的未成功条目。")

    cached_by_iid: Dict[str, Optional[Dict[str, Any]]] = {}
    src_by_iid: Dict[str, str] = {}
    for iid, q, it_src in retry_candidates:
        src_by_iid[iid] = it_src
        c_hit = _find_cached_history_record(
            query=q,
            content_mode=content_mode,
            asset_source=it_src,
            resolve_short_douyin=True,
            viewer_user=user,
            allow_cross_user_sha_reuse=False,
            for_cloning=True,
            target_visibility=b_vis,
            target_visible_teams=b_vteams,
            target_owner_id=eff_owner["id"],
        )
        if c_hit is not None:
            is_cross_sub = bool(eff_owner["id"] and eff_owner["id"] != user["id"])
            if str(c_hit.get("owner_user_id") or "") != eff_owner["id"]:
                c_hit = _clone_reusable_asset_for_user(
                    c_hit, eff_owner, visibility=b_vis, visible_teams=b_vteams, caller_query=q, cross_submitter=is_cross_sub
                )
            elif is_cross_sub and not _record_satisfies_target_visibility(c_hit, b_vis, b_vteams):
                c_hit = None
            if c_hit is not None and not record_visibility_allows_batch(c_hit, eff_batch_owner_id, b_vis, b_vteams):
                c_hit = None
        cached_by_iid[iid] = c_hit

    retried = 0
    deferred_jobs: List[Dict[str, Any]] = []
    with _BATCH_LOCK:
        b = db_get_batch(batch_id)
        if not b:
            raise HTTPException(status_code=404, detail="未找到该素材合集")
        if not can_edit_entity(user, b):
            raise HTTPException(status_code=403, detail="无权限重试该合集的失败项")
        for it in b.get("items") or []:
            iid = str(it.get("item_id") or "")
            if it.get("status") != "failed" or iid not in cached_by_iid:
                continue
            q = str(it.get("raw_query") or "").strip()
            if not q:
                continue
            it_src = src_by_iid.get(iid) or batch_asset_source
            retried += 1
            cached = cached_by_iid[iid]
            if cached is not None:
                _apply_record_meta_to_batch_item(it, cached, cached_hit=True)
                it["job_id"] = ""
                continue

            it["error"] = ""
            it["job_id"] = ""
            it["record_id"] = ""
            it["percent"] = 5
            it["asset_source"] = it_src
            if payload.client_has_ext and _is_batch_query_mkt_candidate(q, content_mode=content_mode, asset_source=it_src):
                src_label = "宙斯" if it_src == "zeus" else ("MKT" if it_src == "mkt" else "MKT/宙斯")
                it["status"] = "pending_ext"
                it["stage"] = f"等待伴侣拉取{src_label}原片…"
            else:
                it["status"] = "queued"
                it["stage"] = "已重新进入公平并发诊断队列…"
                deferred_jobs.append({
                    "item_id": iid,
                    "payload": {
                        "owner_user_id": eff_owner["id"],
                        "owner_name": eff_owner["display_name"],
                        "owner_team": eff_owner["team_group"],
                        "owner_role": str(eff_owner.get("role") or "member"),
                        "submitted_by_user_id": user["id"],
                        "visibility": b_vis,
                        "visible_teams": b_vteams,
                        "dedup_key": _compute_job_dedup_key(
                            query=q,
                            file_sha256="",
                            content_mode=content_mode,
                            asset_source=it_src,
                            owner_user_id=eff_owner["id"],
                            visibility=b_vis,
                        ),
                        "query": q,
                        "demo_mode": "",
                        "source_url": "",
                        "content_mode": content_mode,
                        "asset_source": it_src,
                        "local_media_path": "",
                        "original_filename": "",
                        "batch_id": batch_id,
                        "batch_item_id": iid,
                    },
                })

        if retried == 0:
            raise HTTPException(status_code=400, detail="当前合集没有需要重试的未成功条目。")
        b["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        db_upsert_batch(b)

    _enqueue_deferred_batch_jobs(batch_id, deferred_jobs)
    _maybe_auto_trigger_trend(batch_id)
    history_map = {h.get("id"): _enrich_record_ids(h) for h in _load_history()}
    with _BATCH_LOCK:
        b2 = db_get_batch(batch_id)
        if not b2:
            raise HTTPException(status_code=404, detail="该素材合集已被删除")
        pub, _, _ = _hydrate_batch_view(b2, history_map, include_item_details=True, viewer_user=user)
    return JSONResponse({"ok": True, "retried_count": retried, "batch": pub})


def _clean_csv_cell(v: Any) -> str:
    """Scrub CR/LF/TAB and neutralize Excel/Feishu CSV formula injection (=, +, -, @)."""
    s = re.sub(r"[\r\n\t]+", " ", str(v or "")).strip()
    if s and s[0] in ("=", "+", "-", "@"):
        s = "'" + s
    return s


def _clean_material_title_for_table(raw_title: str, fallback: str = "") -> str:
    """Strip one or more stacked leading numeric IDs (e.g. '956462-200003-仙侠Demo') without stripping 4-digit years (1998-2099)."""
    s = re.sub(r"[\r\n\t]+", " ", str(raw_title or fallback or "")).strip()
    cur = s
    for _ in range(3):
        m = re.match(r"^(\d{4,10})\s*[·\-_\s]+(.+)$", cur)
        if not m:
            break
        num_s, rest = m.group(1), m.group(2).strip()
        if len(num_s) == 4 and 1998 <= int(num_s) <= 2099:
            break
        if not rest:
            break
        cur = rest
    return cur or s


@app.get("/api/batches/{batch_id}/export-csv")
def export_batch_weekly_csv(batch_id: str, request: Request) -> Response:
    """Export exact 3-column CSV for authorized batch viewers."""
    user = _require_user(request)
    history_map = {h.get("id"): _enrich_record_ids(h) for h in _load_history()}
    with _BATCH_LOCK:
        b = db_get_batch(batch_id)
        if not b:
            raise HTTPException(status_code=404, detail="未找到该素材合集")
        if not can_view_entity(user, b, allow_admin_audit=True):
            raise HTTPException(status_code=403, detail="无权限导出该私人或非本组复盘合集")
        is_audit_csv = is_admin_user(user) and not can_view_entity(user, b, allow_admin_audit=False)
        pub, _, _ = _hydrate_batch_view(b, history_map, include_item_details=True, viewer_user=user, allow_admin_audit=is_audit_csv)

    weekly_map = ((pub.get("trend_report") or {}).get("material_weekly_briefs") or {})
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["设计ID", "素材名", "素材节奏逻辑"])
    granted_ids = get_batch_granted_record_ids(user)
    for it in pub.get("items") or []:
        if it.get("status") != "completed" or it.get("restricted"):
            continue
        rid = str(it.get("record_id") or "").strip()
        rec = history_map.get(rid) if rid else None
        if rec is not None and not can_view_record(user, rec, batch_granted_ids=granted_ids, allow_admin_audit=is_audit_csv):
            continue
        did = str(it.get("design_id") or "").strip()
        mid = str(it.get("material_id") or "").strip()
        col_id = _clean_csv_cell(did or mid or str(it.get("raw_query") or ""))
        raw_title = str(it.get("title") or it.get("raw_query") or "")
        clean_name = _clean_csv_cell(_clean_material_title_for_table(raw_title, col_id))
        rep = (rec or {}).get("report") or {}
        core = rep.get("core_logic") or {}
        fallback_logic = str(core.get("overall_flow") or it.get("flow_preview") or it.get("hook_preview") or "").strip()
        col_logic = _clean_csv_cell(
            weekly_map.get(rid) or weekly_map.get(mid) or weekly_map.get(did) or fallback_logic
        )
        writer.writerow([col_id, clean_name, col_logic])

    csv_bytes = ("\ufeff" + buf.getvalue()).encode("utf-8")
    safe_name = re.sub(r"[\\/:*?\"<>|\s]+", "_", str(pub.get("name") or "素材周报"))[:40]
    disp = f"attachment; filename*=UTF-8''{quote(safe_name + '_周报表格.csv')}"
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": disp},
    )


@app.post("/api/batches/{batch_id}/trend")
def trigger_batch_trend(batch_id: str, payload: BatchTrendPayload, request: Request) -> JSONResponse:
    user = _require_user(request)
    with _BATCH_LOCK:
        target_b = db_get_batch(batch_id)
    if not target_b:
        raise HTTPException(status_code=404, detail="未找到该素材合集")
    if not can_edit_entity(user, target_b):
        raise HTTPException(status_code=403, detail="无权限刷新该合集的趋势洞察")
    started = _trigger_batch_trend_async(batch_id, force=payload.force)
    if not started:
        raise HTTPException(status_code=400, detail="该合集暂无已完成的素材报告，暂无法生成趋势洞察。")
    history_map = {h.get("id"): _enrich_record_ids(h) for h in _load_history()}
    with _BATCH_LOCK:
        b = db_get_batch(batch_id)
        if not b:
            raise HTTPException(status_code=404, detail="未找到该素材合集")
        pub, _, _ = _hydrate_batch_view(b, history_map, include_item_details=True, viewer_user=user)
    return JSONResponse({"ok": True, "batch": pub})


register_material_notes_routes(
    app,
    require_user_fn=_require_user,
    get_batch_granted_ids_fn=get_batch_granted_record_ids,
)
