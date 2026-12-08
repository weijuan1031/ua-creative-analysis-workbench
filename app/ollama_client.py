from __future__ import annotations

import base64
import io
import json
import re
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import httpx
from PIL import Image

from app.xianjian_kb import HUMAN_EDITOR_STYLE_GUIDE, XIANJIAN_VISION_GLOSSARY

DEFAULT_OLLAMA_CONFIG: Dict[str, Any] = {
    "analysis_mode": "remote_ollama",
    "ollama_enabled": True,
    "ollama_host": "",
    "ollama_port": 11434,
    "ollama_model": "qwen3-vl:8b",
    "batch_size": 2,
    "image_max_side": 768,
    "num_ctx": 4096,
    "max_retries": 2,
    "timeout_sec": 120,
    "mkt_cookie": "",
}


def build_ollama_base_url(host: str, port: Any = 11434) -> str:
    h = (host or "").strip()
    if not h:
        return ""
    if h.startswith("http://") or h.startswith("https://"):
        base = h.rstrip("/")
        # Append port only if no explicit port in host URL
        after_scheme = base.split("://", 1)[1]
        if ":" not in after_scheme.split("/")[0] and port:
            base = f"{base}:{int(port)}"
        return base
    h = h.rstrip("/")
    if ":" in h:
        return f"http://{h}"
    return f"http://{h}:{int(port or 11434)}"


def test_ollama_connection(host: str, port: Any = 11434, model_name: str = "") -> Dict[str, Any]:
    """Check remote Ollama server reachability, version, latency, and installed models."""
    base_url = build_ollama_base_url(host, port)
    if not base_url:
        return {
            "ok": False,
            "error": "请先填写远程 Windows 电脑的局域网 IP 地址（例如 192.168.1.88）。",
        }

    t0 = time.time()
    try:
        with httpx.Client(timeout=8.0, trust_env=False) as client:
            ver_resp = client.get(f"{base_url}/api/version")
            if ver_resp.status_code >= 400:
                return {
                    "ok": False,
                    "base_url": base_url,
                    "error": f"服务器响应异常 HTTP {ver_resp.status_code}",
                }
            version = (ver_resp.json() or {}).get("version", "unknown")

            tags_resp = client.get(f"{base_url}/api/tags")
            models_raw = (tags_resp.json() or {}).get("models", []) if tags_resp.status_code < 400 else []
            models = [
                {
                    "name": m.get("name", ""),
                    "size_gb": round((m.get("size") or 0) / (1024 ** 3), 2),
                }
                for m in models_raw
                if m.get("name")
            ]

        latency_ms = int((time.time() - t0) * 1000)
        target = (model_name or "").strip()
        model_names = [m["name"] for m in models]
        target_found = False
        if target:
            target_found = any(n == target or n.startswith(target + ":") or target == n.split(":")[0] for n in model_names)

        hint = ""
        if not models:
            hint = "连接成功，但远程 Ollama 尚未拉取任何模型，请在 Windows 端运行：ollama pull qwen3-vl:8b"
        elif target and not target_found:
            hint = f"连接成功，但未找到模型「{target}」。可在下方已安装列表中点选，或在 Windows 端运行：ollama pull {target}"
        else:
            hint = f"连接正常（延迟 {latency_ms}ms），目标模型已就绪，可直接开始视觉拉片分析！"

        return {
            "ok": True,
            "base_url": base_url,
            "version": version,
            "latency_ms": latency_ms,
            "models": models,
            "target_model_found": target_found,
            "hint": hint,
        }
    except httpx.ConnectTimeout:
        return {
            "ok": False,
            "base_url": base_url,
            "error": (
                f"连接 {base_url} 超时。请检查：① 两台电脑是否在同一公司局域网；"
                "② Windows 端是否已设置环境变量 OLLAMA_HOST=0.0.0.0:11434 并重启 Ollama；"
                "③ Windows 防火墙是否已放行 TCP 11434 端口。"
            ),
        }
    except httpx.ConnectError as exc:
        return {
            "ok": False,
            "base_url": base_url,
            "error": (
                f"无法连接到 {base_url}（连接被拒绝）。请确认 Windows 端 Ollama 正在运行且监听 0.0.0.0:11434（而非仅 127.0.0.1）。详情：{exc}"
            ),
        }
    except httpx.RemoteProtocolError as exc:
        return {
            "ok": False,
            "base_url": base_url,
            "error": (
                f"连接 {base_url} 后对方无响应直接断开了（{exc}）。通常只有 2 个原因："
                "① Windows 端 Ollama 还没打开「Settings → Expose Ollama to the network」或防火墙拦截了 11434 端口；"
                "② Mac 开启的 VPN（增强模式/虚拟网卡）接管了局域网连接，导致 11434 连接失败被转成了空断连。"
            ),
        }
    except Exception as exc:
        return {
            "ok": False,
            "base_url": base_url,
            "error": f"测试失败：{exc}",
        }


