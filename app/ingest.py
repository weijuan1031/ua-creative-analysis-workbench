from __future__ import annotations

import ipaddress
import os
import re
import socket
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urljoin, urlparse

import httpx

from .browser_fetcher import fetch_douyin_video, fetch_mkt_video, fetch_zeus_video, search_and_fetch_mkt_video
from .knowledge_base import parse_mkt_filename

MAX_DOWNLOAD_BYTES = 200 * 1024 * 1024  # 200 MB safety cap
VIDEO_EXTS = {".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
MKT_ALLOWED_HOST = (os.environ.get("MKT_ALLOWED_HOST") or "mkt.example.com").strip().lower().rstrip(".")
ZEUS_ALLOWED_HOST = (os.environ.get("ZEUS_ALLOWED_HOST") or "zeus.example.com").strip().lower().rstrip(".")
ZEUS_CDN_HOST = (os.environ.get("ZEUS_CDN_HOST") or "cdn.example.com").strip().lower().rstrip(".")


def is_mkt_host(host: str) -> bool:
    """Strictly match mkt.example.com or any subdomain (*.mkt.example.com), rejecting spoofed domains like mkt.example.com.evil.io."""
    h = (host or "").strip().lower().rstrip(".")
    return h == "mkt.example.com" or h.endswith(".mkt.example.com")


def is_mkt_url(url: str) -> bool:
    if not url:
        return False
    try:
        parsed = urlparse(url)
        return (parsed.scheme or "").lower() in ("http", "https") and is_mkt_host(parsed.hostname or "")
    except Exception:
        return False


def is_zeus_host(host: str) -> bool:
    """Strictly match Zeus asset platform host (zeus.example.com)."""
    h = (host or "").strip().lower().rstrip(".")
    return h == "zeus.example.com"


def is_zeus_url(url: str) -> bool:
    if not url:
        return False
    try:
        parsed = urlparse(url)
        return (parsed.scheme or "").lower() in ("http", "https") and is_zeus_host(parsed.hostname or "")
    except Exception:
        return False


def is_zeus_cdn_url(url: str) -> bool:
    """Strictly match Zeus official media CDN HTTPS URLs (https://cdn.example.com/...)."""
    if not url:
        return False
    try:
        parsed = urlparse(url.strip())
        return (parsed.scheme or "").lower() == "https" and (parsed.hostname or "").strip().lower().rstrip(".") == "cdn.example.com"
    except Exception:
        return False


def extract_zeus_id(raw_query: str) -> Optional[str]:
    q = (raw_query or "").strip()
    m_pref = re.match(r"^(?:zeus|宙斯)\s*[:：]\s*(\d{4,12})\s*$", q, re.I)
    if m_pref:
        return m_pref.group(1)
    u = extract_first_url(q)
    if u and is_zeus_url(u):
        for pat in (
            r"[?&](?:id|designId|idStr)=(\d{4,12})",
            r"[?&](?:materialId|materialIdStr)=(\d{4,12})",
            r"/(\d{4,12})(?:[/?#]|$)",
        ):
            m = re.search(pat, u, re.I)
            if m:
                return m.group(1)
    if re.fullmatch(r"\d{4,12}", q):
        return q
    return None


def normalize_asset_source(raw_source: str = "auto", query: str = "", source_url: str = "") -> str:
    """Resolve explicit/auto asset_source, forcing 'zeus' when input carries a Zeus URL or 'zeus:<id>' / '宙斯：<id>' prefix."""
    q = (query or "").strip()
    if re.match(r"^(?:zeus|宙斯)\s*[:：]\s*\d{4,12}\s*$", q, re.I):
        return "zeus"
    u_q = extract_first_url(q)
    if (u_q and is_zeus_url(u_q)) or (source_url and is_zeus_url(source_url)):
        return "zeus"
    if (u_q and is_mkt_url(u_q)) or (source_url and is_mkt_url(source_url)):
        return "mkt"
    s = (raw_source or "auto").strip().lower()
    if s in ("宙斯", "zeus后台", "宙斯后台"):
        return "zeus"
    return s if s in ("auto", "zeus", "mkt") else "auto"


def is_douyin_host(host: str) -> bool:
    h = (host or "").strip().lower().rstrip(".")
    return (
        h == "douyin.com"
        or h.endswith(".douyin.com")
        or h == "iesdouyin.com"
        or h.endswith(".iesdouyin.com")
    )


def _is_blocked_ip(ip_obj: Any) -> bool:
    """Return True if IP is private, loopback, link-local, multicast, reserved, or unspecified."""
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
    if v4_mapped is not None and _is_blocked_ip(v4_mapped):
        return True
    return False


def validate_public_download_url(url: str) -> Tuple[bool, str]:
    """Validate that a direct download URL targets a public internet host (blocking private/loopback/link-local SSRF)."""
    try:
        parsed = urlparse((url or "").strip())
    except Exception:
        return False, "无效的下载地址"

    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        return False, "仅支持 http:// 或 https:// 直链下载"

    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        return False, "下载地址缺少有效域名"

    if host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
        return False, "安全拦截：禁止直链下载本地回环或局域网地址（防 SSRF）。"

    # Direct IP literal check
    try:
        ip_lit = ipaddress.ip_address(host)
    except ValueError:
        ip_lit = None

    if ip_lit is not None:
        if _is_blocked_ip(ip_lit):
            return False, "安全拦截：禁止直链下载私网/回环/链路本地 IP 地址（防 SSRF）。"
        return True, ""

    # DNS resolution check (reject if ANY resolved IP is private/loopback/link-local)
    port = parsed.port or (443 if scheme == "https" else 80)
    try:
        addr_infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        return False, f"无法解析目标域名：{host}"

    if not addr_infos:
        return False, f"未解析到目标域名 IP：{host}"

    for _family, _socktype, _proto, _canonname, sockaddr in addr_infos:
        ip_str = sockaddr[0]
        try:
            ip_obj = ipaddress.ip_address(ip_str)
        except ValueError:
            return False, "目标地址解析结果无效"
        if _is_blocked_ip(ip_obj):
            return False, "安全拦截：目标域名解析到私网/回环/链路本地地址，已拒绝下载（防 SSRF）。"

    return True, ""


def extract_first_url(text: str) -> Optional[str]:
    m = re.search(r"https?://[A-Za-z0-9._~:/?#\[\]@!$&()*+,;=%-]+", text or "")
    if not m:
        return None
    return m.group(0).rstrip(".,;!?)'\"")


def detect_input_kind(
    query: str,
    has_file: bool,
    filename: Optional[str] = None,
    asset_source: str = "auto",
) -> Dict[str, Any]:
    if has_file:
        ext = Path(filename or "").suffix.lower()
        return {
            "kind": "local_image" if ext in IMAGE_EXTS else "local_video",
            "url": None,
            "label": "本地图片素材" if ext in IMAGE_EXTS else "本地视频文件",
        }

    q_clean = (query or "").strip()
    if re.match(r"^(?:zeus|宙斯)\s*[:：]\s*\d{4,12}\s*$", q_clean, re.I):
        return {"kind": "zeus_search", "url": None, "label": "宙斯后台设计 ID"}

    url = extract_first_url(q_clean)
    if url:
        host = (urlparse(url).hostname or "").lower()
        if is_zeus_host(host):
            return {"kind": "zeus_url", "url": url, "label": "宙斯后台素材链接"}
        if is_mkt_host(host):
            return {"kind": "mkt_url", "url": url, "label": "公司内部 MKT 链接"}
        if is_douyin_host(host):
            return {"kind": "douyin_url", "url": url, "label": "抖音视频链接"}
        path_ext = Path(urlparse(url).path).suffix.lower()
        if path_ext in VIDEO_EXTS:
            return {"kind": "direct_video_url", "url": url, "label": "在线视频直链"}
        if path_ext in IMAGE_EXTS:
            return {"kind": "direct_image_url", "url": url, "label": "在线图片直链"}
        return {"kind": "web_url", "url": url, "label": "网页链接"}

    norm_source = normalize_asset_source(asset_source, query=q_clean)
    if norm_source == "zeus" and re.fullmatch(r"\d{4,12}", q_clean):
        return {"kind": "zeus_search", "url": None, "label": "宙斯后台设计 ID"}

    return {"kind": "text_or_id", "url": None, "label": "素材ID / 文件名 / 口述描述"}


def _stream_download(
    url: str,
    dest_path: Path,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = 35.0,
    block_private_ips: bool = True,
) -> Dict[str, Any]:
    req_headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        )
    }
    if headers:
        req_headers.update(headers)

    current_url = url
    max_redirects = 5
    with httpx.Client(follow_redirects=False, timeout=timeout) as client:
        for _hop in range(max_redirects + 1):
            if block_private_ips:
                ok_url, reason = validate_public_download_url(current_url)
                if not ok_url:
                    return {"ok": False, "reason": reason}

            with client.stream("GET", current_url, headers=req_headers) as resp:
                final_url = str(resp.url)
                if resp.status_code in (301, 302, 303, 307, 308):
                    loc = resp.headers.get("location")
                    if not loc:
                        return {"ok": False, "status_code": resp.status_code, "reason": "重定向缺少目标地址"}
                    current_url = urljoin(final_url, loc)
                    continue

                ctype = (resp.headers.get("content-type") or "").lower()

                if resp.status_code >= 400:
                    return {
                        "ok": False,
                        "status_code": resp.status_code,
                        "final_url": final_url,
                        "content_type": ctype,
                        "reason": f"HTTP {resp.status_code}",
                    }

                if "/welcome" in final_url or "login" in final_url.lower() or "text/html" in ctype:
                    return {
                        "ok": False,
                        "auth_required": True,
                        "status_code": resp.status_code,
                        "final_url": final_url,
                        "content_type": ctype,
                        "reason": "目标链接跳转到登录页，需要先登录公司 MKT 后台才能拉取视频流",
                    }

                clen_raw = resp.headers.get("content-length")
                if clen_raw and clen_raw.isdigit() and int(clen_raw) > MAX_DOWNLOAD_BYTES:
                    return {
                        "ok": False,
                        "reason": f"视频体积超过 {MAX_DOWNLOAD_BYTES // (1024 * 1024)}MB 限制，请压缩或本地截取后拖入。",
                    }

                total = 0
                with dest_path.open("wb") as f:
                    for chunk in resp.iter_bytes(chunk_size=65536):
                        total += len(chunk)
                        if total > MAX_DOWNLOAD_BYTES:
                            f.close()
                            dest_path.unlink(missing_ok=True)
                            return {
                                "ok": False,
                                "reason": f"视频体积超过 {MAX_DOWNLOAD_BYTES // (1024 * 1024)}MB 限制，请压缩或本地截取后拖入。",
                            }
                        f.write(chunk)

                if total < 1024:
                    dest_path.unlink(missing_ok=True)
                    return {"ok": False, "reason": "下载内容过小，可能不是有效音视频文件。"}

                return {
                    "ok": True,
                    "status_code": resp.status_code,
                    "final_url": final_url,
                    "content_type": ctype,
                    "bytes": total,
                    "path": str(dest_path),
                }

    return {"ok": False, "reason": "下载重定向次数过多"}


