from __future__ import annotations

import html as html_lib
import http.cookiejar
import ipaddress
import json
import os
import queue
import re
import socket
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urljoin, urlparse

import httpx

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
STORAGE_FILE = DATA_DIR / "storage_state.json"
STATE_FILE = DATA_DIR / "browser_state.json"
MAX_DOWNLOAD_BYTES = 200 * 1024 * 1024  # 200 MB download safety cap
MAX_HTML_BYTES = 5 * 1024 * 1024  # 5 MB HTML safety cap

LOGIN_URLS = {
    "mkt": "https://mkt.example.com/welcome",
    "zeus": "https://zeus.example.com/#/login",
    "douyin": "https://www.douyin.com/",
}

_LOGIN_THREAD: Optional[threading.Thread] = None
_LOGIN_STOP = threading.Event()
_LOGIN_CMD_Q: "queue.Queue[str]" = queue.Queue()
_LOGIN_SITE: Optional[str] = None
_LOGIN_ERROR: Optional[str] = None
_STATE_LOCK = threading.Lock()


def _atomic_write_json_file(path: Path, obj: Any, mode: Optional[int] = None) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    content = json.dumps(obj, ensure_ascii=False, indent=2)
    fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode if mode is not None else 0o644)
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
            if os.name == "nt":
                try:
                    user = os.environ.get("USERNAME") or ""
                    if user:
                        subprocess.run(
                            ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:(R,W)"],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            timeout=5,
                        )
                except Exception:
                    pass
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _load_state() -> Dict[str, Any]:
    with _STATE_LOCK:
        if STATE_FILE.exists():
            try:
                return json.loads(STATE_FILE.read_text(encoding="utf-8"))
            except Exception:
                pass
    return {
        "mkt_logged_in": False,
        "zeus_logged_in": False,
        "douyin_logged_in": False,
        "last_mkt_login": None,
        "last_zeus_login": None,
        "last_douyin_login": None,
    }


def _save_state(st: Dict[str, Any]) -> None:
    with _STATE_LOCK:
        _atomic_write_json_file(STATE_FILE, st)