def _resize_frame_to_b64(frame_path: Path, max_side: int = 768, quality: int = 80) -> str:
    """Resize image cleanly before sending to RTX 3060 to keep VRAM & vision token usage low."""
    with Image.open(frame_path) as im:
        rgb = im.convert("RGB")
        w, h = rgb.size
        if max(w, h) > max_side:
            rgb.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        rgb.save(buf, format="JPEG", quality=quality, optimize=True)
        return base64.b64encode(buf.getvalue()).decode("ascii")


def _extract_json_object(raw_text: str) -> Dict[str, Any]:
    cleaned = (raw_text or "").strip()
    # Strip Qwen3 <think>...</think> blocks if model emits thinking trace
    cleaned = re.sub(r"<think>.*?</think>", "", cleaned, flags=re.S).strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.S)
    if fence:
        cleaned = fence.group(1)
    else:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            cleaned = cleaned[start : end + 1]
    parsed = json.loads(cleaned)
    if not isinstance(parsed, dict):
        raise ValueError(f"Ollama JSON 根节点须为对象而非 {type(parsed).__name__}")
    return parsed


def _ollama_chat_with_retry(
    base_url: str,
    model: str,
    prompt: str,
    images_b64: Optional[List[str]],
    num_ctx: int,
    num_predict: int,
    timeout_sec: float,
    max_retries: int,
    on_retry: Optional[Callable[[int, str], None]] = None,
    shrink_images_fn: Optional[Callable[[], List[str]]] = None,
    temperature: float = 0.15,
) -> Dict[str, Any]:
    """Call native Ollama API with RTX-3060-safe options, fast Qwen3 closed-think mode, and automatic fallback/retry."""
    last_err = ""
    cur_images = images_b64
    cur_predict = int(num_predict)
    use_qwen3_fast = "qwen3" in (model or "").lower()

    for attempt in range(max_retries + 1):
        try:
            with httpx.Client(timeout=timeout_sec, trust_env=False) as client:
                if use_qwen3_fast:
                    # Fast closed-think path for Qwen3-VL thinking checkpoints: skips multi-thousand-token think essays
                    img_tags = "".join(f"[img-{i}]" for i in range(len(cur_images or [])))
                    raw_prompt = (
                        f"<|im_start|>user\n{img_tags}{prompt}<|im_end|>\n"
                        f"<|im_start|>assistant\n<think>\n</think>\n"
                    )
                    gen_payload: Dict[str, Any] = {
                        "model": model,
                        "prompt": raw_prompt,
                        "raw": True,
                        "format": "json",
                        "stream": False,
                        "keep_alive": "10m",
                        "options": {
                            "num_ctx": int(num_ctx),
                            "temperature": float(temperature),
                            "num_predict": cur_predict,
                            "stop": ["<|im_end|>"],
                        },
                    }
                    if cur_images:
                        gen_payload["images"] = cur_images
                    resp = client.post(f"{base_url}/api/generate", json=gen_payload)
                    if resp.status_code in (400, 404, 405):
                        # Fallback cleanly to standard /api/chat in the same attempt (works even when max_retries=0)
                        use_qwen3_fast = False
                    else:
                        if resp.status_code >= 400:
                            raise RuntimeError(f"Ollama HTTP {resp.status_code}: {(resp.text or '')[:260]}")
                        data = resp.json()
                        content = (data.get("response") or "").strip()
                        done_reason = data.get("done_reason") or ""

                if not use_qwen3_fast:
                    msg: Dict[str, Any] = {"role": "user", "content": prompt}
                    if cur_images:
                        msg["images"] = cur_images
                    chat_payload: Dict[str, Any] = {
                        "model": model,
                        "messages": [msg],
                        "stream": False,
                        "format": "json",
                        "keep_alive": "10m",
                        "options": {
                            "num_ctx": int(num_ctx),
                            "temperature": float(temperature),
                            "num_predict": max(cur_predict, 1800),
                        },
                    }
                    resp = client.post(f"{base_url}/api/chat", json=chat_payload)
                    if resp.status_code >= 400:
                        raise RuntimeError(f"Ollama HTTP {resp.status_code}: {(resp.text or '')[:260]}")
                    data = resp.json()
                    message = data.get("message") or {}
                    content = (message.get("content") or "").strip()
                    done_reason = data.get("done_reason") or ""

            if not content:
                if done_reason == "length":
                    cur_predict = min(4096, cur_predict + 800)
                    raise RuntimeError("输出达到长度上限，准备加大 num_predict 重试")
                raise RuntimeError("Ollama 返回空内容")

            try:
                parsed = _extract_json_object(content)
            except Exception as parse_exc:
                if done_reason == "length":
                    cur_predict = min(4096, cur_predict + 800)
                    raise RuntimeError(f"输出在长度上限处被截断（{parse_exc}），加大 num_predict 重试")
                raise
            return {
                "ok": True,
                "data": parsed,
                "eval_count": data.get("eval_count"),
                "prompt_eval_count": data.get("prompt_eval_count"),
            }
        except Exception as exc:
            last_err = str(exc)
            if attempt < max_retries:
                if on_retry:
                    on_retry(attempt + 1, last_err)
                # Shrink image resolution on retry to relieve RTX 3060 VRAM / speed up inference
                if shrink_images_fn is not None and attempt == 0:
                    try:
                        cur_images = shrink_images_fn()
                    except Exception:
                        pass
                time.sleep(1.5 * (attempt + 1))

    return {"ok": False, "error": last_err}


