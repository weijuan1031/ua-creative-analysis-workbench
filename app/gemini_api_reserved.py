"""Gemini Native Multimodal Video API Client (Google AI Studio v1beta + Files API).

Supports:
- Google AI Studio `AQ.` Auth Keys and `AIza` API Keys via `x-goog-api-key` header.
- Automatic macOS system proxy detection (`scutil --proxy`) so local Surge/Clash/Shadowrocket works zero-config.
- Direct original MP4 upload via Resumable Files API (`/upload/v1beta/files`), polling until `ACTIVE`,
  native dynamic video + original audio analysis, and automatic remote file cleanup (`DELETE`) afterwards.
- Both Xianjian Buying-Ad teardown and Douyin Viral Video teardown schemas.
"""
from __future__ import annotations

import base64
import io
import json
import mimetypes
import os
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import httpx
from PIL import Image

from .codex_vision_client import (
    _build_director_prompt,
    _build_douyin_viral_prompt,
    _extract_json_object,
    _normalize_codex_report,
    _normalize_douyin_viral_report,
    _prepare_visual_inputs,
)

GEMINI_API_BASE = "https://generativelanguage.googleapis.com"
GEMINI_WEB_URL: str = "https://gemini.google.com/app"
GOOGLE_AI_STUDIO_URL: str = "https://aistudio.google.com/prompts/new_chat"
DEFAULT_GEMINI_MODEL: str = "gemini-3-flash-preview"

_KEY_POOL_LOCK = threading.Lock()
_KEY_RR_IDX = 0
_KEY_COOLDOWN_UNTIL: Dict[str, float] = {}


def resolve_gemini_key_pool(config: Optional[Dict[str, Any]] = None) -> List[str]:
    """Merge primary gemini_api_key + optional backup gemini_api_keys (newline/comma-separated) into a deduplicated pool."""
    cfg = config or {}
    raw_items: List[str] = []
    primary = str(cfg.get("gemini_api_key") or "").strip()
    if primary:
        raw_items.append(primary)
    extra = cfg.get("gemini_api_keys")
    if isinstance(extra, list):
        raw_items.extend(str(x or "").strip() for x in extra)
    elif isinstance(extra, str) and extra.strip():
        raw_items.extend(x.strip() for x in re.split(r"[\r\n,;]+", extra) if x.strip())
    out: List[str] = []
    seen = set()
    for k in raw_items:
        if k and k not in seen:
            seen.add(k)
            out.append(k)
    return out


def pick_gemini_api_key(
    config: Optional[Dict[str, Any]] = None,
    exclude_keys: Optional[set] = None,
) -> str:
    """Thread-safe round-robin Gemini API key picker that skips keys cooling down from HTTP 429 or already tried."""
    global _KEY_RR_IDX
    pool = resolve_gemini_key_pool(config)
    if not pool:
        return ""
    excl = exclude_keys or set()
    candidates = [(idx, k) for idx, k in enumerate(pool) if k not in excl]
    if not candidates:
        return ""
    if len(candidates) == 1:
        idx, cand = candidates[0]
        with _KEY_POOL_LOCK:
            _KEY_RR_IDX = (idx + 1) % len(pool)
        return cand
    now = time.time()
    with _KEY_POOL_LOCK:
        n = len(pool)
        start = _KEY_RR_IDX % n
        for offset in range(n):
            idx = (start + offset) % n
            cand = pool[idx]
            if cand in excl:
                continue
            if float(_KEY_COOLDOWN_UNTIL.get(cand, 0.0)) <= now:
                _KEY_RR_IDX = (idx + 1) % n
                return cand
        # All non-excluded keys cooling down: pick the one whose cooldown expires soonest
        best_idx, best_key = min(candidates, key=lambda pair: float(_KEY_COOLDOWN_UNTIL.get(pair[1], 0.0)))
        _KEY_RR_IDX = (best_idx + 1) % n
        return best_key


class GeminiRateLimitError(RuntimeError):
    """Raised when Gemini Files API or generateContent returns HTTP 429 so caller can rotate API keys."""

    def __init__(self, message: str, retry_delay: float = 15.0) -> None:
        super().__init__(message)
        self.retry_delay = retry_delay


def mark_gemini_key_rate_limited(api_key: str, cooldown_sec: float = 25.0) -> None:
    if not api_key:
        return
    with _KEY_POOL_LOCK:
        _KEY_COOLDOWN_UNTIL[api_key] = time.time() + max(5.0, float(cooldown_sec))


def mask_secret_key(key: str) -> str:
    s = (key or "").strip()
    if not s:
        return ""
    if len(s) <= 10:
        return s[:3] + "****"
    return f"{s[:7]}****{s[-4:]}"