def _load_storage_dict_locked() -> Dict[str, Any]:
    if not STORAGE_FILE.exists():
        return {"cookies": [], "origins": []}
    for attempt in range(5):
        try:
            data = json.loads(STORAGE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
            return {"cookies": [], "origins": []}
        except PermissionError:
            time.sleep(0.05 * (2 ** attempt))
        except Exception:
            break
    return {"cookies": [], "origins": []}


def _cookie_belongs_to_site(domain: str, site: str) -> bool:
    d = (domain or "").strip().lower().lstrip(".")
    if site == "mkt":
        return d == "mkt.example.com" or d.endswith(".mkt.example.com")
    if site == "zeus":
        return d == "zeus.example.com" or d.endswith(".example.com") or d == "example.com"
    if site == "douyin":
        return d in ("douyin.com", "iesdouyin.com") or d.endswith(".douyin.com") or d.endswith(".iesdouyin.com")
    return False


def _merge_and_save_storage(new_state: Dict[str, Any], active_sites: Optional[List[str]] = None) -> Dict[str, Any]:
    """Merge Playwright storage_state atomically under lock, replacing cookies for actively logged sites so logged-out cookies are removed."""
    with _STATE_LOCK:
        existing = _load_storage_dict_locked()
        sites = [s for s in (active_sites or []) if s in ("mkt", "zeus", "douyin")]

        cookie_map: Dict[tuple, Dict[str, Any]] = {}
        for c in existing.get("cookies") or []:
            dom = str(c.get("domain") or "")
            if sites and any(_cookie_belongs_to_site(dom, s) for s in sites):
                continue
            cookie_map[(c.get("domain"), c.get("path"), c.get("name"))] = c
        for c in new_state.get("cookies") or []:
            cookie_map[(c.get("domain"), c.get("path"), c.get("name"))] = c

        origin_map: Dict[str, Dict[str, Any]] = {}
        for o in existing.get("origins") or []:
            if o.get("origin"):
                origin_map[o["origin"]] = o
        for o in new_state.get("origins") or []:
            if o.get("origin"):
                origin_map[o["origin"]] = o

        merged = {
            "cookies": list(cookie_map.values()),
            "origins": list(origin_map.values()),
        }
        _atomic_write_json_file(STORAGE_FILE, merged, mode=0o600)
        return merged


def _build_httpx_cookies(domain_filter: Optional[str] = None, raw_cookies: Optional[List[Dict[str, Any]]] = None) -> httpx.Cookies:
    jar = httpx.Cookies()
    if raw_cookies is None:
        with _STATE_LOCK:
            st = _load_storage_dict_locked()
            raw_cookies = list(st.get("cookies") or [])
    now = time.time()
    for c in raw_cookies or []:
        try:
            name = str(c.get("name") or "")
            if not name:
                continue
            raw_dom = str(c.get("domain") or "")
            dom = raw_dom.lstrip(".")
            if domain_filter and domain_filter not in dom:
                continue
            exp_raw = c.get("expires")
            expires: Optional[int] = None
            if exp_raw is not None:
                try:
                    exp_f = float(exp_raw)
                    if exp_f > 0:
                        if exp_f < now:
                            continue  # Skip expired cookies
                        expires = int(exp_f)
                except (TypeError, ValueError):
                    pass
            ck = http.cookiejar.Cookie(
                version=0,
                name=name,
                value=str(c.get("value") or ""),
                port=None,
                port_specified=False,
                domain=raw_dom or dom,
                domain_specified=bool(raw_dom or dom),
                domain_initial_dot=raw_dom.startswith("."),
                path=str(c.get("path") or "/"),
                path_specified=True,
                secure=bool(c.get("secure", False)),
                expires=expires,
                discard=expires is None,
                comment=None,
                comment_url=None,
                rest={},
                rfc2109=False,
            )
            jar.jar.set_cookie(ck)
        except Exception:
            continue
    return jar


def _is_mkt_host_strict(host: str) -> bool:
    h = (host or "").strip().lower().rstrip(".")
    return h == "mkt.example.com" or h.endswith(".mkt.example.com")


def _is_blocked_ip_local(ip_obj: Any) -> bool:
    if (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    ):
        return True
    v4_mapped = getattr(ip_obj, "ipv4_mapped", None)
    if v4_mapped is not None and _is_blocked_ip_local(v4_mapped):
        return True
    return False


def _validate_mkt_or_public_url(url: str, *, allow_mkt: bool = True) -> Tuple[bool, str]:
    try:
        parsed = urlparse((url or "").strip())
    except Exception:
        return False, "无效的下载地址"
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").strip().lower()
    if scheme not in ("http", "https") or not host:
        return False, "仅允许 http/https 地址"
    if allow_mkt and _is_mkt_host_strict(host):
        if scheme != "https":
            return False, "MKT 地址仅允许使用 HTTPS 协议"
        return True, ""
    if host in ("localhost", "127.0.0.1", "::1") or host.endswith(".local") or host.endswith(".internal"):
        return False, "安全拦截：禁止抓取本机或内网域名"
    try:
        ip_obj = ipaddress.ip_address(host.strip("[]"))
        if _is_blocked_ip_local(ip_obj):
            return False, "安全拦截：禁止抓取私网/回环 IP 地址"
        return True, ""
    except ValueError:
        pass
    port = parsed.port or (443 if scheme == "https" else 80)
    try:
        addr_infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        return False, f"无法解析目标域名：{host}"
    if not addr_infos:
        return False, f"未解析到目标域名 IP：{host}"
    for _f, _t, _p, _c, sockaddr in addr_infos:
        try:
            ip_obj = ipaddress.ip_address(sockaddr[0])
            if _is_blocked_ip_local(ip_obj):
                return False, "安全拦截：目标域名解析到私网/回环地址"
        except ValueError:
            return False, "目标地址解析结果无效"
    return True, ""


def _read_limited_html(resp: httpx.Response, max_bytes: int = MAX_HTML_BYTES) -> str:
    chunks: List[bytes] = []
    total = 0
    for chunk in resp.iter_bytes(65536):
        total += len(chunk)
        if total > max_bytes:
            chunks.append(chunk[: max(0, max_bytes - (total - len(chunk)))])
            break
        chunks.append(chunk)
    return b"".join(chunks).decode("utf-8", errors="ignore")


def _stream_download_validated(
    url: str,
    dest_path: Path,
    *,
    jar: Optional[httpx.Cookies] = None,
    headers: Optional[Dict[str, str]] = None,
    max_bytes: int = MAX_DOWNLOAD_BYTES,
    min_bytes: int = 4096,
    allow_mkt: bool = True,
    timeout: float = 50.0,
) -> Dict[str, Any]:
    cur_url = url
    base_headers = dict(headers or {})
    base_headers.pop("Cookie", None)
    base_headers.pop("cookie", None)
    try:
        with httpx.Client(cookies=jar, follow_redirects=False, timeout=timeout) as client:
            for _hop in range(6):
                ok_u, reason = _validate_mkt_or_public_url(cur_url, allow_mkt=allow_mkt)
                if not ok_u:
                    return {"ok": False, "reason": reason}
                with client.stream("GET", cur_url, headers=base_headers) as resp:
                    if resp.status_code in (301, 302, 303, 307, 308):
                        loc = (resp.headers.get("location") or "").strip()
                        if not loc:
                            return {"ok": False, "reason": "下载重定向缺少目标地址"}
                        cur_url = urljoin(str(resp.url), loc)
                        continue
                    if resp.status_code >= 400:
                        return {"ok": False, "reason": f"视频下载返回 HTTP {resp.status_code}"}
                    ctype = (resp.headers.get("content-type") or "").lower()
                    if "text/html" in ctype:
                        return {"ok": False, "reason": "目标地址返回 HTML 页面而非视频流"}
                    clen_raw = (resp.headers.get("content-length") or "").strip()
                    if clen_raw.isdigit() and int(clen_raw) > max_bytes:
                        return {"ok": False, "reason": f"视频超过 {max_bytes // (1024 * 1024)}MB 限制"}
                    total = 0
                    with dest_path.open("wb") as f:
                        for chunk in resp.iter_bytes(65536):
                            total += len(chunk)
                            if total > max_bytes:
                                f.close()
                                dest_path.unlink(missing_ok=True)
                                return {"ok": False, "reason": f"视频超过 {max_bytes // (1024 * 1024)}MB 限制"}
                            f.write(chunk)
                    if total < min_bytes:
                        dest_path.unlink(missing_ok=True)
                        return {"ok": False, "reason": "返回文件内容过小，非有效视频"}
                    return {"ok": True, "path": str(dest_path), "bytes": total, "content_type": ctype, "final_url": str(resp.url)}
        return {"ok": False, "reason": "视频下载重定向次数过多"}
    except Exception as exc:
        dest_path.unlink(missing_ok=True)
        return {"ok": False, "reason": f"视频流下载失败：{exc}"}


def _list_chrome_pids() -> set:
    try:
        out = subprocess.check_output(["pgrep", "-x", "Google Chrome"], text=True, timeout=2)
        return {int(x) for x in out.split() if x.strip().isdigit()}
    except Exception:
        return set()


def _bring_chrome_front(target_pid: Optional[int] = None) -> None:
    """Bring the exact Playwright-launched Chrome window to the very front on macOS."""
    try:
        if target_pid:
            subprocess.run(
                [
                    "osascript",
                    "-e",
                    f'tell application "System Events" to set frontmost of (first process whose unix id is {target_pid}) to true',
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2,
            )
            return
        subprocess.run(
            ["osascript", "-e", 'tell application "Google Chrome" to activate'],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2,
        )
    except Exception:
        pass


def _launch_kwargs(headless: bool) -> Dict[str, Any]:
    kwargs: Dict[str, Any] = {
        "headless": headless,
        "args": ["--disable-blink-features=AutomationControlled"],
    }
    if (
        Path("/Applications/Google Chrome.app").exists()
        or Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe").exists()
        or Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe").exists()
    ):
        kwargs["channel"] = "chrome"
    return kwargs


def _context_kwargs() -> Dict[str, Any]:
    kwargs: Dict[str, Any] = {
        "viewport": {"width": 1280, "height": 820},
        "locale": "zh-CN",
        "user_agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        ),
    }
    with _STATE_LOCK:
        if STORAGE_FILE.exists():
            kwargs["storage_state"] = _load_storage_dict_locked()
    return kwargs


def get_browser_status() -> Dict[str, Any]:
    st = _load_state()
    alive = _LOGIN_THREAD is not None and _LOGIN_THREAD.is_alive()
    st["login_window_open"] = alive
    st["login_window_site"] = _LOGIN_SITE if alive else None
    st["login_error"] = _LOGIN_ERROR
    st["storage_exists"] = STORAGE_FILE.exists()
    return st


def start_login_window(site: str) -> Dict[str, Any]:
    """Open a lock-free visible Chrome login window (or open a new tab if already open) and bring it to front."""
    global _LOGIN_THREAD, _LOGIN_SITE, _LOGIN_ERROR
    if site not in LOGIN_URLS:
        return {"ok": False, "error": f"不支持的站点：{site}"}

    _LOGIN_ERROR = None

    # If a login browser is already open, simply open a tab to the new site & bring to front!
    if _LOGIN_THREAD is not None and _LOGIN_THREAD.is_alive():
        _LOGIN_SITE = site
        _LOGIN_CMD_Q.put(site)
        _bring_chrome_front()
        label = "公司 MKT 后台" if site == "mkt" else ("公司宙斯后台" if site == "zeus" else "抖音登录页")
        return {
            "ok": True,
            "site": site,
            "message": f"已在弹出的 Chrome 窗口为你切换到{label}并置顶，请完成登录（登录成功后顶部标签会自动变绿）。",
        }

    _LOGIN_STOP.clear()
    # Clear leftover queued commands
    while not _LOGIN_CMD_Q.empty():
        try:
            _LOGIN_CMD_Q.get_nowait()
        except Exception:
            break
    _LOGIN_SITE = site

    def _worker() -> None:
        global _LOGIN_SITE, _LOGIN_ERROR
        try:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as p:
                before_pids = _list_chrome_pids()
                browser = p.chromium.launch(**_launch_kwargs(headless=False))
                new_pids = _list_chrome_pids() - before_pids
                chrome_pid = max(new_pids) if new_pids else None
                ctx = browser.new_context(**_context_kwargs())
                page = ctx.new_page()
                try:
                    page.goto(LOGIN_URLS[site], wait_until="domcontentloaded", timeout=25000)
                except Exception:
                    pass
                try:
                    page.bring_to_front()
                except Exception:
                    pass
                _bring_chrome_front(chrome_pid)

                deadline = time.time() + 360
                last_snap = 0.0

                while not _LOGIN_STOP.is_set() and time.time() < deadline:
                    if not browser.is_connected() or len(ctx.pages) == 0:
                        break

                    # Handle requests to open another login tab (e.g. clicking Douyin while MKT window is open)
                    try:
                        next_site = _LOGIN_CMD_Q.get_nowait()
                        if next_site in LOGIN_URLS:
                            new_p = ctx.new_page()
                            try:
                                new_p.goto(LOGIN_URLS[next_site], wait_until="domcontentloaded", timeout=25000)
                                new_p.bring_to_front()
                            except Exception:
                                pass
                            _bring_chrome_front(chrome_pid)
                    except queue.Empty:
                        pass

                    # Periodically snapshot cookies & detect login completion automatically
                    now = time.time()
                    if now - last_snap >= 1.2:
                        last_snap = now
                        try:
                            raw_st = ctx.storage_state()
                            open_sites: List[str] = []
                            for pg in ctx.pages:
                                pu = (pg.url or "").lower()
                                ph = (urlparse(pg.url or "").hostname or "").strip().lower().rstrip(".")
                                if (ph == "mkt.example.com" or ph.endswith(".mkt.example.com")) and "mkt" not in open_sites:
                                    open_sites.append("mkt")
                                if ph == "zeus.example.com" and "zeus" not in open_sites:
                                    open_sites.append("zeus")
                                if ("douyin.com" in pu or "iesdouyin.com" in pu) and "douyin" not in open_sites:
                                    open_sites.append("douyin")
                            merged = _merge_and_save_storage(raw_st, active_sites=open_sites)
                            cookies = merged.get("cookies") or []
                            st = _load_state()
                            ts_str = time.strftime("%Y-%m-%d %H:%M:%S")

                            has_zeus_jwt = False
                            for orig in merged.get("origins") or []:
                                if str(orig.get("origin") or "").rstrip("/").lower() == "https://zeus.example.com":
                                    for item in orig.get("localStorage") or []:
                                        if item.get("name") == "jwt" and str(item.get("value") or "").strip():
                                            has_zeus_jwt = True
                                            break
                            has_zeus_cookie = any(
                                "example.com" in str(c.get("domain") or "").lower() and str(c.get("value") or "").strip()
                                for c in cookies
                            )

                            # Detect MKT / Zeus login from open pages & Zeus localStorage jwt (never log jwt!)
                            for pg in ctx.pages:
                                u = (pg.url or "").lower()
                                ph = (urlparse(pg.url or "").hostname or "").strip().lower().rstrip(".")
                                if ph == "mkt.example.com" and "/welcome" not in u and "/sso" not in u:
                                    st["mkt_logged_in"] = True
                                    st["last_mkt_login"] = ts_str
                                if ph == "zeus.example.com" and "#/login" not in u and "/login" not in u and (has_zeus_jwt or has_zeus_cookie):
                                    st["zeus_logged_in"] = True
                                    st["last_zeus_login"] = ts_str

                            if has_zeus_jwt:
                                st["zeus_logged_in"] = True
                                st["last_zeus_login"] = ts_str

                            # Detect Douyin login via authenticated session cookies
                            dy_names = {c.get("name") for c in cookies if "douyin.com" in (c.get("domain") or "")}
                            if dy_names.intersection({"sessionid", "sessionid_ss", "sid_guard", "uid_tt", "LOGIN_STATUS"}):
                                st["douyin_logged_in"] = True
                                st["last_douyin_login"] = ts_str

                            _save_state(st)
                        except Exception:
                            pass

                    time.sleep(0.35)

                # Final snapshot before clean shutdown
                try:
                    if browser.is_connected():
                        open_sites = []
                        for pg in ctx.pages:
                            pu = (pg.url or "").lower()
                            ph = (urlparse(pg.url or "").hostname or "").strip().lower().rstrip(".")
                            if (ph == "mkt.example.com" or ph.endswith(".mkt.example.com")) and "mkt" not in open_sites:
                                open_sites.append("mkt")
                            if ph == "zeus.example.com" and "zeus" not in open_sites:
                                open_sites.append("zeus")
                            if ("douyin.com" in pu or "iesdouyin.com" in pu) and "douyin" not in open_sites:
                                open_sites.append("douyin")
                        _merge_and_save_storage(ctx.storage_state(), active_sites=open_sites)
                except Exception:
                    pass
                try:
                    browser.close()
                except Exception:
                    pass
        except Exception as exc:
            _LOGIN_ERROR = str(exc)
            print(f"[browser_fetcher] login error: {exc}")
        finally:
            _LOGIN_SITE = None

    t = threading.Thread(target=_worker, daemon=True)
    _LOGIN_THREAD = t
    t.start()

    if site == "mkt":
        label = "公司 MKT 后台（请点「企业 SSO 一键登录」）"
    elif site == "zeus":
        label = "公司宙斯后台（请在页面完成 zeus.example.com 登录）"
    else:
        label = "抖音网页版（请点右上角登录并扫码）"
    return {
        "ok": True,
        "site": site,
        "message": f"正在弹出并置顶本机 Chrome 打开{label}。登录成功后顶部标签会自动变绿，关掉弹窗或点「我已登录完成」即可自动拉片抽帧！",
    }


def finish_login_window() -> Dict[str, Any]:
    global _LOGIN_THREAD
    _LOGIN_STOP.set()
    if _LOGIN_THREAD is not None and _LOGIN_THREAD.is_alive():
        _LOGIN_THREAD.join(timeout=6)
    return {"ok": True, "status": get_browser_status()}


def _extract_video_url_from_html(html: str, base_url: str) -> Optional[str]:
    """If an authenticated MKT vshow page returns an HTML video player, extract the real mp4 URL."""
    patterns = [
        r'<video[^>]+src=["\']([^"\']+)["\']',
        r'<source[^>]+src=["\']([^"\']+)["\']',
        r'(https?://[^\s"\'<>]+\.mp4(?:\?[^\s"\'<>]*)?)',
        r'["\'](/[^"\']+\.mp4(?:\?[^"\']*)?)["\']',
    ]
    for pat in patterns:
        m = re.search(pat, html, flags=re.I)
        if m:
            candidate = m.group(1)
            if "/material/vshow/" not in candidate:
                return urljoin(base_url, candidate)
    return None


def fetch_mkt_video(mkt_url: str, dest_path: Path, manual_cookie: str = "") -> Dict[str, Any]:
    """Fast, lock-free MKT video fetcher using storage_state.json cookies via httpx (with ephemeral headless fallback if vshow is JS-rendered)."""
    # Enforce HTTPS for MKT hosts so Secure session cookies are never exposed over plaintext HTTP
    parsed_in = urlparse((mkt_url or "").strip())
    if _is_mkt_host_strict(parsed_in.hostname or "") and (parsed_in.scheme or "").lower() == "http":
        mkt_url = parsed_in._replace(scheme="https").geturl()

    ok_first, first_reason = _validate_mkt_or_public_url(mkt_url, allow_mkt=True)
    if not ok_first:
        return {"ok": False, "reason": first_reason}

    jar = _build_httpx_cookies()
    base_headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        ),
        "Referer": "https://mkt.example.com/",
    }

    if len(jar) == 0 and not manual_cookie.strip():
        return {
            "ok": False,
            "auth_required": True,
            "reason": "尚未保存 MKT 登录态（请点击「一键弹窗登录 MKT」完成 OA 登录后再分析）。",
        }

    try:
        cur_url = mkt_url
        with httpx.Client(cookies=jar, follow_redirects=False, timeout=45.0) as client:
            for _hop in range(6):
                ok_hop, hop_reason = _validate_mkt_or_public_url(cur_url, allow_mkt=True)
                if not ok_hop:
                    return {"ok": False, "reason": hop_reason}
                hop_headers = dict(base_headers)
                # Never leak legacy manual_cookie to non-MKT 2nd-hop domains or plaintext HTTP
                p_hop = urlparse(cur_url)
                if (
                    manual_cookie.strip()
                    and (p_hop.scheme or "").lower() == "https"
                    and _is_mkt_host_strict(p_hop.hostname or "")
                ):
                    hop_headers["Cookie"] = manual_cookie.strip()

                with client.stream("GET", cur_url, headers=hop_headers) as resp:
                    final_url = str(resp.url)
                    if resp.status_code in (301, 302, 303, 307, 308):
                        loc = (resp.headers.get("location") or "").strip()
                        if not loc:
                            return {"ok": False, "reason": "MKT 重定向缺少目标地址"}
                        next_u = urljoin(final_url, loc)
                        p_next = urlparse(next_u)
                        if _is_mkt_host_strict(p_next.hostname or "") and (p_next.scheme or "").lower() == "http":
                            next_u = p_next._replace(scheme="https").geturl()
                        if "/welcome" in next_u or "/sso" in next_u or "login" in next_u.lower():
                            st = _load_state()
                            st["mkt_logged_in"] = False
                            _save_state(st)
                            return {
                                "ok": False,
                                "auth_required": True,
                                "reason": "MKT 登录态未生效或已过期（请求被重定向回 Market 登录页）。请点「登录 MKT」确认进入后台首页后再试。",
                            }
                        cur_url = next_u
                        continue

                    ctype = (resp.headers.get("content-type") or "").lower()
                    if resp.status_code >= 400:
                        return {"ok": False, "reason": f"MKT 返回 HTTP {resp.status_code}"}

                    if "/welcome" in final_url or "/sso" in final_url or "login" in final_url.lower():
                        st = _load_state()
                        st["mkt_logged_in"] = False
                        _save_state(st)
                        return {
                            "ok": False,
                            "auth_required": True,
                            "reason": "MKT 登录态未生效或已过期（请求被重定向回 Market 登录页）。请点「登录 MKT」确认进入后台首页后再试。",
                        }

                    # Case A: Direct video/binary stream
                    if "text/html" not in ctype:
                        clen_raw = (resp.headers.get("content-length") or "").strip()
                        if clen_raw.isdigit() and int(clen_raw) > MAX_DOWNLOAD_BYTES:
                            return {"ok": False, "reason": f"MKT 视频超过 {MAX_DOWNLOAD_BYTES // (1024 * 1024)}MB 限制"}
                        total = 0
                        with dest_path.open("wb") as f:
                            for chunk in resp.iter_bytes(65536):
                                total += len(chunk)
                                if total > MAX_DOWNLOAD_BYTES:
                                    f.close()
                                    dest_path.unlink(missing_ok=True)
                                    return {"ok": False, "reason": f"MKT 视频超过 {MAX_DOWNLOAD_BYTES // (1024 * 1024)}MB 限制"}
                                f.write(chunk)
                        if total < 4096:
                            dest_path.unlink(missing_ok=True)
                            return {"ok": False, "reason": "MKT 返回文件内容过小，非有效视频"}
                        st = _load_state()
                        st["mkt_logged_in"] = True
                        _save_state(st)
                        return {"ok": True, "path": str(dest_path), "bytes": total, "content_type": ctype}

                    # Case B: Authenticated HTML player page (`vshow` wrapper!) -> extract real video src!
                    html = _read_limited_html(resp, MAX_HTML_BYTES)
                    if "Market广告后台" in html and ("密码登录" in html or "一键登录" in html):
                        st = _load_state()
                        st["mkt_logged_in"] = False
                        _save_state(st)
                        return {
                            "ok": False,
                            "auth_required": True,
                            "reason": "MKT 登录态未生效（页面仍是登录框），请点「登录 MKT」点完「企业 SSO 一键登录」看到后台首页后再点分析。",
                        }

                    inner_mp4 = _extract_video_url_from_html(html, final_url)
                    if inner_mp4:
                        dl2 = _stream_download_validated(
                            inner_mp4,
                            dest_path,
                            jar=jar,
                            headers=base_headers,
                            max_bytes=MAX_DOWNLOAD_BYTES,
                            min_bytes=4096,
                            allow_mkt=True,
                            timeout=45.0,
                        )
                        if dl2.get("ok"):
                            st = _load_state()
                            st["mkt_logged_in"] = True
                            _save_state(st)
                            return {"ok": True, "path": str(dest_path), "bytes": dl2["bytes"], "via": "html_video_src"}
                    break
    except Exception as exc:
        dest_path.unlink(missing_ok=True)
        return {"ok": False, "reason": f"直拉 MKT 请求失败：{exc}"}

    # Case C: JS-rendered vshow player page -> lock-free ephemeral headless Chrome using storage_state.json
    return _fetch_mkt_via_ephemeral_chrome(mkt_url, dest_path)