def _fmt_sec(sec: float) -> str:
    s = max(0.0, float(sec))
    return f"{int(s // 60):02d}:{int(round(s % 60)):02d}"


def _build_batch_prompt(
    batch_idx: int,
    total_batches: int,
    batch_frames: List[Dict[str, Any]],
    transcript_segments: List[Dict[str, Any]],
    sfx_spikes: List[Dict[str, Any]],
    title_hint: str,
) -> str:
    t_start = batch_frames[0]["timestamp"]
    t_end = batch_frames[-1]["timestamp"]
    frame_desc = []
    for i, f in enumerate(batch_frames):
        line = f"图{i+1}({f['time_str']}):"
        if f.get("ocr_text"):
            line += f" 画面字[{f['ocr_text'][:110]}]"
        else:
            line += " 无明显字幕"
        frame_desc.append(line)

    # Strictly match spoken lines & SFX spikes inside this batch window (no cross-segment leaking!)
    win_start = max(0.0, t_start - 0.5)
    win_end = t_end + 0.6
    spoken = [
        f"[{s['time_str']}] {s['text']}"
        for s in transcript_segments
        if s["start"] <= win_end and s["end"] >= win_start
    ]
    spikes = [
        f"{sp['time_str']}({sp.get('short_tag') or sp.get('type_label') or '强音效'})"
        for sp in sfx_spikes
        if win_start <= sp["timestamp"] <= win_end
    ]

    return f"""你是《仙侠 RPG 示例项目》买量素材拉片员。正在看视频「{title_hint}」的第 {batch_idx}/{total_batches} 批画面（{batch_frames[0]['time_str']} ~ {batch_frames[-1]['time_str']}）。

{XIANJIAN_VISION_GLOSSARY}

## 本批帧与音字线索（注意区分：画面字幕/实拍内容 vs 口播旁白！）
{chr(10).join(frame_desc)}
- 本段口播旁白（仅作听觉参考，旁白提到的福利人物不要当成画面里出现的人！语音识别偶有同音错字，以画面字幕为准）：{" ；".join(spoken) if spoken else "无口播（纯画面/音效）"}
- 本段强音效时间点：{", ".join(spikes) if spikes else "无"}

## 看图要求（严格按人话写这2张图里真实发生的事，不写外貌代称、不念商城设置图标！）
1. 人物一律直呼其名（主角剑客、紫衣侠女、蛇身青衣女主、六臂巨神BOSS），队友写「主角剑客和紫衣侠女」「三人合战六臂巨神BOSS」，绝不能写「主角剑客VS紫衣侠女」或「白衣马尾男/紫衣长发女/红发半人半蛇尾」，也别把「山谷练级称号」当角色！
2. UI 只说有没有**仙侠示例1端游经典UI**（登录页、底部复古头像血蓝条、棕色木纹法术栏、紫框对话、白底经验弹窗），绝不念右侧商城/成就/背包/设置按钮！
3. 地图与机关：看清具体是哪张地图，有没有按台子按钮开壁画密道；
4. 开箱与爆装：有没有开宝箱或弹出装备/伙伴卡？读出卡名；
5. 画面归画面、口播归口播：旁白/字幕里的福利（如“送青衫侠客送红衣少女”）只放进 `audio_cue`，别当成画面里的人。

严格返回 JSON：
{{
  "headline": "6-16字说人话概括这2张图的核心内容（直接用角色名和玩法词）",
  "map_name": "具体地图名（12字内，如：经典端游登录页/宗门密道室/古塔迷宫砖石层/古塔迷宫血池层/古塔迷宫底层血海/地宫密道）",
  "characters_and_boss": "直接写规范名与关系（如：主角剑客与紫衣侠女打小怪 / 解救蛇身青衣女主 / 三人合战六臂巨神BOSS；无人写无）",
  "ui_style": "仅写是否出现仙侠示例1端游经典UI（如：端游登录页 / 端游经验弹窗 / 端游底部血蓝条+木纹技能栏 / 常规画面）",
  "chest_or_drops": "是否开箱或爆装？写具体武器/伙伴名，没有写无",
  "visual_events": "用自然大白话说清这2张图里发生了什么动作/机关/剧情（35字内，禁外貌代称和商城图标）",
  "audio_cue": "本段口播核心意思或强音效配合（25字内，没有写无）"
}}"""