def ingest_mkt_url(
    url: str,
    analysis_id: str,
    uploads_dir: Path,
    mkt_cookie: str = "",
) -> Dict[str, Any]:
    mkt_meta = parse_mkt_filename(url)
    result: Dict[str, Any] = {
        "source_kind": "mkt_url",
        "source_url": url,
        "mkt_meta": mkt_meta,
        "video_downloaded": False,
        "local_media_path": None,
        "ingest_status": "metadata_only",
        "ingest_notice": "",
        "suggested_login_site": None,
    }
    if not is_mkt_url(url):
        result["ingest_status"] = "blocked_domain"
        result["ingest_notice"] = "安全拦截：目标域名不属于 mkt.example.com，已拒绝发送 MKT Cookie。"
        return result

    dest = uploads_dir / f"{analysis_id}.mp4"

    # If the URL is an MKT search list URL (/file/video_list?id=...), resolve the actual vshow MP4 first
    is_list_page = "/file/video_list" in (urlparse(url).path or "").lower()
    dl = (
        search_and_fetch_mkt_video(url, dest, manual_cookie=mkt_cookie)
        if is_list_page
        else fetch_mkt_video(url, dest, manual_cookie=mkt_cookie)
    )
    if dl.get("ok"):
        matched_u = str(dl.get("matched_url") or url)
        parsed_matched = parse_mkt_filename(matched_u)
        if parsed_matched.get("video_id"):
            result["mkt_meta"] = parsed_matched
            result["source_url"] = matched_u
            result["original_filename"] = parsed_matched.get("raw_filename") or ""
        result["video_downloaded"] = True
        result["local_media_path"] = str(dest)
        result["ingest_status"] = "video_ready"
        result["ingest_notice"] = ""
        return result

    result["ingest_status"] = "needs_extension"
    result["suggested_login_site"] = "mkt" if dl.get("auth_required") else "extension"
    result["ingest_notice"] = (
        dl.get("reason")
        or "已解析 MKT 命名元数据。请在主机登录一次 MKT 后台、安装 Chrome 伴侣扩展，或直接将本地 MP4 拖入页面。"
    )
    return result