def detect_macos_system_proxy() -> Optional[str]:
    """Read macOS system HTTP/HTTPS proxy via `scutil --proxy` when env vars are not set."""
    try:
        proc = subprocess.run(
            ["scutil", "--proxy"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=3,
        )
        out = proc.stdout or ""
        for prefix in ("HTTPS", "HTTP"):
            en = re.search(rf"{prefix}Enable\s*:\s*(\d+)", out)
            host = re.search(rf"{prefix}Proxy\s*:\s*(\S+)", out)
            port = re.search(rf"{prefix}Port\s*:\s*(\d+)", out)
            if en and en.group(1) == "1" and host and port:
                return f"http://{host.group(1)}:{port.group(1)}"
    except Exception:
        pass
    return None


def resolve_gemini_proxy(config: Optional[Dict[str, Any]] = None) -> Optional[str]:
    custom = str((config or {}).get("gemini_proxy") or "").strip()
    if custom:
        return custom
    for env_k in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        v = (os.environ.get(env_k) or "").strip()
        if v and v.startswith(("http://", "https://", "socks")):
            return v
    return detect_macos_system_proxy()


def _scrub_exc_str(exc: BaseException) -> str:
    return re.sub(r"(https?|socks5h?)://[^/\s@]+@", r"\1://***@", str(exc))


def redact_proxy_url(proxy_url: Optional[str]) -> str:
    """Strip embedded username/password credentials from a proxy URL before exposing in metadata."""
    raw = str(proxy_url or "").strip()
    if not raw:
        return ""
    try:
        from urllib.parse import urlsplit, urlunsplit

        parts = urlsplit(raw)
        if parts.username is not None or parts.password is not None:
            host = parts.hostname or ""
            if ":" in host and not host.startswith("["):
                host = f"[{host}]"
            netloc = f"{host}:{parts.port}" if parts.port else host
            return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
        return raw
    except Exception:
        return re.sub(r"://[^/@]+@", "://***@", raw)


def get_reserved_api_info(config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Return safe public status metadata (never exposes raw API key or proxy credentials)."""
    cfg = config or {}
    pool = resolve_gemini_key_pool(cfg)
    key = pool[0] if pool else ""
    model = str(cfg.get("gemini_model") or DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL
    proxy_url = resolve_gemini_proxy(cfg)
    active = cfg.get("analysis_mode") in ("gemini_api", "smart_dual") and bool(key)
    return {
        "enabled": active,
        "configured": bool(key),
        "masked_key": mask_secret_key(key),
        "key_pool_count": len(pool),
        "masked_extra_keys": [mask_secret_key(k) for k in pool[1:]],
        "model": model,
        "default_model": DEFAULT_GEMINI_MODEL,
        "detected_proxy": redact_proxy_url(proxy_url),
        "gemini_web_url": GEMINI_WEB_URL,
        "ai_studio_url": GOOGLE_AI_STUDIO_URL,
    }


def _make_httpx_client(timeout_sec: float, proxy_url: Optional[str]) -> httpx.Client:
    kwargs: Dict[str, Any] = {"timeout": timeout_sec, "trust_env": True}
    if proxy_url:
        kwargs["proxy"] = proxy_url
    return httpx.Client(**kwargs)


def test_gemini_api_connection(
    api_key: str,
    model: str = DEFAULT_GEMINI_MODEL,
    proxy_override: str = "",
) -> Dict[str, Any]:
    """Verify Google AI Studio key (`AQ.` or `AIza`), measure latency, and return callable Gemini models."""
    clean_key = (api_key or "").strip()
    if not clean_key:
        return {"ok": False, "error": "请先填写 Google AI Studio API 密钥。"}

    target_model = (model or DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL
    proxy_url = (proxy_override or "").strip() or resolve_gemini_proxy()
    t0 = time.time()

    try:
        with _make_httpx_client(timeout_sec=20.0, proxy_url=proxy_url) as cl:
            list_r = cl.get(
                f"{GEMINI_API_BASE}/v1beta/models",
                headers={"x-goog-api-key": clean_key},
            )
            if list_r.status_code >= 400:
                err_txt = list_r.text[:240]
                return {"ok": False, "error": f"密钥校验失败（HTTP {list_r.status_code}）：{err_txt}"}

            models_raw = list_r.json().get("models") or []
            candidate_models: List[str] = []
            for m in models_raw:
                name = str(m.get("name") or "").replace("models/", "")
                methods = m.get("supportedGenerationMethods") or []
                if "generateContent" not in methods:
                    continue
                if not name.startswith("gemini-"):
                    continue
                if any(skip in name for skip in ("tts", "image", "embedding", "robotics", "computer-use")):
                    continue
                candidate_models.append(name)

            # Prioritize modern Gemini 3 Flash/Lite/Pro models first
            preferred_order = [
                "gemini-3-flash-preview",
                "gemini-3.1-flash-lite-preview",
                "gemini-3.1-flash-lite",
                "gemini-3.1-pro-preview",
                "gemini-flash-latest",
            ]
            ordered = [m for m in preferred_order if m in candidate_models] + [
                m for m in candidate_models if m not in preferred_order
            ]

            gen_r = cl.post(
                f"{GEMINI_API_BASE}/v1beta/models/{target_model}:generateContent",
                headers={"x-goog-api-key": clean_key, "Content-Type": "application/json"},
                json={
                    "contents": [{"parts": [{"text": "Reply OK"}]}],
                    "generationConfig": {"maxOutputTokens": 12},
                },
            )
            latency_ms = int(round((time.time() - t0) * 1000))
            if gen_r.status_code == 200:
                return {
                    "ok": True,
                    "model": target_model,
                    "latency_ms": latency_ms,
                    "proxy": redact_proxy_url(proxy_url) or "直连",
                    "models": ordered[:10],
                    "hint": "已验证支持原生 MP4 视频 + 原声音轨直传拆解（免费层推荐 gemini-3-flash-preview）。",
                }

            err_body = {}
            try:
                err_body = gen_r.json().get("error") or {}
            except Exception:
                pass
            err_msg = str(err_body.get("message") or gen_r.text[:220])
            if gen_r.status_code == 429:
                return {
                    "ok": False,
                    "models": ordered[:10],
                    "error": f"模型 {target_model} 在当前免费层无配额或触发限流（HTTP 429）。建议改选 gemini-3-flash-preview 或 gemini-3.1-flash-lite-preview。",
                }
            if gen_r.status_code == 404:
                return {
                    "ok": False,
                    "models": ordered[:10],
                    "error": f"模型 {target_model} 对当前账号不可用（HTTP 404）。请点击下方可用模型切换为 gemini-3-flash-preview。",
                }
            return {"ok": False, "models": ordered[:10], "error": f"调用失败（HTTP {gen_r.status_code}）：{err_msg}"}
    except Exception as exc:
        return {
            "ok": False,
            "error": f"连接 Google Gemini 接口超时或失败（当前代理：{redact_proxy_url(proxy_url) or '未检测到代理'}）：{_scrub_exc_str(exc)}",
        }


def _upload_media_to_gemini_files(
    media_path: Path,
    api_key: str,
    proxy_url: Optional[str],
    progress_cb: Optional[Callable[[int, str, Optional[Dict[str, Any]]], None]] = None,
) -> Dict[str, str]:
    """Upload MP4 / image via Gemini Resumable Files API and wait until state == ACTIVE."""
    file_size = media_path.stat().st_size
    if file_size <= 0:
        raise RuntimeError("待上传的媒体文件为空。")
    if file_size > 200 * 1024 * 1024:
        raise RuntimeError("视频超过 200MB 安全上限，建议裁剪或压缩后再分析。")

    guessed_mime, _ = mimetypes.guess_type(str(media_path))
    ext = media_path.suffix.lower()
    if ext in (".mp4", ".m4v"):
        mime_type = "video/mp4"
    elif ext == ".mov":
        mime_type = "video/quicktime"
    elif ext == ".webm":
        mime_type = "video/webm"
    else:
        mime_type = guessed_mime or "video/mp4"

    size_mb = file_size / (1024 * 1024)
    if progress_cb:
        progress_cb(28, f"正在向 Gemini Files API 直传原始视频（{size_mb:.1f} MB，含完整动态画面与原声）…", None)

    with _make_httpx_client(timeout_sec=180.0, proxy_url=proxy_url) as cl:
        init_r = cl.post(
            f"{GEMINI_API_BASE}/upload/v1beta/files",
            headers={
                "x-goog-api-key": api_key,
                "X-Goog-Upload-Protocol": "resumable",
                "X-Goog-Upload-Command": "start",
                "X-Goog-Upload-Header-Content-Length": str(file_size),
                "X-Goog-Upload-Header-Content-Type": mime_type,
                "Content-Type": "application/json",
            },
            json={"file": {"display_name": media_path.name[:60]}},
        )
        if init_r.status_code == 429:
            m_delay = re.search(r'"retryDelay"\s*:\s*"(\d+)', init_r.text)
            wait_s = min(28.0, max(12.0, float(m_delay.group(1)) + 1.5)) if m_delay else 18.0
            raise GeminiRateLimitError(
                f"初始化 Gemini 视频上传触发限流（HTTP 429）：{init_r.text[:180]}",
                retry_delay=wait_s,
            )
        if init_r.status_code >= 400:
            raise RuntimeError(f"初始化 Gemini 视频上传失败（HTTP {init_r.status_code}）：{init_r.text[:220]}")

        upload_url = init_r.headers.get("x-goog-upload-url")
        if not upload_url:
            raise RuntimeError("Gemini Files API 未返回上传地址 x-goog-upload-url。")

        def _iter_file_chunks(path: Path, chunk_size: int = 262144):
            with path.open("rb") as fh:
                while True:
                    chunk = fh.read(chunk_size)
                    if not chunk:
                        break
                    yield chunk

        up_r = cl.post(
            upload_url,
            headers={
                "Content-Length": str(file_size),
                "X-Goog-Upload-Offset": "0",
                "X-Goog-Upload-Command": "upload, finalize",
            },
            content=_iter_file_chunks(media_path),
        )
        if up_r.status_code == 429:
            m_delay = re.search(r'"retryDelay"\s*:\s*"(\d+)', up_r.text)
            wait_s = min(28.0, max(12.0, float(m_delay.group(1)) + 1.5)) if m_delay else 18.0
            raise GeminiRateLimitError(
                f"上传视频数据触发限流（HTTP 429）：{up_r.text[:180]}",
                retry_delay=wait_s,
            )
        if up_r.status_code >= 400:
            raise RuntimeError(f"上传视频数据失败（HTTP {up_r.status_code}）：{up_r.text[:220]}")

        payload = up_r.json()
        fmeta = payload.get("file") if isinstance(payload.get("file"), dict) else payload
        file_name = str(fmeta.get("name") or "")
        file_uri = str(fmeta.get("uri") or "")
        state = str(fmeta.get("state") or "ACTIVE")

        if not file_name or not file_uri:
            if file_name:
                _delete_gemini_remote_file(file_name, api_key, proxy_url)
            raise RuntimeError("Gemini Files API 返回的文件元数据不完整。")

        # Poll until video indexing completes (state == ACTIVE); clean up remote file if polling fails or ends non-ACTIVE
        try:
            waited = 0.0
            while state == "PROCESSING" and waited < 180.0:
                if progress_cb:
                    pct = min(48, 36 + int(waited / 4))
                    progress_cb(pct, f"原片已上传，Gemini 正在云端解码连续视频帧与原声音轨（{int(waited)}s）…", None)
                time.sleep(2.0)
                waited += 2.0
                chk = cl.get(
                    f"{GEMINI_API_BASE}/v1beta/{file_name}",
                    headers={"x-goog-api-key": api_key},
                )
                if chk.status_code < 400:
                    cjson = chk.json()
                    cf = cjson.get("file") if isinstance(cjson.get("file"), dict) else cjson
                    state = str(cf.get("state") or state)
                    file_uri = str(cf.get("uri") or file_uri)

            if state != "ACTIVE":
                raise RuntimeError(f"Gemini 云端视频解码状态异常（state={state}），请稍后重试。")
        except Exception:
            _delete_gemini_remote_file(file_name, api_key, proxy_url)
            raise

        return {"name": file_name, "uri": file_uri, "mime_type": mime_type}


def _delete_gemini_remote_file(file_name: str, api_key: str, proxy_url: Optional[str]) -> None:
    if not file_name:
        return
    try:
        with _make_httpx_client(timeout_sec=12.0, proxy_url=proxy_url) as cl:
            cl.delete(
                f"{GEMINI_API_BASE}/v1beta/{file_name}",
                headers={"x-goog-api-key": api_key},
            )
    except Exception:
        pass


def _extract_gemini_response_text(resp_json: Dict[str, Any]) -> str:
    candidates = resp_json.get("candidates") or []
    chunks: List[str] = []
    for cand in candidates:
        content = cand.get("content") or {}
        for part in content.get("parts") or []:
            if isinstance(part, dict) and part.get("thought"):
                continue
            txt = part.get("text") if isinstance(part, dict) else None
            if isinstance(txt, str) and txt.strip():
                chunks.append(txt.strip())
    return "\n".join(chunks).strip()


def analyze_media_with_gemini_api(
    media_path: Path,
    frames: List[Dict[str, Any]],
    audio_info: Dict[str, Any],
    transcript_info: Dict[str, Any],
    title_hint: str,
    duration: float,
    config: Dict[str, Any],
    is_douyin_mode: bool = False,
    douyin_meta: Optional[Dict[str, Any]] = None,
    progress_cb: Optional[Callable[[int, str, Optional[Dict[str, Any]]], None]] = None,
    product_context_note: str = "",
) -> Dict[str, Any]:
    """Upload full original MP4 (or image) to Gemini API and produce normalized Buying-Ad or Douyin teardown."""
    pool = resolve_gemini_key_pool(config)
    if not pool:
        return {"ok": False, "error": "尚未填写 Google AI Studio API 密钥，请在右上角「引擎设置」中填入。"}

    primary_model = str((config or {}).get("gemini_model") or DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL
    proxy_url = resolve_gemini_proxy(config)
    t0 = time.time()

    # Build keyframe index anchor guide + attach high-res 2048px numbered storyboard sheets so Gemini never blurs small UI or guesses frame_no!
    frame_anchor_lines = [
        f"  - frame_no={idx}: 时间点 {f.get('time_str', '00:00.0')}（{f.get('stage_label', '')}）"
        for idx, f in enumerate(frames, 1)
    ]
    inline_sheet_parts: List[Dict[str, Any]] = []
    if frames and (not is_douyin_mode or duration <= 120.0):
        try:
            vis_inputs = _prepare_visual_inputs(frames[:22])
            for cap_lbl, data_url in vis_inputs[:6]:
                if "," in data_url:
                    b64_str = data_url.split(",", 1)[1]
                    inline_sheet_parts.append({"text": f"【高清核验分镜图：{cap_lbl}】"})
                    inline_sheet_parts.append({"inlineData": {"mimeType": "image/jpeg", "data": b64_str}})
        except Exception:
            inline_sheet_parts = []

    anchor_guide = (
        "\n\n## 补充：你同时拥有【完整原始 MP4 动态视频（含原声音轨）】与【2048px 高清编号分镜图（#01 ~ #{n:02d}）】！\n"
        "- **画面细节核验铁律**：云端视频流可能压缩小字与UI，因此**凡涉及每段画面到底演了什么、是哪一代画风/UI、有没有上下固定福利礼包码大字报外框、有没有绿色警戒视线锥、道具弹窗叫什么名字、角色是谁**，请务必对照上方【2048px 高清编号分镜图】逐格核实，**绝对禁止顺着口播台词脑补画面里根本没出现的场景（如没出现客栈经营就绝不写客栈经营）**！\n"
        "- **原声与动态结合**：利用原始 MP4 听清每一秒真实的口播词、语气与重音卡点，观察连续动作走向，并严格核查口播卖点与该秒画面是否真正对应（若口播吹A、画面混剪贴B，必须如实揭穿音画错位）！\n"
        "- 输出 `highlight_frames` 中的 `frame_no` 时，请直接对应高清编号分镜图格头上的 `#编号`（1 ~ {n}，正文中严禁出现 `#01` 或 `frame_no` 字样）：\n"
        + "\n".join(frame_anchor_lines[:24])
    ).format(n=len(frames))

    if is_douyin_mode:
        base_prompt = _build_douyin_viral_prompt(
            frames=frames,
            audio_info=audio_info,
            transcript_info=transcript_info,
            douyin_meta=douyin_meta or {},
            title_hint=title_hint,
            duration=duration,
        )
    else:
        base_prompt = _build_director_prompt(
            frames=frames,
            audio_info=audio_info,
            transcript_info=transcript_info,
            title_hint=title_hint,
            duration=duration,
        )
    full_prompt = base_prompt + anchor_guide
    if product_context_note and product_context_note.strip():
        full_prompt = full_prompt + "\n\n" + product_context_note.strip()
    default_vo = (transcript_info or {}).get("voiceover_mode") or "原片音画直传"

    candidate_models: List[str] = [primary_model]
    if DEFAULT_GEMINI_MODEL not in candidate_models:
        candidate_models.append(DEFAULT_GEMINI_MODEL)
    if "gemini-3.1-flash-lite-preview" not in candidate_models:
        candidate_models.append("gemini-3.1-flash-lite-preview")

    last_err = ""
    retries_used = 0
    call_step = 0
    tried_keys: set = set()
    max_key_rounds = max(1, min(len(pool), 4))

    for _key_round in range(max_key_rounds):
        api_key = pick_gemini_api_key(config, exclude_keys=tried_keys)
        if not api_key:
            break
        tried_keys.add(api_key)
        has_backup_key = (_key_round + 1) < max_key_rounds and len(tried_keys) < len(pool)
        remote_file: Optional[Dict[str, str]] = None
        rotated_to_next_key = False
        try:
            try:
                remote_file = _upload_media_to_gemini_files(media_path, api_key, proxy_url, progress_cb=progress_cb)
            except GeminiRateLimitError as rl_exc:
                mark_gemini_key_rate_limited(api_key, cooldown_sec=rl_exc.retry_delay + 5.0)
                last_err = str(rl_exc)
                if has_backup_key:
                    retries_used += 1
                    if progress_cb:
                        progress_cb(30, "当前 Gemini Key 上传触发限流，正在毫秒切换备用 Key 重试…", {"retry_count": retries_used})
                    continue
                time.sleep(min(15.0, rl_exc.retry_delay))
                remote_file = _upload_media_to_gemini_files(media_path, api_key, proxy_url, progress_cb=progress_cb)

            for m_idx, m_name in enumerate(candidate_models):
                use_thinking = (m_name != "gemini-3.1-flash-lite-preview") and m_name.startswith("gemini-3")
                thinking_downgraded = False
                max_attempts = 3 if m_name == primary_model else 1
                attempt = 0

                while attempt < max_attempts:
                    if progress_cb:
                        mode_lbl = "抖音爆款起量逻辑" if is_douyin_mode else "买量画面核验与转化逻辑"
                        progress_cb(
                            56 + min(30, call_step * 8),
                            f"正在由 Gemini ({m_name}) 结合原片音轨与高清分镜板深度拆解{mode_lbl}…",
                            {"retry_count": retries_used},
                        )
                    call_step += 1
                    req_parts: List[Dict[str, Any]] = [
                        {
                            "fileData": {
                                "mimeType": remote_file["mime_type"],
                                "fileUri": remote_file["uri"],
                            }
                        },
                        *inline_sheet_parts,
                        {"text": full_prompt},
                    ]
                    gen_cfg: Dict[str, Any] = {
                        "temperature": 0.2,
                        "maxOutputTokens": 16384 if use_thinking else 8192,
                        "responseMimeType": "application/json",
                    }
                    if use_thinking:
                        gen_cfg["thinkingConfig"] = {"thinkingBudget": 4096}

                    with _make_httpx_client(timeout_sec=210.0, proxy_url=proxy_url) as cl:
                        gen_r = cl.post(
                            f"{GEMINI_API_BASE}/v1beta/models/{m_name}:generateContent",
                            headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                            json={
                                "contents": [{"role": "user", "parts": req_parts}],
                                "generationConfig": gen_cfg,
                            },
                        )

                    if gen_r.status_code >= 400:
                        last_err = f"{m_name} 返回 HTTP {gen_r.status_code}：{gen_r.text[:220]}"
                        if gen_r.status_code in (401, 403):
                            mark_gemini_key_rate_limited(api_key, cooldown_sec=120.0)
                            if has_backup_key:
                                retries_used += 1
                                rotated_to_next_key = True
                                break
                            return {"ok": False, "model": m_name, "error": last_err}
                        if gen_r.status_code == 400:
                            if use_thinking and not thinking_downgraded:
                                use_thinking = False
                                thinking_downgraded = True
                                retries_used += 1
                                if progress_cb:
                                    progress_cb(
                                        60,
                                        f"模型 {m_name} 不兼容当前 thinkingConfig 参数，已降级关闭思考预算重试一次…",
                                        {"retry_count": retries_used},
                                    )
                                continue
                            if m_idx + 1 < len(candidate_models):
                                retries_used += 1
                            break
                        if gen_r.status_code == 404:
                            if m_idx + 1 < len(candidate_models):
                                retries_used += 1
                            break
                        if gen_r.status_code in (429, 500, 503):
                            if gen_r.status_code == 429:
                                m_delay = re.search(r'"retryDelay"\s*:\s*"(\d+)', gen_r.text)
                                wait_s = min(28.0, max(12.0, float(m_delay.group(1)) + 1.5)) if m_delay else 15.0
                                mark_gemini_key_rate_limited(api_key, cooldown_sec=wait_s + 5.0)
                                # If another Gemini Key is available in the pool, rotate IMMEDIATELY instead of sleeping!
                                if has_backup_key:
                                    retries_used += 1
                                    if progress_cb:
                                        progress_cb(
                                            58,
                                            f"当前 Key 触发限流（429），正在切换备用 Gemini Key 极速重传分析…",
                                            {"retry_count": retries_used},
                                        )
                                    rotated_to_next_key = True
                                    break
                            else:
                                wait_s = 2.5

                            attempt += 1
                            has_same_retry = attempt < max_attempts
                            has_next_model = m_idx + 1 < len(candidate_models)
                            if has_same_retry or has_next_model:
                                retries_used += 1
                                if gen_r.status_code == 429 and has_same_retry and progress_cb:
                                    progress_cb(
                                        62,
                                        f"触发 Google API 每分钟速率限制，等待 {int(wait_s)}s 冷却后继续使用满血 {m_name}…",
                                        {"retry_count": retries_used},
                                    )
                                time.sleep(wait_s)
                                if has_same_retry:
                                    continue
                            break
                        break

                    resp_data = gen_r.json()
                    raw_text = _extract_gemini_response_text(resp_data)
                    parsed = _extract_json_object(raw_text)
                    if not parsed or not parsed.get("segments"):
                        last_err = f"{m_name} 返回内容未包含有效结构化分段。"
                        attempt += 1
                        if attempt < max_attempts:
                            retries_used += 1
                            continue
                        if m_idx + 1 < len(candidate_models):
                            retries_used += 1
                        break

                    normalized = (
                        _normalize_douyin_viral_report(parsed, default_vo)
                        if is_douyin_mode
                        else _normalize_codex_report(parsed, default_vo)
                    )
                    if not normalized.get("segments"):
                        last_err = f"{m_name} 归一化后的分段为空，准备重试。"
                        attempt += 1
                        if attempt < max_attempts:
                            retries_used += 1
                            continue
                        if m_idx + 1 < len(candidate_models):
                            retries_used += 1
                        break
                    if progress_cb:
                        progress_cb(94, "Gemini 原生视频拆解完成，正在绑定时间轴缩略图…", {"retry_count": retries_used})

                    return {
                        "ok": True,
                        "model": m_name,
                        "retry_count": retries_used,
                        "elapsed_sec": round(time.time() - t0, 2),
                        "data": normalized,
                    }

                if rotated_to_next_key:
                    break

            if not rotated_to_next_key:
                break
        except Exception as exc:
            last_err = f"Gemini 原生视频分析异常：{_scrub_exc_str(exc)}"
            if not has_backup_key:
                return {"ok": False, "model": primary_model, "error": last_err}
        finally:
            if remote_file and remote_file.get("name"):
                _delete_gemini_remote_file(remote_file["name"], api_key, proxy_url)

    return {"ok": False, "model": primary_model, "error": last_err or "Gemini 原生视频分析未成功返回结果。"}


_AD_TEXT_STRONG_RE = re.compile(
    r"示例仙侠RPG|新的开始|微信小游戏|抖音小游戏|小游戏|不用下载|点开即玩|即点即玩|点击下方|点击左下角|点击右下角|"
    r"立即下载|立即体验|开始游戏|来试试|免费试玩|礼包码|兑换码|激活码|VIP\s*\d+|SVIP|\d+\s*连抽|千抽|百抽|"
    r"开局送|上线送|送SSR|送神装|高爆率|超高爆率|零氪|微氪|首充|不肝不氪|正版授权|手游|新游|公测|删档|内测",
    re.IGNORECASE,
)
_AD_GENRE_RE = re.compile(
    r"传奇|攻沙|修仙|渡劫|卡牌|回合制|SLG|塔防|割草|肉鸽|三国|西游手游|仙侠手游|RPG|MMO|放置|挂机",
    re.IGNORECASE,
)
_AD_OCR_SCREEN_RE = re.compile(
    r"广告素材|仅作展示|仅供参考|以游戏内实际|适龄提示|抵制不良游戏|注意自我保护|谨防受骗上当|"
    r"著作权人|批准文号|出版物号|立即下载|立即体验|点击试玩|开始游戏|微信小游戏|抖音小游戏|"
    r"战力|恭喜获得|十连抽|100连抽|礼包码|VIP666|VIP888|BOSS|暴击|生命值|攻击力|防御",
    re.IGNORECASE,
)
_HOTSPOT_LONGFORM_RE = re.compile(
    r"合集\s*\d+|第\s*\d+\s*集|影视解说|全集|综艺|演唱会|晚会|采访|品鉴团|赛博西游|超级服务员|GTA6|GTA之",
    re.IGNORECASE,
)
_HOTSPOT_VIBE_TAG_RE = re.compile(
    r"#?AI视频|#?AI整活|#?AI短剧|#?搞笑|#?沙雕|#?整活|#?打工人|#?餐饮人|#?服务员|感谢.*投稿|#?日常|#?剧情短片|#?鬼畜",
    re.IGNORECASE,
)


def classify_video_content_mode(
    video_path: Optional[Path],
    duration: float,
    title_text: str,
    hashtags: List[str],
    douyin_meta: Dict[str, Any],
    config: Dict[str, Any],
) -> str:
    """Content-based classifier returning `'buying_ad'` (game buying ad, own or competitor) vs `'douyin_viral'` (hotspot/entertainment).

    Never classifies merely by whether the URL is `douyin.com`!
    """
    tags_joined = " ".join(f"#{t}" for t in (hashtags or []) if t)
    uploader = str((douyin_meta or {}).get("uploader") or "")
    blob = f"{title_text} {tags_joined} {uploader}".strip()

    ad_score = 0
    viral_score = 0

    strong_ad_hits = len(_AD_TEXT_STRONG_RE.findall(blob))
    if strong_ad_hits:
        ad_score += 5 + min(4, strong_ad_hits * 2)
    if _AD_GENRE_RE.search(blob) and (duration <= 0 or duration <= 85.0):
        ad_score += 3

    longform_viral_hits = len(_HOTSPOT_LONGFORM_RE.findall(blob))
    if longform_viral_hits:
        viral_score += 4 + min(3, longform_viral_hits)
    vibe_viral_hits = len(_HOTSPOT_VIBE_TAG_RE.findall(blob))
    if vibe_viral_hits:
        # Competitor game ads often bait traffic with #搞笑 / #日常, so keep text weight modest
        viral_score += min(3, vibe_viral_hits)

    if duration > 105.0:
        viral_score += 6
    elif 6.0 <= duration <= 62.0:
        ad_score += 1

    likes_val = (douyin_meta or {}).get("like_count")
    try:
        likes_int = int(likes_val) if likes_val is not None else None
    except Exception:
        likes_int = None

    if likes_int is not None:
        if likes_int >= 25000 and strong_ad_hits == 0:
            viral_score += 5
        elif likes_int <= 300 and 6.0 <= duration <= 65.0 and longform_viral_hits == 0:
            ad_score += 2

    # Fast-path ONLY when text/duration/likes are unmistakable:
    # 1) Explicit game buying ad keywords in caption/hashtags
    if ad_score - viral_score >= 4:
        return "buying_ad"
    # 2) Long-form video (>105s) or mega-viral hotspot (>=2.5w likes) with zero ad keywords
    if strong_ad_hits == 0 and (duration > 105.0 or (likes_int is not None and likes_int >= 25000)) and viral_score - ad_score >= 4:
        return "douyin_viral"

    # For all <=105s videos without explicit ad copy (including competitor ads hiding behind #搞笑/#日常),
    # inspect 4 actual frames across hook, mid-gameplay, climax, and endcard!
    if video_path and video_path.exists() and duration > 0:
        from .media_processor import VISION_OCR_BIN, get_ffmpeg_exe

        ffmpeg = get_ffmpeg_exe()
        probe_pts = sorted({
            round(min(max(0.4, 0.9), max(0.4, duration - 0.3)), 2),
            round(max(0.5, duration * 0.38), 2),
            round(max(0.6, duration * 0.72), 2),
            round(max(0.7, duration - 1.1), 2),
        })
        probe_imgs: List[Path] = []
        ocr_blob_parts: List[str] = []
        with tempfile.TemporaryDirectory(prefix="xj_mode_probe_") as tmpdir:
            tmp_p = Path(tmpdir)
            for i, ts in enumerate(probe_pts):
                out_jpg = tmp_p / f"p_{i}.jpg"
                try:
                    subprocess.run(
                        [
                            ffmpeg, "-hide_banner", "-loglevel", "error",
                            "-ss", f"{ts:.2f}", "-i", str(video_path),
                            "-frames:v", "1", "-vf", "scale='min(640,iw)':-2",
                            "-q:v", "4", "-y", str(out_jpg),
                        ],
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        timeout=8,
                    )
                    if out_jpg.exists() and out_jpg.stat().st_size > 0:
                        probe_imgs.append(out_jpg)
                except Exception:
                    continue

            if probe_imgs and VISION_OCR_BIN.exists():
                try:
                    ocr_proc = subprocess.run(
                        [str(VISION_OCR_BIN), *[str(p) for p in probe_imgs]],
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                        timeout=8,
                    )
                    if ocr_proc.returncode == 0 and ocr_proc.stdout.strip():
                        for item in json.loads(ocr_proc.stdout):
                            ocr_blob_parts.extend(item.get("lines") or [])
                except Exception:
                    pass

            ocr_text = " / ".join(ocr_blob_parts)
            ocr_ad_hits = len(_AD_OCR_SCREEN_RE.findall(ocr_text))
            if ocr_ad_hits >= 2 or (ocr_ad_hits == 1 and ad_score >= viral_score):
                return "buying_ad"
            if ocr_ad_hits == 1:
                ad_score += 4

            # Lightweight Gemini 3 Flash visual arbiter (~1s inline thumbnail check)
            api_key = pick_gemini_api_key(config)
            if api_key and probe_imgs:
                try:
                    parts_in: List[Dict[str, Any]] = []
                    for p_img in probe_imgs[:4]:
                        with Image.open(p_img) as im:
                            im_rgb = im.convert("RGB")
                            im_rgb.thumbnail((384, 384))
                            buf = io.BytesIO()
                            im_rgb.save(buf, format="JPEG", quality=72)
                            b64 = base64.b64encode(buf.getvalue()).decode("ascii")
                            parts_in.append({"inlineData": {"mimeType": "image/jpeg", "data": b64}})
                    parts_in.append({
                        "text": (
                            f"请看这4张视频关键帧（兼顾参考信息——标题/标签：{blob[:120]}；时长：{duration:.1f}s；画面OCR：{ocr_text[:220]}），判断该视频属于哪一类：\n"
                            "- `buying_ad`：手机游戏/小游戏买量投放广告（不论自家还是竞品，只要画面主体是手游/小游戏实机界面、卡牌战斗/数值养成/副玩法演示、真人情景剧转手游推广、或片尾引导玩游戏/下载，即使标题挂了 #搞笑 #日常 也必须判为 `buying_ad`！）\n"
                            "- `douyin_viral`：非手游投放广告的泛娱乐抖音热点视频（纯影视综艺切片、明星舞台、纯AI搞笑短片且无任何手游推广、日常段子等）\n"
                            "只输出 JSON：{\"mode\": \"buying_ad\"} 或 {\"mode\": \"douyin_viral\"}"
                        )
                    })
                    proxy_url = resolve_gemini_proxy(config)
                    with _make_httpx_client(timeout_sec=12.0, proxy_url=proxy_url) as cl:
                        tried_cls: set = set()
                        for _ in range(2):
                            cur_k = pick_gemini_api_key(config, exclude_keys=tried_cls)
                            if not cur_k:
                                break
                            tried_cls.add(cur_k)
                            r = cl.post(
                                f"{GEMINI_API_BASE}/v1beta/models/gemini-3.1-flash-lite-preview:generateContent",
                                headers={"x-goog-api-key": cur_k, "Content-Type": "application/json"},
                                json={
                                    "contents": [{"role": "user", "parts": parts_in}],
                                    "generationConfig": {"temperature": 0.0, "maxOutputTokens": 40, "responseMimeType": "application/json"},
                                },
                            )
                            if r.status_code == 200:
                                obj = _extract_json_object(_extract_gemini_response_text(r.json()))
                                if obj and obj.get("mode") in ("buying_ad", "douyin_viral"):
                                    return str(obj["mode"])
                                break
                            if r.status_code == 429:
                                mark_gemini_key_rate_limited(cur_k, cooldown_sec=20.0)
                                continue
                            break
                except Exception:
                    pass

    return "buying_ad" if ad_score >= viral_score else "douyin_viral"

