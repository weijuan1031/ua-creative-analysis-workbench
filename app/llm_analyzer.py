from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any, Dict, List, Optional

from .xianjian_kb import ANTI_CLICHE_RULES, XIANJIAN_VISION_GLOSSARY


def build_logic_prompt(context: Dict[str, Any]) -> str:
    """Pro multimodal buying-ops analysis prompt built specifically for uploading the ORIGINAL MP4 to Gemini Web / Google AI Studio."""
    media = context.get("media_info") or {}
    audio = context.get("audio_info") or {}
    transcript = context.get("transcript_info") or {}
    mkt = context.get("mkt_meta") or {}

    material_id = (
        context.get("material_id")
        or mkt.get("video_id")
        or context.get("record_id")
        or "未知素材ID"
    )
    title = (
        context.get("title")
        or mkt.get("creative_name")
        or context.get("raw_query")
        or "未命名素材"
    )
    dur = media.get("duration") or 0
    res = media.get("resolution") or "未知"
    vo_mode = transcript.get("voiceover_mode") or (
        "无口播 · 纯画面/音效/BGM驱动" if not transcript.get("full_text") else "口播 + 画面双轨驱动"
    )
    spikes = [s.get("time_str") for s in (audio.get("sfx_spikes") or []) if s.get("time_str")]
    ocr_lines = [
        f"{f.get('time_str')}: {f.get('ocr_text')}"
        for f in (media.get("frames") or [])
        if f.get("ocr_text")
    ][:18]
    whisper_text = (transcript.get("full_text") or "").strip()

    aux_block = [
        f"- 关联素材 ID：{material_id}",
        f"- 素材标题/文件名：{title}",
        f"- 原片规格：时长 {dur}s ｜ 分辨率 {res} ｜ 声音类型初判：{vo_mode}",
        f"- 自动检测强音效候选秒数：{', '.join(spikes) if spikes else '无明显突刺（请直接听原片细节音效）'}",
    ]
    if whisper_text:
        aux_block.append(f"- 离线语音听写参考（可能有同音错字，请以你直接听到的 MP4 原声为准）：{whisper_text[:450]}")
    if ocr_lines:
        aux_block.append("- 关键帧画面文字摘录（辅助参考）：\n  " + "\n  ".join(ocr_lines))

    return f"""你是《仙侠 RPG 示例项目》资深买量素材主编 + 仙侠示例系列骨灰级玩家。
我已经随本条消息上传了【原始 MP4 视频素材】，请你**直接观看完整视频画面并仔细聆听原片真实声音（含口播、角色台词、甩鞭/挥剑/开箱/技能/爆炸音效与 BGM 变化）**，不要只看下面辅助文字！

## 一、当前素材基础档案（仅作辅助定位，以原片 MP4 视听为准）
{chr(10).join(aux_block)}

## 二、仙侠示例买量拉片核心拆解要求（务必拆细、说人话、零套话！）
{XIANJIAN_VISION_GLOSSARY}

请按时间顺序逐段拆透这条素材，重点回答以下买量核心问题：
1. **前 3 秒吸睛钩子**：开场用什么精准抓人？（如：仙侠示例1 98端游登录界面抓老玩家 / 3D AI 第一人称强动作冲突 / 反常识口播吐槽？画面和声音怎么配合？）
2. **端游经典 UI 与画风识别**：是否全程或局部使用了《仙侠示例1》端游经典 UI（经典登录页、底部 2~3 人复古头像红蓝条、木纹法术栏、紫框剧情对话框、经验/文钱弹窗）？
3. **核心玩法与爽感细节**：
   - 有没有**机关解谜动作**（例如按台子按钮→墙上壁画打开进入密道、迷宫机关等）？
   - 切换了几张地图？请直接**查证并写明具体是哪几张仙侠示例经典地图**（如古塔迷宫上层砖石层 / 血池层 / 底层血海石台、地宫密道、古墓地宫、古镇客栈、擂台广场等）！
   - **一共开了几次宝箱 / 弹了几次装备卡？分别爆出了什么具体武器或伙伴名称**？节奏爽感强在哪里？
4. **经典 IP 剧情、角色动作与 BOSS**：
   - 出镜角色与招牌动作（如主角剑客挥剑、紫衣侠女甩鞭带鞭打音效、解救被铁链锁在石柱上的蛇身青衣女主等）；
   - 打的 BOSS 具体是谁（如古塔迷宫底层六臂六臂巨神BOSS、蛇妖、地宫炎魔BOSS等），技能特效和原声音效是什么？
5. **无口播 / 双轨配合诊断**：
   - 如果是**无口播素材**：重点写清每段画面动作、地图切换、开箱频次与原声音效如何支撑留存；
   - 如果是**有口播素材**：明确区分「画面在演什么」和「口播在讲什么」，指出两者是否贴合或存在画音断层（顺便纠正口播里的福利词，如“送青衫侠客、送红衣少女”是福利卖点，不要当成画面出镜角色）。

{ANTI_CLICHE_RULES}

## 三、输出格式要求（用于一键导入回本机「创意买量拉片工作台」）
请先用 2~3 句话给出你最一针见血的总评，然后在最后**严格输出一个完整的 ```json ... ``` 代码块**（按时间顺序拆成 **5~9 个清晰结构段**，每段 `time_range` 与 `start_sec` 精准对齐原片秒数）：

```json
{{
  "material_id": "{material_id}",
  "audio_mode": "{vo_mode}",
  "flow_chain": [
    "第1段精炼标签（6-16字）",
    "第2段精炼标签",
    "..."
  ],
  "segments": [
    {{
      "time_range": "00:00 - 00:03",
      "start_sec": 0.0,
      "headline": "6-16字一眼看懂的买量结构标签（与flow_chain一一对应）",
      "key_elements": "具体地图名 · 角色/BOSS · 是否端游经典UI · 机关/开箱次数与武器名 · 动作与原声音效/口播（干货写全，50-100字）",
      "logic_role": "买量视角下的具体作用（抓哪类玩家/给什么爽感/情绪怎么推，20-35字，禁套话）"
    }}
  ],
  "core_logic": {{
    "hook_3s": "前3秒具体靠什么画面+情怀UI/动作/音效/口播抓人？（一句话直说透）",
    "overall_flow": "全片核心玩法与爽感推进逻辑链（明确写清：开场抓手→解谜切地图→几次开箱爆什么神兵→经典剧情/BOSS/端游UI收束）",
    "why_it_works": [
      "核心跑量逻辑1（硬核具体，不写空话）",
      "核心跑量逻辑2",
      "核心跑量逻辑3（如有明显断层、画面瑕疵或可优化点也直接点出）"
    ]
  }}
}}
```"""