def _build_synthesis_prompt(
    title_hint: str,
    duration: float,
    audio_info: Dict[str, Any],
    transcript_info: Dict[str, Any],
    batch_results: List[Dict[str, Any]],
) -> str:
    vo_mode = transcript_info.get("voiceover_mode") or ("无口播 · 纯画面音效流" if not transcript_info.get("full_text") else "口播+画面")

    # Compact, crystal-clear batch timeline table with explicit B1..BN IDs so Stage 2 NEVER drifts timestamps!
    lines = []
    for b in batch_results:
        bid = b["batch_id"]
        parts = [
            f"[B{bid} {b['time_range']}] {b.get('headline', '')}",
            f"地图:{b.get('map_name', '-')}",
            f"角色/BOSS:{b.get('characters_and_boss', '-')}",
            f"UI:{b.get('ui_style', '-')}",
        ]
        drops = b.get("chest_or_drops", "")
        if drops and drops not in ("无", "无。", "-"):
            parts.append(f"宝箱/爆装:{drops}")
        if b.get("visual_events"):
            parts.append(f"画面:{b['visual_events']}")
        if b.get("audio_cue"):
            parts.append(f"声音:{b['audio_cue']}")
        lines.append(" | ".join(parts))

    spikes = [
        f"{s.get('time_str', '')}({s.get('short_tag') or '强音效'})"
        for s in (audio_info.get("sfx_spikes") or [])
        if s.get("time_str")
    ]

    return f"""你是做了 8 年《仙侠示例》买量的资深创意总监，现在在会议室直接给剪辑和策划口头拆这条素材「{title_hint}」（全长 {duration:.1f}s，{vo_mode}，强音效点：{", ".join(spikes) or "无显著峰值"}）。

## 逐批看图原始记录（B1 ~ B{len(batch_results)}，注意清洗掉里面任何生硬的AI词）
{chr(10).join(lines)}

## 口播摘要
{(transcript_info.get("full_text") or "无口播（纯画面 + 原声音效驱动）")[:360]}

{HUMAN_EDITOR_STYLE_GUIDE}

## 合并与写作要求（少废话、讲人话、有编导味！）
1. 按真正的内容转折合并成 **5 到 8 个干净段落**（每段必须填 `"batch_ids": [...]`，从 1 到 {len(batch_results)} 严格连续覆盖所有批次，不要把重复的结尾画面拆成两段！）；
2. **关键节点各自成段**：登录页开场、按台子开壁画密道解谜、打小怪、切换多张地图连开宝箱爆装、解救蛇身青衣女主剧情、端游UI打经典BOSS、结尾三连奖励——只要片子里出现了，就清清楚楚拆出来！
3. **重写成真人编导口吻**：
   - `headline`（6-15字）：像人写的分镜标题，一眼懂核心（不要堆砌地名或乱写VS）；
   - `key_elements`（30-65字）：用自然流畅的中文讲清「在哪张地图、谁在干嘛、用了什么端游老UI、开了几次箱爆了什么武器、配了什么音效或口播」——绝不写成「A·B·C·商城按钮」的机器人报菜名！
   - `logic_role`（15-30字）：用大白话说清这一段为什么这么剪、爽在哪、抓谁（**严禁出现“强化/刺激/唤起/提升/锚定/闭环/渴望/收集欲/记忆点/沉浸感”这些AI套话！**）；
4. `core_logic` 直接说透整条片子的核心打法：前3秒靠什么留人、核心玩法和爽点链条（比如解谜切迷宫、几次开宝箱爆装的爽感、经典剧情和端游UI情怀）、以及3句真正能拿去跟团队复盘的大白话结论。

严格返回以下 JSON（不要输出 JSON 以外任何文字）：
{{
  "audio_mode": "{vo_mode}",
  "segments": [
    {{
      "batch_ids": [1],
      "headline": "6-15字大白话分镜标题",
      "key_elements": "用流畅人话写清本段地图、角色动作、端游老UI、开箱武器、音效或口播（禁机器人代称和商城图标）",
      "logic_role": "大白话说透这段为什么这么放、抓哪类人或给什么爽感（禁AI公文套话）"
    }}
  ],
  "core_logic": {{
    "hook_3s": "大白话一句话说透前3秒靠什么留人",
    "overall_flow": "大白话讲透整条片子的编排思路和爽感推进（例如：开场怎么抓老玩家→怎么进玩法→核心爽点是什么→最后怎么拉高潮）",
    "why_it_works": [
      "复盘干货1（大白话，直击核心玩法或情怀卖点）",
      "复盘干货2",
      "复盘干货3（如有画音断层或瑕疵直接点出）"
    ]
  }}
}}"""


