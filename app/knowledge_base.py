from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import unquote, urlparse

KB_PATH = Path(__file__).resolve().parent.parent / "knowledge" / "demo_game_kb.json"


def load_kb() -> Dict[str, Any]:
    with KB_PATH.open("r", encoding="utf-8") as f:
        return json.load(f)


def parse_mkt_filename(raw: str) -> Dict[str, Any]:
    """Parse enterprise asset platform URL or standard material filename.

    Example:
    100001-200001-仙侠示例（小）-260731-AI剧情演示（设计师A）-TP-water3-1280x720.mp4
    """
    decoded = unquote(raw.strip())
    filename = decoded
    if decoded.startswith("http://") or decoded.startswith("https://"):
        parsed = urlparse(decoded)
        filename = Path(parsed.path).name or decoded

    stem = re.sub(r"\.(mp4|mov|webm|mkv|avi|png|jpg|jpeg)$", "", filename, flags=re.I)
    info: Dict[str, Any] = {
        "raw_filename": filename,
        "video_id": None,
        "design_id": None,
        "game_tag": None,
        "channel_hint": None,
        "date_code": None,
        "creative_name": None,
        "creator": None,
        "resolution": None,
        "orientation": None,
        "watermark": None,
        "is_standard_mkt_naming": False,
    }

    # Resolution like 1280x720 or 720x1280
    res_m = re.search(r"(\d{3,4})\s*[xX×]\s*(\d{3,4})", stem)
    if res_m:
        w, h = int(res_m.group(1)), int(res_m.group(2))
        info["resolution"] = f"{w}x{h}"
        info["orientation"] = "横屏 (16:9)" if w > h else ("竖屏 (9:16)" if h > w else "方屏 (1:1)")

    wm_m = re.search(r"(water\d*)", stem, flags=re.I)
    if wm_m:
        info["watermark"] = wm_m.group(1)

    parts = [p.strip() for p in stem.split("-") if p.strip()]
    if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
        info["video_id"] = parts[0]
        info["design_id"] = parts[1]
        info["is_standard_mkt_naming"] = True
        idx = 2
        if idx < len(parts) and ("仙侠示例" in parts[idx] or "侠客" in parts[idx]):
            info["game_tag"] = parts[idx]
            if "小" in parts[idx]:
                info["channel_hint"] = "小游戏"
            elif "ios" in parts[idx].lower():
                info["channel_hint"] = "iOS"
            idx += 1
        if idx < len(parts) and re.fullmatch(r"\d{4,6}", parts[idx]):
            info["date_code"] = parts[idx]
            idx += 1
        # Collect middle segments before water/resolution/TP markers
        creative_segs: List[str] = []
        for seg in parts[idx:]:
            if re.fullmatch(r"\d{3,4}[xX×]\d{3,4}", seg):
                continue
            if re.fullmatch(r"water\d*", seg, flags=re.I):
                continue
            if seg.upper() in {"TP", "HD", "FINAL"}:
                continue
            creative_segs.append(seg)
        if creative_segs:
            joined = "-".join(creative_segs)
            info["creative_name"] = joined
            # Creator often appears in parentheses at end, e.g. （设计师B） or （设计师D）
            creators = re.findall(r"[（(]([^（）()]{2,8})[）)]", joined)
            if creators:
                info["creator"] = " / ".join(creators)
    else:
        # Try loose extraction of standalone 6-digit video ID
        vid_m = re.search(r"\b(8\d{5}|9\d{5}|2\d{5}|4\d{5})\b", stem)
        if vid_m:
            info["video_id"] = vid_m.group(1)

    return info


def match_kb_entities(text: str, kb: Dict[str, Any]) -> Dict[str, Any]:
    lower = text.lower()
    profile = kb["game_profile"]
    weekly = kb["weekly_directions_1201"]

    characters = [c for c in profile["classic_characters"] if c in text]
    scenes_skills = [s for s in profile["classic_scenes_and_skills"] if s in text]
    gift_codes = [g for g in profile["valid_gift_codes"] if g.lower() in lower]

    matched_directions: List[Dict[str, Any]] = []
    for d in weekly["must_produce_tags"]:
        hits = [kw for kw in d["keywords"] if kw.lower() in lower]
        if hits:
            matched_directions.append({
                "name": d["name"],
                "desc": d["desc"],
                "matched_keywords": hits,
            })

    category_scores: List[tuple] = []
    for cat in weekly["creative_categories"]:
        hits = [kw for kw in cat["keywords"] if kw.lower() in lower]
        if hits:
            category_scores.append((len(hits), cat["type"], hits))
    category_scores.sort(key=lambda x: x[0], reverse=True)
    predicted_type = category_scores[0][1] if category_scores else "综合/待多模态细判"

    return {
        "characters": characters,
        "scenes_skills": scenes_skills,
        "gift_codes": gift_codes,
        "matched_directions": matched_directions,
        "predicted_type": predicted_type,
        "category_candidates": [{"type": c[1], "hits": c[2]} for c in category_scores[:3]],
    }