def _parse_time_to_sec(text: str) -> float:
    s = str(text or "")
    m_hms = re.search(r"(\d{1,2})\s*[:：]\s*(\d{1,2})\s*[:：]\s*(\d{1,2}(?:\.\d+)?)", s)
    if m_hms:
        return round(int(m_hms.group(1)) * 3600 + int(m_hms.group(2)) * 60 + float(m_hms.group(3)), 1)
    m = re.search(r"(\d{1,2})\s*[:：]\s*(\d{1,2}(?:\.\d+)?)", s)
    if m:
        return round(int(m.group(1)) * 60 + float(m.group(2)), 1)
    m2 = re.search(r"(\d+(?:\.\d+)?)\s*(?:s|秒)", s)
    if m2:
        return round(float(m2.group(1)), 1)
    return 0.0


def _try_extract_json_payload(raw_text: str) -> tuple:
    """Return (parsed_dict_or_None, outside_markdown_notes)."""
    text = (raw_text or "").strip()
    if not text:
        return None, ""

    # 1. Prefer fenced ```json ... ``` block
    fences = list(re.finditer(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.S | re.I))
    for match in reversed(fences):
        candidate = match.group(1).strip()
        try:
            obj = json.loads(candidate)
            if isinstance(obj, dict):
                notes = (text[: match.start()] + "\n" + text[match.end() :]).strip()
                return obj, notes
        except Exception:
            continue

    # 2. Try raw JSON object { ... }
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        candidate = text[start : end + 1]
        try:
            obj = json.loads(candidate)
            if isinstance(obj, dict):
                notes = (text[:start] + "\n" + text[end + 1 :]).strip()
                return obj, notes
        except Exception:
            pass

    return None, text