def _lock_segment_timestamps(
    raw_segments: List[Dict[str, Any]],
    batch_results: List[Dict[str, Any]],
    duration: float,
) -> List[Dict[str, Any]]:
    """Deterministically lock every segment's time_range and start_sec from real batch_ids so timestamps NEVER drift."""
    if not batch_results:
        return raw_segments
    by_id = {int(b["batch_id"]): b for b in batch_results}
    total_b = len(batch_results)

    cleaned: List[Dict[str, Any]] = []
    covered: set = set()
    for seg in raw_segments:
        raw_ids = seg.get("batch_ids") or []
        valid_ids = sorted({int(x) for x in raw_ids if str(x).isdigit() and int(x) in by_id})
        if not valid_ids:
            continue
        # Remove already-covered IDs if LLM slightly overlapped adjacent segments
        fresh_ids = [x for x in valid_ids if x not in covered]
        if not fresh_ids:
            continue
        covered.update(fresh_ids)
        b_first = by_id[fresh_ids[0]]
        b_last = by_id[fresh_ids[-1]]
        t_start = float(b_first["start_sec"])
        # End at next batch's start or last batch's end for smooth continuous timeline
        next_b = by_id.get(fresh_ids[-1] + 1)
        t_end = float(next_b["start_sec"]) if next_b else min(float(duration or b_last["end_sec"]), max(float(b_last["end_sec"]), t_start + 1.0))
        cleaned.append({
            "time_range": f"{_fmt_sec(t_start)} - {_fmt_sec(t_end)}",
            "start_sec": round(t_start, 1),
            "batch_ids": fresh_ids,
            "headline": (seg.get("headline") or b_first.get("headline") or "关键画面段").strip(),
            "key_elements": (seg.get("key_elements") or "").strip() or _format_batch_elements(b_first),
            "logic_role": (seg.get("logic_role") or "推进核心玩法展示").strip(),
        })

    # If the model missed any batch completely (e.g., forgot a middle plot beat!), restore it automatically so ZERO beats vanish!
    missing = [bid for bid in range(1, total_b + 1) if bid not in covered]
    if missing:
        # Group consecutive missing IDs
        groups: List[List[int]] = []
        for bid in missing:
            if not groups or bid != groups[-1][-1] + 1:
                groups.append([bid])
            else:
                groups[-1].append(bid)
        for grp in groups:
            b_first = by_id[grp[0]]
            b_last = by_id[grp[-1]]
            t_start = float(b_first["start_sec"])
            next_b = by_id.get(grp[-1] + 1)
            t_end = float(next_b["start_sec"]) if next_b else float(duration or b_last["end_sec"])
            cleaned.append({
                "time_range": f"{_fmt_sec(t_start)} - {_fmt_sec(t_end)}",
                "start_sec": round(t_start, 1),
                "batch_ids": grp,
                "headline": b_first.get("headline") or "补充画面段",
                "key_elements": "；".join(_format_batch_elements(by_id[g]) for g in grp)[:120],
                "logic_role": b_first.get("audio_cue") or "补全画面节奏节点",
            })

    cleaned.sort(key=lambda s: float(s.get("start_sec", 0.0)))
    # Merge adjacent duplicate trailing segments (e.g. identical 2-3s reward/logo cards)
    merged: List[Dict[str, Any]] = []
    for seg in cleaned:
        if merged:
            prev = merged[-1]
            # Same headline or identical ending drops -> cleanly merge time range
            if prev["headline"] == seg["headline"]:
                end_part = seg["time_range"].split("-")[-1].strip()
                start_part = prev["time_range"].split("-")[0].strip()
                prev["time_range"] = f"{start_part} - {end_part}"
                prev["batch_ids"] = sorted(set((prev.get("batch_ids") or []) + (seg.get("batch_ids") or [])))
                continue
        merged.append(seg)
    return merged if merged else _batches_to_segments(batch_results)