def match_historical_hits(
    text: str,
    mkt_meta: Dict[str, Any],
    kb: Dict[str, Any],
) -> List[Dict[str, Any]]:
    hits_db = kb.get("historical_hits", [])
    results: List[tuple] = []
    vid = mkt_meta.get("video_id")
    did = mkt_meta.get("design_id")
    lower = text.lower()

    for item in hits_db:
        score = 0
        reason = []
        if vid and item.get("video_id") == vid:
            score += 100
            reason.append(f"精确命中历史视频ID {vid}")
        if did and item.get("design_id") == did:
            score += 90
            reason.append(f"精确命中历史设计ID {did}")

        # Keyword overlap against name / type / summary
        tokens = [
            "擂台", "擂台比武", "紫衣侠女", "青衣女主", "主角剑客", "飞踹", "探云手",
            "第一人称", "女主传送", "对比", "古塔迷宫", "山谷试炼", "众所周知",
            "单机", "搞笑片头", "掉落", "二创", "二分屏", "端游", "武器", "混剪",
        ]
        overlap = [
            t for t in tokens
            if t in lower and (t in item["name"].lower() or t in item["summary"].lower() or t in item["type"].lower())
        ]
        if overlap:
            score += len(overlap) * 12
            reason.append("题材/元素相似：" + "、".join(overlap[:4]))

        if score > 0:
            results.append((score, {**item, "match_score": score, "match_reason": "；".join(reason)}))

    results.sort(key=lambda x: x[0], reverse=True)
    return [r[1] for r in results[:3]]


def run_compliance_audit(
    text: str,
    media_info: Optional[Dict[str, Any]],
    kb: Dict[str, Any],
) -> Dict[str, Any]:
    rules = kb["compliance_rules"]
    lower = text.lower()
    findings: List[Dict[str, Any]] = []

    for rule in rules["hard_redlines"]:
        matched = [p for p in rule["patterns"] if p.lower() in lower]
        if matched:
            findings.append({
                "severity": "red",
                "category": rule["category"],
                "matched": matched,
                "detail": rule["rule"],
            })

    for rule in rules["soft_warnings"]:
        matched = [p for p in rule["patterns"] if p.lower() in lower]
        if matched:
            findings.append({
                "severity": "yellow",
                "category": rule["category"],
                "matched": matched,
                "detail": rule["rule"],
            })

    # Technical media checks (from real ffmpeg/Pillow analysis)
    if media_info and media_info.get("media_type") == "video":
        w = media_info.get("width") or 0
        h = media_info.get("height") or 0
        dur = media_info.get("duration") or 0
        sharpness = media_info.get("avg_sharpness")
        static_ratio = media_info.get("static_frame_ratio")
        has_audio = media_info.get("has_audio")

        if min(w, h) > 0 and min(w, h) < 540:
            findings.append({
                "severity": "red",
                "category": "视频分辨率偏低（高概率因模糊被打回）",
                "matched": [f"{w}x{h}"],
                "detail": f"检测到视频分辨率仅 {w}x{h}，近期星广审核频繁因“画面好糊”驳回，建议至少 720p（720x1280 或 1280x720）以上导出。",
            })
        elif sharpness is not None and sharpness < 9.5:
            findings.append({
                "severity": "yellow",
                "category": "画面锐度偏低提醒",
                "matched": [f"平均锐度 {sharpness:.1f}"],
                "detail": "关键帧边缘清晰度偏低，提审前请复核是否压缩过糊或存在大面积模糊背景。",
            })

        if dur > 120:
            findings.append({
                "severity": "yellow",
                "category": "视频时长超出建议范围",
                "matched": [f"{dur:.1f}秒"],
                "detail": f"当前时长 {dur:.1f} 秒。根据《达人素材指导》，剪辑类建议 ≤50秒，剧情植入类建议 ≤2分钟（120秒）。",
            })
        elif dur > 55:
            findings.append({
                "severity": "yellow",
                "category": "剪辑节奏时长提示",
                "matched": [f"{dur:.1f}秒"],
                "detail": f"当前时长 {dur:.1f} 秒：若为纯剪辑/混剪买量素材，建议压至 50 秒以内保完播；若为达人剧情植入，需确保植入在 1/2–2/3 处且口播 ≥15秒。",
            })

        if has_audio is False:
            findings.append({
                "severity": "yellow",
                "category": "无音轨警告",
                "matched": ["无音频流"],
                "detail": "未检测到音轨！前3秒音效（打击/技能/口播）和强节奏BGM是仙侠示例素材起量核心抓手，请确认是否漏导音轨。",
            })

        if static_ratio is not None and static_ratio >= 0.5:
            findings.append({
                "severity": "yellow",
                "category": "静态画面占比偏高",
                "matched": [f"静态帧占比 {int(static_ratio * 100)}%"],
                "detail": "《仙侠示例素材分析》明确指出“静态画面占比过高/无动作展示”会显著拉低起量与过审率，建议增加动效、切镜或实机技能展示。",
            })

    # OCR-detected clickable UI button text reminders
    ocr_sum = (media_info or {}).get("ocr_summary") or {}
    ui_hits = ocr_sum.get("ui_button_hits") or []
    if ui_hits:
        spots = [f"{u['time_str']}({'/'.join(u['buttons'][:2])})" for u in ui_hits[:4]]
        findings.append({
            "severity": "yellow",
            "category": "画面识别到疑似可点击游戏按钮（须确认打码）",
            "matched": spots,
            "detail": f"逐帧 OCR 在 {'、'.join(spots)} 识别到游戏交互按钮文字。根据《常见不过审原因模板》，所有绿/红/黄可点击按钮须做好马赛克遮挡，防止拒审。",
        })

    red_count = sum(1 for f in findings if f["severity"] == "red")
    yellow_count = sum(1 for f in findings if f["severity"] == "yellow")
    overall = "red" if red_count > 0 else ("yellow" if yellow_count > 0 else "green")

    return {
        "overall_status": overall,
        "red_count": red_count,
        "yellow_count": yellow_count,
        "findings": findings,
        "checklist": rules["general_audit_checklist"],
    }