def _build_mkt_search_urls(raw_query: str) -> Dict[str, Any]:
    q = (raw_query or "").strip()
    base = "https://mkt.example.com/file/video_list"

    def _make(name: str = "", did: str = "", vid: str = "") -> str:
        return (
            f"{base}?name={quote(name)}&id={quote(did)}&video_id={quote(vid)}"
            "&size=&duration=&strdate=&enddate=&page_count=25&is_like="
        )

    if re.match(r"^https?://market\.shouyou\.xy\.com/file/video_list", q, re.I):
        m_id = re.search(r"[?&]id=(\d+)", q)
        m_vid = re.search(r"[?&]video_id=(\d+)", q)
        return {
            "urls": [q],
            "preferred_vid": m_vid.group(1) if m_vid else "",
            "design_id": m_id.group(1) if m_id else "",
        }

    m_pair = re.match(r"^(\d{5,8})-(\d{5,8})-(.+)$", q)
    if m_pair:
        return {
            "urls": [_make(did=m_pair.group(2)), _make(vid=m_pair.group(1))],
            "preferred_vid": m_pair.group(1),
            "design_id": m_pair.group(2),
        }

    m_digits = re.match(r"^(\d{4,10})$", q)
    if m_digits:
        num = m_digits.group(1)
        return {
            "urls": [_make(did=num), _make(vid=num)],
            "preferred_vid": num,
            "design_id": num,
        }

    return {
        "urls": [_make(name=q)],
        "preferred_vid": "",
        "design_id": "",
    }


