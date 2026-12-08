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
from starlette.datastructures import Headers

from .batch_manager import (
    _BATCH_LOCK,
    _compute_record_signature,
    classify_team_direction,
    compute_local_batch_stats,
    default_batch_name,
    generate_batch_trend_report,
    load_batches,
    parse_batch_inputs,
    save_batches,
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
from .gemini_api_reserved import (
    DEFAULT_GEMINI_MODEL,
    GEMINI_WEB_URL,
    GOOGLE_AI_STUDIO_URL,
    analyze_media_with_gemini_api,
    get_reserved_api_info,
    test_gemini_api_connection,
)
from .ingest import (
    IMAGE_EXTS,
    VIDEO_EXTS,
    detect_input_kind,
    extract_first_url,
    ingest_direct_media_url,
    ingest_douyin_url,
    ingest_mkt_search_query,
    ingest_mkt_url,
    is_douyin_host,
    is_mkt_host,
    is_mkt_url,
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
DATA_DIR = BASE_DIR / "data"
UPLOADS_DIR = DATA_DIR / "uploads"
FRAMES_DIR = DATA_DIR / "frames"
HISTORY_FILE = DATA_DIR / "history.json"
CONFIG_FILE = DATA_DIR / "config.json"
STORAGE_STATE_FILE = DATA_DIR / "storage_state.json"
EXT_DIR = BASE_DIR / "chrome_extension"

MAX_UPLOAD_BYTES = 200 * 1024 * 1024  # 200 MB upload safety cap

_LOGGER = logging.getLogger("xianjian.workbench")
_CONFIG_LOCK = threading.RLock()
_HISTORY_LOCK = threading.RLock()

_SERVER_PORT = os.environ.get("XIANJIAN_PORT", "8765").strip() or "8765"
_ALLOW_LAN = os.environ.get("XIANJIAN_ALLOW_LAN", "0").strip().lower() in ("1", "true", "yes")
_BATCH_ENABLED = os.environ.get("XIANJIAN_ENABLE_BATCH", "1").strip().lower() in ("1", "true", "yes")
_MIN_EXTENSION_VERSION = "1.2.2"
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
}
_HOST_ADMIN_ONLY_PATHS = {
    "/api/settings",
    "/api/codex/test",
    "/api/gemini/test",
    "/api/ollama/test",
    "/api/open-extension-folder",
    "/api/douyin/login",
    "/api/mkt/login",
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
    if not client_ip or client_ip in ("127.0.0.1", "::1", "localhost", "testclient"):
        return True
    try:
        return bool(ipaddress.ip_address(client_ip).is_loopback)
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
    if h_host and o_host not in ("127.0.0.1", "localhost") and h_host != o_host:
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

        is_admin_only = path in _HOST_ADMIN_ONLY_PATHS or path.endswith("/reveal-mp4")
        if is_admin_only:
            if not _is_loopback_client(scope):
                resp = JSONResponse(
                    {"detail": "安全保护：引擎设置、API 密钥与主机本机窗口操作仅限在部署主机本机 (http://127.0.0.1:8765) 执行"},
                    status_code=403,
                )
                await resp(scope, receive, send)
                return
            if origin and not _is_loopback_origin(origin, host_header):
                resp = JSONResponse({"detail": "禁止跨站、跨端口或远程修改主机设置"}, status_code=403)
                await resp(scope, receive, send)
                return
            if method in _WRITE_METHODS and sec_fetch_site and sec_fetch_site not in ("same-origin", "none"):
                resp = JSONResponse({"detail": "禁止跨站修改主机设置（Sec-Fetch-Site 未授权）"}, status_code=403)
                await resp(scope, receive, send)
                return

        if not _BATCH_ENABLED and (path.startswith("/api/batches") or path == "/api/library"):
            resp = JSONResponse({"detail": "当前实例未启用批量合集与好素材库功能（XIANJIAN_ENABLE_BATCH=0）"}, status_code=403)
            await resp(scope, receive, send)
            return

        if method == "DELETE" and (path.startswith("/api/history/") or path.startswith("/api/batches/")):
            if origin and not is_same_local:
                resp = JSONResponse({"detail": "禁止跨站或扩展删除记录"}, status_code=403)
                await resp(scope, receive, send)
                return
            if sec_fetch_site and sec_fetch_site not in ("same-origin", "none"):
                resp = JSONResponse({"detail": "禁止跨站删除记录（Sec-Fetch-Site 未授权）"}, status_code=403)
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
                    {"detail": "安全拦截：删除操作需来自工作台同源页面或携带 X-Requested-With 请求头"},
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

            if sec_fetch_site == "cross-site" and not (is_chrome_ext and _is_extension_allowed_path(path)):
                resp = JSONResponse({"detail": "禁止跨站写操作（Sec-Fetch-Site 未授权）"}, status_code=403)
                await resp(scope, receive, send)
                return

            if method in ("POST", "PATCH", "PUT") and (
                path in _JSON_WRITE_PATHS
                or path.endswith("/import-gemini")
                or path.endswith("/organize")
                or path == "/api/batches"
                or path.startswith("/api/batches/")
            ):
                ctype = (headers.get("content-type") or "").strip().lower()
                media_type = ctype.split(";", 1)[0].strip()
                if media_type != "application/json":
                    resp = JSONResponse(
                        {"detail": "该接口仅接受 Content-Type: application/json 请求"},
                        status_code=415,
                    )
                    await resp(scope, receive, send)
                    return

        if req_path.startswith("/static/"):
            async def _send_no_cache(message: Dict[str, Any]) -> None:
                if message.get("type") == "http.response.start":
                    hdrs = [
                        (k, v)
                        for k, v in (message.get("headers") or [])
                        if k.lower() != b"cache-control"
                    ]
                    hdrs.append((b"cache-control", b"no-store, must-revalidate"))
                    message = {**message, "headers": hdrs}
                await send(message)

            await self.app(scope, receive, _send_no_cache)
            return

        await self.app(scope, receive, send)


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
app.mount("/media/frames", StaticFiles(directory=str(FRAMES_DIR)), name="frames")
app.mount("/media/uploads", StaticFiles(directory=str(UPLOADS_DIR)), name="uploads")


DEFAULT_WORKBENCH_CONFIG: Dict[str, Any] = {
    **DEFAULT_OLLAMA_CONFIG,
    **DEFAULT_CODEX_CONFIG,
    "analysis_mode": "gemini_api",
    "gemini_api_key": "",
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
        if not HISTORY_FILE.exists():
            return []
        try:
            raw_text = _read_text_with_retry(HISTORY_FILE)
        except FileNotFoundError:
            return []
        except OSError as exc:
            _LOGGER.error("读取 history.json 时文件被占用（%s），拒绝返回空列表以防覆盖丢数据", exc)
            raise RuntimeError(f"无法读取 history.json（文件暂被占用）：{exc}") from exc
        try:
            data = json.loads(raw_text)
            if not isinstance(data, list):
                raise ValueError("history root is not a JSON list")
            return data
        except (json.JSONDecodeError, ValueError) as exc:
            _LOGGER.warning("history.json 内容损坏（%s），先备份为 corrupt 文件并阻止静默覆盖", exc)
            _backup_corrupt_file(HISTORY_FILE)
            raise RuntimeError(f"history.json 解析损坏，已保护性备份，阻止覆盖写入：{exc}") from exc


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


def _extract_asset_tokens(
    *,
    query: str = "",
    source_url: str = "",
    orig_name: str = "",
    title: str = "",
    mkt_meta: Optional[Dict[str, Any]] = None,
    douyin_meta: Optional[Dict[str, Any]] = None,
    material_id: str = "",
    video_id: str = "",
    design_id: str = "",
    file_sha256: str = "",
    resolve_short_douyin: bool = False,
) -> Dict[str, Any]:
    video_ids: Set[str] = set()
    design_ids: Set[str] = set()
    query_ids: Set[str] = set()
    aweme_ids: Set[str] = set()
    url_keys: Set[str] = set()
    exact_titles: Set[str] = set()

    for raw_vid in (video_id, (mkt_meta or {}).get("video_id")):
        s_id = str(raw_vid or "").strip()
        if re.fullmatch(r"\d{4,12}", s_id):
            video_ids.add(s_id)

    for raw_did in (design_id, (mkt_meta or {}).get("design_id")):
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
    if re.fullmatch(r"\d{4,12}", q_clean):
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
            if uk.startswith("mkt_vid:"):
                video_ids.add(uk.split(":", 1)[1])
            elif uk.startswith("mkt_did:"):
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

    for full_t in (title, q_clean if (not u_in_q and not q_clean.isdigit()) else ""):
        ft = str(full_t or "").strip().lower()
        if len(ft) >= 6:
            exact_titles.add(ft)
            # Also index stripped title after `<id> · <name>`
            m_after_dot = re.match(r"^\d{4,12}\s*·\s*(.+)$", ft)
            if m_after_dot and len(m_after_dot.group(1).strip()) >= 6:
                exact_titles.add(m_after_dot.group(1).strip())

    return {
        "sha256": str(file_sha256 or "").strip().lower(),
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
        douyin_meta=rec.get("douyin_meta") if isinstance(rec.get("douyin_meta"), dict) else None,
        material_id=str(rec.get("material_id") or ""),
        video_id=str(rec.get("video_id") or ""),
        design_id=str(rec.get("design_id") or ""),
        file_sha256=sha,
        resolve_short_douyin=False,
    )
    return tokens


def _enrich_record_ids(rec: Dict[str, Any]) -> Dict[str, Any]:
    """Ensure video_id, design_id, and material_id are populated on any record returned to the UI."""
    vid = str(rec.get("video_id") or "").strip()
    did = str(rec.get("design_id") or "").strip()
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
        out["material_id"] = _extract_material_id(out)
    if vid:
        out["video_id"] = vid
    if did:
        out["design_id"] = did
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

    # 2. Distinct MKT video_ids NEVER represent the same video (even if they share a design_id!)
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


def _find_cached_history_record(
    *,
    query: str = "",
    source_url: str = "",
    orig_name: str = "",
    file_sha256: str = "",
    content_mode: str = "auto",
    resolve_short_douyin: bool = False,
) -> Optional[Dict[str, Any]]:
    """Find an already-analyzed AI report matching by video_id, design_id, aweme_id, URL, SHA-256, or exact creative title."""
    req_tokens = _extract_asset_tokens(
        query=query,
        source_url=source_url,
        orig_name=orig_name,
        file_sha256=file_sha256,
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
    with _HISTORY_LOCK:
        history = _load_history()
        dirty = False
        matched: Optional[Dict[str, Any]] = None
        for rec in history:
            rep = rec.get("report") or {}
            # Only serve genuine AI-powered or imported Gemini reports from cache (never lock in an offline fallback)
            if not (rep.get("ai_powered") or rep.get("analysis_source") in ("gemini_web", "google_ai_studio")):
                continue
            if mode_norm in ("buying_ad", "douyin_viral") and _record_analysis_type(rec) != mode_norm:
                continue
            up_name = Path(str(rec.get("local_upload_name") or "")).name
            if up_name and not (UPLOADS_DIR / up_name).exists():
                continue
            prev_sha = rec.get("file_sha256")
            rec_tokens = _record_asset_tokens(rec)
            if rec.get("file_sha256") != prev_sha:
                dirty = True
            if _tokens_match(req_tokens, rec_tokens, allow_exact_title=True, allow_design_lookup=not bool(file_sha256)):
                matched = _enrich_record_ids(rec)
                break
        if dirty:
            try:
                _atomic_write_text(HISTORY_FILE, json.dumps(history, ensure_ascii=False, indent=2))
            except Exception:
                pass
        return matched


def _cleanup_orphaned_record_assets(removed_records: List[Dict[str, Any]], remaining_history: List[Dict[str, Any]]) -> None:
    kept_ids = {str(h.get("id") or "") for h in remaining_history}
    kept_uploads = {Path(str(h.get("local_upload_name") or "")).name for h in remaining_history if h.get("local_upload_name")}
    kept_uploads.add(_DEMO_PROTECTED_MP4)

    for rem in removed_records:
        rid = str(rem.get("id") or "").strip()
        if rid and rid not in kept_ids and re.fullmatch(r"[A-Za-z0-9_\-]+", rid):
            fdir = FRAMES_DIR / rid
            if fdir.exists() and fdir.is_dir():
                shutil.rmtree(fdir, ignore_errors=True)
        up_name = Path(str(rem.get("local_upload_name") or "")).name
        if up_name and up_name not in kept_uploads:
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
    with _HISTORY_LOCK:
        in_use = any(Path(str(h.get("local_upload_name") or "")).name == safe_name for h in _load_history())
    if not in_use:
        try:
            (UPLOADS_DIR / safe_name).unlink(missing_ok=True)
        except OSError:
            pass


_MAX_HISTORY_RECORDS = 2000
ASSET_CATEGORIES = ["爆量标杆", "剧情类", "展示类", "玩法类", "解说混剪类", "福利类", "IP/星广类", "热点参考"]
BATCH_CATEGORIES = ["周会复盘", "月度复盘", "爆量好素材", "竞品拆解", "热点参考", "专题归档"]


def _maybe_daily_backup_history() -> None:
    try:
        if not HISTORY_FILE.exists():
            return
        backups_root = DATA_DIR / "backups"
        bdir = backups_root / datetime.now().strftime("%Y-%m-%d")
        dst = bdir / "history.json"
        if not dst.exists():
            bdir.mkdir(parents=True, exist_ok=True)
            raw = HISTORY_FILE.read_bytes()
            tmp = bdir / f".history.json.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp"
            tmp.write_bytes(raw)
            os.replace(str(tmp), str(dst))
            dirs = sorted([
                d for d in backups_root.iterdir()
                if d.is_dir() and re.fullmatch(r"\d{4}-\d{2}-\d{2}", d.name)
            ])
            for old in dirs[:-14]:
                for child in old.iterdir():
                    child.unlink(missing_ok=True)
                old.rmdir()
    except Exception:
        pass


def _sync_replaced_record_ids_in_batches(replaced_ids: List[str], new_rec: Dict[str, Any]) -> None:
    """When re-analysis replaces old record IDs with a new record ID, update batch items so they never become missing_record."""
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
            changed = False
            for b in batches:
                for it in b.get("items") or []:
                    if str(it.get("record_id") or "").strip() in old_set:
                        _apply_record_meta_to_batch_item(it, new_rec, cached_hit=bool(it.get("cached_hit")))
                        changed = True
            if changed:
                save_batches(batches)
    except Exception:
        pass


def _auto_classify_record_category(rec: Dict[str, Any]) -> str:
    """Map assets automatically into the team's exact 6 creative directions."""
    if _record_analysis_type(rec) == "douyin_viral":
        return "热点参考"
    direction, _ = classify_team_direction(rec)
    return direction


def _save_history_entry(entry: Dict[str, Any]) -> None:
    """Insert newest report at index 0 while deduplicating older reports of the exact same asset + analysis_type."""
    with _HISTORY_LOCK:
        history = _load_history()
        new_type = _record_analysis_type(entry)
        new_tokens = _record_asset_tokens(entry)
        kept: List[Dict[str, Any]] = []
        removed: List[Dict[str, Any]] = []
        preserved_meta: Dict[str, Any] = {}
        for item in history:
            if item.get("id") == entry.get("id") or (
                _record_analysis_type(item) == new_type
                and _tokens_match(new_tokens, _record_asset_tokens(item), allow_exact_title=False)
            ):
                # Preserve user's star / archive category / note across re-analyses!
                for mk in ("starred", "archive_category", "archive_tags", "archive_note"):
                    if item.get(mk) and mk not in preserved_meta:
                        preserved_meta[mk] = item[mk]
                removed.append(item)
                continue
            kept.append(item)
        for mk, mv in preserved_meta.items():
            if not entry.get(mk):
                entry[mk] = mv
        kept.insert(0, entry)
        if len(kept) > _MAX_HISTORY_RECORDS:
            # Never auto-evict starred records
            overflow = kept[_MAX_HISTORY_RECORDS:]
            protected = [x for x in overflow if x.get("starred")]
            evicted = [x for x in overflow if not x.get("starred")]
            removed.extend(evicted)
            kept = kept[:_MAX_HISTORY_RECORDS] + protected
        _maybe_daily_backup_history()
        _atomic_write_text(HISTORY_FILE, json.dumps(kept, ensure_ascii=False, indent=2))
        _cleanup_orphaned_record_assets(removed, kept)
        replaced_ids = [str(r.get("id") or "") for r in removed if r.get("id") and r.get("id") != entry.get("id")]
    if replaced_ids:
        _sync_replaced_record_ids_in_batches(replaced_ids, entry)


def _delete_history_entry(analysis_id: str) -> str:
    """Delete a non-starred history entry. Returns 'deleted', 'not_found', or 'starred'."""
    with _HISTORY_LOCK:
        history = _load_history()
        kept: List[Dict[str, Any]] = []
        removed: List[Dict[str, Any]] = []
        for item in history:
            if item.get("id") == analysis_id:
                if item.get("starred"):
                    return "starred"
                removed.append(item)
            else:
                kept.append(item)
        if not removed:
            return "not_found"
        _maybe_daily_backup_history()
        _atomic_write_text(HISTORY_FILE, json.dumps(kept, ensure_ascii=False, indent=2))
        _cleanup_orphaned_record_assets(removed, kept)
        return "deleted"


def _update_history_entry(record_id: str, updater: Callable[[Dict[str, Any]], Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    with _HISTORY_LOCK:
        history = _load_history()
        updated: Optional[Dict[str, Any]] = None
        for idx, item in enumerate(history):
            if item.get("id") == record_id:
                updated = updater(item)
                history[idx] = updated
                break
        if updated is not None:
            _atomic_write_text(HISTORY_FILE, json.dumps(history, ensure_ascii=False, indent=2))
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
    """Persist failed job outcome into batches.json immediately (and clean up orphaned temp artifacts)."""
    b_id = str(payload.get("batch_id") or "").strip()
    bi_id = str(payload.get("batch_item_id") or "").strip()
    if b_id and bi_id:
        try:
            _bind_batch_item_state(b_id, bi_id, error=err_str or "分析失败", stage=f"分析失败：{err_str}")
            _maybe_auto_trigger_trend(b_id)
        except Exception:
            pass
    # Clean up uploaded temp media if not referenced by any history record (never delete re-analyzed history file)
    if not payload.get("force_reanalyze"):
        up_p = str(payload.get("local_media_path") or "").strip()
        if up_p:
            _cleanup_duplicate_upload(up_p)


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

    # Demo mode (instant showcase, optional real cached video for 100002; reuse shared demo folder to prevent disk leak)
    if demo_key in ("100002", "demo_arena"):
        if local_media_str:
            _cleanup_duplicate_upload(local_media_str)
        progress_cb(30, "正在加载拉片示范素材…", None)
        demo_report = build_offline_logic_report({}, demo_mode=demo_key)
        media_info: Dict[str, Any] = {}
        audio_info: Dict[str, Any] = {}
        transcript_info: Dict[str, Any] = {}
        if demo_key == "100002":
            cached_mp4 = UPLOADS_DIR / "20261203_111755_bd8fa2.mp4"
            if cached_mp4.exists():
                media_info = probe_video(cached_mp4)
                kf = extract_smart_keyframes(cached_mp4, FRAMES_DIR, "demo_100002", media_info.get("duration") or 0.0)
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
            "title": "100002 · 隐藏路线解说（拉片示范）" if demo_key == "100002" else "100001 · 擂台比武 紫衣侠女飞踹（拉片示范）",
            "source_label": "拉片示范",
            "raw_query": query,
            "local_upload_name": "20261203_111755_bd8fa2.mp4" if demo_key == "100002" else "",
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
    local_media_path = Path(local_media_str) if local_media_str else None
    has_file = local_media_path is not None and local_media_path.exists()
    initial_sha256 = _compute_file_sha256(local_media_path) if has_file else ""
    if not force_reanalyze:
        pre_cached = _find_cached_history_record(
            query=query,
            source_url=source_url,
            orig_name=orig_name,
            file_sha256=initial_sha256,
            content_mode=content_mode_req,
            resolve_short_douyin=not has_file,
        )
        if pre_cached is not None:
            if has_file and local_media_path is not None:
                _cleanup_duplicate_upload(str(local_media_path))
            if b_id and bi_id:
                try:
                    _mark_batch_item_completed(b_id, bi_id, pre_cached, cached_hit=True)
                except Exception:
                    pass
            return _enrich_record_ids(pre_cached)
    detected = detect_input_kind(query, has_file, orig_name or (local_media_path.name if local_media_path else None))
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
        "source_url": detected.get("url"),
        "ingest_status": "ready",
        "ingest_notice": "",
        "suggested_login_site": None,
    }
    mkt_meta: Dict[str, Any] = {}
    douyin_meta: Dict[str, Any] = dict(preset_douyin_meta)
    uploaded_web_url: Optional[str] = None

    progress_cb(8, "正在拉取抖音无水印原片与基础元数据…" if kind == "douyin_url" else "正在准备视频与命名元数据…", None)
    if has_file and local_media_path is not None:
        uploaded_web_url = f"/media/uploads/{local_media_path.name}"
        effective_url = source_url or (query if query.startswith("http") else "")
        mkt_meta = parse_mkt_filename(effective_url or orig_name or local_media_path.name)
        if not mkt_meta.get("video_id") and orig_name:
            mkt_meta = parse_mkt_filename(orig_name)
        if effective_url and is_mkt_url(effective_url):
            detected["label"] = "MKT 原片"
            ingest_info["source_kind"] = "mkt_url"
            ingest_info["source_url"] = effective_url
        elif url_is_douyin or preset_douyin_meta:
            detected["label"] = "抖音视频"
            ingest_info["source_kind"] = "douyin_url" if url_is_douyin else "local_video"
            ingest_info["source_url"] = effective_url or None
        else:
            detected["label"] = "本地视频"
        ingest_info["original_filename"] = orig_name or local_media_path.name
    elif kind == "douyin_url":
        ingest_info = ingest_douyin_url(query, detected["url"], analysis_id, UPLOADS_DIR)
        douyin_meta = {**douyin_meta, **(ingest_info.get("douyin_meta") or {})}
        detected["label"] = "抖音视频"
        if ingest_info.get("local_media_path"):
            local_media_path = Path(ingest_info["local_media_path"])
            uploaded_web_url = f"/media/uploads/{local_media_path.name}"
        else:
            raise RuntimeError(ingest_info.get("ingest_notice") or "未能拉取该抖音视频，请检查登录状态或直接拖入下载好的 MP4。")
    elif kind == "mkt_url":
        ingest_info = ingest_mkt_url(detected["url"], analysis_id, UPLOADS_DIR, cfg.get("mkt_cookie", ""))
        mkt_meta = ingest_info.get("mkt_meta") or {}
        if ingest_info.get("local_media_path"):
            local_media_path = Path(ingest_info["local_media_path"])
            uploaded_web_url = f"/media/uploads/{local_media_path.name}"
    elif kind in ("direct_video_url", "direct_image_url"):
        ingest_info = ingest_direct_media_url(detected["url"], kind, analysis_id, UPLOADS_DIR)
        mkt_meta = ingest_info.get("mkt_meta") or {}
        if ingest_info.get("local_media_path"):
            local_media_path = Path(ingest_info["local_media_path"])
            uploaded_web_url = f"/media/uploads/{local_media_path.name}"
    else:
        mkt_meta = parse_mkt_filename(query)
        if query and len(query) <= 96 and not re.search(r"[。！？\n]", query):
            ingest_info = ingest_mkt_search_query(query, analysis_id, UPLOADS_DIR, cfg.get("mkt_cookie", ""))
            if ingest_info.get("mkt_meta", {}).get("video_id"):
                mkt_meta = ingest_info["mkt_meta"]
            if ingest_info.get("local_media_path"):
                local_media_path = Path(ingest_info["local_media_path"])
                uploaded_web_url = f"/media/uploads/{local_media_path.name}"
                detected["label"] = "MKT 原片"
            elif ingest_info.get("ingest_status") == "mkt_auth_needed":
                raise RuntimeError(
                    "未能直接拉取 MKT 原片：请在 Chrome 地址栏打开 chrome://extensions 刷新或更新「浏览器伴侣 v1.2.2」（并刷新本页使顶栏变绿显示 MKT 伴侣），即可复用你本机已登录的 MKT 一键拉片。"
                )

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
            resolve_short_douyin=False,
        )
        if post_ingest_cached is not None:
            if local_media_path and local_media_path.exists():
                _cleanup_duplicate_upload(str(local_media_path))
            if b_id and bi_id:
                try:
                    _mark_batch_item_completed(b_id, bi_id, post_ingest_cached, cached_hit=True)
                except Exception:
                    pass
            return _enrich_record_ids(post_ingest_cached)

    # 2. Zero-AI-Cost Deterministic Mode Routing:
    #    - MKT 设计 ID / MKT 链接 / 图片 -> 100% 游戏买量素材拉片 (buying_ad)
    #    - 抖音链接：<= 60s (1分钟以内) -> 买量素材拉片；> 90s (超1分30秒) -> 泛娱乐热点拆解；
    #      60~90s 过渡带仅做本地关键词毫秒级匹配（0 次额外 AI 请求）
    media_info: Dict[str, Any] = {}
    audio_info: Dict[str, Any] = {}
    transcript_info: Dict[str, Any] = {}
    is_mkt_asset = bool(
        kind == "mkt_url"
        or mkt_meta.get("video_id")
        or (effective_check_url and is_mkt_url(effective_check_url))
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
            r"仙侠示例|示例项目|小游戏|手游|不用下载|点开即玩|\d+\s*连抽|百抽|千抽|礼包码|兑换码|高爆率|传奇|修仙|卡牌|SLG",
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
    elif is_mkt_asset:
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
    has_gem = bool(str(cfg.get("gemini_api_key") or "").strip())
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

    is_xianjian_hint = bool(
        is_mkt_asset
        or re.search(
            r"仙侠示例|主角剑客|青衣女主|紫衣侠女|苗疆少女|酒道长|青衫侠客|红衣少女|蓝衣剑灵|红发魔王|黑袍反派|古塔迷宫|地宫密道|擂台比武|擂台|山谷试炼|探云手",
            f"{query} {orig_name} {douyin_meta.get('title', '')} {' '.join(douyin_meta.get('hashtags') or [])}",
        )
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
        or (f"{mkt_meta['video_id']} · {mkt_meta['creative_name']}" if mkt_meta.get("video_id") and mkt_meta.get("creative_name") else None)
        or mkt_meta.get("creative_name")
        or ingest_info.get("original_filename")
        or (query[:48] if query else "未命名素材")
    )
    material_id = (
        douyin_meta.get("aweme_id")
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
    record = {
        "id": analysis_id,
        "material_id": material_id,
        "video_id": str(mkt_meta.get("video_id") or ""),
        "design_id": str(mkt_meta.get("design_id") or ""),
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
    _save_history_entry(record)
    enriched_record = _enrich_record_ids(record)
    if b_id and bi_id:
        try:
            _mark_batch_item_completed(b_id, bi_id, enriched_record, cached_hit=False)
        except Exception:
            pass
    return enriched_record


_JOB_QUEUE = SingleTaskQueue()
_JOB_QUEUE.start(_execute_analysis_job, on_job_failed=_on_job_failed_persist_batch)


class OllamaSettingsPayload(BaseModel):
    analysis_mode: str = "gemini_api"
    gemini_api_key: str = ""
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


class GeminiImportPayload(BaseModel):
    raw_text: str
    source_platform: str = "gemini_web"


@app.get("/")
def serve_index() -> FileResponse:
    return FileResponse(
        str(STATIC_DIR / "index.html"),
        headers={"Cache-Control": "no-store, no-cache, must-revalidate", "Pragma": "no-cache"},
    )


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

    if not is_loopback:
        # Strip host-private filesystem paths, masked keys, proxies, and internal topology for LAN visitors
        gem_info["masked_key"] = ""
        gem_info["detected_proxy"] = ""
        for priv_k in ("codex_local_base_url", "codex_base_url", "codex_masked_key"):
            if priv_k in codex_pub:
                codex_pub[priv_k] = ""

    return JSONResponse({
        "app_name": "creative_workbench",
        "analysis_mode": mode,
        "primary_engine": primary_engine,
        "gemini_priority": True,
        "min_extension_version": _MIN_EXTENSION_VERSION,
        "recommended_extension_version": _MIN_EXTENSION_VERSION,
        "is_host_admin": is_loopback,
        "lan_enabled": _ALLOW_LAN,
        "batch_enabled": _BATCH_ENABLED,
        "env_label": _ENV_LABEL,
        "mkt_logged_in": bool(b_status.get("mkt_logged_in") or (cfg.get("mkt_cookie") or "").strip()),
        **codex_pub,
        "gemini_configured": gem_info["configured"],
        "gemini_model": gem_info["model"],
        "gemini_masked_key": gem_info["masked_key"] if is_loopback else "",
        "ollama_configured": bool(host and cfg.get("ollama_enabled", False) and mode == "remote_ollama"),
        "ollama_host": host if is_loopback else "",
        "ollama_port": cfg.get("ollama_port", 11434) if is_loopback else 0,
        "ollama_model": cfg.get("ollama_model", "qwen3-vl:8b"),
        "queue": _JOB_QUEUE.get_queue_summary(),
        "extension_path": str(EXT_DIR) if is_loopback else "",
        "cloud_api_disabled": False,
        "gemini_web_url": GEMINI_WEB_URL,
        "ai_studio_url": GOOGLE_AI_STUDIO_URL,
        "gemini_api_reserved": gem_info,
    })


@app.post("/api/open-extension-folder")
def api_open_extension_folder() -> JSONResponse:
    if EXT_DIR.exists():
        _open_path_in_os(EXT_DIR, reveal_file=False)
        return JSONResponse({"ok": True, "path": str(EXT_DIR)})
    raise HTTPException(status_code=404, detail="未找到扩展目录")


@app.post("/api/douyin/login")
def api_douyin_login() -> JSONResponse:
    """Open visible Chrome window on host for optional Douyin login if local session cookies expired."""
    res = start_login_window("douyin")
    return JSONResponse(res)


@app.post("/api/mkt/login")
def api_mkt_login() -> JSONResponse:
    """Open visible Chrome window on host for MKT OA login so all LAN teammates can query MKT IDs without plugins."""
    res = start_login_window("mkt")
    return JSONResponse(res)


@app.get("/api/settings")
def get_settings() -> JSONResponse:
    cfg = _load_config()
    codex_pub = get_codex_public_summary(cfg)
    gem_info = get_reserved_api_info(cfg)
    return JSONResponse({
        "analysis_mode": cfg.get("analysis_mode", "smart_dual"),
        "gemini_has_key": gem_info["configured"],
        "gemini_masked_key": gem_info["masked_key"],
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
    })


@app.post("/api/settings")
def update_settings(payload: OllamaSettingsPayload) -> JSONResponse:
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
def api_test_gemini(payload: GeminiTestPayload) -> JSONResponse:
    cfg = _load_config()
    eff_key = payload.gemini_api_key.strip() or str(cfg.get("gemini_api_key") or "").strip()
    eff_model = payload.gemini_model.strip() or str(cfg.get("gemini_model") or DEFAULT_GEMINI_MODEL).strip()
    eff_proxy = payload.gemini_proxy.strip() or str(cfg.get("gemini_proxy") or "").strip()
    res = test_gemini_api_connection(api_key=eff_key, model=eff_model, proxy_override=eff_proxy)
    return JSONResponse(res)


@app.post("/api/codex/test")
def api_test_codex(payload: CodexTestPayload) -> JSONResponse:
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
def api_test_ollama(payload: OllamaTestPayload) -> JSONResponse:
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


@app.post("/api/history/lookup")
def lookup_cached_history(payload: HistoryLookupPayload) -> JSONResponse:
    """Instant pre-flight cache check by MKT video_id, design_id, URL, Douyin aweme_id/short-link, or exact title."""
    q = (payload.query or "").strip()
    if not q:
        return JSONResponse({"hit": False})
    cached = _find_cached_history_record(
        query=q,
        content_mode=payload.content_mode or "auto",
        resolve_short_douyin=True,
    )
    if cached is not None:
        return JSONResponse({"hit": True, "record": cached})
    return JSONResponse({"hit": False})


@app.post("/api/analyze/start")
def start_analyze_job(
    query: str = Form(""),
    demo_mode: str = Form(""),
    source_url: str = Form(""),
    content_mode: str = Form("auto"),
    batch_id: str = Form(""),
    batch_item_id: str = Form(""),
    file: Optional[UploadFile] = File(None),
) -> JSONResponse:
    """Enqueue an analysis task into the concurrent worker pool (or return cached report immediately if already analyzed)."""
    has_file = file is not None and bool(file.filename)
    if not demo_mode.strip() and not has_file and not query.strip():
        raise HTTPException(status_code=400, detail="请粘贴 MKT 网址、抖音分享链接或拖入本地 MP4 视频。")

    saved_path = ""
    orig_name = ""
    file_sha256 = ""
    if has_file and file is not None:
        saved_path, orig_name = _save_upload_file(file)
        file_sha256 = _compute_file_sha256(Path(saved_path))

    b_id = (batch_id or "").strip()
    bi_id = (batch_item_id or "").strip()

    if not demo_mode.strip():
        cached = _find_cached_history_record(
            query=query,
            source_url=source_url,
            orig_name=orig_name,
            file_sha256=file_sha256,
            content_mode=content_mode,
            resolve_short_douyin=not has_file,
        )
        if cached is not None:
            if saved_path:
                _cleanup_duplicate_upload(saved_path)
            if b_id and bi_id:
                try:
                    _mark_batch_item_completed(b_id, bi_id, cached, cached_hit=True)
                except Exception:
                    pass
            return JSONResponse({
                "status": "completed",
                "cached_hit": True,
                "job_id": "",
                "record": cached,
            })

    ollama_flags = _resolve_job_ollama_flags()
    state = _JOB_QUEUE.submit({
        "query": query,
        "demo_mode": demo_mode,
        "source_url": source_url,
        "content_mode": content_mode,
        "local_media_path": saved_path,
        "original_filename": orig_name,
        "batch_id": b_id,
        "batch_item_id": bi_id,
        **ollama_flags,
    })
    if b_id and bi_id and state.get("job_id"):
        try:
            _bind_batch_item_state(b_id, bi_id, job_id=state["job_id"], status="queued", stage="已进入 4 路并发队列…")
        except Exception:
            pass
    return JSONResponse(state)


@app.post("/api/analyze/reanalyze")
def reanalyze_cached_media(payload: ReanalyzePayload, request: Request) -> JSONResponse:
    """Re-run analysis on an already-uploaded local MP4 using the active AI vision engine without re-downloading."""
    safe_name = Path(payload.local_upload_name).name
    target = UPLOADS_DIR / safe_name
    if not safe_name or not target.exists():
        raise HTTPException(status_code=404, detail="未找到本地缓存的原片文件，请重新拉取或拖入。")

    cfg = _load_config()
    valid_engines = ("smart_dual", "gemini_api", "codex_api", "remote_ollama")
    host_mode = str(cfg.get("analysis_mode") or "gemini_api").strip()
    if host_mode not in valid_engines:
        host_mode = "gemini_api"
    eng = payload.engine.strip() if payload.engine.strip() in valid_engines else ""
    if not eng:
        eng = host_mode
    # Security / Quota guard: non-loopback LAN clients cannot force codex_api (GPT) when host is locked to Gemini-First
    if not _is_loopback_client(request.scope) and eng == "codex_api" and host_mode != "codex_api":
        eng = host_mode

    # Preserve Douyin metadata; only lock mode if user explicitly forced one previously
    prev_rec = next((h for h in _load_history() if h.get("local_upload_name") == safe_name), None)
    saved_dy_meta = (prev_rec or {}).get("douyin_meta") or {}
    saved_mode = payload.content_mode.strip() or ((prev_rec or {}).get("explicit_content_mode") or "auto")

    state = _JOB_QUEUE.submit({
        "query": payload.raw_query or payload.title,
        "source_url": payload.raw_query if payload.raw_query.startswith("http") else "",
        "local_media_path": str(target),
        "original_filename": payload.title or safe_name,
        "engine_override": eng,
        "require_ollama": eng == "remote_ollama",
        "content_mode": saved_mode,
        "douyin_meta": saved_dy_meta,
        "force_reanalyze": True,
    })
    return JSONResponse(state)


@app.get("/api/jobs/active")
def get_active_job_status() -> JSONResponse:
    """Expose live progress of the currently active job (including jobs submitted synchronously by the Chrome extension)."""
    summary = _JOB_QUEUE.get_queue_summary()
    aid = summary.get("active_job_id")
    if not aid:
        return JSONResponse({"active": False, "queue": summary})
    st = _JOB_QUEUE.get_public_state(aid)
    if not st:
        return JSONResponse({"active": False, "queue": summary})
    compact = {k: v for k, v in st.items() if k != "record"}
    compact["active"] = True
    return JSONResponse(compact)


@app.get("/api/jobs/{job_id}")
def get_job_status(job_id: str) -> JSONResponse:
    st = _JOB_QUEUE.get_public_state(job_id)
    if not st:
        raise HTTPException(status_code=404, detail="任务不存在或已过期")
    if isinstance(st.get("record"), dict):
        st = {**st, "record": _enrich_record_ids(st["record"])}
    return JSONResponse(st)


@app.post("/api/jobs/{job_id}/retry")
def retry_job(job_id: str) -> JSONResponse:
    st = _JOB_QUEUE.retry_job(job_id)
    if not st:
        raise HTTPException(status_code=404, detail="找不到原任务，无法重试")
    return JSONResponse(st)


@app.post("/api/analyze")
def analyze_sync_compat(
    query: str = Form(""),
    demo_mode: str = Form(""),
    source_url: str = Form(""),
    content_mode: str = Form("auto"),
    file: Optional[UploadFile] = File(None),
) -> JSONResponse:
    """Backward-compatible synchronous endpoint (serves cached report immediately if already analyzed)."""
    has_file = file is not None and bool(file.filename)
    if not demo_mode.strip() and not has_file and not query.strip():
        raise HTTPException(status_code=400, detail="请粘贴 MKT 素材网址、抖音视频链接或拖入本地 MP4 视频。")

    saved_path = ""
    orig_name = ""
    file_sha256 = ""
    if has_file and file is not None:
        saved_path, orig_name = _save_upload_file(file)
        file_sha256 = _compute_file_sha256(Path(saved_path))

    if not demo_mode.strip():
        cached = _find_cached_history_record(
            query=query,
            source_url=source_url,
            orig_name=orig_name,
            file_sha256=file_sha256,
            content_mode=content_mode,
            resolve_short_douyin=not has_file,
        )
        if cached is not None:
            if saved_path:
                _cleanup_duplicate_upload(saved_path)
            return JSONResponse(cached)

    ollama_flags = _resolve_job_ollama_flags()
    job = _JOB_QUEUE.submit({
        "query": query,
        "demo_mode": demo_mode,
        "source_url": source_url,
        "content_mode": content_mode,
        "local_media_path": saved_path,
        "original_filename": orig_name,
        **ollama_flags,
    })
    done = _JOB_QUEUE.wait_for_result(job["job_id"], timeout=360.0)
    if not done or done["status"] != "completed" or not done.get("record"):
        raise HTTPException(status_code=500, detail=(done or {}).get("error") or "分析任务超时或失败")
    return JSONResponse(_enrich_record_ids(done["record"]))


@app.get("/api/history")
def get_history(q: str = "") -> JSONResponse:
    history = [_enrich_record_ids(h) for h in _load_history()]
    if q.strip():
        ql = q.strip().lower()
        history = [
            h for h in history
            if ql in (h.get("title") or "").lower()
            or ql in str(h.get("material_id") or "").lower()
            or ql in str(h.get("video_id") or "").lower()
            or ql in str(h.get("design_id") or "").lower()
            or ql in (h.get("raw_query") or "").lower()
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
def get_history_item(analysis_id: str) -> JSONResponse:
    for h in _load_history():
        if h["id"] == analysis_id:
            enriched = _enrich_record_ids(h)
            enriched["starred"] = bool(enriched.get("starred", False))
            enriched["archive_category"] = enriched.get("archive_category") or _auto_classify_record_category(enriched)
            return JSONResponse(enriched)
    raise HTTPException(status_code=404, detail="未找到该分析记录")


@app.delete("/api/history/{analysis_id}")
def delete_history_item(analysis_id: str) -> JSONResponse:
    res = _delete_history_entry(analysis_id)
    if res == "starred":
        raise HTTPException(status_code=409, detail="该素材已标星为好素材，请先取消星标再删除")
    if res != "deleted":
        raise HTTPException(status_code=404, detail="未找到该分析记录")
    return JSONResponse({"ok": True, "deleted_id": analysis_id})


@app.get("/api/records/{record_id}/download-mp4")
def download_record_mp4(record_id: str) -> FileResponse:
    """Export the exact original MP4 file with a clean readable filename for Gemini / Google AI Studio multimodal upload."""
    rec = next((h for h in _load_history() if h.get("id") == record_id), None)
    if not rec:
        raise HTTPException(status_code=404, detail="未找到该素材记录")
    mp4_path = _resolve_record_mp4_path(rec)
    if not mp4_path or not mp4_path.exists():
        raise HTTPException(status_code=404, detail="该记录没有可导出的本地 MP4 原片（请重新拉取或拖入视频）")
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
def reveal_record_mp4(record_id: str) -> JSONResponse:
    """Reveal the original cached MP4 in Finder / Explorer on the host machine."""
    rec = next((h for h in _load_history() if h.get("id") == record_id), None)
    if not rec:
        raise HTTPException(status_code=404, detail="未找到该素材记录")
    mp4_path = _resolve_record_mp4_path(rec)
    if not mp4_path or not mp4_path.exists():
        raise HTTPException(status_code=404, detail="未找到本地原片文件")
    _open_path_in_os(mp4_path, reveal_file=True)
    return JSONResponse({"ok": True, "path": str(mp4_path), "filename": mp4_path.name})


@app.get("/api/records/{record_id}/prompt")
def get_record_pro_prompt(record_id: str) -> JSONResponse:
    """Dynamically build the latest pro MP4 multimodal prompt for any current or historical material."""
    rec = next((h for h in _load_history() if h.get("id") == record_id), None)
    if not rec:
        raise HTTPException(status_code=404, detail="未找到该素材记录")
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
    return JSONResponse({
        "ok": True,
        "record_id": record_id,
        "material_id": mat_id,
        "prompt": prompt_text,
    })


@app.post("/api/records/{record_id}/import-gemini")
def import_gemini_report(record_id: str, payload: GeminiImportPayload) -> JSONResponse:
    """Parse Gemini Web / Google AI Studio response and permanently bind it to the specified material record."""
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
    raw_inputs: str = ""
    record_ids: List[str] = []
    content_mode: str = "auto"
    client_has_ext: bool = False
    note: str = ""
    category: str = "周会复盘"


class BatchAppendPayload(BaseModel):
    raw_inputs: str = ""
    record_ids: List[str] = []
    content_mode: str = ""
    client_has_ext: bool = False


class BatchUpdatePayload(BaseModel):
    name: str = ""
    note: Optional[str] = None
    category: Optional[str] = None
    pinned: Optional[bool] = None


class HistoryOrganizePayload(BaseModel):
    starred: Optional[bool] = None
    archive_category: Optional[str] = None
    archive_tags: Optional[List[str]] = None
    archive_note: Optional[str] = None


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
    batch_id: str = ""


class BatchRetryPayload(BaseModel):
    item_ids: List[str] = []
    client_has_ext: bool = False


def _is_batch_query_mkt_candidate(raw_q: str, content_mode: str = "auto") -> bool:
    s = (raw_q or "").strip()
    if not s or content_mode == "douyin_viral":
        return False
    u = extract_first_url(s)
    if u:
        try:
            if is_douyin_host(urlparse(u).hostname or ""):
                return False
        except Exception:
            pass
        return is_mkt_url(u)
    if re.search(r"douyin\.com|iesdouyin\.com", s, re.I):
        return False
    if re.fullmatch(r"\d{4,10}", s) or re.match(r"^\d{4,10}-\d{4,10}-", s):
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
        batches = load_batches()
        target_batch = next((b for b in batches if b.get("id") == batch_id), None)
        if not target_batch:
            return None
        target_item = next((it for it in (target_batch.get("items") or []) if it.get("item_id") == item_id), None)
        if not target_item:
            return None
        if job_id:
            target_item["job_id"] = job_id
        if record_id:
            rec = next((h for h in _load_history() if h.get("id") == record_id), None)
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
        save_batches(batches)
        return target_batch


def _maybe_auto_trigger_trend(batch_id: str) -> None:
    with _BATCH_LOCK:
        batches = load_batches()
        b = next((x for x in batches if x.get("id") == batch_id), None)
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
        batches = load_batches()
        b = next((x for x in batches if x.get("id") == batch_id), None)
        if not b:
            return
        it = next((i for i in (b.get("items") or []) if i.get("item_id") == item_id), None)
        if not it:
            return
        _apply_record_meta_to_batch_item(it, rec, cached_hit=cached_hit)
        b["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        save_batches(batches)
    _maybe_auto_trigger_trend(batch_id)


def _trigger_batch_trend_async(batch_id: str, force: bool = False) -> bool:
    with _BATCH_LOCK:
        batches = load_batches()
        b = next((x for x in batches if x.get("id") == batch_id), None)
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
        save_batches(batches)

    def _bg_trend() -> None:
        try:
            hist_map = {h.get("id"): _enrich_record_ids(h) for h in _load_history()}
            seen_r: Set[str] = set()
            recs: List[Dict[str, Any]] = []
            for rid in comp_ids:
                if rid in hist_map and rid not in seen_r:
                    seen_r.add(rid)
                    recs.append(hist_map[rid])
            if not recs:
                raise ValueError("未找到可用的已完成素材报告")
            cfg = _load_config()
            trend_obj = generate_batch_trend_report(batch_name, recs, cfg)
            with _BATCH_LOCK:
                batches2 = load_batches()
                b2 = next((x for x in batches2 if x.get("id") == batch_id), None)
                if b2 and b2.get("trend_generation_token") == gen_token:
                    b2["trend_status"] = "ready"
                    b2["trend_report"] = trend_obj
                    b2["trend_error"] = ""
                    b2["trend_generated_at"] = trend_obj.get("generated_at") or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    b2["trend_record_signature"] = sig
                    b2["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    save_batches(batches2)
        except Exception as exc:
            with _BATCH_LOCK:
                batches2 = load_batches()
                b2 = next((x for x in batches2 if x.get("id") == batch_id), None)
                if b2 and b2.get("trend_generation_token") == gen_token:
                    b2["trend_status"] = "error"
                    b2["trend_error"] = str(exc)
                    b2["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    save_batches(batches2)

    threading.Thread(target=_bg_trend, daemon=True, name=f"trend-{batch_id[-6:]}").start()
    return True


def _hydrate_batch_view(batch: Dict[str, Any], history_map: Dict[str, Dict[str, Any]], include_item_details: bool = True) -> tuple:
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

    for it in items:
        jid = str(it.get("job_id") or "")
        st_name = str(it.get("status") or "queued")
        if jid and st_name in ("queued", "processing"):
            jst = _JOB_QUEUE.get_public_state(jid)
            if jst:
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

        # Reconcile completed record details from history
        rec_id = str(it.get("record_id") or "")
        rec = history_map.get(rec_id) if rec_id else None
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
            if rec:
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
        completed_recs
        and batch.get("trend_status") == "ready"
        and batch.get("trend_record_signature")
        and batch.get("trend_record_signature") != comp_sig
    )
    thumbs = [
        ((r.get("media_info") or {}).get("frames") or [{}])[0].get("url")
        for r in completed_recs[:4]
    ]
    thumbs = [t for t in thumbs if t]

    created_s = str(batch.get("created_at") or "")
    out: Dict[str, Any] = {
        "id": batch["id"],
        "name": batch.get("name") or "未命名合集",
        "note": batch.get("note") or "",
        "category": batch.get("category") or "周会复盘",
        "pinned": bool(batch.get("pinned", False)),
        "month": created_s[:7] if len(created_s) >= 7 else "",
        "content_mode": batch.get("content_mode") or "auto",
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
        "dominant_trend_tag": ((batch.get("trend_report") or {}).get("dominant_trend_tag") or ""),
        "thumbs": thumbs,
    }
    if include_item_details:
        out["items"] = public_items
        out["local_stats"] = compute_local_batch_stats(completed_recs)
        out["trend_report"] = batch.get("trend_report")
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
            batches = load_batches()
            b = next((x for x in batches if x.get("id") == batch_id), None)
            if b:
                for it in b.get("items") or []:
                    iid = str(it.get("item_id") or "")
                    if iid in bound_map and not it.get("job_id") and it.get("status") == "queued":
                        it["job_id"] = bound_map[iid]
                save_batches(batches)


def _build_batch_items_from_inputs(
    batch_id: str,
    raw_inputs: str,
    record_ids: List[str],
    content_mode: str,
    client_has_ext: bool,
    existing_items: Optional[List[Dict[str, Any]]] = None,
) -> tuple:
    """Resolve batch inputs OUTSIDE _BATCH_LOCK and return (new_items, deferred_jobs) so caller saves before enqueueing."""
    history_map = {h.get("id"): _enrich_record_ids(h) for h in _load_history()}
    existing_rec_ids = {str(it.get("record_id") or "") for it in (existing_items or []) if it.get("record_id")}
    existing_queries = {str(it.get("raw_query") or "").strip().lower() for it in (existing_items or []) if it.get("raw_query")}
    new_items: List[Dict[str, Any]] = []
    deferred_jobs: List[Dict[str, Any]] = []

    # 1. Existing history records explicitly added to collection (strictly capped at 50 per submit to protect trend LLM context)
    for rid in (record_ids or [])[:50]:
        rid_s = str(rid or "").strip()
        if not rid_s or rid_s in existing_rec_ids or rid_s not in history_map:
            continue
        rec = history_map[rid_s]
        item: Dict[str, Any] = {
            "item_id": "bi_" + uuid.uuid4().hex[:8],
            "raw_query": str(rec.get("material_id") or rec.get("title") or rid_s),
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

    # 2. Raw pasted IDs / MKT URLs / Douyin links
    parsed_queries = parse_batch_inputs(raw_inputs)
    for q in parsed_queries:
        if q.lower() in existing_queries:
            continue
        item_id = "bi_" + uuid.uuid4().hex[:8]
        cached = _find_cached_history_record(
            query=q,
            content_mode=content_mode,
            resolve_short_douyin=True,
        )
        if cached is not None:
            cid = str(cached.get("id") or "")
            if cid and cid in existing_rec_ids:
                # Same underlying asset already in this collection (e.g. user pasted both 100003 and 200003!)
                continue
            item = {
                "item_id": item_id,
                "raw_query": q,
                "status": "completed",
                "cached_hit": True,
                "job_id": "",
                "record_id": cid,
                "title": cached.get("title") or q,
                "material_id": str(cached.get("material_id") or ""),
                "design_id": str(cached.get("design_id") or ""),
                "thumb_url": "",
                "error": "",
                "percent": 100,
                "stage": "已命中历史库秒调",
            }
            _apply_record_meta_to_batch_item(item, cached, cached_hit=True)
            if cid:
                existing_rec_ids.add(cid)
            existing_queries.add(q.lower())
            new_items.append(item)
            continue

        existing_queries.add(q.lower())
        if client_has_ext and _is_batch_query_mkt_candidate(q, content_mode=content_mode):
            new_items.append({
                "item_id": item_id,
                "raw_query": q,
                "status": "pending_ext",
                "cached_hit": False,
                "job_id": "",
                "record_id": "",
                "title": q,
                "material_id": q if re.fullmatch(r"\d{4,10}", q) else "",
                "design_id": "",
                "thumb_url": "",
                "error": "",
                "percent": 5,
                "stage": "等待 MKT 伴侣拉取原片…",
            })
        else:
            deferred_jobs.append({
                "item_id": item_id,
                "payload": {
                    "query": q,
                    "demo_mode": "",
                    "source_url": "",
                    "content_mode": content_mode,
                    "local_media_path": "",
                    "original_filename": "",
                    "batch_id": batch_id,
                    "batch_item_id": item_id,
                },
            })
            new_items.append({
                "item_id": item_id,
                "raw_query": q,
                "status": "queued",
                "cached_hit": False,
                "job_id": "",
                "record_id": "",
                "title": q,
                "material_id": q if re.fullmatch(r"\d{4,10}", q) else "",
                "design_id": "",
                "thumb_url": "",
                "error": "",
                "percent": 5,
                "stage": "已进入 4 路并发队列…",
            })

    return new_items, deferred_jobs


@app.post("/api/batches/precheck")
def precheck_batch_inputs(payload: BatchPrecheckPayload) -> JSONResponse:
    """Preview parsed IDs/links and automatically match against existing history records (zero AI calls)."""
    parsed = parse_batch_inputs(payload.raw_inputs)
    content_mode = (payload.content_mode or "auto").strip().lower()
    existing_rec_ids: Set[str] = set()
    existing_queries: Set[str] = set()
    if payload.batch_id.strip():
        with _BATCH_LOCK:
            b = next((x for x in load_batches() if x.get("id") == payload.batch_id.strip()), None)
            if b:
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
        cached = _find_cached_history_record(
            query=q,
            content_mode=content_mode,
            resolve_short_douyin=False,
        )
        if cached is not None:
            cid = str(cached.get("id") or "")
            if cid in existing_rec_ids or cid in seen_cached_ids:
                dup_cnt += 1
                items.append({
                    "raw_query": q,
                    "state": "duplicate",
                    "title": cached.get("title") or "同素材已存在",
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
def list_batches() -> JSONResponse:
    history_map = {h.get("id"): _enrich_record_ids(h) for h in _load_history()}
    auto_trend_ids: List[str] = []
    with _BATCH_LOCK:
        batches = load_batches()
        any_dirty = False
        out_list: List[Dict[str, Any]] = []
        for b in batches:
            pub, dirty, finished_now = _hydrate_batch_view(b, history_map, include_item_details=False)
            if dirty:
                any_dirty = True
            if finished_now:
                auto_trend_ids.append(b["id"])
            out_list.append(pub)
        if any_dirty:
            save_batches(batches)
    for bid in auto_trend_ids:
        _maybe_auto_trigger_trend(bid)
    # Keep pinned first, then newest updated_at descending
    pinned_list = [x for x in out_list if x.get("pinned")]
    normal_list = [x for x in out_list if not x.get("pinned")]
    pinned_list.sort(key=lambda x: str(x.get("updated_at") or x.get("created_at") or ""), reverse=True)
    normal_list.sort(key=lambda x: str(x.get("updated_at") or x.get("created_at") or ""), reverse=True)
    return JSONResponse({"items": pinned_list + normal_list})


@app.post("/api/batches")
def create_batch(payload: BatchCreatePayload) -> JSONResponse:
    content_mode = payload.content_mode.strip().lower() if payload.content_mode.strip().lower() in ("auto", "buying_ad", "douyin_viral") else "auto"
    batch_id = "batch_" + datetime.now().strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:6]
    name = (payload.name or "").strip()[:80] or default_batch_name()
    items, deferred_jobs = _build_batch_items_from_inputs(
        batch_id=batch_id,
        raw_inputs=payload.raw_inputs,
        record_ids=payload.record_ids,
        content_mode=content_mode,
        client_has_ext=payload.client_has_ext,
    )
    if not items:
        raise HTTPException(status_code=400, detail="请至少输入 1 个素材 ID、MKT 链接、抖音链接或勾选历史记录。")

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cat = (payload.category or "").strip()
    if cat not in BATCH_CATEGORIES:
        cat = "周会复盘"
    batch_obj: Dict[str, Any] = {
        "id": batch_id,
        "name": name,
        "note": (payload.note or "").strip()[:240],
        "category": cat,
        "pinned": False,
        "content_mode": content_mode,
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
        batches = load_batches()
        batches.insert(0, batch_obj)
        save_batches(batches)

    # Enqueue deferred background jobs strictly AFTER batch is persisted on disk!
    _enqueue_deferred_batch_jobs(batch_id, deferred_jobs)

    _maybe_auto_trigger_trend(batch_id)
    history_map = {h.get("id"): _enrich_record_ids(h) for h in _load_history()}
    with _BATCH_LOCK:
        batches = load_batches()
        saved_b = next((x for x in batches if x.get("id") == batch_id), batch_obj)
        pub, _, _ = _hydrate_batch_view(saved_b, history_map, include_item_details=True)
    return JSONResponse({"ok": True, "batch": pub})


@app.get("/api/batches/{batch_id}")
def get_batch_detail(batch_id: str) -> JSONResponse:
    history_map = {h.get("id"): _enrich_record_ids(h) for h in _load_history()}
    trigger_auto = False
    with _BATCH_LOCK:
        batches = load_batches()
        b = next((x for x in batches if x.get("id") == batch_id), None)
        if not b:
            raise HTTPException(status_code=404, detail="未找到该素材合集")
        pub, dirty, finished_now = _hydrate_batch_view(b, history_map, include_item_details=True)
        if dirty:
            save_batches(batches)
        if finished_now:
            trigger_auto = True
    if trigger_auto:
        _maybe_auto_trigger_trend(batch_id)
    return JSONResponse({"ok": True, "batch": pub})


@app.post("/api/batches/{batch_id}/items")
def append_batch_items(batch_id: str, payload: BatchAppendPayload) -> JSONResponse:
    # 1. Snapshot existing items & mode quickly under lock (never hold _BATCH_LOCK during external short-URL HTTP!)
    with _BATCH_LOCK:
        batches = load_batches()
        b = next((x for x in batches if x.get("id") == batch_id), None)
        if not b:
            raise HTTPException(status_code=404, detail="未找到该素材合集")
        mode = payload.content_mode.strip().lower() if payload.content_mode.strip().lower() in ("auto", "buying_ad", "douyin_viral") else (b.get("content_mode") or "auto")
        existing_snapshot = list(b.get("items") or [])

    # 2. Resolve inputs & caches outside _BATCH_LOCK
    added, deferred_jobs = _build_batch_items_from_inputs(
        batch_id=batch_id,
        raw_inputs=payload.raw_inputs,
        record_ids=payload.record_ids,
        content_mode=mode,
        client_has_ext=payload.client_has_ext,
        existing_items=existing_snapshot,
    )
    if not added:
        raise HTTPException(status_code=400, detail="没有可追加的新素材（可能均已在该合集中）。")

    # 3. Persist under lock with concurrent-dedup check, then enqueue deferred jobs AFTER save
    final_added: List[Dict[str, Any]] = []
    final_added_ids: Set[str] = set()
    with _BATCH_LOCK:
        batches = load_batches()
        b = next((x for x in batches if x.get("id") == batch_id), None)
        if not b:
            raise HTTPException(status_code=404, detail="未找到该素材合集")
        cur_items = list(b.get("items") or [])
        cur_rids = {str(it.get("record_id") or "") for it in cur_items if it.get("record_id")}
        cur_qs = {str(it.get("raw_query") or "").strip().lower() for it in cur_items if it.get("raw_query")}
        for it in added:
            rid_i = str(it.get("record_id") or "")
            q_i = str(it.get("raw_query") or "").strip().lower()
            if (rid_i and rid_i in cur_rids) or (q_i and q_i in cur_qs):
                continue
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
        save_batches(batches)

    filtered_deferred = [dj for dj in deferred_jobs if str(dj.get("item_id") or "") in final_added_ids]
    _enqueue_deferred_batch_jobs(batch_id, filtered_deferred)

    _maybe_auto_trigger_trend(batch_id)
    history_map = {h.get("id"): _enrich_record_ids(h) for h in _load_history()}
    with _BATCH_LOCK:
        batches = load_batches()
        b2 = next((x for x in batches if x.get("id") == batch_id), None)
        if not b2:
            raise HTTPException(status_code=404, detail="该素材合集已被删除")
        pub, _, _ = _hydrate_batch_view(b2, history_map, include_item_details=True)
    return JSONResponse({"ok": True, "added_count": len(final_added), "batch": pub})


@app.post("/api/batches/{batch_id}/items/{item_id}/bind")
def bind_batch_item(batch_id: str, item_id: str, payload: BatchItemBindPayload) -> JSONResponse:
    updated = _bind_batch_item_state(
        batch_id,
        item_id,
        job_id=payload.job_id.strip(),
        record_id=payload.record_id.strip(),
        status=payload.status.strip(),
        stage=payload.stage.strip(),
        error=payload.error.strip(),
        cached_hit=payload.cached_hit,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="未找到对应合集或素材条目")
    if payload.record_id.strip():
        _maybe_auto_trigger_trend(batch_id)
    return JSONResponse({"ok": True})


@app.patch("/api/batches/{batch_id}")
def update_batch_meta(batch_id: str, payload: BatchUpdatePayload) -> JSONResponse:
    with _BATCH_LOCK:
        batches = load_batches()
        b = next((x for x in batches if x.get("id") == batch_id), None)
        if not b:
            raise HTTPException(status_code=404, detail="未找到该素材合集")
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
        b["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        save_batches(batches)
    return JSONResponse({
        "ok": True,
        "id": batch_id,
        "name": b["name"],
        "category": b.get("category") or "周会复盘",
        "pinned": bool(b.get("pinned", False)),
    })


@app.patch("/api/history/{record_id}/organize")
def organize_history_record(record_id: str, payload: HistoryOrganizePayload) -> JSONResponse:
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
        return nxt

    updated = _update_history_entry(record_id, _updater)
    if not updated:
        raise HTTPException(status_code=404, detail="未找到该素材历史记录")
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
    })


@app.get("/api/library")
def get_asset_library() -> JSONResponse:
    """Unified permanent archive view: all analyzed good creatives + all review collections with auto-categorization."""
    history = [_enrich_record_ids(h) for h in _load_history()]
    history_map = {h.get("id"): h for h in history}

    with _BATCH_LOCK:
        raw_batches = load_batches()
        hydrated_batches: List[Dict[str, Any]] = []
        rec_to_batches: Dict[str, List[Dict[str, str]]] = {}
        for b in raw_batches:
            pub, _, _ = _hydrate_batch_view(b, history_map, include_item_details=False)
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

        assets.append({
            "id": rid,
            "title": rec.get("title") or rid,
            "material_id": str(rec.get("material_id") or ""),
            "design_id": str(rec.get("design_id") or ""),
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
    })


@app.delete("/api/batches/{batch_id}")
def delete_batch(batch_id: str) -> JSONResponse:
    with _BATCH_LOCK:
        batches = load_batches()
        target = next((x for x in batches if x.get("id") == batch_id), None)
        if not target:
            raise HTTPException(status_code=404, detail="未找到该素材合集")
        if target.get("pinned"):
            raise HTTPException(status_code=409, detail="该合集已置顶保护，请先取消置顶再删除")
        kept = [x for x in batches if x.get("id") != batch_id]
        save_batches(kept)
    return JSONResponse({"ok": True, "deleted_id": batch_id})


@app.delete("/api/batches/{batch_id}/items/{item_id}")
def delete_batch_item(batch_id: str, item_id: str) -> JSONResponse:
    with _BATCH_LOCK:
        batches = load_batches()
        b = next((x for x in batches if x.get("id") == batch_id), None)
        if not b:
            raise HTTPException(status_code=404, detail="未找到该素材合集")
        before = len(b.get("items") or [])
        b["items"] = [it for it in (b.get("items") or []) if it.get("item_id") != item_id]
        if len(b["items"]) == before:
            raise HTTPException(status_code=404, detail="未找到该条目")
        b["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        save_batches(batches)
    return JSONResponse({"ok": True})


@app.post("/api/batches/{batch_id}/retry-failed")
def retry_batch_failed_items(batch_id: str, payload: BatchRetryPayload) -> JSONResponse:
    target_ids = {str(x).strip() for x in (payload.item_ids or []) if str(x).strip()}
    # 1. Snapshot candidate failed items quickly under lock
    with _BATCH_LOCK:
        batches = load_batches()
        b = next((x for x in batches if x.get("id") == batch_id), None)
        if not b:
            raise HTTPException(status_code=404, detail="未找到该素材合集")
        content_mode = str(b.get("content_mode") or "auto")
        retry_candidates: List[tuple] = []
        for it in b.get("items") or []:
            if it.get("status") != "failed":
                continue
            iid = str(it.get("item_id") or "")
            if target_ids and iid not in target_ids:
                continue
            q = str(it.get("raw_query") or "").strip()
            if q:
                retry_candidates.append((iid, q))

    if not retry_candidates:
        raise HTTPException(status_code=400, detail="当前合集没有需要重试的未成功条目。")

    # 2. Pre-resolve cache hits (including external Douyin short-URL redirects) OUTSIDE _BATCH_LOCK
    cached_by_iid: Dict[str, Optional[Dict[str, Any]]] = {}
    for iid, q in retry_candidates:
        cached_by_iid[iid] = _find_cached_history_record(
            query=q,
            content_mode=content_mode,
            resolve_short_douyin=True,
        )

    # 3. Update state & save under lock, then submit deferred jobs AFTER saving
    retried = 0
    deferred_jobs: List[Dict[str, Any]] = []
    with _BATCH_LOCK:
        batches = load_batches()
        b = next((x for x in batches if x.get("id") == batch_id), None)
        if not b:
            raise HTTPException(status_code=404, detail="未找到该素材合集")
        for it in b.get("items") or []:
            iid = str(it.get("item_id") or "")
            if it.get("status") != "failed" or iid not in cached_by_iid:
                continue
            q = str(it.get("raw_query") or "").strip()
            if not q:
                continue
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
            if payload.client_has_ext and _is_batch_query_mkt_candidate(q, content_mode=content_mode):
                it["status"] = "pending_ext"
                it["stage"] = "等待 MKT 伴侣拉取原片…"
            else:
                it["status"] = "queued"
                it["stage"] = "已重新进入 4 路并发队列…"
                deferred_jobs.append({
                    "item_id": iid,
                    "payload": {
                        "query": q,
                        "demo_mode": "",
                        "source_url": "",
                        "content_mode": content_mode,
                        "local_media_path": "",
                        "original_filename": "",
                        "batch_id": batch_id,
                        "batch_item_id": iid,
                    },
                })

        if retried == 0:
            raise HTTPException(status_code=400, detail="当前合集没有需要重试的未成功条目。")
        b["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        save_batches(batches)

    _enqueue_deferred_batch_jobs(batch_id, deferred_jobs)
    _maybe_auto_trigger_trend(batch_id)
    history_map = {h.get("id"): _enrich_record_ids(h) for h in _load_history()}
    with _BATCH_LOCK:
        batches = load_batches()
        b2 = next((x for x in batches if x.get("id") == batch_id), None)
        if not b2:
            raise HTTPException(status_code=404, detail="该素材合集已被删除")
        pub, _, _ = _hydrate_batch_view(b2, history_map, include_item_details=True)
    return JSONResponse({"ok": True, "retried_count": retried, "batch": pub})


def _clean_csv_cell(v: Any) -> str:
    """Scrub CR/LF/TAB and neutralize Excel/Feishu CSV formula injection (=, +, -, @)."""
    s = re.sub(r"[\r\n\t]+", " ", str(v or "")).strip()
    if s and s[0] in ("=", "+", "-", "@"):
        s = "'" + s
    return s


def _clean_material_title_for_table(raw_title: str, fallback: str = "") -> str:
    """Strip one or more stacked leading numeric IDs (e.g. '100001-200001-仙侠示例') without stripping 4-digit years (1998-2099)."""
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
def export_batch_weekly_csv(batch_id: str) -> Response:
    """Export exact 3-column CSV (UTF-8 BOM for Excel & Feishu Sheets): 设计ID | 素材名 | 素材节奏逻辑."""
    history_map = {h.get("id"): _enrich_record_ids(h) for h in _load_history()}
    with _BATCH_LOCK:
        batches = load_batches()
        b = next((x for x in batches if x.get("id") == batch_id), None)
        if not b:
            raise HTTPException(status_code=404, detail="未找到该素材合集")
        pub, _, _ = _hydrate_batch_view(b, history_map, include_item_details=True)

    weekly_map = ((pub.get("trend_report") or {}).get("material_weekly_briefs") or {})
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["设计ID", "素材名", "素材节奏逻辑"])
    for it in pub.get("items") or []:
        if it.get("status") != "completed":
            continue
        rid = str(it.get("record_id") or "").strip()
        did = str(it.get("design_id") or "").strip()
        mid = str(it.get("material_id") or "").strip()
        col_id = _clean_csv_cell(did or mid or str(it.get("raw_query") or ""))
        raw_title = str(it.get("title") or it.get("raw_query") or "")
        clean_name = _clean_csv_cell(_clean_material_title_for_table(raw_title, col_id))
        rec = history_map.get(rid) or {}
        rep = rec.get("report") or {}
        core = rep.get("core_logic") or {}
        fallback_logic = str(core.get("overall_flow") or it.get("flow_preview") or it.get("hook_preview") or "").strip()
        # Lookup record_id / material_id BEFORE design_id so multi-video same-design-ID items don't collide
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
def trigger_batch_trend(batch_id: str, payload: BatchTrendPayload) -> JSONResponse:
    started = _trigger_batch_trend_async(batch_id, force=payload.force)
    if not started:
        raise HTTPException(status_code=400, detail="该合集暂无已完成的素材报告，暂无法生成趋势洞察。")
    history_map = {h.get("id"): _enrich_record_ids(h) for h in _load_history()}
    with _BATCH_LOCK:
        batches = load_batches()
        b = next((x for x in batches if x.get("id") == batch_id), None)
        if not b:
            raise HTTPException(status_code=404, detail="未找到该素材合集")
        pub, _, _ = _hydrate_batch_view(b, history_map, include_item_details=True)
    return JSONResponse({"ok": True, "batch": pub})