def ingest_mkt_search_query(
    raw_query: str,
    analysis_id: str,
    uploads_dir: Path,
    mkt_cookie: str = "",
) -> Dict[str, Any]:
    """Search MKT by design_id / video_id / material name using the host's MKT session."""
    mkt_meta = parse_mkt_filename(raw_query)
    dest = uploads_dir / f"{analysis_id}.mp4"
    dl = search_and_fetch_mkt_video(raw_query, dest, manual_cookie=mkt_cookie)
    if dl.get("ok"):
        matched_u = str(dl.get("matched_url") or "")
        parsed_matched = parse_mkt_filename(matched_u) if matched_u else {}
        if parsed_matched.get("video_id"):
            mkt_meta = parsed_matched
        return {
            "source_kind": "mkt_url",
            "source_url": matched_u or None,
            "original_filename": mkt_meta.get("raw_filename") or "",
            "mkt_meta": mkt_meta,
            "video_downloaded": True,
            "local_media_path": str(dest),
            "ingest_status": "video_ready",
            "ingest_notice": "",
            "suggested_login_site": None,
        }
    return {
        "source_kind": "text_or_id",
        "source_url": None,
        "mkt_meta": mkt_meta,
        "video_downloaded": False,
        "local_media_path": None,
        "ingest_status": "mkt_auth_needed" if dl.get("auth_required") else "metadata_only",
        "ingest_notice": dl.get("reason") or "",
        "suggested_login_site": "mkt" if dl.get("auth_required") else "extension",
    }