def _extract_mkt_candidates_from_list_html(html_text: str, base_url: str, preferred_vid: str = "") -> List[str]:
    clean = html_lib.unescape(html_text or "")
    scored: List[tuple] = []
    seen: set = set()

    def _add(raw_u: str, prio: int) -> None:
        u = (raw_u or "").strip()
        if not u or u.startswith(("javascript:", "#")):
            return
        full = urljoin(base_url, u)
        if not full.lower().startswith(("http://", "https://")) or full in seen:
            return
        seen.add(full)
        bonus = 30 if (preferred_vid and re.search(rf"(?:^|/|_|-)({re.escape(preferred_vid)})(?:-|_|\.|/|$)", full)) else 0
        scored.append((prio + bonus, full))

    for m in re.finditer(r"(?:https?://market\.shouyou\.xy\.com)?/material/vshow/[^\"'<>\\\s)]+?\.mp4(?:\?[^\"'<>\\\s)]*)?", clean, re.I):
        _add(m.group(0), 100)
    for m in re.finditer(r"(?:https?://[^\"'<>\\\s)]+|/[^\"'<>\\\s)]+)\.mp4(?:\?[^\"'<>\\\s)]*)?", clean, re.I):
        _add(m.group(0), 85)
    for m in re.finditer(r"<a[^>]+href=[\"']([^\"']+)[\"'][^>]*>[^<]*(?:下载|1920x|1280x|720x|1080x)[^<]*</a>", clean, re.I):
        _add(m.group(1), 70)

    scored.sort(key=lambda x: x[0], reverse=True)
    return [u for _p, u in scored]