def _parse_markdown_fallback(raw_text: str) -> Dict[str, Any]:
    """Gracefully parse plain Markdown Gemini responses that lack a JSON block so import still succeeds cleanly."""
    segments: List[Dict[str, Any]] = []
    time_line_re = re.compile(
        r"(?:^|\n)\s*(?:[-*•#]|\d+[.、)])?\s*\*?\*?(\d{1,2}:\d{2}(?:\.\d+)?\s*[-~—–至到]\s*\d{1,2}:\d{2}(?:\.\d+)?|\d{1,2}:\d{2})\*?\*?\s*[:：|｜\-—]?\s*(.+)"
    )
    for m in time_line_re.finditer(raw_text):
        tr = m.group(1).strip()
        rest = re.sub(r"\*+", "", m.group(2)).strip()
        if not rest:
            continue
        # Split headline vs body if delimited
        parts = re.split(r"[：:|｜—–]\s*", rest, maxsplit=1)
        headline = parts[0][:28].strip() or "关键画面段"
        elements = parts[1].strip() if len(parts) > 1 else rest
        segments.append({
            "time_range": tr,
            "start_sec": _parse_time_to_sec(tr),
            "headline": headline,
            "key_elements": elements,
            "logic_role": "来自 Gemini 原文拆解（点击下方可展开完整原文）",
        })

    # Extract concise non-empty lines for summary bullets
    bullets = [
        re.sub(r"^[-*•\d.、\s]+|\*+", "", ln).strip()
        for ln in raw_text.splitlines()
        if ln.strip() and not ln.strip().startswith("#") and len(ln.strip()) >= 8
    ]
    return {
        "audio_mode": "Gemini 原片多模态分析（Markdown 导入）",
        "segments": segments[:12],
        "flow_chain": [s["headline"] for s in segments[:12]] or ["Gemini 原文报告已绑定"],
        "core_logic": {
            "hook_3s": bullets[0] if bullets else "已导入 Gemini 原文分析报告，请展开下方原文查看完整细节。",
            "overall_flow": " → ".join(s["headline"] for s in segments[:8]) if segments else "详见下方导入的 Gemini 原文报告。",
            "why_it_works": bullets[1:4] if len(bullets) > 1 else ["完整 Gemini 原文已永久绑定至当前素材 ID。"],
        },
    }