def ingest_zeus_query(
    raw_query: str,
    analysis_id: str,
    uploads_dir: Path,
) -> Dict[str, Any]:
    """Search Zeus (zeus.example.com) by design_id / material_id and download watermark-free MP4 from cdn.example.com."""
    dest = uploads_dir / f"{analysis_id}.mp4"
    dl = fetch_zeus_video(raw_query, dest)
    if dl.get("ok"):
        zmeta = dl.get("zeus_meta") if isinstance(dl.get("zeus_meta"), dict) else {}
        return {
            "source_kind": "zeus_url",
            "source_platform": "zeus",
            "source_url": zmeta.get("source_url") or dl.get("matched_url"),
            "original_filename": zmeta.get("title") or f"zeus_{zmeta.get('design_id') or analysis_id}.mp4",
            "zeus_meta": zmeta,
            "mkt_meta": {},
            "video_downloaded": True,
            "local_media_path": str(dest),
            "ingest_status": "video_ready",
            "ingest_notice": "",
            "suggested_login_site": None,
        }
    return {
        "source_kind": "zeus_search",
        "source_platform": "zeus",
        "source_url": None,
        "zeus_meta": {},
        "mkt_meta": {},
        "video_downloaded": False,
        "local_media_path": None,
        "ingest_status": "zeus_auth_needed" if dl.get("auth_required") else "metadata_only",
        "ingest_notice": dl.get("reason") or "",
        "suggested_login_site": "zeus" if dl.get("auth_required") else "extension",
    }