def search_and_fetch_mkt_video(raw_query: str, dest_path: Path, manual_cookie: str = "") -> Dict[str, Any]:
    """Server-side MKT design_id / video_id / keyword search + download so LAN teammates need zero browser plugins."""
    jar = _build_httpx_cookies()
    if len(jar) == 0 and not manual_cookie.strip():
        return {
            "ok": False,
            "auth_required": True,
            "reason": "主机尚未登录公司 MKT 后台（请在主机本机点一次「登录 MKT」或安装 Chrome 伴侣插件）。",
        }

    plan = _build_mkt_search_urls(raw_query)
    req_headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        ),
        "Referer": "https://mkt.example.com/",
    }
    if manual_cookie.strip():
        req_headers["Cookie"] = manual_cookie.strip()

    candidates: List[str] = []
    try:
        with httpx.Client(cookies=jar, follow_redirects=False, timeout=25.0) as client:
            for list_url in plan["urls"]:
                p_lu = urlparse(list_url)
                if _is_mkt_host_strict(p_lu.hostname or "") and (p_lu.scheme or "").lower() == "http":
                    list_url = p_lu._replace(scheme="https").geturl()
                cur_u = list_url
                html_txt = ""
                final_u = cur_u
                for _hop in range(5):
                    ok_u, _ = _validate_mkt_or_public_url(cur_u, allow_mkt=True)
                    if not ok_u:
                        break
                    h_req = dict(req_headers)
                    p_cur = urlparse(cur_u)
                    if not ((p_cur.scheme or "").lower() == "https" and _is_mkt_host_strict(p_cur.hostname or "")):
                        h_req.pop("Cookie", None)
                    with client.stream("GET", cur_u, headers=h_req) as resp:
                        final_u = str(resp.url)
                        if resp.status_code in (301, 302, 303, 307, 308):
                            loc = (resp.headers.get("location") or "").strip()
                            if not loc:
                                break
                            cur_u = urljoin(final_u, loc)
                            if "/welcome" in cur_u or "/sso" in cur_u or "login" in cur_u.lower():
                                return {
                                    "ok": False,
                                    "auth_required": True,
                                    "reason": "主机 MKT 登录态已过期，请在主机本机重新登录一次 MKT 后台。",
                                }
                            continue
                        if "/welcome" in final_u or "/sso" in final_u or "login" in final_u.lower():
                            return {
                                "ok": False,
                                "auth_required": True,
                                "reason": "主机 MKT 登录态已过期，请在主机本机重新登录一次 MKT 后台。",
                            }
                        html_txt = _read_limited_html(resp, MAX_HTML_BYTES)
                        break
                if "Market广告后台" in html_txt and ("密码登录" in html_txt or "一键登录" in html_txt):
                    return {
                        "ok": False,
                        "auth_required": True,
                        "reason": "主机 MKT 尚未登录，请在主机本机完成 OA 一键登录。",
                    }
                found = _extract_mkt_candidates_from_list_html(html_txt, final_u, plan["preferred_vid"])
                if found:
                    candidates = found
                    break
    except Exception as exc:
        return {"ok": False, "reason": f"检索 MKT 视频列表失败：{exc}"}

    if not candidates:
        return {
            "ok": False,
            "reason": f"未在 MKT 视频列表中查到「{raw_query[:36]}」对应的可下载原片（请核对设计 ID / 视频 ID 权限，或直接拖入本地 MP4）。",
        }

    for cand_url in candidates[:4]:
        ok_c, _ = _validate_mkt_or_public_url(cand_url, allow_mkt=True)
        if not ok_c:
            continue
        dl = fetch_mkt_video(cand_url, dest_path, manual_cookie=manual_cookie)
        if dl.get("ok"):
            dl["matched_url"] = cand_url
            return dl
    return {"ok": False, "reason": "已在 MKT 搜到候选记录，但视频流下载未成功，请直接拖入 MP4 或使用伴侣插件。"}


def _is_zeus_cdn_url_strict(url: str) -> bool:
    """Allow strictly HTTPS URLs on Zeus official media CDN (cdn.example.com)."""
    try:
        p = urlparse((url or "").strip())
        return (p.scheme or "").lower() == "https" and (p.hostname or "").strip().lower() == "cdn.example.com"
    except Exception:
        return False


def _extract_zeus_local_storage_auth() -> Tuple[str, str]:
    """Read optional Zeus jwt & dept_id from storage_state.json localStorage under lock (NEVER log or expose jwt!)."""
    with _STATE_LOCK:
        st = _load_storage_dict_locked()
    jwt_val = ""
    dept_id = ""
    for orig in st.get("origins") or []:
        if str(orig.get("origin") or "").rstrip("/").lower() != "https://zeus.example.com":
            continue
        for item in orig.get("localStorage") or []:
            name = str(item.get("name") or "")
            val = str(item.get("value") or "").strip()
            if name == "jwt" and val:
                jwt_val = val
            elif name == "zeusdep" and val:
                try:
                    dep_obj = json.loads(val)
                    if isinstance(dep_obj, dict) and dep_obj.get("id") is not None:
                        dept_id = str(dep_obj.get("id")).strip()
                except Exception:
                    if val.isdigit():
                        dept_id = val
    return jwt_val, dept_id