def parse_gemini_report_text(
    raw_text: str,
    frames: List[Dict[str, Any]],
    material_id: str,
    source_platform: str = "gemini_web",
) -> Dict[str, Any]:
    """Parse Gemini Web / Google AI Studio output (JSON or Markdown) and bind cleanly to workbench schema."""
    cleaned_raw = (raw_text or "").strip()
    if len(cleaned_raw) < 10:
        raise ValueError("导入内容太短，请粘贴 Gemini 返回的完整分析内容（建议包含 JSON 代码块）。")

    parsed, outside_notes = _try_extract_json_payload(cleaned_raw)
    parse_mode = "json"
    if not parsed or not (parsed.get("segments") or parsed.get("core_logic") or parsed.get("flow_chain")):
        parsed = _parse_markdown_fallback(cleaned_raw)
        outside_notes = cleaned_raw
        parse_mode = "markdown"

    raw_segs = parsed.get("segments") or []
    norm_segs: List[Dict[str, Any]] = []
    for s in raw_segs:
        if not isinstance(s, dict):
            continue
        tr = str(s.get("time_range") or s.get("time") or "").strip()
        start_sec = s.get("start_sec")
        if start_sec is None or start_sec == "":
            start_sec = _parse_time_to_sec(tr)
        else:
            try:
                start_sec = round(float(start_sec), 1)
            except Exception:
                start_sec = _parse_time_to_sec(tr)
        headline = str(s.get("headline") or s.get("title") or "关键画面段").strip()
        key_el = str(s.get("key_elements") or s.get("elements") or s.get("visual") or "-").strip()
        role = str(s.get("logic_role") or s.get("role") or "推进核心创意逻辑").strip()
        norm_segs.append({
            "time_range": tr or f"{int(start_sec // 60):02d}:{int(start_sec % 60):02d}",
            "start_sec": start_sec,
            "headline": headline,
            "key_elements": key_el,
            "logic_role": role,
        })

    if frames and norm_segs:
        norm_segs = attach_nearest_frames(norm_segs, frames)

    flow_chain = [s["headline"] for s in norm_segs if s.get("headline")]
    if not flow_chain and isinstance(parsed.get("flow_chain"), list):
        flow_chain = [str(x).strip() for x in parsed["flow_chain"] if str(x).strip()]

    core_in = parsed.get("core_logic") if isinstance(parsed.get("core_logic"), dict) else {}
    why_raw = core_in.get("why_it_works")
    if isinstance(why_raw, str):
        why_list = [why_raw.strip()] if why_raw.strip() else []
    elif isinstance(why_raw, list):
        why_list = [str(x).strip() for x in why_raw if str(x).strip()]
    else:
        why_list = []

    platform_label = "Google AI Studio" if source_platform == "google_ai_studio" else "Gemini 网页版"
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return {
        "engine": f"{platform_label} · 原始 MP4 多模态分析（已绑定素材 {material_id}）",
        "ai_powered": True,
        "needs_ollama_config": False,
        "awaiting_gemini_import": False,
        "analysis_source": source_platform,
        "parse_mode": parse_mode,
        "bound_material_id": material_id,
        "imported_at": now_str,
        "audio_mode": str(parsed.get("audio_mode") or "原片多模态视听分析"),
        "flow_chain": flow_chain or ["Gemini 报告已导入"],
        "segments": norm_segs,
        "core_logic": {
            "hook_3s": str(core_in.get("hook_3s") or (norm_segs[0]["key_elements"] if norm_segs else "-")),
            "overall_flow": str(core_in.get("overall_flow") or (" → ".join(flow_chain) if flow_chain else "-")),
            "why_it_works": why_list or ["已导入 Gemini 原始 MP4 多模态分析报告。"],
        },
        "gemini_notes": outside_notes.strip(),
        "gemini_raw_text": cleaned_raw,
    }


