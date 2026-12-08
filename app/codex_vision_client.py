from __future__ import annotations

import base64
import io
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import httpx
from PIL import Image, ImageDraw, ImageFont

from app.xianjian_kb import HUMAN_EDITOR_STYLE_GUIDE, XIANJIAN_VISION_GLOSSARY

CODEX_CONFIG_PATH = Path.home() / ".codex" / "config.toml"
CODEX_AUTH_PATH = Path.home() / ".codex" / "auth.json"

DEFAULT_CODEX_CONFIG: Dict[str, Any] = {
    "codex_use_local": True,
    "codex_base_url": "",
    "codex_model": "",
    "codex_wire_api": "responses",
    "codex_api_key": "",
    "codex_timeout_sec": 210,
}


def _strip_toml_comment(line: str) -> str:
    """Remove trailing TOML comment outside quoted strings."""
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_double:
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            return line[:idx]
    return line


def _parse_toml_scalar(raw: str) -> Any:
    s = raw.strip()
    if not s:
        return ""
    if (s.startswith('"') and s.endswith('"')) or (s.startswith("'") and s.endswith("'")):
        inner = s[1:-1]
        if s.startswith('"'):
            try:
                return json.loads(s)
            except Exception:
                return inner
        return inner
    if s.lower() == "true":
        return True
    if s.lower() == "false":
        return False
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    if re.fullmatch(r"-?\d+\.\d+", s):
        return float(s)
    return s