def _extract_zeus_lookup_id(raw_query: str) -> str:
    q = (raw_query or "").strip()
    m_pref = re.match(r"^(?:zeus|宙斯)\s*[:：]\s*(\d{4,12})\s*$", q, re.I)
    if m_pref:
        return m_pref.group(1)
    try:
        parsed_q = urlparse(q)
        if (parsed_q.scheme or "").lower() in ("http", "https") and (parsed_q.hostname or "").strip().lower().rstrip(".") == "zeus.example.com":
            for pat in (
                r"[?&](?:id|designId|idStr)=(\d{4,12})",
                r"[?&](?:materialId|materialIdStr)=(\d{4,12})",
                r"/(\d{4,12})(?:[/?#]|$)",
            ):
                m = re.search(pat, q, re.I)
                if m:
                    return m.group(1)
    except Exception:
        pass
    if re.fullmatch(r"\d{4,12}", q):
        return q
    m_num = re.search(r"\b(\d{5,10})\b", q)
    return m_num.group(1) if m_num else ""


def _pick_best_zeus_video_url(rec: Dict[str, Any], preferred_id: str = "") -> Tuple[str, str]:
    """Select the highest-priority watermark-free Zeus CDN video URL and corresponding material_id."""
    video_exts = (".mp4", ".mov", ".webm", ".mkv", ".m4v")
    top_url = str(rec.get("url") or "").strip()
    design_id_s = str(rec.get("id") or "").strip()
    pref_s = str(preferred_id or "").strip()
    materials = rec.get("materials") if isinstance(rec.get("materials"), list) else []

    def _looks_like_video_url(u: str) -> bool:
        if not _is_zeus_cdn_url_strict(u):
            return False
        path_l = (urlparse(u).path or "").lower()
        if path_l.endswith((".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".html", ".htm")):
            return False
        return path_l.endswith(video_exts) or "/material/" in path_l or "/video" in path_l

    # Collect valid video material entries from materials[]
    cands: List[Tuple[int, str, str]] = []
    for m in materials:
        if not isinstance(m, dict):
            continue
        raw_type = m.get("type")
        try:
            m_type = int(raw_type) if raw_type is not None else -1
        except (TypeError, ValueError):
            m_type = 0
        mu = str(m.get("url") or "").strip()
        if not _looks_like_video_url(mu):
            continue
        if m_type not in (1, -1):
            continue
        if m_type == -1 and not (urlparse(mu).path or "").lower().endswith(video_exts):
            continue
        try:
            wm = int(m.get("watermark") or 0)
        except (TypeError, ValueError):
            wm = 1
        has_wm_in_url = "-watermark" in (urlparse(mu).path or "").lower()
        rank = 0 if (wm == 0 and not has_wm_in_url) else 1
        mid = str(m.get("id") or "").strip()
        cands.append((rank, mu, mid))

    # If user explicitly queried a specific materialId in a multi-video design, prefer that matched material's video
    if pref_s and pref_s != design_id_s and len(cands) > 1:
        matched_cands = [c for c in cands if c[2] == pref_s]
        if matched_cands:
            matched_cands.sort(key=lambda x: x[0])
            return matched_cands[0][1], matched_cands[0][2]

    # Priority 1: record.url (official watermark-free original video on cdn.example.com)
    if _looks_like_video_url(top_url):
        first_mat_id = ""
        for _, _, mid in cands:
            if pref_s and mid == pref_s:
                first_mat_id = mid
                break
        if not first_mat_id:
            for m in materials:
                if isinstance(m, dict) and int(m.get("type") or 0) == 1 and m.get("id") is not None:
                    first_mat_id = str(m.get("id"))
                    break
        return top_url, first_mat_id

    # Priority 2: materials[] preferring watermark-free URLs
    if cands:
        cands.sort(key=lambda x: (0 if (pref_s and x[2] == pref_s) else 1, x[0]))
        return cands[0][1], cands[0][2]
    return "", ""


def fetch_zeus_video(raw_query: str, dest_path: Path) -> Dict[str, Any]:
    """Server-side Zeus (zeus.example.com) design_id / material_id search + watermark-free CDN streaming download."""
    clean_id = _extract_zeus_lookup_id(raw_query)
    if not clean_id:
        return {"ok": False, "reason": "未从输入中提取到有效的宙斯设计 ID 或素材 ID。"}

    jar = _build_httpx_cookies(domain_filter="example.com")
    jwt_val, dept_id = _extract_zeus_local_storage_auth()
    if len(jar) == 0 and not jwt_val:
        return {
            "ok": False,
            "auth_required": True,
            "reason": "主机尚未登录公司宙斯后台（请点击「本机登录宙斯」或安装浏览器伴侣 v1.2.3 后重试）。",
        }

    api_url = "https://zeus.example.com/api/design/list"
    req_headers: Dict[str, str] = {
        "Content-Type": "application/json",
        "X-Requested-With": "XMLHttpRequest",
        "Origin": "https://zeus.example.com",
        "Referer": "https://zeus.example.com/",
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        ),
    }
    if jwt_val:
        req_headers["Authorization"] = jwt_val if jwt_val.lower().startswith("bearer ") else f"Bearer {jwt_val}"
    if dept_id:
        req_headers["x-dept-id"] = dept_id

    records: List[Dict[str, Any]] = []
    try:
        with httpx.Client(cookies=jar, follow_redirects=False, timeout=25.0) as client:
            for body in (
                {"idStr": clean_id, "current": 1, "size": 10, "showType": 1},
                {"materialIdStr": clean_id, "current": 1, "size": 10, "showType": 1},
            ):
                resp = client.post(api_url, headers=req_headers, json=body)
                if resp.status_code in (301, 302, 303, 307, 308, 401, 403):
                    st = _load_state()
                    st["zeus_logged_in"] = False
                    _save_state(st)
                    return {
                        "ok": False,
                        "auth_required": True,
                        "reason": "宙斯后台登录态已过期，请先在 Chrome 打开 https://zeus.example.com 完成登录（或点击「本机登录宙斯」）后重试。",
                    }
                if resp.status_code >= 400:
                    return {"ok": False, "reason": f"宙斯后台返回 HTTP {resp.status_code}"}
                try:
                    data = resp.json()
                except Exception:
                    st = _load_state()
                    st["zeus_logged_in"] = False
                    _save_state(st)
                    return {
                        "ok": False,
                        "auth_required": True,
                        "reason": "宙斯后台未返回合法 JSON（可能登录已失效或跳转到 SSO 登录页），请重新登录宙斯。",
                    }
                if not isinstance(data, dict):
                    return {"ok": False, "reason": "宙斯后台返回格式异常。"}
                code = data.get("code")
                msg = str(data.get("msg") or data.get("message") or "")
                if code != 0:
                    if code in (401, 403, 10001) or any(k in msg for k in ("登录", "token", "Token", "未授权", "失效")):
                        st = _load_state()
                        st["zeus_logged_in"] = False
                        _save_state(st)
                        return {
                            "ok": False,
                            "auth_required": True,
                            "reason": "宙斯后台登录态已失效，请先打开 https://zeus.example.com 完成登录后重试。",
                        }
                    return {"ok": False, "reason": f"宙斯后台查询失败：{msg or f'code={code}'}"}
                recs = ((data.get("data") or {}).get("records")) or []
                if isinstance(recs, list) and recs:
                    records = [r for r in recs if isinstance(r, dict)]
                    if records:
                        break
    except Exception as exc:
        return {"ok": False, "reason": f"请求宙斯后台失败：{exc}"}

    if not records:
        return {
            "ok": False,
            "not_found": True,
            "reason": f"未在宙斯后台查到 ID「{clean_id}」对应的素材记录。",
        }

    # Prefer exact design id / oldId / material id match
    chosen = records[0]
    for r in records:
        if str(r.get("id") or "").strip() == clean_id or str(r.get("oldId") or "").strip() == clean_id:
            chosen = r
            break
        mats = r.get("materials") if isinstance(r.get("materials"), list) else []
        if any(isinstance(m, dict) and str(m.get("id") or "").strip() == clean_id for m in mats):
            chosen = r
            break

    video_url, chosen_mat_id = _pick_best_zeus_video_url(chosen, preferred_id=clean_id)
    if not video_url:
        return {
            "ok": False,
            "reason": f"宙斯设计单 {chosen.get('id') or clean_id} 暂未包含可下载的视频原片链接（可能为纯图素材）。",
        }

    # Download strictly from validated HTTPS public CDN (NO Zeus jwt/cookies forwarded to CDN!)
    dl = _stream_download_validated(
        video_url,
        dest_path,
        jar=None,
        headers={"Referer": "https://zeus.example.com/"},
        max_bytes=MAX_DOWNLOAD_BYTES,
        min_bytes=4096,
        allow_mkt=False,
        timeout=50.0,
    )
    if not dl.get("ok"):
        return {"ok": False, "reason": dl.get("reason") or "宙斯视频 CDN 下载失败"}

    design_id_s = str(chosen.get("id") or clean_id).strip()
    old_id_s = str(chosen.get("oldId") or "").strip()
    title_s = str(chosen.get("name") or "").strip()
    raw_gnames = chosen.get("gameNames") if isinstance(chosen.get("gameNames"), list) else ([str(chosen.get("gameNames"))] if chosen.get("gameNames") else [])
    proj_name = str(chosen.get("projectName") or "").strip()
    merged_gnames = [str(x).strip() for x in raw_gnames if str(x).strip()]
    if proj_name and proj_name not in merged_gnames:
        merged_gnames.append(proj_name)
    zeus_meta = {
        "design_id": design_id_s,
        "old_id": old_id_s,
        "material_id": chosen_mat_id or design_id_s,
        "title": title_s,
        "direct_user": str(chosen.get("directUserName") or "").strip(),
        "project_name": proj_name,
        "game_names": merged_gnames,
        "game_type_names": chosen.get("gameTypeNames") if isinstance(chosen.get("gameTypeNames"), list) else ([str(chosen.get("gameTypeNames"))] if chosen.get("gameTypeNames") else []),
        "duration_name": str(chosen.get("durationName") or "").strip(),
        "cover": str(chosen.get("cover") or "").strip(),
        "cdn_url": video_url,
        "source_url": f"https://zeus.example.com/#/bullet/material/tab/listNew?id={design_id_s}",
    }
    st = _load_state()
    st["zeus_logged_in"] = True
    _save_state(st)
    return {
        "ok": True,
        "path": str(dest_path),
        "bytes": dl["bytes"],
        "matched_url": zeus_meta["source_url"],
        "zeus_meta": zeus_meta,
    }


def _fetch_mkt_via_ephemeral_chrome(mkt_url: str, dest_path: Path) -> Dict[str, Any]:
    captured: List[str] = []
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(**_launch_kwargs(headless=True))
            ctx = browser.new_context(**_context_kwargs())
            try:
                page = ctx.new_page()

                def _on_resp(r) -> None:
                    ct = (r.headers.get("content-type") or "").lower()
                    if "video/" in ct or r.url.lower().endswith(".mp4"):
                        if r.url != mkt_url and not r.url.startswith("blob:"):
                            captured.append(r.url)

                page.on("response", _on_resp)
                page.goto(mkt_url, wait_until="domcontentloaded", timeout=25000)
                if "/welcome" in page.url:
                    return {"ok": False, "auth_required": True, "reason": "MKT 跳转到登录页，请先登录 MKT 后台。"}

                for _ in range(10):
                    if captured:
                        break
                    src = page.evaluate("""() => {
                        const v = document.querySelector('video');
                        if (!v) return null;
                        return v.currentSrc || v.src || (v.querySelector('source') && v.querySelector('source').src) || null;
                    }""")
                    if src and not src.startswith("blob:"):
                        captured.append(src)
                        break
                    page.wait_for_timeout(400)

                ctx_jar = _build_httpx_cookies(raw_cookies=ctx.cookies())
                for vu in captured[:3]:
                    dl_s = _stream_download_validated(
                        vu,
                        dest_path,
                        jar=ctx_jar,
                        headers={"Referer": mkt_url},
                        max_bytes=MAX_DOWNLOAD_BYTES,
                        min_bytes=4096,
                        allow_mkt=True,
                        timeout=45.0,
                    )
                    if dl_s.get("ok"):
                        st = _load_state()
                        st["mkt_logged_in"] = True
                        _save_state(st)
                        return {"ok": True, "path": str(dest_path), "bytes": dl_s["bytes"], "via": "chrome_vshow"}
                    if "超过" in str(dl_s.get("reason") or ""):
                        return {"ok": False, "reason": dl_s["reason"]}

                return {"ok": False, "reason": "已打开 MKT 预览页但未捕获到可下载的 MP4 视频流，建议右键保存视频后直接拖入分析。"}
            finally:
                browser.close()
    except Exception as exc:
        return {"ok": False, "reason": f"MKT 预览页解析失败：{exc}"}


def fetch_douyin_video(douyin_url: str, aweme_id: Optional[str], dest_path: Path) -> Dict[str, Any]:
    """Lock-free Douyin video + engagement stats + hot comments fetcher using headless Chrome + storage_state.json (never bypasses CAPTCHAs)."""
    target_url = f"https://www.douyin.com/video/{aweme_id}" if aweme_id else douyin_url
    meta: Dict[str, Any] = {"hot_comments": []}
    comments_map: Dict[str, Dict[str, Any]] = {}
    captured_video_urls: List[str] = []
    captcha_seen = False
    max_video_bytes = MAX_DOWNLOAD_BYTES

    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(**_launch_kwargs(headless=True))
            ctx = browser.new_context(**_context_kwargs())
            try:
                page = ctx.new_page()

                def _on_response(resp) -> None:
                    nonlocal captcha_seen
                    u = resp.url
                    ul = u.lower()
                    ctype = (resp.headers.get("content-type") or "").lower()

                    # Ignore normal JS/CSS SDK bundles (e.g. secsdk-captcha.js); only flag real challenge endpoints
                    if not ul.endswith(".js") and not ul.endswith(".css") and "javascript" not in ctype:
                        if "/captcha/get" in ul or "verifycenter/ttcaptcha" in ul:
                            captcha_seen = True
                            return

                    if "aweme/v1/web/aweme/detail" in u or "/aweme/detail" in u:
                        try:
                            data = resp.json()
                            detail = data.get("aweme_detail") or {}
                            if detail:
                                meta["aweme_id"] = str(detail.get("aweme_id") or aweme_id or "")
                                meta["title"] = detail.get("desc") or meta.get("title")
                                meta["uploader"] = (detail.get("author") or {}).get("nickname") or meta.get("uploader")
                                stats = detail.get("statistics") or {}
                                meta["like_count"] = stats.get("digg_count")
                                meta["comment_count"] = stats.get("comment_count")
                                meta["share_count"] = stats.get("share_count")
                                meta["collect_count"] = stats.get("collect_count")
                                meta["recommend_count"] = stats.get("recommend_count")
                                tags = [
                                    str(t.get("hashtag_name")).strip()
                                    for t in (detail.get("text_extra") or [])
                                    if isinstance(t, dict) and t.get("hashtag_name")
                                ]
                                if tags:
                                    meta["hashtags"] = list(dict.fromkeys(tags))[:10]
                                play_list = ((detail.get("video") or {}).get("play_addr") or {}).get("url_list") or []
                                for pu in reversed(play_list):
                                    if pu and pu not in captured_video_urls:
                                        captured_video_urls.insert(0, pu)
                        except Exception:
                            pass
                    elif "aweme/v1/web/comment/list" in u:
                        try:
                            cdata = resp.json()
                            for cm in (cdata.get("comments") or []):
                                if not isinstance(cm, dict):
                                    continue
                                txt = str(cm.get("text") or "").strip()
                                if not txt:
                                    continue
                                cid = str(cm.get("cid") or txt[:40])
                                sub_replies = []
                                for rc in (cm.get("reply_comment") or [])[:2]:
                                    if isinstance(rc, dict) and rc.get("text"):
                                        sub_replies.append({
                                            "user": ((rc.get("user") or {}).get("nickname") or "网友"),
                                            "text": str(rc.get("text")).strip(),
                                            "likes": int(rc.get("digg_count") or 0),
                                        })
                                comments_map[cid] = {
                                    "text": txt,
                                    "likes": int(cm.get("digg_count") or 0),
                                    "user": ((cm.get("user") or {}).get("nickname") or "抖音用户"),
                                    "ip": str(cm.get("ip_label") or ""),
                                    "reply_count": int(cm.get("reply_comment_total") or 0),
                                    "top_replies": sub_replies,
                                }
                        except Exception:
                            pass
                    elif ("video/mp4" in ctype or "douyinvod.com" in u or "/aweme/v1/play" in u) and not ul.endswith(".js"):
                        if u not in captured_video_urls and not u.startswith("blob:"):
                            captured_video_urls.append(u)

                page.on("response", _on_response)
                page.goto(target_url, wait_until="domcontentloaded", timeout=25000)

                for _ in range(16):
                    if captured_video_urls and meta.get("title"):
                        break
                    if captcha_seen:
                        break
                    page.wait_for_timeout(450)

                # Always open the comment panel & scroll once (when no captcha) so we get full top-liked comments instead of only 4-5 preview items
                if not captcha_seen and len(comments_map) < 15:
                    try:
                        page.evaluate("""() => {
                            const btn = document.querySelector('[data-e2e="feed-comment-icon"]');
                            if (btn && btn.click) btn.click();
                        }""")
                        page.wait_for_timeout(1300)
                        page.evaluate("""() => {
                            const list = document.querySelector('[data-e2e="comment-list"]') || document.querySelector('.comment-mainContent');
                            if (list) list.scrollTop = list.scrollHeight;
                        }""")
                        page.wait_for_timeout(900)
                    except Exception:
                        pass

                if not captcha_seen:
                    try:
                        dom_info = page.evaluate("""() => {
                            const v = document.querySelector('video');
                            const srcs = [];
                            if (v) {
                                if (v.currentSrc && !v.currentSrc.startsWith('blob:')) srcs.push(v.currentSrc);
                                if (v.src && !v.src.startsWith('blob:')) srcs.push(v.src);
                                v.querySelectorAll('source').forEach(s => {
                                    if (s.src && !s.src.startsWith('blob:')) srcs.push(s.src);
                                });
                            }
                            const h1 = document.querySelector('h1');
                            const bodyTxt = (document.body && document.body.innerText ? document.body.innerText : '').slice(0, 1500);
                            return {
                                srcs,
                                title: (h1 && h1.innerText) || document.title || '',
                                hasVerify: /拖动滑块|完成拼图|请完成下列验证/.test(bodyTxt),
                            };
                        }""")
                        if dom_info.get("hasVerify"):
                            captcha_seen = True
                        if dom_info.get("title") and not meta.get("title"):
                            t = re.sub(r"\s*-\s*抖音\s*$", "", dom_info["title"]).strip()
                            if t and t != "抖音":
                                meta["title"] = t
                        for s in dom_info.get("srcs") or []:
                            if s not in captured_video_urls:
                                captured_video_urls.append(s)
                    except Exception:
                        pass

                if comments_map:
                    meta["hot_comments"] = sorted(
                        comments_map.values(),
                        key=lambda x: int(x.get("likes") or 0),
                        reverse=True,
                    )[:15]

                if captcha_seen and not captured_video_urls:
                    return {
                        "ok": False,
                        "captcha_or_login": True,
                        "meta": meta,
                        "reason": "抖音触发了安全验证或登录提示（遵循合规原则绝不绕过验证码）。可点「登录抖音」在弹窗正常登录一次后重试，或直接将视频文件拖入分析。",
                    }

                ctx_jar = _build_httpx_cookies(raw_cookies=ctx.cookies())
                for vu in captured_video_urls[:5]:
                    try:
                        dl_s = _stream_download_validated(
                            vu,
                            dest_path,
                            jar=ctx_jar,
                            headers={"Referer": "https://www.douyin.com/"},
                            max_bytes=max_video_bytes,
                            min_bytes=30000,
                            allow_mkt=False,
                            timeout=50.0,
                        )
                        if dl_s.get("ok"):
                            st = _load_state()
                            st["douyin_logged_in"] = True
                            _save_state(st)
                            return {"ok": True, "path": str(dest_path), "bytes": dl_s["bytes"], "meta": meta}
                        if "超过" in str(dl_s.get("reason") or ""):
                            return {"ok": False, "meta": meta, "reason": "抖音原片超过 200MB 安全上限，建议裁剪或压缩后拖入分析。"}
                    except Exception:
                        continue

                return {
                    "ok": False,
                    "captcha_or_login": True,
                    "meta": meta,
                    "reason": "当前抖音会话已过期或未返回可直拉视频流。请点「登录抖音」扫码一次后再试，或直接拖入下载好的 MP4。",
                }
            finally:
                browser.close()
    except Exception as exc:
        return {"ok": False, "meta": meta, "reason": f"抖音视频拉取异常：{exc}"}