def _format_batch_elements(b: Dict[str, Any]) -> str:
    bits = []
    if b.get("map_name") and b["map_name"] not in ("-", "未知"):
        bits.append(f"地图：{b['map_name']}")
    if b.get("characters_and_boss") and b["characters_and_boss"] not in ("-", "无"):
        bits.append(f"角色：{b['characters_and_boss']}")
    if b.get("ui_style") and b["ui_style"] not in ("-", "常规UI", "无"):
        bits.append(f"UI：{b['ui_style']}")
    if b.get("chest_or_drops") and b["chest_or_drops"] not in ("-", "无", "无。"):
        bits.append(f"爆装：{b['chest_or_drops']}")
    if b.get("visual_events"):
        bits.append(b["visual_events"])
    if b.get("audio_cue"):
        bits.append(b["audio_cue"])
    return " · ".join(bits) or "-"


def analyze_video_with_remote_ollama(
    frames: List[Dict[str, Any]],
    audio_info: Dict[str, Any],
    transcript_info: Dict[str, Any],
    title_hint: str,
    duration: float,
    config: Dict[str, Any],
    progress_cb: Optional[Callable[[int, str, Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    """Two-stage RTX-3060-friendly Map-Reduce visual analysis using remote Ollama + Qwen3-VL."""
    base_url = build_ollama_base_url(config.get("ollama_host", ""), config.get("ollama_port", 11434))
    model = (config.get("ollama_model") or "qwen3-vl:8b").strip()
    batch_size = max(1, min(4, int(config.get("batch_size") or 2)))
    max_side = max(384, min(1024, int(config.get("image_max_side") or 768)))
    num_ctx = max(2048, min(8192, int(config.get("num_ctx") or 4096)))
    max_retries = max(0, min(4, int(config.get("max_retries") if config.get("max_retries") is not None else 2)))
    timeout_sec = max(30, min(300, int(config.get("timeout_sec") or 120)))

    if not base_url:
        return {"ok": False, "error": "未配置远程 Ollama 服务器 IP"}
    if not frames:
        return {"ok": False, "error": "没有可供视觉分析的关键帧"}

    # Split frames into small batches tailored for RTX 3060 VRAM
    batches: List[List[Dict[str, Any]]] = [
        frames[i : i + batch_size] for i in range(0, len(frames), batch_size)
    ]
    total_batches = len(batches)
    total_retries = 0
    batch_results: List[Dict[str, Any]] = []
    failed_batches = 0

    transcript_segs = transcript_info.get("segments") or []
    sfx_spikes = audio_info.get("sfx_spikes") or []

    for idx, b_frames in enumerate(batches, start=1):
        pct = 24 + int(((idx - 1) / max(1, total_batches)) * 56)
        span_str = f"{b_frames[0]['time_str']}–{b_frames[-1]['time_str']}"
        if progress_cb:
            progress_cb(
                pct,
                f"正在调用远程 3060 ({model}) 分析第 {idx}/{total_batches} 批画面（{span_str}）…",
                {"batch_current": idx, "batch_total": total_batches, "retry_count": total_retries},
            )

        valid_paths = [Path(f["file_path"]) for f in b_frames if f.get("file_path") and Path(f["file_path"]).exists()]
        imgs_b64 = [_resize_frame_to_b64(p, max_side=max_side, quality=84) for p in valid_paths]
        batch_prompt = _build_batch_prompt(idx, total_batches, b_frames, transcript_segs, sfx_spikes, title_hint)

        def _on_batch_retry(attempt_num: int, err: str) -> None:
            nonlocal total_retries
            total_retries += 1
            if progress_cb:
                progress_cb(
                    pct,
                    f"第 {idx}/{total_batches} 批波动，正在降分辨率自动重试（第 {attempt_num}/{max_retries} 次）…",
                    {"batch_current": idx, "batch_total": total_batches, "retry_count": total_retries},
                )

        def _shrink_imgs() -> List[str]:
            smaller = max(384, min(512, max_side - 200))
            return [_resize_frame_to_b64(p, max_side=smaller, quality=74) for p in valid_paths]

        # Strictly cap context at 4096 when batch_size<=2 so RTX 3070 8GB VRAM stays 100% GPU-offloaded with zero KV-cache reload!
        eff_batch_ctx = num_ctx if len(imgs_b64) <= 2 else max(num_ctx, len(imgs_b64) * 1150 + 1400)
        res = _ollama_chat_with_retry(
            base_url=base_url,
            model=model,
            prompt=batch_prompt,
            images_b64=imgs_b64,
            num_ctx=eff_batch_ctx,
            num_predict=750,
            timeout_sec=float(timeout_sec),
            max_retries=max_retries,
            on_retry=_on_batch_retry,
            shrink_images_fn=_shrink_imgs,
        )

        b_start = round(float(b_frames[0]["timestamp"]), 1)
        b_end = round(float(b_frames[-1]["timestamp"]), 1)
        if res.get("ok"):
            item = res["data"]
            item["batch_id"] = idx
            item["start_sec"] = b_start
            item["end_sec"] = b_end
            item["time_range"] = f"{b_frames[0]['time_str']} - {b_frames[-1]['time_str']}"
            batch_results.append(item)
        else:
            failed_batches += 1
            # If the very first batch fails completely with connection error, abort early instead of wasting all batches
            err_low = (res.get("error") or "").lower()
            if idx == 1 and ("connect" in err_low or "refused" in err_low or "disconnected" in err_low):
                return {
                    "ok": False,
                    "error": f"远程 Ollama ({base_url}) 连接失败：{res.get('error')}",
                    "retry_count": total_retries,
                }
            batch_results.append({
                "batch_id": idx,
                "time_range": f"{b_frames[0]['time_str']} - {b_frames[-1]['time_str']}",
                "start_sec": b_start,
                "end_sec": b_end,
                "headline": f"第{idx}批画面（视觉解析超时，保留OCR记录）",
                "map_name": "解析超时",
                "characters_and_boss": "-",
                "ui_style": "-",
                "chest_or_drops": "无",
                "visual_events": " / ".join(f.get("ocr_text", "") for f in b_frames if f.get("ocr_text")) or "无字幕",
                "audio_cue": "请查看原片对应秒数",
            })

    if failed_batches == total_batches:
        return {
            "ok": False,
            "error": f"所有 {total_batches} 批视觉分析均失败，请检查 Windows 端 Ollama 日志与显存占用。",
            "retry_count": total_retries,
        }

    # Stage 2: Text-only Reduce pass to synthesize the concise whole-video logic chain & segments
    if progress_cb:
        progress_cb(
            84,
            f"全部 {total_batches} 批画面已看完，正在汇总整片创意逻辑…",
            {"batch_current": total_batches, "batch_total": total_batches, "retry_count": total_retries},
        )

    synth_prompt = _build_synthesis_prompt(title_hint, duration, audio_info, transcript_info, batch_results)

    def _on_synth_retry(attempt_num: int, err: str) -> None:
        nonlocal total_retries
        total_retries += 1
        if progress_cb:
            progress_cb(
                88,
                f"整片逻辑汇总重试中（第 {attempt_num}/{max_retries} 次）…",
                {"batch_current": total_batches, "batch_total": total_batches, "retry_count": total_retries},
            )

    synth_res = _ollama_chat_with_retry(
        base_url=base_url,
        model=model,
        prompt=synth_prompt,
        images_b64=None,
        num_ctx=max(num_ctx, 4096),
        num_predict=1600,
        timeout_sec=float(timeout_sec),
        max_retries=max_retries,
        on_retry=_on_synth_retry,
        temperature=0.42,
    )

    if synth_res.get("ok"):
        data = _polish_human_report(synth_res["data"])
        raw_segs = data.get("segments") or []
        if raw_segs and any(isinstance(s.get("batch_ids"), list) and s.get("batch_ids") for s in raw_segs):
            data["segments"] = _lock_segment_timestamps(raw_segs, batch_results, duration)
        elif not raw_segs:
            data["segments"] = _batches_to_segments(batch_results)
        # Keep flow_chain strictly 1:1 aligned with segments so every pill jumps cleanly to its timestamp
        data["flow_chain"] = [s.get("headline", "") for s in data["segments"] if s.get("headline")]
        return {
            "ok": True,
            "data": data,
            "model": model,
            "base_url": base_url,
            "batches": total_batches,
            "failed_batches": failed_batches,
            "retry_count": total_retries,
            "batch_details": batch_results,
        }

    # Graceful degrade: if final reduce pass fails, still deliver the real per-batch visual breakdown!
    segs = _batches_to_segments(batch_results)
    return {
        "ok": True,
        "data": {
            "audio_mode": transcript_info.get("voiceover_mode") or "视觉分批模式",
            "flow_chain": [s["headline"] for s in segs],
            "segments": segs,
            "core_logic": {
                "hook_3s": segs[0]["key_elements"] if segs else "-",
                "overall_flow": " → ".join(s["headline"] for s in segs),
                "why_it_works": [
                    f"已完成 {total_batches} 批远程视觉看图（汇总阶段超时，已直接保留逐批真实看图结果）。"
                ],
            },
        },
        "model": model,
        "base_url": base_url,
        "batches": total_batches,
        "failed_batches": failed_batches,
        "retry_count": total_retries,
        "batch_details": batch_results,
    }


_ROBOTIC_TEXT_FIXES = [
    ("白衣马尾持剑男", "主角剑客"),
    ("持剑白衣马尾男", "主角剑客"),
    ("白衣持剑男", "主角剑客"),
    ("白衣持剑人", "主角剑客"),
    ("白发持剑人", "主角剑客"),
    ("持剑黄衣男", "主角剑客"),
    ("紫衣长发甩紫鞭女", "紫衣侠女"),
    ("紫衣长发甩鞭女", "紫衣侠女"),
    ("紫衣长发持鞭女", "紫衣侠女"),
    ("紫衣长发女", "紫衣侠女"),
    ("紫衣持剑女", "紫衣侠女"),
    ("紫衣女", "紫衣侠女"),
    ("红发半人半蛇尾女", "蛇身青衣女主"),
    ("红发半人半蛇尾", "蛇身青衣女主"),
    ("绿白衣抱蛇尾女", "主角剑客解救蛇身青衣女主"),
    ("白衣男抱蛇尾女", "主角剑客抱住蛇身青衣女主"),
    ("粉发人鱼", "蛇身青衣女主"),
    ("红发人鱼", "蛇身青衣女主"),
    ("蛇尾女", "蛇身青衣女主"),
    ("主角剑客VS紫衣侠女", "主角剑客与紫衣侠女"),
    ("紫衣侠女VS主角剑客", "主角剑客与紫衣侠女"),
    ("主角剑客VS蛇身青衣女主", "主角剑客与蛇身青衣女主"),
    ("绝阳赤霄", "纯阳赤霄"),
]


def _clean_human_str(text: Any) -> str:
    s = str(text or "").strip()
    for bad, good in _ROBOTIC_TEXT_FIXES:
        if bad in s:
            s = s.replace(bad, good)
    # Strip boilerplate HUD icon spam if the model still echoed it
    s = re.sub(r"[·•，,、+＋\s]*(?:右上角|右侧|左下角|左上角|底部)?(?:商城|成就|背包|设置|任务|组队|战力显示|角色头像战力显示)(?:[/、+＋](?:商城|成就|背包|设置|任务|组队|图标|按钮)){1,6}(?:图标|按钮)?", "", s)
    s = re.sub(r"\s{2,}", " ", s).strip(" ·•，,")
    return s


def _polish_human_report(data: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(data, dict):
        return data
    out = dict(data)
    if isinstance(out.get("segments"), list):
        segs = []
        for seg in out["segments"]:
            if not isinstance(seg, dict):
                continue
            segs.append({
                **seg,
                "headline": _clean_human_str(seg.get("headline")),
                "key_elements": _clean_human_str(seg.get("key_elements")),
                "logic_role": _clean_human_str(seg.get("logic_role")),
            })
        out["segments"] = segs
    if isinstance(out.get("core_logic"), dict):
        cl = dict(out["core_logic"])
        cl["hook_3s"] = _clean_human_str(cl.get("hook_3s"))
        cl["overall_flow"] = _clean_human_str(cl.get("overall_flow"))
        if isinstance(cl.get("why_it_works"), list):
            cl["why_it_works"] = [_clean_human_str(w) for w in cl["why_it_works"] if _clean_human_str(w)]
        out["core_logic"] = cl
    return out


def _batches_to_segments(batch_results: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for b in batch_results:
        out.append({
            "time_range": b.get("time_range", ""),
            "start_sec": b.get("start_sec", 0),
            "headline": b.get("headline", "画面段"),
            "key_elements": _format_batch_elements(b),
            "logic_role": b.get("audio_cue") or "推进核心画面逻辑",
        })
    return out