def evaluate_metrics_vs_benchmark(
    channel: Optional[str],
    metrics: Optional[Dict[str, Any]],
    kb: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    if not metrics:
        return None
    has_any = any(metrics.get(k) not in (None, "") for k in ("spend", "cpa", "d2_retention", "roi_to_date"))
    if not has_any:
        return None

    channels_db = kb["channel_benchmarks_2026_11"]["channels"]
    ch_name = channel if channel in channels_db else "小游戏头条"
    bench = channels_db[ch_name]

    def _to_float(v: Any) -> Optional[float]:
        if v is None or v == "":
            return None
        try:
            return float(str(v).replace("%", "").strip())
        except ValueError:
            return None

    spend = _to_float(metrics.get("spend"))
    cpa = _to_float(metrics.get("cpa"))
    ret = _to_float(metrics.get("d2_retention"))
    roi = _to_float(metrics.get("roi_to_date"))

    judgments: List[str] = []
    tags: List[str] = []

    if spend is not None:
        if spend >= 50000:
            tags.append("头部大爆款消耗")
            judgments.append(f"消耗 {spend:,.0f} 元，已达到大爆量级别（远超 SOP 5,000 元分析门槛）。")
        elif spend >= 5000:
            tags.append("达到起量门槛")
            judgments.append(f"消耗 {spend:,.0f} 元，达到 SOP 周消耗 5k+ 重点分析标准。")
        else:
            tags.append("小量测试/未起量")
            judgments.append(f"消耗 {spend:,.0f} 元（低于 5k 起量线），需重点排查前3秒钩子、画质或同质化问题。")

    if cpa is not None:
        if cpa <= bench["cpa"]:
            tags.append("获客成本优于大盘")
            judgments.append(f"创角单价 {cpa:.2f} 元，低于 {ch_name} 近期大盘均值（{bench['cpa']} 元）。")
        else:
            tags.append("创角单价偏高")
            judgments.append(f"创角单价 {cpa:.2f} 元，高于 {ch_name} 近期大盘均值（{bench['cpa']} 元），需检查投放站点（ROI站点 vs 注册站点）或优化前3秒CTR。")

    if ret is not None:
        if ret >= bench["d2_retention"]:
            tags.append("次留表现优秀")
            judgments.append(f"次日留存 {ret:.2f}%，高于 {ch_name} 大盘（{bench['d2_retention']}%），说明受众精准、无严重货不对板。")
        else:
            tags.append("次留偏弱")
            judgments.append(f"次日留存 {ret:.2f}%，低于 {ch_name} 大盘（{bench['d2_retention']}%），需核查素材是否过度标题党或中后段玩法承接脱节。")

    if roi is not None:
        if roi >= bench["good_roi_min"]:
            tags.append("回本优质/高R潜质")
            judgments.append(f"至今回本率 {roi:.2f}%，达到该渠道高回本标准（≥{bench['good_roi_min']}%），建议重点扩量与星广复投。")
        else:
            tags.append("回本率偏弱")
            judgments.append(f"至今回本率 {roi:.2f}%（低于优质线 {bench['good_roi_min']}%），若前端消耗高则属于「强吸量但付费心智不足」，建议在中后段补强高价值养成/战力反杀/礼包码转化钩子。")

    verdict = "综合表现均衡"
    if spend and spend >= 20000 and roi is not None and roi < bench["good_roi_min"]:
        verdict = "前端强吸量 · 后端回本偏弱（建议做高回本二创迭代）"
    elif spend and spend >= 10000 and roi is not None and roi >= bench["good_roi_min"]:
        verdict = "量效双优爆款（建议立即列入本周必出扩量模板）"
    elif spend is not None and spend < 5000:
        verdict = "尚未跑出量级（建议先优化前3秒钩子与新素材占比）"

    return {
        "channel": ch_name,
        "benchmark_period": kb["channel_benchmarks_2026_11"]["period"],
        "benchmark": bench,
        "input_metrics": {
            "spend": spend,
            "cpa": cpa,
            "d2_retention": ret,
            "roi_to_date": roi,
        },
        "verdict": verdict,
        "tags": tags,
        "judgments": judgments,
    }