def ingest_douyin_url(
    raw_query: str,
    url: str,
    analysis_id: str,
    uploads_dir: Path,
) -> Dict[str, Any]:
    """Fetch Douyin video cleanly via persistent Chrome browser session (or yt-dlp fallback); never bypasses CAPTCHAs."""
    result: Dict[str, Any] = {
        "source_kind": "douyin_url",
        "source_url": url,
        "share_text": raw_query.strip(),
        "douyin_meta": {},
        "video_downloaded": False,
        "local_media_path": None,
        "ingest_status": "metadata_only",
        "ingest_notice": "",
        "suggested_login_site": None,
    }

    # Strictly validate public Douyin host before any network / headless browser fetch (anti-SSRF)
    resolved_url = url
    ok_pub, pub_reason = validate_public_download_url(url)
    if not ok_pub:
        result["ingest_status"] = "blocked_ssrf"
        result["ingest_notice"] = f"抖音链接安全校验未通过（{pub_reason}），已拦截抓取。"
        return result

    # Resolve short v.douyin.com link cleanly with hop-by-hop public & Douyin-host checks
    try:
        cur = url
        with httpx.Client(follow_redirects=False, timeout=10.0) as client:
            for _hop in range(5):
                ok_hop, _ = validate_public_download_url(cur)
                if not ok_hop:
                    break
                r = client.head(
                    cur,
                    headers={"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_2 like Mac OS X)"},
                )
                if r.status_code in (301, 302, 303, 307, 308):
                    loc = (r.headers.get("location") or "").strip()
                    if not loc:
                        break
                    next_url = urljoin(cur, loc)
                    p_next = urlparse(next_url)
                    if not is_douyin_host(p_next.hostname or ""):
                        break
                    ok_next, _ = validate_public_download_url(next_url)
                    if not ok_next:
                        break
                    resolved_url = next_url
                    cur = next_url
                    continue
                resolved_url = str(r.url)
                break
    except Exception:
        pass

    aweme_m = (
        re.search(r"/video/(\d+)", resolved_url)
        or re.search(r"/note/(\d+)", resolved_url)
        or re.search(r"modal_id=(\d+)", resolved_url)
    )
    aweme_id = aweme_m.group(1) if aweme_m else None
    if aweme_id:
        result["douyin_meta"]["aweme_id"] = aweme_id
    result["douyin_meta"]["resolved_url"] = resolved_url

    hashtags = re.findall(r"#([^\s#]+)", raw_query)
    if hashtags:
        result["douyin_meta"]["hashtags"] = hashtags
    cleaned_copy = re.sub(r"https?://\S+", "", raw_query).strip()
    if cleaned_copy and cleaned_copy != url:
        result["douyin_meta"]["copy_text"] = cleaned_copy

    dest = uploads_dir / f"{analysis_id}.mp4"
    dl = fetch_douyin_video(url, aweme_id, dest)
    fetched_meta = dl.get("meta") or {}
    if fetched_meta:
        merged_meta = dict(result["douyin_meta"])
        for mk, mv in fetched_meta.items():
            if mv is not None and mv != "" and mv != []:
                merged_meta[mk] = mv
        result["douyin_meta"] = merged_meta

    if dl.get("ok") and dest.exists():
        result["video_downloaded"] = True
        result["local_media_path"] = str(dest)
        result["original_filename"] = str(result["douyin_meta"].get("title") or f"抖音视频_{aweme_id or analysis_id}")
        result["ingest_status"] = "video_ready"
        result["ingest_notice"] = ""
        return result

    dest.unlink(missing_ok=True)
    result["ingest_status"] = "douyin_auth_needed"
    result["suggested_login_site"] = "douyin"
    result["ingest_notice"] = dl.get("reason") or "未能直接拉取抖音视频流，请点右侧「登录抖音」扫码更新会话后重试，或直接拖入下载好的 MP4。"
    return result


def ingest_direct_media_url(
    url: str,
    kind: str,
    analysis_id: str,
    uploads_dir: Path,
) -> Dict[str, Any]:
    mkt_meta = parse_mkt_filename(url)
    ok_url, reason = validate_public_download_url(url)
    if not ok_url:
        return {
            "source_kind": kind,
            "source_url": url,
            "mkt_meta": mkt_meta,
            "video_downloaded": False,
            "local_media_path": None,
            "ingest_status": "blocked_ssrf",
            "ingest_notice": f"在线直链下载已拦截（{reason}）。",
        }
    ext = Path(urlparse(url).path).suffix.lower() or (".jpg" if kind == "direct_image_url" else ".mp4")
    dest = uploads_dir / f"{analysis_id}{ext}"
    try:
        dl = _stream_download(url, dest, block_private_ips=True)
    except Exception as exc:
        dest.unlink(missing_ok=True)
        dl = {"ok": False, "reason": str(exc)}
    if dl.get("ok"):
        return {
            "source_kind": kind,
            "source_url": url,
            "mkt_meta": mkt_meta,
            "video_downloaded": True,
            "local_media_path": str(dest),
            "ingest_status": "video_ready",
            "ingest_notice": f"已下载在线素材（{dl['bytes'] / (1024*1024):.1f} MB），已完成抽帧、OCR 与口播分析！",
        }
    return {
        "source_kind": kind,
        "source_url": url,
        "mkt_meta": mkt_meta,
        "video_downloaded": False,
        "local_media_path": None,
        "ingest_status": "download_failed",
        "ingest_notice": f"在线直链下载失败（{dl.get('reason', '未知错误')}），已基于链接文本做基础诊断。",
    }