def attach_nearest_frames(segments: List[Dict[str, Any]], frames: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Attach the closest extracted frame thumbnail to each logical segment."""
    if not frames:
        return segments
    out: List[Dict[str, Any]] = []
    for seg in segments:
        start_sec = seg.get("start_sec")
        if start_sec is None:
            start_sec = _parse_time_to_sec(str(seg.get("time_range") or ""))
        nearest = min(frames, key=lambda f: abs(float(f.get("timestamp", 0)) - float(start_sec)))
        out.append({
            **seg,
            "start_sec": round(float(start_sec), 1),
            "frame_url": nearest.get("url"),
        })
    return out


def build_offline_logic_report(context: Dict[str, Any], demo_mode: str = "") -> Dict[str, Any]:
    """Offline timeline report when remote Ollama is not configured yet (ZERO cloud API calls)."""
    if demo_mode == "demo_arena":
        return _demo_demo_arena()
    if demo_mode == "100002":
        return _demo_100002()

    media = context.get("media_info") or {}
    audio = context.get("audio_info") or {}
    transcript = context.get("transcript_info") or {}
    frames = media.get("frames") or []
    dur = media.get("duration") or 0.0
    vo_mode = transcript.get("voiceover_mode") or ("无口播 · 纯画面音效流" if frames and not transcript.get("full_text") else "待检测")
    spikes = audio.get("sfx_spikes") or []

    segments: List[Dict[str, Any]] = []
    if frames:
        group_size = max(1, len(frames) // 6)
        for i in range(0, len(frames), group_size):
            grp = frames[i : i + group_size]
            t1 = grp[0]["timestamp"]
            t2 = frames[i + group_size]["timestamp"] if (i + group_size) < len(frames) else dur
            if t2 <= t1:
                t2 = min(dur, t1 + 3.0) if dur > 0 else t1 + 3.0

            ocr_bits = [g.get("ocr_text", "") for g in grp if g.get("ocr_text")]
            seg_spikes = [s["time_str"] for s in spikes if t1 <= s["timestamp"] <= t2]
            if t1 < 3.0:
                headline = "前3秒开场镜头（待导入 Gemini 原片拆解）"
                role = "前3秒视听截停"
            elif t2 >= max(4.0, dur - 3.0):
                headline = "结尾收口 / 落版"
                role = "收尾与品牌转化"
            else:
                headline = f"中段切镜 #{len(segments)}（待导入 Gemini 原片拆解）"
                role = "承接中段画面推进"

            parts = []
            if ocr_bits:
                parts.append("画面字：" + " / ".join(ocr_bits)[:55])
            else:
                parts.append("无明显字幕（纯画面镜头）")
            if seg_spikes:
                parts.append("强音效点：" + "、".join(seg_spikes[:2]))

            segments.append({
                "time_range": f"{int(t1 // 60):02d}:{t1 % 60:04.1f} - {int(t2 // 60):02d}:{t2 % 60:04.1f}",
                "start_sec": round(t1, 1),
                "frame_url": grp[0]["url"],
                "headline": headline,
                "key_elements": " ｜ ".join(parts),
                "logic_role": role,
            })

    flow_chain = [s["headline"].split("（")[0] for s in segments] if segments else ["尚未拉取到原片"]

    return {
        "engine": "本地拉片台已就绪 · 待导入 Gemini 原片多模态报告",
        "ai_powered": False,
        "needs_ollama_config": False,
        "awaiting_gemini_import": True,
        "analysis_source": "local_workbench",
        "audio_mode": vo_mode,
        "flow_chain": flow_chain,
        "segments": segments,
        "core_logic": {
            "hook_3s": (
                f"前3秒音轨信号：{audio.get('hook_audio_signal', '已检测')}。点击上方「导出原片 MP4 + 复制专业拆解 Prompt → 打开 Gemini / AI Studio」，上传原始 MP4 即可获原声音效+完整画面的买量深度拆解。"
                if frames
                else "请粘贴 MKT 链接或拖入 MP4 视频开始拉片。"
            ),
            "overall_flow": f"全片 {dur:.1f}s，已切出 {len(frames)} 个高清关键帧、{len(spikes)} 处强音效峰值，属于「{vo_mode}」。导入 Gemini 报告后将自动替换并永久绑定到当前素材 ID。",
            "why_it_works": [
                "已自动完成 MKT 原片缓存、24 帧高清分镜、60 柱音轨波形、强音效点检测与离线口播时间轴。",
                "推荐优先把原始 MP4（而非仅分镜图）上传到 Gemini 网页版或 Google AI Studio，连原片音效和口播一起精准分析。",
                "把 Gemini 回复粘贴进「导入 Gemini 报告」，每一段会自动匹配左侧原片缩略图并支持点秒跳转。",
            ],
        },
    }


def _demo_100002() -> Dict[str, Any]:
    return {
        "engine": "视觉拉片示范 · 100002 隐藏路线解说（39s 原片实看）",
        "ai_powered": True,
        "needs_ollama_config": False,
        "audio_mode": "短剧情对白 + 怀旧口播 + 多玩法画面混剪",
        "flow_chain": [
            "3D AI 第一人称蛇妖洞片头",
            "3D 俯视回合制战斗",
            "夕阳回忆杀转场",
            "仙侠示例1老端游城镇对峙",
            "仙侠示例4迷宫机关 + 4把神兵弹卡",
            "五灵盘与主角面板 + 满屏大招",
            "仙侠示例1客栈探索",
            "水墨葫芦 Logo 落版",
        ],
        "segments": [
            {
                "time_range": "00:00 - 00:08",
                "start_sec": 0.4,
                "headline": "3D AI 第一人称蛇妖洞剧情片头",
                "key_elements": "地宫密道溶洞窄桥 · 主角剑客(POV)+紫衣侠女+扛斧蛇妖男 · 借鞭子动作 · 洞穴水声+紧张鼓点+急促对白",
                "logic_role": "前3秒用危险场景+经典人物互动强截停",
            },
            {
                "time_range": "00:09 - 00:14",
                "start_sec": 9.0,
                "headline": "3D 俯视回合制战斗",
                "key_elements": "主角剑客+紫衣侠女对战蛇妖男 · 跳出63伤害 · 鞭击打击音效 · 切入怀旧单机女声口播",
                "logic_role": "从3D剧情顺滑落到游戏回合制战斗认知",
            },
            {
                "time_range": "00:15 - 00:17",
                "start_sec": 15.0,
                "headline": "夕阳回忆杀转场",
                "key_elements": "夕阳双人剪影 · 经典台词“你不是答应过我 / 你不会离开我的吗” · 情绪转折",
                "logic_role": "快速戳中仙侠示例老粉情怀泪点",
            },
            {
                "time_range": "00:18 - 00:22",
                "start_sec": 18.6,
                "headline": "老端游《仙侠示例1》城镇剧情对峙",
                "key_elements": "经典俯视像素风城镇街道 · 主角团与NPC/妖物对峙 · 复古单机氛围",
                "logic_role": "印证“保留熟悉单机探索味道”的怀旧锚点",
            },
            {
                "time_range": "00:23 - 00:25",
                "start_sec": 23.0,
                "headline": "仙侠示例4迷宫华容道 + 4把神兵连弹",
                "key_elements": "青铜华容道机关(神/痛/感/哀/心/怀/悲) · 弹4把武器(寒月冰刃+350/征星紫冥剑+355/含光之剑+241/天音九霄琴+319) · 00:25强音效",
                "logic_role": "解谜+顶级装备属性卡连击，提供探索爽感（未出现直接开宝箱动作）",
            },
            {
                "time_range": "00:26 - 00:32",
                "start_sec": 26.3,
                "headline": "五灵仙术盘 + 3主角面板 + 满屏金光大招",
                "key_elements": "仙侠示例五行盘 · 山野剑客/琴韵仙子/红衣侠客属性页 · 3D回合制群体大招(-175/-207)",
                "logic_role": "展示阵容养成深度与战斗爆发爽点",
            },
            {
                "time_range": "00:33 - 00:35",
                "start_sec": 33.0,
                "headline": "仙侠示例1客栈室内探索翻箱倒柜",
                "key_elements": "古镇客栈室内地图 · 主角剑客自由探索(体447/545 灵322/460) · 节奏收缓",
                "logic_role": "回归最经典客栈场景收拢情绪",
            },
            {
                "time_range": "00:36 - 00:39",
                "start_sec": 36.5,
                "headline": "水墨葫芦 Logo 落版",
                "key_elements": "黑底水墨葫芦《仙侠 RPG 示例项目》Logo · 经典旋律收尾",
                "logic_role": "完成品牌定格",
            },
        ],
        "core_logic": {
            "hook_3s": "地宫密道溶洞窄桥 + 远端扛斧蛇妖 + 第一人称拉住紫衣侠女的危机感，叠加洞穴水声与紧张鼓点，0秒立住冲突。",
            "overall_flow": "前8秒用高精 3D AI 第一人称剧情抓停 → 立刻接 3D 回合制建立游戏感 → 中段用「回忆杀 + 复古端游 + 经典迷宫机关 + 4把神兵 + 大招爆发」高密度堆单机探索与养卡记忆 → 结尾回古镇客栈与水墨Logo收情绪。",
            "why_it_works": [
                "高精 3D AI 片头负责拉高点击和3秒留存，老端游+迷宫+武器面板负责留住真正的仙侠示例核心粉。",
                "中段从00:23到00:32切镜极密（机关→4神兵→五灵盘→大招），哪怕关掉口播光看画面节奏也很抓人。",
                "明显断层：口播在讲“找到隐藏路线、隐藏宝箱”，但画面其实没放“真正开宝箱”动作，而是拿经典复古+3D双版本素材快切替代。",
            ],
        },
    }


def _demo_demo_arena() -> Dict[str, Any]:
    return {
        "engine": "视觉拉片示范 · 100001 擂台比武（紫衣侠女飞踹）",
        "ai_powered": True,
        "needs_ollama_config": False,
        "audio_mode": "短剧情冲突对白 + 强动作音效驱动（非长口播）",
        "flow_chain": [
            "第一人称紫衣侠女飞踹（强音效）",
            "青衣女主出场 · 复刻擂台比武",
            "主角剑客怼刁蛮紫衣侠女台词冲突",
            "经典回合制战斗承接",
            "探云手扯衣角彩蛋收尾",
        ],
        "segments": [
            {
                "time_range": "00:00 - 00:03",
                "start_sec": 0,
                "headline": "第一人称紫衣侠女迎面飞踹",
                "key_elements": "苏州比武擂台 · 紫衣侠女凌空飞踹镜头 · 凌厉飞踹打击音效 · 第一人称POV",
                "logic_role": "视听双重冲突0秒截停划屏",
            },
            {
                "time_range": "00:03 - 00:08",
                "start_sec": 4,
                "headline": "青衣女主出场 · 复刻擂台比武",
                "key_elements": "青衣女主+紫衣侠女+主角剑客经典三角同框 · 1:1 复刻仙侠示例1擂台比武名场面",
                "logic_role": "瞬间锚定仙侠示例老粉IP情怀",
            },
            {
                "time_range": "00:08 - 00:15",
                "start_sec": 9,
                "headline": "主角剑客嫌弃紫衣侠女 · 人设冲突对话",
                "key_elements": "第一人称近景对峙 · 主角剑客看不上刁蛮任性大小姐 · 反差怼人台词",
                "logic_role": "用角色关系张力留住中段观看",
            },
            {
                "time_range": "00:15 - 00:24",
                "start_sec": 16,
                "headline": "经典回合制实机战斗",
                "key_elements": "常规回合制对战演示 · 节奏利落不拖沓 · 技能打击音效",
                "logic_role": "平滑完成从剧情到真实游戏玩法的过渡",
            },
            {
                "time_range": "00:24 - 00:29",
                "start_sec": 25,
                "headline": "探云手扯紫衣侠女衣角彩蛋",
                "key_elements": "第一人称发动招牌技能「探云手」 · 扯掉衣角好玩微擦边反转",
                "logic_role": "经典技能梗 + 趣味记忆点拉高完播与互动",
            },
        ],
        "core_logic": {
            "hook_3s": "第一人称迎面吃紫衣侠女一记飞踹 + 干脆打击音效，不靠任何旁白废话，前3秒视觉听觉同时拉满冲突。",
            "overall_flow": "动作冲突硬截停 → 经典女主名场面锁人 → 人设反差台词留人 → 克制不拖沓的回合制战斗交底玩法 → 经典技能轻趣味彩蛋收尾。",
            "why_it_works": [
                "全程第一人称视角贯穿，把“看剧情”变成“我就是主角剑客”，代入感极强。",
                "哪怕去掉对白，开头的飞踹和结尾的探云手依然靠画面动作+音效完全成立。",
                "中后段回合制战斗偏常规，承担了玩法展示但缺少强数值/爆装刺激点。",
            ],
        },
    }