def _parse_simple_toml(text: str) -> Dict[str, Any]:
    """Lightweight pure-Python 3.9 TOML parser for ~/.codex/config.toml."""
    root: Dict[str, Any] = {}
    current: Dict[str, Any] = root

    for raw_line in text.splitlines():
        line = _strip_toml_comment(raw_line).strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]") and not line.startswith("[["):
            section_path = line[1:-1].strip()
            # Split dotted section keys while respecting quoted segments
            parts = [
                p.strip().strip('"').strip("'")
                for p in re.findall(r'"[^"]+"|\'[^\']+\'|[^.]+', section_path)
                if p.strip()
            ]
            node = root
            for part in parts:
                if part not in node or not isinstance(node[part], dict):
                    node[part] = {}
                node = node[part]
            current = node
            continue
        if "=" in line:
            k_raw, v_raw = line.split("=", 1)
            key = k_raw.strip().strip('"').strip("'")
            if key:
                current[key] = _parse_toml_scalar(v_raw)
    return root


def _is_official_openai_base_url(base_url: str) -> bool:
    """Return True strictly when base_url targets official https://api.openai.com."""
    try:
        parsed = urlparse((base_url or "").strip())
        return (
            (parsed.scheme or "").lower() == "https"
            and (parsed.hostname or "").lower() == "api.openai.com"
        )
    except Exception:
        return False


def _read_codex_auth_token_fallback(base_url: str = "") -> str:
    """Fallback auth.json / OPENAI_API_KEY lookup — strictly restricted to api.openai.com."""
    if not _is_official_openai_base_url(base_url):
        return ""
    if CODEX_AUTH_PATH.exists():
        try:
            data = json.loads(CODEX_AUTH_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for key in ("OPENAI_API_KEY", "api_key", "access_token", "token"):
                    val = str(data.get(key) or "").strip()
                    if val:
                        return val
                tokens = data.get("tokens")
                if isinstance(tokens, dict):
                    val = str(tokens.get("access_token") or tokens.get("id_token") or "").strip()
                    if val:
                        return val
        except Exception:
            pass
    return (os.environ.get("OPENAI_API_KEY") or "").strip()


def read_local_codex_config() -> Dict[str, Any]:
    """Read active CC Switch / Codex provider config directly from ~/.codex/config.toml.

    Security: never print, log, or serialize `api_key` into API responses.
    """
    if not CODEX_CONFIG_PATH.exists():
        return {
            "ok": False,
            "error": "未找到本机 ~/.codex/config.toml，请先在 CC Switch 中启用 Codex 供应商或手动填写 API。",
            "base_url": "",
            "model": "",
            "wire_api": "responses",
            "api_key": "",
            "provider": "",
            "has_token": False,
            "source": "ccswitch_missing",
        }

    try:
        parsed = _parse_simple_toml(CODEX_CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception as exc:
        return {
            "ok": False,
            "error": f"解析 ~/.codex/config.toml 失败：{exc}",
            "base_url": "",
            "model": "",
            "wire_api": "responses",
            "api_key": "",
            "provider": "",
            "has_token": False,
            "source": "ccswitch_error",
        }

    provider_name = str(parsed.get("model_provider") or "").strip()
    model_name = str(parsed.get("model") or "").strip()
    providers = parsed.get("model_providers") if isinstance(parsed.get("model_providers"), dict) else {}

    prov_cfg: Dict[str, Any] = {}
    if provider_name:
        if isinstance(providers.get(provider_name), dict):
            prov_cfg = providers[provider_name]
    else:
        for pname, pval in providers.items():
            if isinstance(pval, dict) and pval.get("base_url"):
                provider_name = str(pname)
                prov_cfg = pval
                break

    base_url = str(prov_cfg.get("base_url") or parsed.get("base_url") or "").strip().rstrip("/")
    if not base_url:
        # Official OpenAI Codex fallback if no custom provider base_url
        base_url = "https://api.openai.com/v1"

    wire_api = str(prov_cfg.get("wire_api") or "responses").strip().lower()
    if wire_api not in ("responses", "chat", "chat_completions"):
        wire_api = "responses"

    token = ""
    for tk_key in ("experimental_bearer_token", "bearer_token", "api_key"):
        val = str(prov_cfg.get(tk_key) or "").strip()
        if val:
            token = val
            break
    if not token:
        env_key_name = str(prov_cfg.get("env_key") or "").strip()
        if env_key_name:
            token = (os.environ.get(env_key_name) or "").strip()
    if not token:
        token = _read_codex_auth_token_fallback(base_url)

    return {
        "ok": bool(base_url and model_name and token),
        "base_url": base_url,
        "model": model_name or "gpt-5.2",
        "wire_api": wire_api,
        "api_key": token,
        "provider": provider_name or "custom",
        "has_token": bool(token),
        "source": "ccswitch_auto",
        "error": "" if (base_url and token) else "已找到 ~/.codex/config.toml，但未检测到可用的 API Base URL 或认证令牌。",
    }


def resolve_effective_codex_config(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Resolve effective endpoint/model/token honoring `codex_use_local` (CC Switch auto-sync)."""
    use_local = bool(cfg.get("codex_use_local", True))
    local = read_local_codex_config()

    if use_local:
        model_override = str(cfg.get("codex_model") or "").strip()
        return {
            "ok": local["ok"],
            "use_local": True,
            "base_url": local["base_url"],
            "model": model_override or local["model"],
            "wire_api": local["wire_api"],
            "api_key": local["api_key"],
            "provider": local["provider"],
            "has_token": local["has_token"],
            "source": "ccswitch_auto",
            "timeout_sec": int(cfg.get("codex_timeout_sec") or 210),
            "error": local.get("error", ""),
        }

    manual_base_url = str(cfg.get("codex_base_url") or "").strip().rstrip("/")
    local_base_url = str(local.get("base_url") or "").strip().rstrip("/")
    base_url = manual_base_url or local_base_url
    model = str(cfg.get("codex_model") or local.get("model") or "").strip()
    wire_api = str(cfg.get("codex_wire_api") or local.get("wire_api") or "responses").strip().lower()
    api_key = str(cfg.get("codex_api_key") or "").strip()
    # Security: in manual mode (use_local=False), NEVER fall back to local CC Switch api_key
    # unless base_url matches local["base_url"] exactly.
    if not api_key and base_url and local_base_url and base_url == local_base_url:
        api_key = str(local.get("api_key") or "").strip()
    return {
        "ok": bool(base_url and model and api_key),
        "use_local": False,
        "base_url": base_url,
        "model": model,
        "wire_api": wire_api,
        "api_key": api_key,
        "provider": "manual",
        "has_token": bool(api_key),
        "source": "manual_override",
        "timeout_sec": int(cfg.get("codex_timeout_sec") or 210),
        "error": "" if (base_url and model and api_key) else "手动模式下请填写完整的 Base URL、模型名称与 API Key。",
    }


def get_codex_public_summary(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Return safe, secret-free Codex status for frontend topbar & settings modal."""
    eff = resolve_effective_codex_config(cfg)
    local = read_local_codex_config()
    return {
        "codex_configured": bool(eff["ok"]),
        "codex_use_local": bool(cfg.get("codex_use_local", True)),
        "codex_base_url": eff["base_url"],
        "codex_model": eff["model"],
        "codex_wire_api": eff["wire_api"],
        "codex_source": eff["source"],
        "codex_has_token": bool(eff["has_token"]),
        "codex_local_detected": bool(local["ok"]),
        "codex_local_base_url": local["base_url"],
        "codex_local_model": local["model"],
        "codex_has_custom_key": bool((cfg.get("codex_api_key") or "").strip()),
        "codex_token_hint": (
            "已自动同步本机 CC Switch / Codex 凭证（密钥仅本机直读，不外泄）"
            if eff["use_local"] and eff["has_token"]
            else ("已保存自定义 API Key" if eff["has_token"] else "未检测到可用凭证")
        ),
    }


def _extract_responses_text(data: Dict[str, Any]) -> str:
    if isinstance(data.get("output_text"), str) and data["output_text"].strip():
        return data["output_text"].strip()
    parts: List[str] = []
    for item in data.get("output") or []:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "message":
            for c in item.get("content") or []:
                if isinstance(c, dict) and c.get("type") in ("output_text", "text"):
                    txt = str(c.get("text") or "").strip()
                    if txt:
                        parts.append(txt)
        elif item.get("type") in ("output_text", "text"):
            txt = str(item.get("text") or "").strip()
            if txt:
                parts.append(txt)
    if parts:
        return "\n".join(parts).strip()
    # Chat completions fallback format
    choices = data.get("choices") or []
    if choices and isinstance(choices[0], dict):
        msg = choices[0].get("message") or {}
        content = msg.get("content")
        if isinstance(content, str):
            return content.strip()
        if isinstance(content, list):
            return "\n".join(
                str(p.get("text") or "") for p in content if isinstance(p, dict) and p.get("text")
            ).strip()
    return ""


def _post_json_endpoint(
    url: str,
    api_key: str,
    payload: Dict[str, Any],
    timeout_sec: float = 90.0,
) -> Tuple[int, Dict[str, Any], str]:
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    with httpx.Client(timeout=timeout_sec) as client:
        resp = client.post(url, headers=headers, json=payload)
        raw_text = resp.text
        try:
            data = resp.json()
        except Exception:
            data = {}
        return resp.status_code, data, raw_text


def test_codex_connection(
    cfg: Dict[str, Any],
    use_local_override: Optional[bool] = None,
    base_url_override: str = "",
    model_override: str = "",
    api_key_override: str = "",
    wire_api_override: str = "",
) -> Dict[str, Any]:
    """Run a quick live connectivity check against the active Codex / CC Switch endpoint."""
    test_cfg = dict(cfg)
    prev_base_url = str(cfg.get("codex_base_url") or "").strip().rstrip("/")
    if use_local_override is not None:
        test_cfg["codex_use_local"] = use_local_override
    override_url_clean = base_url_override.strip().rstrip("/")
    if override_url_clean:
        test_cfg["codex_base_url"] = override_url_clean
        # Security: never forward a previously saved custom API key to a different override base_url
        if override_url_clean != prev_base_url and not api_key_override.strip():
            test_cfg["codex_api_key"] = ""
    if model_override.strip():
        test_cfg["codex_model"] = model_override.strip()
    if api_key_override.strip():
        test_cfg["codex_api_key"] = api_key_override.strip()
    if wire_api_override.strip():
        test_cfg["codex_wire_api"] = wire_api_override.strip()

    eff = resolve_effective_codex_config(test_cfg)
    if not eff["ok"]:
        return {
            "ok": False,
            "base_url": eff["base_url"],
            "model": eff["model"],
            "error": eff.get("error") or "未检测到有效的 Codex / CC Switch 配置。",
        }
    parsed_eff_url = urlparse(eff["base_url"])
    if (parsed_eff_url.scheme or "").lower() not in ("http", "https") or not parsed_eff_url.hostname:
        return {
            "ok": False,
            "base_url": eff["base_url"],
            "model": eff["model"],
            "error": "Base URL 格式无效，仅支持 http:// 或 https:// 地址。",
        }

    t0 = time.time()
    try:
        if eff["wire_api"] == "responses":
            url = f"{eff['base_url']}/responses"
            payload = {
                "model": eff["model"],
                "input": [
                    {
                        "role": "user",
                        "content": [{"type": "input_text", "text": "连接测试：请仅回复 OK"}],
                    }
                ],
                "max_output_tokens": 24,
            }
        else:
            url = f"{eff['base_url']}/chat/completions"
            payload = {
                "model": eff["model"],
                "messages": [{"role": "user", "content": "连接测试：请仅回复 OK"}],
                "max_tokens": 24,
            }

        status, data, raw = _post_json_endpoint(url, eff["api_key"], payload, timeout_sec=25.0)
        latency_ms = int((time.time() - t0) * 1000)
        if status >= 400:
            err_msg = ""
            if isinstance(data.get("error"), dict):
                err_msg = str(data["error"].get("message") or data["error"])
            elif data.get("detail"):
                err_msg = str(data["detail"])
            else:
                err_msg = raw[:240]
            return {
                "ok": False,
                "base_url": eff["base_url"],
                "model": eff["model"],
                "latency_ms": latency_ms,
                "error": f"HTTP {status}：{err_msg}",
            }

        if not isinstance(data, dict) or not data:
            return {
                "ok": False,
                "base_url": eff["base_url"],
                "model": eff["model"],
                "latency_ms": latency_ms,
                "error": f"HTTP {status}：接口未返回合法 JSON 响应（可能是登录页或代理地址配置有误）：{raw[:160]}",
            }

        reply = _extract_responses_text(data)
        if not reply and ("<html" in raw.lower() or "<!doctype" in raw.lower()):
            return {
                "ok": False,
                "base_url": eff["base_url"],
                "model": eff["model"],
                "latency_ms": latency_ms,
                "error": "接口返回 HTML 页面而非模型 API 响应，请检查中转地址与密钥。",
            }
        return {
            "ok": True,
            "base_url": eff["base_url"],
            "model": eff["model"],
            "wire_api": eff["wire_api"],
            "source": eff["source"],
            "latency_ms": latency_ms,
            "reply": reply[:40],
            "hint": f"连接正常（延迟 {latency_ms}ms），模型 {eff['model']} 支持高清多图看片，一键即可完成全片买量拆解！",
        }
    except Exception as exc:
        return {
            "ok": False,
            "base_url": eff["base_url"],
            "model": eff["model"],
            "error": f"连接异常：{exc}",
        }


def _pil_to_data_url(img: Image.Image, max_side: int = 1280, quality: int = 84) -> str:
    im = img.convert("RGB")
    w, h = im.size
    if max(w, h) > max_side:
        scale = max_side / float(max(w, h))
        im = im.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=quality, optimize=True)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{b64}"


_CJK_FONT_CANDIDATES: Tuple[str, ...] = (
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/STHeiti Light.ttc",
    "/Library/Fonts/Arial Unicode.ttf",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/msyhbd.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/simsun.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
)


def _load_cjk_font(size: int = 20) -> Any:
    """Load a crisp macOS Chinese-capable TrueType font so frame numbers & labels never turn into tofu boxes."""
    for font_path in _CJK_FONT_CANDIDATES:
        if Path(font_path).exists():
            try:
                return ImageFont.truetype(font_path, size)
            except Exception:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _fit_letterbox(
    im: Image.Image,
    target_w: int,
    target_h: int,
    bg: Tuple[int, int, int] = (12, 14, 18),
) -> Image.Image:
    """Resize image preserving exact aspect ratio and center it with dark letterbox padding (never stretches 9:16!)."""
    src_w, src_h = im.size
    if src_w <= 0 or src_h <= 0:
        return Image.new("RGB", (target_w, target_h), bg)
    scale = min(target_w / float(src_w), target_h / float(src_h))
    new_w = max(1, int(round(src_w * scale)))
    new_h = max(1, int(round(src_h * scale)))
    resized = im.resize((new_w, new_h), Image.Resampling.LANCZOS)
    box = Image.new("RGB", (target_w, target_h), bg)
    box.paste(resized, ((target_w - new_w) // 2, (target_h - new_h) // 2))
    return box


def _build_contact_sheet_images(
    frames: List[Dict[str, Any]],
    chunk_size: Optional[int] = None,
    max_side: int = 2048,
    quality: int = 85,
) -> List[Tuple[str, str]]:
    """Build aspect-ratio-preserving numbered contact sheet chunks aligned 1:1 with original 1-based `frames` indices.

    - Portrait (e.g. 9:16): 4 columns x 2 rows (8 cells/sheet), letterboxed without stretching.
    - Landscape / square: 3 columns x 3 rows (9 cells/sheet), letterboxed without stretching.
    - Crisp 20px macOS CJK header labels (`#01  00:00.4`) with max_side=2048 so digits never blur.
    """
    indexed_valid: List[Tuple[int, Dict[str, Any]]] = [
        (orig_idx, f)
        for orig_idx, f in enumerate(frames, 1)
        if f.get("file_path") and Path(f["file_path"]).exists()
    ]
    if not indexed_valid:
        return []

    # Probe orientation from first readable image
    first_w, first_h = 16, 9
    for _, fmeta in indexed_valid:
        try:
            with Image.open(fmeta["file_path"]) as probe_im:
                first_w, first_h = probe_im.size
                break
        except Exception:
            continue

    is_portrait = first_h > first_w
    cols = 4 if is_portrait else 3
    effective_chunk = chunk_size if (chunk_size is not None and chunk_size > 0) else (8 if is_portrait else 9)
    effective_chunk = min(9, effective_chunk)

    aspect = first_h / max(1.0, float(first_w))
    if is_portrait:
        cell_w = 360
        cell_h = max(360, min(660, int(round(cell_w * aspect))))
    else:
        cell_w = 520
        cell_h = max(240, min(520, int(round(cell_w * aspect))))

    pad = 12
    bar_h = 34
    font = _load_cjk_font(size=20)

    sheets: List[Tuple[str, str]] = []
    for start in range(0, len(indexed_valid), effective_chunk):
        chunk = indexed_valid[start : start + effective_chunk]
        imgs: List[Tuple[int, Dict[str, Any], Image.Image]] = []
        for frame_no, f in chunk:
            try:
                with Image.open(f["file_path"]) as im:
                    imgs.append((frame_no, f, im.convert("RGB").copy()))
            except Exception:
                continue
        if not imgs:
            continue

        rows = (len(imgs) + cols - 1) // cols
        canvas = Image.new(
            "RGB",
            (cols * (cell_w + pad) + pad, rows * (cell_h + bar_h + pad) + pad),
            (18, 22, 28),
        )
        draw = ImageDraw.Draw(canvas)
        for idx, (frame_no, fmeta, im) in enumerate(imgs):
            r = idx // cols
            c = idx % cols
            x = pad + c * (cell_w + pad)
            y = pad + r * (cell_h + bar_h + pad)
            fitted = _fit_letterbox(im, cell_w, cell_h)
            canvas.paste(fitted, (x, y + bar_h))
            draw.rectangle([x, y, x + cell_w, y + bar_h], fill=(32, 38, 48))
            stage = str(fmeta.get("stage_label") or "").strip()
            base_label = f"#{frame_no:02d}  {fmeta.get('time_str', '00:00.0')}"
            label = f"{base_label}  {stage[:6]}" if stage else base_label
            # Ensure label stays comfortably within cell width
            try:
                bbox = draw.textbbox((0, 0), label, font=font)
                if (bbox[2] - bbox[0]) > (cell_w - 16):
                    label = base_label
            except Exception:
                pass
            draw.text((x + 8, y + 6), label, fill=(250, 224, 140), font=font)

        first_no = imgs[0][0]
        last_no = imgs[-1][0]
        first_t = imgs[0][1].get("time_str", "00:00.0")
        last_t = imgs[-1][1].get("time_str", "00:00.0")
        caption = f"完整时间轴分镜图（第 #{first_no:02d}~#{last_no:02d} 帧，{first_t} ~ {last_t}）"
        sheets.append((caption, _pil_to_data_url(canvas, max_side=max_side, quality=quality)))
    return sheets


def _prepare_visual_inputs(frames: List[Dict[str, Any]]) -> List[Tuple[str, str]]:
    """Build crisp multi-image payload aligned to original 1-based `frames` indices:
    - Single image upload: 1 high-res image (1080px).
    - Video:
      1) Up to 2 razor-sharp individual hook frames (first 3 seconds, 840px);
      2) Up to 3 razor-sharp mid/climax close-up frames (840px) — especially protecting the final 35%
         skill-selection, costume-tear/gag climax, chest-drop, and reward-card beats so tiny details never blur in grid cells!
      3) Full chronological numbered storyboard sheets (2048px) covering ALL frames 1..N!
    """
    indexed_valid: List[Tuple[int, Dict[str, Any]]] = [
        (orig_idx, f)
        for orig_idx, f in enumerate(frames, 1)
        if f.get("file_path") and Path(f["file_path"]).exists()
    ]
    if not indexed_valid:
        return []

    if len(indexed_valid) == 1:
        with Image.open(indexed_valid[0][1]["file_path"]) as im:
            return [("素材原图", _pil_to_data_url(im, max_side=1080, quality=88))]

    inputs: List[Tuple[str, str]] = []
    max_ts = max(float(f.get("timestamp") or 0.0) for _, f in indexed_valid)

    # 1. Razor-sharp individual frames for the critical first 3 seconds (hook analysis)
    hook_pool = [(no, f) for no, f in indexed_valid if float(f.get("timestamp") or 0.0) <= 3.3]
    if len(hook_pool) > 2:
        hook_frames = [hook_pool[0], hook_pool[-1]]
    else:
        hook_frames = hook_pool or indexed_valid[:2]

    used_nos = {no for no, _ in hook_frames}
    for frame_no, f in hook_frames:
        try:
            with Image.open(f["file_path"]) as im:
                cap = f"黄金前3秒高清特写帧 #{frame_no:02d}（{f.get('time_str', '00:00.0')} · {f.get('stage_label', '')}）"
                inputs.append((cap, _pil_to_data_url(im, max_side=840, quality=86)))
        except Exception:
            continue

    # 2. Razor-sharp mid-gameplay & climax/ending close-up frames so key actions (e.g. Feilong Tanyunshou tearing skirt,
    #    pressing altar button to open mural, chest weapon popups) are crystal-clear at 840px!
    later_pool = [(no, f) for no, f in indexed_valid if no not in used_nos and float(f.get("timestamp") or 0.0) > 3.3]
    if later_pool and max_ts > 5.0:
        climax_cut = max_ts * 0.65
        mid_cands = [(no, f) for no, f in later_pool if float(f.get("timestamp") or 0.0) < climax_cut]
        end_cands = [(no, f) for no, f in later_pool if float(f.get("timestamp") or 0.0) >= climax_cut]

        def _score_closeup(item: Tuple[int, Dict[str, Any]]) -> float:
            _no, fm = item
            stg = str(fm.get("stage_label") or "")
            ocr = str(fm.get("ocr_text") or "")
            mot = float(fm.get("motion_from_prev") or 0.0)
            sc = mot
            if "切镜" in stg or "音效" in stg:
                sc += 18.0
            if ocr and not re.search(r"^广告素材", ocr):
                sc += 10.0
            return sc

        picked_closeups: List[Tuple[int, Dict[str, Any]]] = []
        if mid_cands:
            best_mid = max(mid_cands, key=_score_closeup)
            picked_closeups.append(best_mid)

        if end_cands:
            # Pick up to 2 visually distinct beats in the climax/ending (e.g. 1 action/gag frame + 1 menu/reward frame)
            sorted_end = sorted(end_cands, key=_score_closeup, reverse=True)
            for cand_no, cand_f in sorted_end:
                t_c = float(cand_f.get("timestamp") or 0.0)
                if all(abs(t_c - float(pf.get("timestamp") or 0.0)) >= 1.5 for _, pf in picked_closeups):
                    picked_closeups.append((cand_no, cand_f))
                if len(picked_closeups) >= 3:
                    break

        picked_closeups.sort(key=lambda x: x[0])
        for frame_no, f in picked_closeups:
            try:
                with Image.open(f["file_path"]) as im:
                    cap = f"中后段核心动作/弹窗高清特写帧 #{frame_no:02d}（{f.get('time_str', '00:00.0')} · {f.get('stage_label', '')}，请仔细看清人物手部动作、选招与道具细节！）"
                    inputs.append((cap, _pil_to_data_url(im, max_side=840, quality=86)))
            except Exception:
                continue

    # 3. Full chronological storyboard sheets covering ALL frames (aligned with original 1-based frame_no!)
    inputs.extend(_build_contact_sheet_images(frames))
    return inputs


def _build_director_prompt(
    frames: List[Dict[str, Any]],
    audio_info: Dict[str, Any],
    transcript_info: Dict[str, Any],
    title_hint: str,
    duration: float,
) -> str:
    vo_mode = (transcript_info or {}).get("voiceover_mode") or (
        "无口播 · 纯画面/音效/BGM驱动" if not (transcript_info or {}).get("full_text") else "强口播 + 画面双轨驱动"
    )
    spikes = (audio_info or {}).get("sfx_spikes") or []
    spike_lines = [
        f"{sp.get('time_str')}（{sp.get('type_label') or sp.get('short_tag') or '强音效'}）"
        for sp in spikes[:10]
        if sp.get("time_str")
    ]
    sfx_summary = (audio_info or {}).get("sfx_summary") or ""
    hook_audio = (audio_info or {}).get("hook_audio_signal") or ""

    tr_segs = (transcript_info or {}).get("segments") or []
    if tr_segs:
        tr_lines = [f"- {s.get('time_str')}: {s.get('text')}" for s in tr_segs[:28]]
        transcript_block = (
            "【离线语音听写时间轴（存在少量同音识别误差，请结合画面字幕自动理解真意，不要照抄错别字）】\n"
            + "\n".join(tr_lines)
        )
    else:
        transcript_block = "【口播检测】：本条无明显人声口播，属于纯画面 / 动作 / 音效 / BGM 驱动素材。"

    ocr_lines = []
    for idx, f in enumerate(frames, 1):
        txt = (f.get("ocr_text") or "").strip()
        if txt:
            ocr_lines.append(f"- #{idx:02d} ({f.get('time_str')}): {txt}")
    ocr_block = "\n".join(ocr_lines[:24]) if ocr_lines else "（无显著字幕/文字识别记录）"

    dur_str = f"{duration:.1f}s" if duration > 0 else "单图素材"

    return f"""你是游戏买量团队的一线资深买量素材主编兼仙侠示例骨灰级老玩家。
现在请你看我传给你的【黄金前3秒高清特写帧】、【中后段核心动作/弹窗高清特写帧】与【全片编号分镜图】，结合下方音效、口播/对白与画面烧录字幕，输出一份**让买量编导和实习生一眼看懂“怎么拍的、为什么能吸量留人、怎么复刻迭代”**的硬核拉片拆解！

## 一、素材基础档案
- 标题/文件名参考：{title_hint}
- 时长：{dur_str} ｜ 关键帧总数：{len(frames)} 帧（每格顶部标有 `#编号 时间`）
- 声音类型初判：{vo_mode}（请结合台词内容进一步准确界定是：`无口播·纯画面音效驱动` / `角色剧情对白+实机音效` / `达人痛点强口播+混剪`）
- 前3秒音轨信号：{hook_audio or '常规有声'}
- 声学检测到的强音效点：{', '.join(spike_lines) if spike_lines else '无明显声学突刺'} {f'（{sfx_summary}）' if sfx_summary else ''}

{transcript_block}

【关键帧去水印 OCR 画面烧录字幕与文字摘录（当离线语音听写与画面字幕存在同音差异时，100%以画面烧录字幕为准！）】
{ocr_block}

## 二、实战识别词典与事实铁律（绝对禁止串片脑补，也严禁漏看关键包袱！）
（注：若画面明显属于其他外部竞品手游买量广告而非《仙侠示例》，则按该竞品真实画面拆解，不要套用仙侠示例角色名。）
{XIANJIAN_VISION_GLOSSARY}

## 三、买量主编六步必拆核心（有哪项就把哪项拆透，严禁写成隔靴搔痒的文艺影评！）
1. **形式与视角链条必须一眼看懂（重中之重！）**：
   - 每一段的标题 `headline` 和 `flow_chain` 必须直接点明**「表现形式/视角 + 核心冲突或玩法动作」**（例如：`3D第一人称片头：紫衣侠女飞踹强冲突` → `第一人称入局：青衣女主出场+拒婚台词张力` → `切俯视回合制：快节奏走招承接` → `经典UI放探云手：扯衣角趣味微擦边`；或探索类：`经典端游登录页情怀筛人` → `供桌按机关开壁画进密道` → `端游UI连切三地图开三次宝箱` → `古塔迷宫救蛇身青衣女主+战六臂巨神BOSS`）。
   - **绝对禁止写猜谜式文艺短句**（禁写“一声重击引人看擂”“还没开打先谈婚事”这类看不出镜头视角和买量套路的文青词）！
2. **黄金前 3 秒钩子（拆透视听冲突与用户心理）**：
   - 具体用什么抓停划屏？（① 强动作冲突+打击音效，如紫衣侠女凌空飞踹把人踢下擂台；② 生活化真人片头如外卖员骑车，伪装原生短视频绕过广告防备；③ 仙侠示例1登录界面直筛端游情怀盘；④ 强痛点提问如“为什么30岁男人宁愿玩单机”直戳厌倦逼氪内卷的30+男玩家）？后接正片顺不顺？
3. **IP 名场面、第一人称代入感（POV）与人设台词冲突**：
   - 若是剧情类：是否用了**第一人称视角（POV）**制造“我就是主角剑客/被全场看客回头盯上”的强代入感？出场了哪几个经典角色、复刻了什么名场面（如擂台比武、古塔迷宫解救青衣女主）？台词有什么**人设反差与戏剧张力**（例如别人抢着赢招亲娶大小姐，主角剑客偏偏嫌弃刁蛮任性的紫衣侠女撂话“打赢你是不会娶你的”，靠嘴硬反差稳住中段留存）？
4. **玩法承接节奏、迷宫机关开箱细账与选招动作核验**：
   - **战斗承接**：从剧情切入回合制战斗是哪一秒、视角怎么切的？打斗节奏是否干脆不拖沓？
   - **选招与结尾趣味/轻擦边彩蛋核验**：仔细核对中后段高清特写帧！菜单刚弹出时光标可能停在默认第1项，必须看**紧接着实际打出的动作**确认真正放了什么招牌技能（例如用**「探云手」一把扯掉紫衣侠女紫裙衣角**，带点好玩、轻微性暗示的技能梗拉高完播互动）！最后弹出了几张什么具体道具/武器卡？
   - **迷宫探索类硬账本**：若有解谜探索，写清**按了什么机关开密道、切了哪几张具体地图、开了几次宝箱、爆出什么具体武器名、是否全程端游经典UI**！
5. **去AI味、禁散文腔与防语音幻觉铁律**：
{HUMAN_EDITOR_STYLE_GUIDE}
6. **精选前台「去重高价值帧」`highlight_frames`（6~10 张）**：
   - 同一镜头不连选重复帧；务必把**开场冲突帧、经典角色出场帧、核心机关/视角切换帧、选招菜单帧、关键趣味动作帧（如扯衣角/开宝箱/解救青衣女主）、落版奖励卡帧**选齐！`caption` 用 4~10 字直白概括该帧真实画面（禁写秒数和 `#编号`）。

## 四、严格输出格式（只输出一个合法 JSON 对象，不要附加解释文字或多余前后缀）
按镜头形式切换与剧情/玩法推进归并为 **4~6 个清晰结构段**（时间戳对齐实际秒数且覆盖到片尾，正文中严禁出现 `#01` 等分镜编号）：
{{
  "audio_mode": "准确界定声音驱动方式（如：角色剧情对白 + 拟真打斗音效驱动 / 无口播 · 纯画面与音效卡点驱动 / 痛点强口播 + 混剪画面双轨驱动）",
  "highlight_frames": [
    {{
      "frame_no": 1,
      "caption": "4~10字直白画面概略（如：紫衣侠女擂台飞踹 / 青衣女主近景出场 / 探云手扯衣角 / 三张红底道具卡）"
    }}
  ],
  "flow_chain": [
    "第1段【形式/视角+卖点】精炼结构词（6~16字，一眼看懂怎么拍）",
    "第2段结构词",
    "..."
  ],
  "segments": [
    {{
      "time_range": "00:00 - 00:03",
      "start_sec": 0.0,
      "headline": "6~16字买量结构标题（与 flow_chain 一一对应，含视角/形式或核心冲突动作，禁文青散文词！）",
      "tags": ["2~5字买量标签1（如：第一人称POV / 强动作冲突 / 台词反差 / 端游经典UI / 趣味微擦边）", "标签2"],
      "visual_focus": "真实画面与镜头语言（35~75字）：写清视角（第一人称POV/第三人称俯视）、具体动作冲突、地图/机关/开箱次数与武器名、或技能彩蛋细节（如探云手扯掉紫衣侠女衣角），数值直接定性为端游怀旧复古感或高爆秒杀爽感！",
      "audio_focus": "声音、台词冲突与双轨配合（20~55字）：写清关键打击/亮卡音效，或台词里的人设反差张力/口播痛点，判断音画是否贴合。",
      "logic_role": "买量吸量/留存作用与受众心理（25~50字，大白话讲透这几秒凭什么抓人、留人或促完播，每段不重复）"
    }}
  ],
  "core_logic": {{
    "hook_3s": "讲透前3秒：什么镜头视角+什么动作冲突/痛点台词+什么音效 → 抓住了哪类玩家什么心理 → 接后续剧情或实机顺不顺？（2~3句实战干货）",
    "overall_flow": "用『形式/视角1（作用）→ 形式/视角2（作用）→ 高潮玩法/趣味彩蛋收尾』一句话串清整条片子的可复刻买量公式！",
    "why_it_works": [
      "核心起量支点：拆透本片最抓人的冲突/爽感/视角代入机制（让实习生和编导知道为什么能跑出来、哪一招最值钱）",
      "IP情怀与玩法包装亮点：点明名场面还原、端游复古UI、开箱节奏或结尾趣味微擦边彩蛋的具体加分项（若含扯衣角等轻擦边元素顺带提醒提审控尺度）",
      "买量投流诊断与二创复刻建议：站在前端吸量 vs 后端付费回本角度一针见血给建议（例如剧情强但中后段战斗常规/缺礼包码DEMO666或百抽高星养成钩子怎么补强，或同套公式怎么换名场面批量裂变）"
    ]
  }}
}}"""


def _loads_json_object_tolerant(candidate: str) -> Optional[Dict[str, Any]]:
    """Parse JSON dict strictly first, falling back to trailing-comma cleanup when needed."""
    s = (candidate or "").strip()
    if not s:
        return None
    try:
        obj = json.loads(s)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    # Repair trailing commas before `}` or `]` (e.g. `{"a": [1, 2,],}`)
    repaired = s
    for _ in range(3):
        nxt = re.sub(r",\s*([}\]])", r"\1", repaired)
        if nxt == repaired:
            break
        repaired = nxt
    try:
        obj = json.loads(repaired)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    return None


def _extract_json_object(raw_text: str) -> Optional[Dict[str, Any]]:
    text = (raw_text or "").strip()
    if not text:
        return None
    # Strip reasoning blocks such as <think>...</think> emitted by reasoning models
    text = re.sub(r"<think\b[^>]*>.*?</think>", "", text, flags=re.S | re.I).strip()
    if not text:
        return None
    fences = list(re.finditer(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.S | re.I))
    for match in reversed(fences):
        obj = _loads_json_object_tolerant(match.group(1))
        if obj is not None:
            return obj
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        obj = _loads_json_object_tolerant(text[start : end + 1])
        if obj is not None:
            return obj
    return None


def _parse_start_sec(time_range: str, fallback: Any = 0.0) -> float:
    try:
        if fallback is not None and fallback != "":
            return round(float(fallback), 1)
    except Exception:
        pass
    m = re.search(r"(\d{1,2})\s*[:：]\s*(\d{1,2}(?:\.\d+)?)", str(time_range or ""))
    if m:
        return round(int(m.group(1)) * 60 + float(m.group(2)), 1)
    return 0.0


def _normalize_codex_report(raw: Dict[str, Any], default_audio_mode: str) -> Dict[str, Any]:
    raw_segs = raw.get("segments") or []
    segments: List[Dict[str, Any]] = []
    for s in raw_segs:
        if not isinstance(s, dict):
            continue
        tr = str(s.get("time_range") or "").strip()
        st = _parse_start_sec(tr, s.get("start_sec"))
        headline = str(s.get("headline") or "关键节点").strip()

        raw_tags = s.get("tags") or []
        if isinstance(raw_tags, str):
            tags = [t.strip() for t in re.split(r"[,，、/|｜]+", raw_tags) if t.strip()][:3]
        elif isinstance(raw_tags, list):
            tags = [str(t).strip() for t in raw_tags if str(t).strip()][:3]
        else:
            tags = []

        visual_focus = str(s.get("visual_focus") or "").strip()
        audio_focus = str(s.get("audio_focus") or "").strip()
        key_el = str(s.get("key_elements") or "").strip()
        if not key_el:
            parts = []
            if visual_focus:
                parts.append(f"画面：{visual_focus}")
            if audio_focus:
                parts.append(f"声画：{audio_focus}")
            key_el = " ".join(parts) if parts else "-"
        if not visual_focus:
            visual_focus = key_el

        role = str(s.get("logic_role") or "-").strip()
        segments.append({
            "time_range": tr or f"{int(st // 60):02d}:{int(st % 60):02d}",
            "start_sec": st,
            "headline": headline,
            "tags": tags,
            "visual_focus": visual_focus,
            "audio_focus": audio_focus,
            "key_elements": key_el,
            "logic_role": role,
        })

    # Parse deduplicated highlight frames + concise visual captions for the frontend filmstrip
    raw_hf = raw.get("highlight_frames") or []
    highlight_frames: List[Dict[str, Any]] = []
    seen_fno = set()
    for hf in raw_hf:
        if not isinstance(hf, dict):
            continue
        try:
            fno = int(hf.get("frame_no") or hf.get("index") or 0)
        except Exception:
            continue
        cap = re.sub(r"[\r\n]+", " ", str(hf.get("caption") or hf.get("summary") or "").strip())[:18]
        if fno >= 1 and fno not in seen_fno and cap:
            seen_fno.add(fno)
            highlight_frames.append({"frame_no": fno, "caption": cap})

    flow_chain = [s["headline"] for s in segments if s.get("headline")]
    if not flow_chain and isinstance(raw.get("flow_chain"), list):
        flow_chain = [str(x).strip() for x in raw["flow_chain"] if str(x).strip()]

    core_in = raw.get("core_logic") if isinstance(raw.get("core_logic"), dict) else {}
    why_raw = core_in.get("why_it_works")
    if isinstance(why_raw, str):
        why_list = [ln.strip("-• ") for ln in why_raw.splitlines() if ln.strip()]
    elif isinstance(why_raw, list):
        why_list = [str(x).strip() for x in why_raw if str(x).strip()]
    else:
        why_list = []

    raw_am = str(raw.get("audio_mode") or default_audio_mode).strip()
    concise_am = re.split(r"[。；;！!\n（(]", raw_am)[0].strip()[:22] or default_audio_mode

    return {
        "audio_mode": concise_am,
        "highlight_frames": highlight_frames,
        "flow_chain": flow_chain,
        "segments": segments,
        "core_logic": {
            "hook_3s": str(core_in.get("hook_3s") or "-").strip(),
            "overall_flow": str(core_in.get("overall_flow") or (" → ".join(flow_chain) if flow_chain else "-")).strip(),
            "why_it_works": why_list or ["-"],
        },
    }


def analyze_video_with_codex_vision(
    frames: List[Dict[str, Any]],
    audio_info: Dict[str, Any],
    transcript_info: Dict[str, Any],
    title_hint: str,
    duration: float,
    config: Dict[str, Any],
    progress_cb: Optional[Callable[[int, str, Optional[Dict[str, Any]]], None]] = None,
) -> Dict[str, Any]:
    """Run holistic multi-image multimodal buying-ops analysis via CC Switch / Codex flagship API."""
    eff = resolve_effective_codex_config(config)
    if not eff["ok"]:
        return {"ok": False, "error": eff.get("error") or "未检测到可用的 CC Switch / Codex 配置。"}

    if progress_cb:
        progress_cb(30, f"正在打包前3秒高清原帧与全片分镜图，发送给 {eff['model']}…", None)

    visual_inputs = _prepare_visual_inputs(frames)
    if not visual_inputs:
        return {"ok": False, "error": "未生成可供视觉分析的关键帧图像。"}

    prompt = _build_director_prompt(frames, audio_info, transcript_info, title_hint, duration)
    default_vo = (transcript_info or {}).get("voiceover_mode") or "画面/音效驱动"
    timeout_sec = max(35.0, float(eff.get("timeout_sec") or 210))
    max_retries = max(1, min(3, int(config.get("max_retries", 2))))

    def _build_payload(wire_api: str) -> Tuple[str, Dict[str, Any]]:
        if wire_api == "responses":
            content: List[Dict[str, Any]] = []
            for caption, data_url in visual_inputs:
                content.append({"type": "input_text", "text": caption})
                content.append({"type": "input_image", "image_url": data_url})
            content.append({"type": "input_text", "text": prompt})
            return (
                f"{eff['base_url']}/responses",
                {
                    "model": eff["model"],
                    "input": [{"role": "user", "content": content}],
                    "max_output_tokens": 6500,
                },
            )
        # Chat Completions API format
        content_cc: List[Dict[str, Any]] = []
        for caption, data_url in visual_inputs:
            content_cc.append({"type": "text", "text": caption})
            content_cc.append({"type": "image_url", "image_url": {"url": data_url}})
        content_cc.append({"type": "text", "text": prompt})
        return (
            f"{eff['base_url']}/chat/completions",
            {
                "model": eff["model"],
                "messages": [{"role": "user", "content": content_cc}],
                "max_tokens": 6500,
            },
        )

    wire_api = eff["wire_api"]
    last_error = ""
    retries_used = 0
    t0 = time.time()

    for attempt in range(max_retries + 1):
        if progress_cb:
            retry_tip = f"（第 {attempt} 次重试）" if attempt > 0 else ""
            progress_cb(
                45 + attempt * 10,
                f"正在由旗舰视觉模型 {eff['model']} 深度拆解全片逻辑与前3秒心理{retry_tip}…",
                {"retry_count": retries_used},
            )
        try:
            url, payload = _build_payload(wire_api)
            status, data, raw = _post_json_endpoint(url, eff["api_key"], payload, timeout_sec=timeout_sec)

            # Automatic protocol fallback if endpoint doesn't serve /responses
            if status in (404, 405) and wire_api == "responses":
                wire_api = "chat"
                url, payload = _build_payload(wire_api)
                status, data, raw = _post_json_endpoint(url, eff["api_key"], payload, timeout_sec=timeout_sec)

            if status >= 400:
                err_msg = ""
                if isinstance(data.get("error"), dict):
                    err_msg = str(data["error"].get("message") or data["error"])
                elif data.get("detail"):
                    err_msg = str(data["detail"])
                else:
                    err_msg = raw[:280]
                last_error = f"API 返回 HTTP {status}：{err_msg}"
                if status in (401, 403):
                    break
                retries_used += 1
                time.sleep(1.2)
                continue

            text_out = _extract_responses_text(data)
            parsed = _extract_json_object(text_out)
            if not parsed or not parsed.get("segments"):
                if data.get("status") == "incomplete":
                    reason = (data.get("incomplete_details") or {}).get("reason") or "token_limit"
                    last_error = f"旗舰模型输出不完整（{reason}），正在自动重试…"
                else:
                    last_error = "旗舰模型返回内容未能解析为结构化 JSON，正在自动重试…"
                retries_used += 1
                time.sleep(1.0)
                continue

            normalized = _normalize_codex_report(parsed, default_vo)
            if not normalized.get("segments"):
                last_error = "旗舰模型返回的分段列表均无效，正在自动重试…"
                retries_used += 1
                time.sleep(1.0)
                continue
            if progress_cb:
                progress_cb(94, "旗舰视觉拆解完成，正在绑定时间轴与关键帧缩略图…", {"retry_count": retries_used})
            return {
                "ok": True,
                "model": eff["model"],
                "base_url": eff["base_url"],
                "source": eff["source"],
                "images_sent": len(visual_inputs),
                "retry_count": retries_used,
                "elapsed_sec": round(time.time() - t0, 2),
                "data": normalized,
            }
        except Exception as exc:
            last_error = f"调用旗舰视觉 API 异常：{exc}"
            retries_used += 1
            time.sleep(1.2)

    return {
        "ok": False,
        "model": eff["model"],
        "error": last_error or "旗舰视觉模型分析失败，请检查 CC Switch 供应商网络状态后重试。",
    }


def _prepare_douyin_visual_inputs(frames: List[Dict[str, Any]]) -> List[Tuple[str, str]]:
    """Build fast, crisp 6-image Douyin visual payload:
    - 2 individual frames from the golden first 10 seconds (640px).
    - 2 individual frames from mid-to-late high-motion / scene-switch peaks (parkour, vehicle chase, prop dodge, 640px).
    - 2 numbered contact sheets (1560px) covering all ~16-18 frames in timeline order.
    """
    valid_indexed: List[Tuple[int, Dict[str, Any]]] = [
        (idx + 1, f)
        for idx, f in enumerate(frames)
        if f.get("file_path") and Path(f["file_path"]).exists()
    ]
    if not valid_indexed:
        return []

    if len(valid_indexed) == 1:
        _, f0 = valid_indexed[0]
        with Image.open(f0["file_path"]) as im:
            return [("抖音画面原图", _pil_to_data_url(im, max_side=1080, quality=88))]

    inputs: List[Tuple[str, str]] = []
    hook_pool = [(fno, f) for fno, f in valid_indexed if float(f.get("timestamp") or 0.0) <= 10.2]
    if len(hook_pool) >= 2:
        hook_10s = [hook_pool[0], hook_pool[-1]]
    else:
        hook_10s = hook_pool or valid_indexed[:2]

    for fno, f in hook_10s:
        try:
            with Image.open(f["file_path"]) as im:
                cap = f"黄金前10秒高清关键帧 #{fno:02d}（{f.get('time_str', '00:00.0')} · {f.get('stage_label', '')}）"
                inputs.append((cap, _pil_to_data_url(im, max_side=640, quality=82)))
        except Exception:
            continue

    # Send 2 high-res mid/late action peak frames so vehicle chase / parkour / prop-dodge details are crystal clear
    later_pool = [(fno, f) for fno, f in valid_indexed if float(f.get("timestamp") or 0.0) > 10.5]
    if later_pool:
        scored_later: List[Tuple[float, int, Dict[str, Any]]] = []
        for fno, f in later_pool:
            stg = str(f.get("stage_label") or "")
            mot = float(f.get("motion_from_prev") or 0.0)
            bonus = 35.0 if "切镜" in stg else (20.0 if "动作" in stg else 0.0)
            scored_later.append((mot + bonus, fno, f))
        scored_later.sort(key=lambda x: x[0], reverse=True)
        picked_later: List[Tuple[int, Dict[str, Any]]] = []
        for _sc, fno, f in scored_later:
            ts_cur = float(f.get("timestamp") or 0.0)
            if all(abs(ts_cur - float(pf.get("timestamp") or 0.0)) >= 9.0 for _, pf in picked_later):
                picked_later.append((fno, f))
            if len(picked_later) >= 2:
                break
        picked_later.sort(key=lambda x: x[0])
        for fno, f in picked_later:
            try:
                with Image.open(f["file_path"]) as im:
                    cap = f"中后段高能动作/跑酷转场高清帧 #{fno:02d}（{f.get('time_str', '00:00.0')} · {f.get('stage_label', '')}）"
                    inputs.append((cap, _pil_to_data_url(im, max_side=640, quality=82)))
            except Exception:
                continue

    inputs.extend(_build_contact_sheet_images(frames, chunk_size=9, max_side=1560, quality=82))
    return inputs


def _format_count_cn(val: Any) -> str:
    try:
        n = int(val)
    except Exception:
        return "-"
    if n >= 10000:
        return f"{n / 10000:.1f}万"
    return str(n)


def _format_full_timeline_transcript(tr_segs: List[Dict[str, Any]], max_blocks: int = 46, max_chars: int = 3800) -> str:
    """Group short ASR lines into chronological time windows covering 0%~100% of even 12-minute compilation videos."""
    if not tr_segs:
        return ""
    last_end = max(float(s.get("end") or s.get("start") or 0.0) for s in tr_segs)
    win_sec = 10.0 if last_end <= 120 else max(15.0, last_end / float(max_blocks))
    buckets: List[Tuple[str, List[str]]] = []
    cur_bucket_idx = -1
    for s in tr_segs:
        txt = str(s.get("text") or "").strip()
        if not txt:
            continue
        st = float(s.get("start") or 0.0)
        b_idx = int(st // win_sec)
        if b_idx != cur_bucket_idx or not buckets:
            cur_bucket_idx = b_idx
            t_lbl = str(s.get("time_str") or f"{int(st // 60):02d}:{st % 60:04.1f}")
            buckets.append((t_lbl, [txt]))
        else:
            buckets[-1][1].append(txt)

    lines: List[str] = []
    total_len = 0
    step = max(1, (len(buckets) + max_blocks - 1) // max_blocks)
    sampled = buckets[::step]
    if buckets and sampled[-1] != buckets[-1]:
        sampled.append(buckets[-1])
    for t_lbl, parts in sampled:
        merged = " ".join(parts)
        if len(merged) > 130:
            merged = merged[:128] + "…"
        ln = f"- {t_lbl}: {merged}"
        if total_len + len(ln) > max_chars:
            break
        lines.append(ln)
        total_len += len(ln)
    return "\n".join(lines)


def _build_douyin_viral_prompt(
    frames: List[Dict[str, Any]],
    audio_info: Dict[str, Any],
    transcript_info: Dict[str, Any],
    douyin_meta: Dict[str, Any],
    title_hint: str,
    duration: float,
) -> str:
    vo_mode = (transcript_info or {}).get("voiceover_mode") or (
        "无口播 · 纯画面/音效/BGM驱动" if not (transcript_info or {}).get("full_text") else "对白/旁白 + 画面驱动"
    )
    author = (douyin_meta or {}).get("uploader") or "未知创作者"
    hashtags = (douyin_meta or {}).get("hashtags") or []
    likes = _format_count_cn((douyin_meta or {}).get("like_count"))
    shares = _format_count_cn((douyin_meta or {}).get("share_count"))
    comments_cnt = _format_count_cn((douyin_meta or {}).get("comment_count"))
    collects = _format_count_cn((douyin_meta or {}).get("collect_count"))

    hot_comments = (douyin_meta or {}).get("hot_comments") or []
    if hot_comments:
        cm_lines = []
        for idx, cm in enumerate(hot_comments[:15], 1):
            ip_tag = f"·{cm['ip']}" if cm.get("ip") else ""
            line = f"  {idx}. [赞 {_format_count_cn(cm.get('likes'))}] {cm.get('user', '网友')}{ip_tag}：{cm.get('text', '')}"
            sub = cm.get("top_replies") or []
            if sub:
                line += " ｜ 高赞回复：" + " / ".join(f"{r.get('user')}:{r.get('text')}" for r in sub[:2])
            cm_lines.append(line)
        comments_block = "【已抓取的真实高赞评论区样本（请重点挖掘里面的爆梗、笑点与观众真实嗨点）】\n" + "\n".join(cm_lines)
    else:
        comments_block = "【评论区数据】：当前未抓取到公开评论样本，请聚焦视频画面与声音本身拆解观众可能的槽点与嗨点（不要编造虚假评论）。"

    tr_segs = (transcript_info or {}).get("segments") or []
    if tr_segs:
        tr_text = _format_full_timeline_transcript(tr_segs)
        transcript_block = "【全片离线语音听写时间轴（覆盖全片 0%~100% 进度；若有同音字如『六尔->六耳 / 简身房->健身房 / 田妹->甜妹 / 小雷英子->小雷音寺』请结合语境自动还原！）】\n" + tr_text
    else:
        transcript_block = "【语音检测】：本条无明显连贯旁白，主要靠动作演绎、音效与字幕推进。"

    ocr_lines = []
    for idx, f in enumerate(frames, 1):
        txt = (f.get("ocr_text") or "").strip()
        if txt:
            ocr_lines.append(f"- ({f.get('time_str')}): {txt}")
    ocr_block = "\n".join(ocr_lines[:18]) if ocr_lines else "（无显著画面字幕识别记录）"

    spikes = (audio_info or {}).get("sfx_spikes") or []
    spike_str = ", ".join(
        f"{sp.get('time_str')}({sp.get('short_tag') or '强音效'})" for sp in spikes[:10] if sp.get("time_str")
    )
    dur_str = f"{duration:.1f}s" if duration > 0 else "未知时长"

    return f"""你是一位实战派【游戏买量创意总监 & 爆款底层起量逻辑导师】。
你的使用对象是游戏买量创意团队（包括能看懂“视频挺好笑、点赞高”，但**不会提炼底层起量逻辑、抓不准可迁移核心机制**的新人/实习生）。
现在团队丢给你一条【抖音外部高赞爆款视频】，请你结合画面关键帧、全片时间轴台词与真实高赞评论，做一份**真正对做买量素材有用**的硬核创意与起量逻辑拆解！

## 一、抖音作品档案与真实互动数据
- 作品标题/文案：{title_hint}
- 创作者：@{author} ｜ 话题标签：{' '.join('#' + t for t in hashtags) if hashtags else '无'}
- 视频时长：{dur_str} ｜ 关键节点抽帧数：{len(frames)} 帧
- 真实互动表现：点赞 {likes} ｜ 转发分享 {shares} ｜ 评论 {comments_cnt} ｜ 收藏 {collects}
- 声音驱动类型：{vo_mode} ｜ 关键声学重击/转场点：{spike_str or '平稳'}

{comments_block}

{transcript_block}

【各帧画面文字摘录（OCR 辅助参考）】
{ocr_block}

## 二、买量总监级拆解要求（题材自适应、句句干货、严守三条铁律！）

### 铁律 1：先准确识别视频题材类型与结构（严禁生搬硬套无关标签！）
抖音爆款题材多样，必须**实事求是按该片真正的吸睛内核来拆**，严禁张冠李戴：
- **若是【动作/玩法/交互爽感型】**（如仿GTA客栈/餐厅暴治恶客、载具跑酷追逃、解压破坏、副玩法整活）：重点拆它的**即时动手爽感、场景道具交互、跨场景跑酷/躲避障碍机制，以及为什么让人觉得“自由度高、好玩”**。
- **若是【经典IP解构 / 反差人设 / 毒舌台词漫剧型】**（如《赛博西游》经典师徒穿潮牌聊现代创业/消费梗、冷面吐槽短剧）：重点拆它的**经典IP现代错位反差感（无需介绍人物背景秒认人）、密集毒舌拆台与神转折脑回路笑点（如歪解“没有穷人”等金句）、角色高富帅/反差萌人设红利**！**绝对不要在纯对话漫剧里强行找跑酷/载具，更严禁写“缺少载具追逃画面依据”这种呆板废话！**
- **若是【多集连播合集】**（如标题含“合集xx-xx”或时长数分钟串联了多个独立小单元）：必须一眼认出这是**多集短剧合集**，按各个独立单元剧里的**最佳爆梗/名场面**来拆，**绝不能把几个毫无关联的单元故事硬串成一条离奇流水账！**

### 铁律 2：严禁写文艺影评散文腔，且正文中严禁出现 `#01 / #10` 等分镜编号！
- 禁用晦涩散文腔、抒情腔或公文套话；也严禁出现 `#01`、`#14` 等格子编号！全篇用买量策划一眼看懂的实战大白话：直指**爽感/笑点来源、预期违背钩子、好玩的桥段机制、去皮底层起量公式**！

### 铁律 3：提炼「去皮通用底层起量公式」，但绝不越界代写我们自家游戏的具体角色脚本！
- 实习生的最大难点是：知道热点好玩，但只会复述表面剧情，提炼不出**可迁移到游戏买量里的底层起量逻辑**。
- 你在 `viral_formulas` 里必须帮她完成**「去皮抽骨」**——剥掉原片表面剧情，提炼出 3~4 套**不绑定任何具体游戏 IP 的通用买量起量公式**（讲清底层起量原理 + 通用买量镜头/台词结构骨架）。**严禁出现“仙侠示例 / 主角剑客 / 紫衣侠女 / 青衣女主”等具体游戏名**，怎么结合自家游戏完全留给人工思考！

## 三、严格输出格式（只输出一个合法 JSON 对象，不要附加任何额外文字）
{{
  "audio_mode": "{vo_mode}",
  "core_attraction": "2~3句直白硬核总结：先点明这是什么题材/结构（单支剧情还是多集漫剧合集、动作玩法流还是IP反差台词梗流），再一针见血说清它到底靠什么【爽感 / 反差笑点 / 好奇钩子】让人一直看下去！",
  "hook_10s": "按【0-3s 第一眼视觉/身份反差 → 3-6s 抛出的反常问题或挑衅冲突 → 6-10s 首轮爽点/毒舌拆台兑现与留存钩子】三步拆透前10秒为什么让人停手！",
  "mechanic_deep_dive_title": "针对本片最核心爆点机制定制一个犀利小标题（例如动作交互片写：『为什么观众觉得自由度高、挺好玩？』；IP反差台词漫剧写：『为什么「经典IP赛博反差 + 冷面毒舌脑回路」让人上头连刷？』）",
  "mechanic_deep_dive": "围绕上面的小标题，用3~4句实战大白话拆透这个核心机制是怎么做出来的（写实招，严禁写『缺少某某画面依据』之类的免责废话）！",
  "playable_highlights": [
    {{
      "time_range": "00:00 - 01:15",
      "start_sec": 0.0,
      "title": "片中最有意思的桥段/名场面/爆梗亮点标题（全片提炼 3~4 个最有买量借鉴价值的精华段落：动作片抓交互/跑酷/躲障亮点；合集漫剧抓最炸裂的几个独立爆梗单元或反常道具设定！）",
      "tags": ["2~5字亮点标签1", "标签2"],
      "design_detail": "具体拆解这一段演了什么核心包袱、反常规则、视觉错位或动作玩法设计（40~85字，结合全片语音台词把好玩的点讲清楚、讲透！）",
      "why_fun": "为什么这个设计吸引人看？对做买量开头钩子或中段留存有什么直接启发？（30~65字）"
    }}
  ],
  "viral_formulas": [
    {{
      "formula_name": "去皮后的底层起量公式名称（提炼 3~4 条，直白好懂）",
      "core_mechanic": "底层起量原理：剥掉原片外壳，讲透这套心理/视听/造梗机制为什么能拉高停留率、完播率或评论互动？（帮实习生吃透底层逻辑，40~75字）",
      "reusable_skeleton": "通用买量脚本结构骨架：用『步骤1 → 步骤2 → 步骤3』写出跨游戏通用的买量镜头与台词节奏公式（40~80字，严禁出现具体游戏名或角色名！）"
    }}
  ],
  "highlight_frames": [
    {{
      "frame_no": 1,
      "caption": "4~10字简洁画面概略（挑8~10张不重复代表帧，禁写秒数）"
    }}
  ],
  "flow_chain": [
    "阶段/单元1精炼标题（6~14字）",
    "阶段/单元2精炼标题",
    "阶段/单元3精炼标题",
    "阶段/单元4精炼标题"
  ],
  "segments": [
    {{
      "time_range": "00:00 - 02:10",
      "start_sec": 0.0,
      "headline": "阶段或分集单元标题（4~5段，若是合集则按各集/各单元核心故事切分！）",
      "tags": ["核心看点标签1", "标签2"],
      "visual_focus": "这一段/这一集具体讲了什么好玩剧情、名场面或动作设计（35~75字，结合全片台词准确还原，严禁看图瞎编！）",
      "audio_focus": "核心爆梗金句、吐槽台词或关键音效卡点（15~45字）",
      "logic_role": "在留存与起量链条里的作用（25~50字）"
    }}
  ],
  "comment_insights": {{
    "vibe_summary": "一句话总结：高赞评论证明观众最买账的是哪类反差人设、爆梗金句或爽点机制？",
    "fun_points": [
      "热评信号1：结合真实热评，直接点破观众在嗨哪个具体包袱或人设反差，以及对买量选材的信号意义（严禁写播放量/安装转化缺数据之类的废话！）",
      "热评信号2：...",
      "热评信号3：..."
    ]
  }},
  "user_psychology": "用买量人一听就懂的大白话拆透 3 个底层人性驱动力（按本片真实题材写：比如经典IP认知零门槛+人设颠覆新鲜感、荒诞歪理拆台的爽感、单元悬念钩子等）",
  "pacing_formula": "全片完播与留存节奏公式：一句话讲清它是怎么把整条片子（或数分钟合集）的完播率撑住不掉人的"
}}"""


_SHEET_REF_RE = re.compile(r"(?<![A-Za-z0-9])#(?:0[1-9]|[12]\d)(?:\s*[~～\-至到]\s*#?(?:0[1-9]|[12]\d))?\s*")


def _clean_sheet_refs(text: Any) -> str:
    s = str(text or "").strip()
    if not s:
        return ""
    return re.sub(r"\s{2,}", " ", _SHEET_REF_RE.sub("", s)).strip()


def _normalize_douyin_viral_report(raw: Dict[str, Any], default_audio_mode: str) -> Dict[str, Any]:
    base = _normalize_codex_report(raw, default_audio_mode)
    for seg in base["segments"]:
        for k in ("headline", "visual_focus", "audio_focus", "key_elements", "logic_role"):
            if seg.get(k):
                seg[k] = _clean_sheet_refs(seg[k])

    core_attraction = _clean_sheet_refs(raw.get("core_attraction") or raw.get("video_synopsis") or "")
    hook_10s = _clean_sheet_refs(raw.get("hook_10s") or base["core_logic"].get("hook_3s") or "-") or "-"
    mech_title = _clean_sheet_refs(raw.get("mechanic_deep_dive_title") or "") or "为什么观众觉得「自由度高 / 挺好玩」？"
    mech_body = _clean_sheet_refs(raw.get("mechanic_deep_dive") or raw.get("why_high_freedom") or "")
    why_high_freedom = mech_body
    user_psych = _clean_sheet_refs(raw.get("user_psychology") or "")
    pacing_formula = _clean_sheet_refs(raw.get("pacing_formula") or "")

    # Normalize playable_highlights
    ph_raw = raw.get("playable_highlights")
    playable_highlights: List[Dict[str, Any]] = []
    if isinstance(ph_raw, list):
        for item in ph_raw[:6]:
            if not isinstance(item, dict):
                continue
            title = _clean_sheet_refs(item.get("title") or "")
            detail = _clean_sheet_refs(item.get("design_detail") or item.get("what_happens") or "")
            why_fun = _clean_sheet_refs(item.get("why_fun") or item.get("why_attractive") or "")
            if not (title or detail):
                continue
            t_range = str(item.get("time_range") or "00:00 - 00:10").strip()
            try:
                st_sec = round(max(0.0, float(item.get("start_sec") or 0.0)), 1)
            except Exception:
                st_sec = 0.0
            raw_tags = item.get("tags")
            tags = [str(t).strip() for t in raw_tags if str(t).strip()][:4] if isinstance(raw_tags, list) else []
            playable_highlights.append({
                "time_range": t_range,
                "start_sec": st_sec,
                "title": title or "核心好玩桥段",
                "tags": tags,
                "design_detail": detail or "-",
                "why_fun": why_fun or "-",
            })

    # Normalize viral_formulas (transferable underlying viral logic for interns & buying-ad creatives)
    vf_raw = raw.get("viral_formulas")
    viral_formulas: List[Dict[str, Any]] = []
    if isinstance(vf_raw, list):
        for item in vf_raw[:5]:
            if not isinstance(item, dict):
                continue
            f_name = str(item.get("formula_name") or item.get("title") or "").strip()
            c_mech = str(item.get("core_mechanic") or item.get("mechanic") or "").strip()
            r_skel = str(item.get("reusable_skeleton") or item.get("skeleton") or "").strip()
            if not (f_name or c_mech):
                continue
            viral_formulas.append({
                "formula_name": f_name or "底层起量公式",
                "core_mechanic": c_mech or "-",
                "reusable_skeleton": r_skel or "-",
            })

    viral_raw = raw.get("viral_logic")
    if viral_formulas:
        viral_list = [
            f"{vf['formula_name']}：{vf['core_mechanic']}（通用结构：{vf['reusable_skeleton']}）"
            for vf in viral_formulas
        ]
    elif isinstance(viral_raw, str):
        viral_list = [ln.strip("-• ") for ln in viral_raw.splitlines() if ln.strip()]
    elif isinstance(viral_raw, list):
        viral_list = [str(x).strip() for x in viral_raw if str(x).strip()]
    else:
        viral_list = base["core_logic"].get("why_it_works") or ["-"]

    cm_in = raw.get("comment_insights") if isinstance(raw.get("comment_insights"), dict) else {}
    vibe_summary = str(cm_in.get("vibe_summary") or "").strip()
    fp_raw = cm_in.get("fun_points")
    if isinstance(fp_raw, str):
        fun_points = [ln.strip("-• ") for ln in fp_raw.splitlines() if ln.strip()]
    elif isinstance(fp_raw, list):
        fun_points = [str(x).strip() for x in fp_raw if str(x).strip()]
    else:
        fun_points = []

    synopsis_final = core_attraction or (" → ".join(base["flow_chain"]) if base["flow_chain"] else "-")
    return {
        "report_kind": "douyin_viral",
        "audio_mode": base["audio_mode"],
        "highlight_frames": base["highlight_frames"],
        "flow_chain": base["flow_chain"],
        "segments": base["segments"],
        "core_attraction": synopsis_final,
        "video_synopsis": synopsis_final,
        "hook_10s": hook_10s,
        "mechanic_deep_dive_title": mech_title,
        "mechanic_deep_dive": mech_body,
        "why_high_freedom": why_high_freedom,
        "playable_highlights": playable_highlights,
        "viral_formulas": viral_formulas,
        "user_psychology": user_psych or "-",
        "pacing_formula": pacing_formula,
        "viral_logic": viral_list or ["-"],
        "comment_insights": {
            "vibe_summary": vibe_summary,
            "fun_points": fun_points,
        },
        "core_logic": {
            "hook_3s": hook_10s,
            "overall_flow": user_psych or synopsis_final,
            "why_it_works": viral_list or ["-"],
        },
    }


def analyze_douyin_viral_with_codex(
    frames: List[Dict[str, Any]],
    audio_info: Dict[str, Any],
    transcript_info: Dict[str, Any],
    douyin_meta: Dict[str, Any],
    title_hint: str,
    duration: float,
    config: Dict[str, Any],
    progress_cb: Optional[Callable[[int, str, Optional[Dict[str, Any]]], None]] = None,
) -> Dict[str, Any]:
    """Run Douyin viral video teardown (first 10s hook + coarse story + hot comments + user psychology & viral logic)."""
    eff = resolve_effective_codex_config(config)
    if not eff["ok"]:
        return {"ok": False, "error": eff.get("error") or "未检测到可用的 CC Switch / Codex 配置。"}

    if progress_cb:
        progress_cb(32, f"正在打包黄金前10秒关键帧、粗粒度全片拼图与高赞热评，发送给 {eff['model']}…", None)

    visual_inputs = _prepare_douyin_visual_inputs(frames)
    if not visual_inputs:
        return {"ok": False, "error": "未生成可供视觉分析的关键帧图像。"}

    prompt = _build_douyin_viral_prompt(frames, audio_info, transcript_info, douyin_meta, title_hint, duration)
    default_vo = (transcript_info or {}).get("voiceover_mode") or "对白/音效驱动"
    timeout_sec = max(210.0, float(eff.get("timeout_sec") or 210))
    max_retries = max(1, min(2, int(config.get("max_retries", 2))))
    use_medium_effort = True

    def _build_payload(wire_api: str) -> Tuple[str, Dict[str, Any]]:
        if wire_api == "responses":
            content: List[Dict[str, Any]] = []
            for caption, data_url in visual_inputs:
                content.append({"type": "input_text", "text": caption})
                content.append({"type": "input_image", "image_url": data_url})
            content.append({"type": "input_text", "text": prompt})
            body_resp: Dict[str, Any] = {
                "model": eff["model"],
                "input": [{"role": "user", "content": content}],
                "max_output_tokens": 8000,
            }
            if use_medium_effort:
                body_resp["reasoning"] = {"effort": "medium"}
            return (f"{eff['base_url']}/responses", body_resp)
        content_cc: List[Dict[str, Any]] = []
        for caption, data_url in visual_inputs:
            content_cc.append({"type": "text", "text": caption})
            content_cc.append({"type": "image_url", "image_url": {"url": data_url}})
        content_cc.append({"type": "text", "text": prompt})
        return (
            f"{eff['base_url']}/chat/completions",
            {
                "model": eff["model"],
                "messages": [{"role": "user", "content": content_cc}],
                "max_tokens": 6500,
            },
        )

    wire_api = eff["wire_api"]
    last_error = ""
    retries_used = 0
    t0 = time.time()

    for attempt in range(max_retries + 1):
        if progress_cb:
            retry_tip = f"（第 {attempt} 次重试）" if attempt > 0 else ""
            progress_cb(
                48 + attempt * 10,
                f"正在由 {eff['model']} 拆解抖音前 10 秒钩子、热评梗点与起量心理{retry_tip}…",
                {"retry_count": retries_used},
            )
        try:
            url, payload = _build_payload(wire_api)
            status, data, raw = _post_json_endpoint(url, eff["api_key"], payload, timeout_sec=timeout_sec)
            if status == 400 and wire_api == "responses" and use_medium_effort:
                use_medium_effort = False
                url, payload = _build_payload(wire_api)
                status, data, raw = _post_json_endpoint(url, eff["api_key"], payload, timeout_sec=timeout_sec)
            if status in (404, 405) and wire_api == "responses":
                wire_api = "chat"
                url, payload = _build_payload(wire_api)
                status, data, raw = _post_json_endpoint(url, eff["api_key"], payload, timeout_sec=timeout_sec)

            if status >= 400:
                err_msg = ""
                if isinstance(data.get("error"), dict):
                    err_msg = str(data["error"].get("message") or data["error"])
                elif data.get("detail"):
                    err_msg = str(data["detail"])
                else:
                    err_msg = raw[:280]
                last_error = f"API 返回 HTTP {status}：{err_msg}"
                if status in (401, 403):
                    break
                retries_used += 1
                time.sleep(1.2)
                continue

            text_out = _extract_responses_text(data)
            parsed = _extract_json_object(text_out)
            if not parsed or not parsed.get("segments"):
                last_error = "旗舰模型返回内容未能解析为结构化 JSON，正在自动重试…"
                retries_used += 1
                time.sleep(1.0)
                continue

            normalized = _normalize_douyin_viral_report(parsed, default_vo)
            if not normalized.get("segments"):
                last_error = "旗舰模型返回的抖音分段列表均无效，正在自动重试…"
                retries_used += 1
                time.sleep(1.0)
                continue
            if progress_cb:
                progress_cb(94, "抖音爆款拆解完成，正在整合热评梗点与阶段缩略图…", {"retry_count": retries_used})
            return {
                "ok": True,
                "model": eff["model"],
                "base_url": eff["base_url"],
                "source": eff["source"],
                "images_sent": len(visual_inputs),
                "retry_count": retries_used,
                "elapsed_sec": round(time.time() - t0, 2),
                "data": normalized,
            }
        except Exception as exc:
            last_error = f"调用旗舰视觉 API 异常：{exc}"
            retries_used += 1
            time.sleep(1.2)

    return {
        "ok": False,
        "model": eff["model"],
        "error": last_error or "旗舰视觉模型分析失败，请检查 CC Switch 供应商网络状态后重试。",
    }
