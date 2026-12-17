from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from .codex_vision_client import (
    _extract_responses_text,
    _post_json_endpoint,
    resolve_effective_codex_config,
)
from .gemini_api_reserved import (
    DEFAULT_GEMINI_MODEL,
    GEMINI_API_BASE,
    _make_httpx_client,
    mark_gemini_key_rate_limited,
    pick_gemini_api_key,
    resolve_gemini_key_pool,
    resolve_gemini_proxy,
)

TEAM_DIRECTIONS: List[str] = ["剧情类", "展示类", "玩法类", "解说混剪类", "福利类", "IP/星广类"]


def classify_team_direction(rec: Dict[str, Any], is_xianjian: bool = True) -> tuple:
    """Map any analyzed creative deterministically into the team's standard 6 directions + sub-tier."""
    rep = rec.get("report") or {}
    amode = str(rep.get("audio_mode") or "")
    title = str(rec.get("title") or "")
    flow = " ".join(str(x) for x in (rep.get("flow_chain") or []))
    segs = rep.get("segments") or []
    seg_tags = " ".join(str(t) for s in segs[:3] for t in (s.get("tags") or []))
    blob = f"{title} {amode} {flow} {seg_tags}"
    blob_l = blob.lower()

    if not is_xianjian:
        if any(k in blob for k in ("领邮件", "邮件福利", "01折", "0.1折", "零元购", "福利", "抽卡", "礼包", "兑换码", "白嫖", "十连")):
            return ("福利类", "福利引导")
        if any(k in blob for k in ("加点", "组合技", "养成", "攻略", "阵容", "战力", "炼妖", "收妖", "法宝")):
            return ("玩法类", "养成攻略")
        if any(k in blob_l for k in ("探索", "跑图", "宝箱", "迷宫", "机关", "解谜", "小房间", "修罗", "滑屏", "录屏", "单机", "序列")):
            return ("玩法类", "单机探索")
        if any(k in blob for k in ("神器", "武器", "装备卡", "兵器")):
            return ("展示类", "神器武器展示")
        if any(k in blob_l for k in ("q版", "微动")):
            return ("展示类", "Q版微动展示")
        if any(k in blob for k in ("立绘", "水墨", "场景画风")):
            return ("展示类", "场景立绘展示")
        if any(k in blob for k in ("角色展示", "人物展示", "图鉴", "人物cg", "展示", "特效")):
            return ("展示类", "角色实机展示")
        if any(k in blob for k in ("结局", "剧情", "回忆", "名场面", "第一人称", "怀旧", "三个人的时光", "决战", "对比")):
            return ("剧情类", "经典剧情")
        if any(k in blob for k in ("外采", "星广", "大字报", "片头", "op")):
            return ("IP/星广类", "IP混剪与外采")
        if any(k in blob for k in ("解说", "口播", "混剪", "快剪")):
            return ("解说混剪类", "解说与混剪")
        if "无口播" in amode or "无连续口播" in amode:
            return ("玩法类", "单机探索")
        return ("解说混剪类", "素材混剪")

    if any(k in blob for k in ("领邮件", "邮件福利", "01折", "0.1折", "零元购", "福利解说")):
        return ("福利类", "福利解说")
    if any(k in blob for k in ("擂台", "比武招亲", "仙灵岛求药", "烧心除妖", "监控彩依", "名场面", "第一人称", "3d擂台")):
        return ("剧情类", "仙侠Demo经典剧情")
    if any(k in blob_l for k in ("高塔副本", "迷宫", "闪身步", "探索", "技能书", "密道", "机关", "解谜", "序列")):
        return ("玩法类", "序列探索")
    if any(k in blob for k in ("武器展示", "黄皮纸武器", "木剑", "太极剑", "装备卡", "水墨登录")):
        return ("展示类", "武器展示")
    if any(k in blob for k in ("角色展示", "人物展示", "瓦罗兰特", "侠客展示", "图鉴")):
        return ("展示类", "人物展示")
    if any(k in blob for k in ("盗版仙侠Demo", "经典单机RPG-A", "缝合", "解说", "口播", "掉落ai剧情")):
        return ("解说混剪类", "怀旧解说混剪")
    if any(k in blob for k in ("星广", "大字报", "外采", "过往素材", "录屏")):
        return ("IP/星广类", "星广与IP混剪")
    if "无口播" in amode or "无连续口播" in amode:
        return ("玩法类", "序列探索")
    return ("解说混剪类", "好素材混剪")

from .db import db_list_batches, db_replace_all_batches, init_db

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
BATCHES_FILE = DATA_DIR / "batches.json"

_BATCH_LOCK = threading.RLock()
_MAX_BATCHES = 10000
_MAX_ITEMS_PER_SUBMIT = 50
BACKUPS_DIR = DATA_DIR / "backups"


def load_batches() -> List[Dict[str, Any]]:
    with _BATCH_LOCK:
        init_db()
        return db_list_batches()


def save_batches(batches: List[Dict[str, Any]]) -> None:
    with _BATCH_LOCK:
        init_db()
        db_replace_all_batches(list(batches))


def parse_batch_inputs(raw_text: str) -> List[str]:
    """Parse pasted IDs / URLs from Feishu sheets, Excel columns, or comma/space-separated text."""
    text = (raw_text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return []

    out: List[str] = []
    seen: set = set()

    def _add(item: str) -> None:
        clean = item.strip().strip("\"'")
        if not clean:
            return
        key = clean.lower()
        if key in seen:
            return
        seen.add(key)
        out.append(clean)

    for raw_line in text.split("\n"):
        line = raw_line.strip()
        if not line:
            continue
        # Preserve Douyin share text lines (contains Chinese copy + https://v.douyin.com/...)
        if re.search(r"douyin\.com|iesdouyin\.com", line, re.I):
            urls = re.findall(r"https?://[^\s,，、;；]+", line)
            if len(urls) > 1:
                for u in urls:
                    _add(u.rstrip(".,;!?)'\""))
            else:
                _add(line)
            continue
        # Preserve single MKT URL lines or split multiple URLs on the same line
        if re.search(r"https?://", line, re.I):
            parts = re.split(r"[\s,，、;；\t]+", line)
            for p in parts:
                if p.strip():
                    _add(p.strip().rstrip(".,;!?)'\""))
            continue
        # Full MKT filename line (contains dashes and Chinese/resolution)
        if re.match(r"^\d{4,10}-\d{4,10}-", line):
            _add(line)
            continue
        # Otherwise split by commas / Chinese commas / pause marks / tabs / spaces
        tokens = re.split(r"[,，、;；\t\s]+", line)
        # If line looks like a single creative title (e.g. "御灵吸毒气（编导A）SCSC1") with spaces inside? Keep if non-numeric multi-word?
        # Most buying-ad batch inputs are IDs (100011 236658 200003) or one title per line.
        if len(tokens) > 1 and all(re.fullmatch(r"\d{4,22}", t) for t in tokens if t):
            for t in tokens:
                _add(t)
        elif re.search(r"[,，、;；\t]", line):
            for t in re.split(r"[,，、;；\t]+", line):
                t_s = t.strip()
                if not t_s:
                    continue
                if re.fullmatch(r"[\d\s]+", t_s):
                    for sub in t_s.split():
                        _add(sub)
                else:
                    _add(t_s)
        else:
            _add(line)

    return out[:_MAX_ITEMS_PER_SUBMIT]


def default_batch_name() -> str:
    now = datetime.now()
    return f"{now.month}/{now.day} 素材复盘"


def _compute_record_signature(record_ids: List[str]) -> str:
    joined = "|".join(sorted(r for r in record_ids if r))
    if not joined:
        return ""
    return hashlib.sha1(joined.encode("utf-8")).hexdigest()[:12]


def _extract_json_from_llm_text(raw: str) -> Optional[Dict[str, Any]]:
    txt = (raw or "").strip()
    if not txt:
        return None
    fenced = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", txt, re.I)
    cand = fenced.group(1) if fenced else txt
    if not cand.startswith("{"):
        start = cand.find("{")
        end = cand.rfind("}")
        if start >= 0 and end > start:
            cand = cand[start : end + 1]
    try:
        parsed = json.loads(cand)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def compute_local_batch_stats(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    total = len(records)
    if total == 0:
        return {
            "total": 0,
            "buying_ad_count": 0,
            "douyin_viral_count": 0,
            "vertical_count": 0,
            "horizontal_count": 0,
            "voiceover_count": 0,
            "non_voiceover_count": 0,
            "avg_duration_sec": 0.0,
            "min_duration_sec": 0.0,
            "max_duration_sec": 0.0,
            "duration_buckets": [],
        }

    buying_cnt = 0
    viral_cnt = 0
    vert_cnt = 0
    horiz_cnt = 0
    vo_cnt = 0
    non_vo_cnt = 0
    durs: List[float] = []
    b_short = 0   # <= 30s
    b_mid = 0     # 30-60s
    b_long = 0    # > 60s

    for rec in records:
        rep = rec.get("report") or {}
        media = rec.get("media_info") or {}
        tr = rec.get("transcript_info") or {}
        atype = rec.get("analysis_type") or ("douyin_viral" if rep.get("report_kind") == "douyin_viral" else "buying_ad")
        if atype == "douyin_viral":
            viral_cnt += 1
        else:
            buying_cnt += 1

        orient = str(media.get("orientation") or "")
        if "竖" in orient or (media.get("height") and media.get("width") and media["height"] > media["width"]):
            vert_cnt += 1
        elif "横" in orient or (media.get("width") and media.get("height") and media["width"] > media["height"]):
            horiz_cnt += 1

        dur = float(media.get("duration") or 0.0)
        if dur > 0:
            durs.append(dur)
            if dur <= 30.0:
                b_short += 1
            elif dur <= 60.0:
                b_mid += 1
            else:
                b_long += 1

        amode = str(rep.get("audio_mode") or "")
        if "无口播" in amode or "无连续口播" in amode or (not tr.get("has_voiceover") and "口播" not in amode):
            non_vo_cnt += 1
        else:
            vo_cnt += 1

    avg_d = round(sum(durs) / len(durs), 1) if durs else 0.0
    min_d = round(min(durs), 1) if durs else 0.0
    max_d = round(max(durs), 1) if durs else 0.0
    dur_total = max(1, len(durs))

    return {
        "total": total,
        "buying_ad_count": buying_cnt,
        "douyin_viral_count": viral_cnt,
        "vertical_count": vert_cnt,
        "horizontal_count": horiz_cnt,
        "voiceover_count": vo_cnt,
        "non_voiceover_count": non_vo_cnt,
        "avg_duration_sec": avg_d,
        "min_duration_sec": min_d,
        "max_duration_sec": max_d,
        "duration_buckets": [
            {"label": "30秒以内短快节奏", "count": b_short, "pct": round(b_short * 100 / dur_total)},
            {"label": "30~60秒标准买量", "count": b_mid, "pct": round(b_mid * 100 / dur_total)},
            {"label": "60秒以上长片", "count": b_long, "pct": round(b_long * 100 / dur_total)},
        ],
    }


_EXTERNAL_REF_BOILERPLATE_RE = re.compile(
    r"团队(?:人物池|画风库|剧情库|参考库|历史验证|武器展示画风库|外部单机\s*RPG\s*融合库)"
    r"|外部单机\s*RPG\s*融合库|历史验证参考库|团队月度画风/界面参考库",
    re.I,
)


def _detect_batch_product_context(batch_name: str, records: List[Dict[str, Any]]) -> tuple:
    """Detect (product_name, is_xianjian) from batch name segment 1 or record titles / zeus_meta.game_names."""
    bn = (batch_name or "").strip()
    seg1 = bn.split("-", 1)[0].strip() if "-" in bn else ""
    known_other_products = ("武侠Demo", "问道", "热血江湖", "传奇", "斗罗", "凡人修仙", "大话", "梦幻", "诛仙", "天龙")

    if "仙侠Demo" in seg1 or "仙侠Demo" in bn:
        return (seg1 or "示例仙侠RPG"), True

    for kp in known_other_products:
        if kp in seg1 or kp in bn:
            return kp, False

    game_counts: Dict[str, int] = {}
    xianjian_hits = 0
    for rec in records:
        zmeta = rec.get("zeus_meta") if isinstance(rec.get("zeus_meta"), dict) else {}
        gnames = zmeta.get("game_names") if isinstance(zmeta.get("game_names"), list) else []
        title_s = str(rec.get("title") or "")
        if "仙侠Demo" in title_s or any("仙侠Demo" in str(g) for g in gnames):
            xianjian_hits += 1
        for g in gnames:
            gs = str(g or "").strip()
            if gs and "仙侠Demo" not in gs:
                game_counts[gs] = game_counts.get(gs, 0) + 1
        for kp in known_other_products:
            if kp in title_s:
                game_counts[kp] = game_counts.get(kp, 0) + 1

    if game_counts and xianjian_hits == 0:
        top_game = max(game_counts.items(), key=lambda x: x[1])[0]
        return top_game, False

    if seg1 and len(seg1) <= 16 and not re.search(r"^\d+月|周会|月度|素材|复盘|好素材|合集", seg1):
        if xianjian_hits == 0:
            return seg1, False

    return "示例仙侠RPG", True


def _build_trend_prompt(batch_name: str, records: List[Dict[str, Any]], stats: Dict[str, Any]) -> str:
    product_name, is_xianjian = _detect_batch_product_context(batch_name, records)
    items_digest: List[str] = []
    # Keep per-item digest compact when batch is large (20-50 videos) so all items fit comfortably
    compact_mode = len(records) >= 12
    for idx, rec in enumerate(records, start=1):
        rep = rec.get("report") or {}
        media = rec.get("media_info") or {}
        core = rep.get("core_logic") or {}
        tr_info = rec.get("transcript_info") or {}
        mat_id = str(rec.get("material_id") or rec.get("id") or "")
        des_id = str(rec.get("design_id") or "")
        primary_id = des_id or mat_id
        id_str = f"设计ID:{des_id}" + (f"/视频ID:{mat_id}" if mat_id and mat_id != des_id else "") if des_id else f"ID:{mat_id}"
        flow = " -> ".join((rep.get("flow_chain") or [])[:5])
        amode = str(rep.get("audio_mode") or "")
        is_non_vo = "无口播" in amode or "无连续口播" in amode or (not tr_info.get("has_voiceover") and "口播" not in amode)

        vo_lines: List[str] = []
        for tseg in (tr_info.get("segments") or []):
            try:
                st_t = float(tseg.get("start") or 0)
            except Exception:
                st_t = 99.0
            txt = str(tseg.get("text") or "").strip()
            if txt and (st_t <= 7.0 or len(vo_lines) < 1):
                vo_lines.append(txt[:36])
            if len(vo_lines) >= 2:
                break
        vo_str = "无口播" if (is_non_vo and not vo_lines) else (" / ".join(vo_lines) or str(tr_info.get("full_text") or "")[:50] or "-")
        ov = str(core.get("overall_flow") or rep.get("video_synopsis") or "")[: (90 if compact_mode else 140)]
        pre_dir, pre_sub = classify_team_direction(rec, is_xianjian=is_xianjian)
        title_clean = str(rec.get("title") or primary_id)[:56]

        items_digest.append(
            f"{idx}. [{id_str}] {title_clean} ({media.get('duration', '?')}s {media.get('orientation', '')} | 预归类:{pre_dir}-{pre_sub} | 口播:{vo_str})\n"
            f"   结构: {flow}\n"
            f"   概要: {ov}"
        )

    joined_items = "\n".join(items_digest)
    if is_xianjian:
        return (
            f"你是《示例仙侠RPG》买量创意负责人，现在要基于合集「{batch_name}」的 {len(records)} 条好素材，输出一份**可直接用于月度/周度复盘会、结构严谨且不怕素材多**的标准好素材总结报告。\n\n"
            f"## 本批基础统计\n"
            f"- 样本数：{stats['total']} 条（买量 {stats['buying_ad_count']} 条 / 热点 {stats['douyin_viral_count']} 条）\n"
            f"- 画幅与时长：竖屏 {stats['vertical_count']} 条 / 横屏 {stats['horizontal_count']} 条；平均时长 {stats['avg_duration_sec']}s（区间 {stats['min_duration_sec']}s ~ {stats['max_duration_sec']}s）\n"
            f"- 声画结构：无口播实机 {stats['non_voiceover_count']} 条 / 口播或台词 {stats['voiceover_count']} 条\n\n"
            f"## 本批 {len(records)} 条素材档案\n{joined_items}\n\n"
            f"## 写作铁律（严格 100% 基于本批实测素材，严禁混入任何外部未出现内容！）\n"
            f"1. **所有素材必须严格收敛到固定 6 大方向之一**（禁止自己乱造零散分类！只允许使用：`剧情类`、`展示类`、`玩法类`、`解说混剪类`、`福利类`、`IP/星广类`；占比总和约 100%）：\n"
            f"   - `direction_allocation`：给出每个出现方向的占比、细分层级占比以及归属的**全部** `design_ids`（优先填设计ID，无设计ID务必填完整的视频ID/抖音ID，不要漏掉任何一条，也不要截断长数字ID！）。\n"
            f"2. **`category_deep_dives`（分大类拆解总结与批内可复用迭代方向）**：**必须覆盖 `direction_allocation` 里每一个出现的大类**（按条数从高到低），每类写透：\n"
            f"   - `representative_ids`：挑本类 2~4 条最具代表性的设计ID或完整视频ID；\n"
            f"   - `core_formula`：1~2 句总结本类这批为什么能跑、本批实际出现的主画风/结构是什么；\n"
            f"   - `expansion_ideas`：仅限 1~2 条**严格基于本批已有素材提炼的可复用迭代方向**（如把本批 A 素材已验证的开场钩子/口播，与本批 B 素材的实机/结构组合优化），每条 `basis` **只能引用本批真实存在的素材编号**（如 `基于本批 100012 / 486627 实测`）。**绝对禁止混入本批素材里没出现过的角色、剧情、画风、外部游戏，也禁止写「参考团队画风库」「团队人物池」「团队剧情库」等外部概念！如果该大类仅 1~2 条素材且没有扎实的批内对照依据，直接输出空数组 `[]`（宁缺毋滥）！**\n"
            f"3. **`effective_optimizations`（本批有效优化手段）**：只提炼**本批素材里真实出现过**且可跨素材复用的优化套路，并列出对应的本批素材编号；没有则输出 `[]`，绝不照搬本批没有的套路！\n"
            f"4. **`top_voiceovers`（精选好口播）**：宁缺毋滥，只挑本批真正出彩、可复用的 2~3 句原话好口播（纯谈文案，不混写画面）；无口播素材单列到 `non_voiceover_material_ids`。\n"
            f"5. **`material_weekly_briefs`（周报表格第 3 列「素材节奏逻辑」）**：必须覆盖本批**全部 {len(records)} 条**素材！每条仅写 1~2 句极简大白话（严格 26~52 字，**严禁换行符**），写清「什么开头/机制 → 什么画面/玩法展示 → 什么战斗或收尾」，键 `design_id` 填对应设计ID（无设计ID填完整视频ID）。\n"
            f"6. 说人话、禁用公文黑话（赋能、抓手、闭环、心智占领、拉满爽感），严禁编造样本里没有的编号或非本批内容。\n"
            f"7. 必须严格输出一个合法 JSON 对象（不要输出额外散文）：\n"
            "```json\n"
            "{\n"
            '  "dominant_trend_tag": "6-14字精炼主趋势标题",\n'
            '  "executive_verdict": "1-2句核心定调（不超过60字）：基于本批实际占比给出下阶段主方向与结论。",\n'
            '  "direction_allocation": [\n'
            "    {\n"
            '      "direction": "剧情类",\n'
            '      "count": 6,\n'
            '      "ratio_pct": 30,\n'
            '      "sub_breakdown": "本批实际出现的细分主题占比",\n'
            '      "design_ids": ["填本类全部素材的设计ID或完整视频ID"],\n'
            '      "why_it_works": "1句点透本批该类为什么能打（20-34字）"\n'
            "    }\n"
            "  ],\n"
            '  "category_deep_dives": [\n'
            "    {\n"
            '      "direction": "剧情类",\n'
            '      "count": 6,\n'
            '      "representative_ids": ["填本类2-4条代表素材ID"],\n'
            '      "core_formula": "1-2句总结本批该类跑量公式与主画风（30-55字）",\n'
            '      "expansion_ideas": [\n'
            '        {"dim": "批内组合迭代", "basis": "基于本批 <真实ID1> / <真实ID2> 实测", "idea": "仅基于本批已验证元素提出的可落地迭代方向（22-45字，无外部虚构内容）"}\n'
            "      ]\n"
            "    }\n"
            "  ],\n"
            '  "effective_optimizations": [\n'
            "    {\n"
            '      "tag": "批内高频复用",\n'
            '      "title": "8-14字本批真实出现的优化手段标题",\n'
            '      "design_ids": ["填对应本批真实ID"],\n'
            '      "how_to": "24-48字讲清怎么把本批这套打法复用到下一批"\n'
            "    }\n"
            "  ],\n"
            '  "pacing_metrics_note": "1-2句总结整体画幅、时长区间与口播/无口播实机节奏分布（不超过48字）",\n'
            '  "top_voiceovers": [\n'
            "    {\n"
            '      "title": "好口播特点短标题（6-12字）",\n'
            '      "quote": "引述本批真实出彩口播原话（10-28字）",\n'
            '      "design_ids": ["填对应本批真实ID"],\n'
            '      "why_good": "1句讲清为什么抓人（18-32字，不写画面）",\n'
            '      "reusable_angle": "1句可复用口播句式（18-32字，不写画面）"\n'
            "    }\n"
            "  ],\n"
            '  "non_voiceover_material_ids": [],\n'
            '  "non_voiceover_note": "若有无口播素材，1句说明其纯画面/音效推进特点（不超过30字；全有口播则留空）",\n'
            '  "material_weekly_briefs": [\n'
            '    {"design_id": "填设计ID或完整视频ID", "material_id": "视频ID(如有)", "brief": "26-52字极简大白话素材节奏逻辑（无换行），直接贴周报表格第3列"}\n'
            "  ],\n"
            '  "risk_material_ids": [],\n'
            '  "risk_and_fatigue_alert": "1句基于本批样本的同质化/节奏预警与应对建议（不超过48字）"\n'
            "}\n"
            "```"
        )

    # Non-Xianjian product prompt (e.g. 武侠Demo): dynamic product context + fine-grained sub_tiers for UA label comparison
    return (
        f"你是《{product_name}》买量创意负责人，现在要基于合集「{batch_name}」的 {len(records)} 条素材，输出一份**可直接用于团队周度/月度复盘与投手数据标签对比**的标准好素材趋势总结报告。\n"
        f"**严格产品边界**：本批素材属于《{product_name}》，请 100% 基于本批《{product_name}》真实画面、角色、剧情与玩法作答，**绝对禁止混入其他产品（如仙侠Demo角色/地图/专属梗）**！\n\n"
        f"## 本批基础统计\n"
        f"- 样本数：{stats['total']} 条（买量 {stats['buying_ad_count']} 条 / 热点 {stats['douyin_viral_count']} 条）\n"
        f"- 画幅与时长：竖屏 {stats['vertical_count']} 条 / 横屏 {stats['horizontal_count']} 条；平均时长 {stats['avg_duration_sec']}s（区间 {stats['min_duration_sec']}s ~ {stats['max_duration_sec']}s）\n"
        f"- 声画结构：无口播实机 {stats['non_voiceover_count']} 条 / 口播或台词 {stats['voiceover_count']} 条\n\n"
        f"## 本批 {len(records)} 条素材档案\n{joined_items}\n\n"
        f"## 《{product_name}》6 大方向 + 细分子标签体系（供投手与主管对比跑量结构）\n"
        f"- 所有素材必须先收敛到固定 6 大方向：`剧情类`、`展示类`、`玩法类`、`解说混剪类`、`福利类`、`IP/星广类`；\n"
        f"- 同时在每个方向的 `sub_tiers` 与 `sub_breakdown` 中明确细分出可直接用于数据打标的二级标签，重点覆盖：\n"
        f"  * **单机探索**（大地图跑图/迷宫机关/隐藏宝箱/怀旧单机探索）\n"
        f"  * **纯展示细分**（`角色实机展示` / `技能特效展示` / `场景画风展示` / `神器武器展示`）\n"
        f"  * **养成攻略**（阵容搭配/角色强度/战力养成/实战推图）\n"
        f"  * **经典剧情**（名场面还原/第一人称 POV/角色冲突剧情）\n"
        f"  * **福利引导**（连抽福利/礼包码/零氪起号/大字报转化）\n\n"
        f"## 写作铁律（严格 100% 基于本批实测素材，严禁混入任何外部未出现内容！）\n"
        f"1. `direction_allocation` 仅允许使用固定 6 大方向，并输出 `sub_tiers` 数组（如 `[{{\"label\": \"单机探索\", \"count\": 3, \"ratio_pct\": 25}}]`）与 `sub_breakdown` 摘要及归属的**全部** `design_ids`（无设计ID务必填完整视频ID/抖音ID，不要漏掉也不要截断）。\n"
        f"2. `category_deep_dives` 必须覆盖 `direction_allocation` 中每一个出现的大类，给出 `representative_ids`、`core_formula` 与 1~2 条**严格基于本批已有样本提炼的** `expansion_ideas`（每条 `basis` 只能引用本批真实存在的素材编号，严禁混入本批未出现的角色/画风/外部参考库；样本不足直接输出 `[]`）。\n"
        f"3. `effective_optimizations` 提炼本批可跨素材复用的高频起量优化手段。\n"
        f"4. `top_voiceovers` 精选 2~3 句真实出彩的原话好口播；无口播素材单列 `non_voiceover_material_ids`。\n"
        f"5. `material_weekly_briefs` 必须覆盖本批全部 {len(records)} 条素材（每条 26~52 字大白话，严禁换行符，填 `design_id` 与 `material_id`）。\n"
        f"6. 说人话、禁用公文黑话，严禁编造样本中不存在的 ID 或他游角色。\n"
        f"7. 严格输出一个合法 JSON 对象：\n"
        "```json\n"
        "{\n"
        f'  "dominant_trend_tag": "6-14字精炼主趋势标题（聚焦《{product_name}》本批核心跑量方向）",\n'
        '  "executive_verdict": "1-2句核心定调（不超过60字）：下周/下月产出方向占比与细分子标签建议。",\n'
        '  "direction_allocation": [\n'
        "    {\n"
        '      "direction": "展示类",\n'
        '      "count": 6,\n'
        '      "ratio_pct": 30,\n'
        '      "sub_breakdown": "角色实机展示 15% · 技能特效展示 10% · 场景实机展示 5%",\n'
        '      "sub_tiers": [{"label": "角色实机展示", "count": 3, "ratio_pct": 15}, {"label": "技能特效展示", "count": 2, "ratio_pct": 10}],\n'
        '      "design_ids": ["200001"],\n'
        '      "why_it_works": "1句点透为什么能打（20-34字）"\n'
        "    }\n"
        "  ],\n"
        '  "category_deep_dives": [\n'
        "    {\n"
        '      "direction": "展示类",\n'
        '      "count": 6,\n'
        '      "representative_ids": ["200001"],\n'
        '      "core_formula": "1-2句总结本类跑量公式与画风（30-55字）",\n'
        '      "expansion_ideas": [\n'
        f'        {{"dim": "剧情/人物拓展", "basis": "基于本批《{product_name}》高赞实测样本", "idea": "具体可拓展的角色、剧情或场景方向（22-45字）"}},\n'
        '        {"dim": "画风/玩法拓展", "basis": "基于本批细分子标签占比", "idea": "具体可尝试的实机展示、探索或养成方向（22-45字）"}\n'
        "      ]\n"
        "    }\n"
        "  ],\n"
        '  "effective_optimizations": [\n'
        "    {\n"
        '      "tag": "高频复用优化",\n'
        '      "title": "8-14字优化手段标题",\n'
        '      "design_ids": ["200001"],\n'
        '      "how_to": "24-48字讲清怎么复用到新素材"\n'
        "    }\n"
        "  ],\n"
        '  "pacing_metrics_note": "1-2句总结整体画幅、时长区间与口播/无口播实机节奏分布（不超过48字）",\n'
        '  "top_voiceovers": [\n'
        "    {\n"
        '      "title": "好口播特点短标题（6-12字）",\n'
        '      "quote": "引述真实出彩口播原话（10-28字）",\n'
        '      "design_ids": ["200001"],\n'
        '      "why_good": "1句讲清为什么抓人（18-32字，不写画面）",\n'
        '      "reusable_angle": "1句可复用口播句式（18-32字，不写画面）"\n'
        "    }\n"
        "  ],\n"
        '  "non_voiceover_material_ids": [],\n'
        '  "non_voiceover_note": "若有无口播素材，1句说明其纯画面/音效推进特点（不超过30字；全有口播则留空）",\n'
        '  "material_weekly_briefs": [\n'
        '    {"design_id": "200001", "material_id": "视频ID(如有)", "brief": "26-52字极简大白话素材节奏逻辑（无换行），直接贴周报表格第3列"}\n'
        "  ],\n"
        '  "risk_material_ids": [],\n'
        '  "risk_and_fatigue_alert": "1句同质化/衰退预警与应对建议（不超过48字）"\n'
        "}\n"
        "```"
    )


def _build_default_weekly_briefs(records: List[Dict[str, Any]]) -> Dict[str, str]:
    briefs: Dict[str, str] = {}
    for rec in records:
        rep = rec.get("report") or {}
        core = rep.get("core_logic") or {}
        flow = " → ".join((rep.get("flow_chain") or [])[:6])
        ov = re.sub(r"[\r\n\t]+", " ", str(core.get("overall_flow") or rep.get("video_synopsis") or "").strip())
        if len(ov) > 110:
            cut = ov[:110]
            for sep in ("。", "；", "→", "，"):
                pos = cut.rfind(sep)
                if pos >= 45:
                    cut = cut[: pos + (1 if sep == "。" else 0)]
                    break
            ov = cut.rstrip(" →，；")
        txt = ov or flow or "见单条拆解报告"
        rid_k = str(rec.get("id") or "").strip()
        mid_k = str(rec.get("material_id") or "").strip()
        did_k = str(rec.get("design_id") or "").strip()
        if rid_k:
            briefs[rid_k] = txt
        if mid_k:
            briefs[mid_k] = txt
        if did_k and did_k not in briefs:
            briefs[did_k] = txt
    return briefs


def _build_local_fallback_trend(batch_name: str, records: List[Dict[str, Any]], stats: Dict[str, Any], err_note: str = "") -> Dict[str, Any]:
    _product_name, is_xianjian = _detect_batch_product_context(batch_name, records)
    dir_map: Dict[str, Dict[str, Any]] = {}
    total = max(1, len(records))
    for rec in records:
        d, sub = classify_team_direction(rec, is_xianjian=is_xianjian)
        pid = str(rec.get("design_id") or rec.get("material_id") or rec.get("id") or "").strip()
        bucket = dir_map.setdefault(d, {"ids": [], "subs": {}})
        if pid:
            bucket["ids"].append(pid)
        bucket["subs"][sub] = bucket["subs"].get(sub, 0) + 1

    alloc: List[Dict[str, Any]] = []
    dives: List[Dict[str, Any]] = []
    for d in TEAM_DIRECTIONS:
        if d not in dir_map:
            continue
        cnt = len(dir_map[d]["ids"])
        pct = round(cnt * 100 / total)
        sub_str = " · ".join(f"{sn} {round(sc * 100 / total)}%" for sn, sc in dir_map[d]["subs"].items())
        sub_tiers = [
            {"label": sn, "count": sc, "ratio_pct": round(sc * 100 / total)}
            for sn, sc in dir_map[d]["subs"].items()
        ]
        alloc.append({
            "direction": d,
            "count": cnt,
            "ratio_pct": pct,
            "sub_breakdown": sub_str,
            "sub_tiers": sub_tiers,
            "design_ids": dir_map[d]["ids"],
            "why_it_works": f"本批归类 {cnt} 条（占比 {pct}%），点击代表设计 ID 可直达原片复盘。",
        })
        dives.append({
            "direction": d,
            "count": cnt,
            "representative_ids": dir_map[d]["ids"][:4],
            "core_formula": f"当前离线按固定 6 大方向归类（{sub_str}）；点击右上角「刷新趋势洞察」即可补全 AI 深度总结与画风/人物拓展。",
            "expansion_ideas": [],
        })
    alloc.sort(key=lambda x: x["count"], reverse=True)
    dives.sort(key=lambda x: x["count"], reverse=True)
    top_dir = alloc[0]["direction"] if alloc else "买量素材"
    top_pct = alloc[0]["ratio_pct"] if alloc else 100

    return {
        "ai_powered": False,
        "engine": f"本地 6 大类定量归类{f'（上游暂限流：{err_note[:55]}）' if err_note else ''}",
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "sample_count": len(records),
        "stats": stats,
        "dominant_trend_tag": f"{top_dir}占比最高（{top_pct}%）",
        "executive_verdict": (
            f"合集「{batch_name}」共 {stats['total']} 条素材，已按团队标准 6 大方向完成占比归类（{top_dir}占 {top_pct}%），"
            f"平均时长 {stats['avg_duration_sec']}s（口播 {stats['voiceover_count']} 条 / 无口播实机 {stats['non_voiceover_count']} 条）。"
        ),
        "direction_allocation": alloc,
        "category_deep_dives": dives,
        "effective_optimizations": [],
        "pacing_metrics_note": f"本批横屏 {stats['horizontal_count']} 条、竖屏 {stats['vertical_count']} 条，均长 {stats['avg_duration_sec']}s。",
        "top_voiceovers": [],
        "non_voiceover_material_ids": [],
        "non_voiceover_note": "",
        "material_weekly_briefs": _build_default_weekly_briefs(records),
        "risk_material_ids": [],
        "risk_and_fatigue_alert": "上游模型刚刚限流，当前展示为本地 6 大类精准统计，几秒后点右上角「刷新趋势洞察」即可补全 AI 拓展建议。",
    }


def _call_gemini_text_json(prompt: str, cfg: Dict[str, Any], timeout_sec: float = 95.0) -> Optional[tuple]:
    """Primary Gemini text API synthesis with true multi-key 429 rotation and transient 5xx retry."""
    pool = resolve_gemini_key_pool(cfg)
    if not pool:
        return None
    model = str(cfg.get("gemini_model") or DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL
    proxy_url = resolve_gemini_proxy(cfg)
    url = f"{GEMINI_API_BASE}/v1beta/models/{model}:generateContent"
    use_thinking = True
    tried_keys: set = set()
    max_attempts = max(3, min(6, len(pool) + 2))
    pending_sleep = 0.0

    for attempt in range(max_attempts):
        if pending_sleep > 0:
            time.sleep(pending_sleep)
            pending_sleep = 0.0
        api_key = pick_gemini_api_key(cfg, exclude_keys=tried_keys) or pick_gemini_api_key(cfg)
        if not api_key:
            return None
        gen_cfg: Dict[str, Any] = {
            "temperature": 0.25,
            "maxOutputTokens": 16384,
            "responseMimeType": "application/json",
        }
        if use_thinking:
            gen_cfg["thinkingConfig"] = {"thinkingBudget": 1024}
        body = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": gen_cfg,
        }
        try:
            with _make_httpx_client(timeout_sec, proxy_url) as client:
                resp = client.post(url, headers={"x-goog-api-key": api_key, "Content-Type": "application/json"}, json=body)
            if resp.status_code == 400 and use_thinking:
                use_thinking = False
                body["generationConfig"].pop("thinkingConfig", None)
                with _make_httpx_client(timeout_sec, proxy_url) as client:
                    resp = client.post(url, headers={"x-goog-api-key": api_key, "Content-Type": "application/json"}, json=body)
            if resp.status_code == 429:
                mark_gemini_key_rate_limited(api_key, cooldown_sec=30.0)
                tried_keys.add(api_key)
                if len(tried_keys) >= len(pool):
                    tried_keys.clear()
                    pending_sleep = min(8.0, 3.0 + attempt * 2.0)
                continue
            if resp.status_code in (401, 403):
                mark_gemini_key_rate_limited(api_key, cooldown_sec=120.0)
                tried_keys.add(api_key)
                if len(tried_keys) >= len(pool):
                    return None
                continue
            if resp.status_code >= 500:
                pending_sleep = min(6.0, 2.5 + attempt * 1.5)
                continue
            if resp.status_code >= 400:
                return None
            data = resp.json()
            cands = data.get("candidates") or []
            if not cands:
                continue
            parts = ((cands[0].get("content") or {}).get("parts") or [])
            text = "".join(
                str(p.get("text") or "")
                for p in parts
                if isinstance(p, dict) and not p.get("thought")
            ).strip()
            parsed = _extract_json_from_llm_text(text)
            if parsed:
                return (parsed, model)
        except Exception:
            pending_sleep = 2.0
            continue
    return None


def generate_batch_trend_report(
    batch_name: str,
    records: List[Dict[str, Any]],
    cfg: Dict[str, Any],
) -> Dict[str, Any]:
    """Synthesize cross-material creative trends: Gemini API First (never spends GPT quota when Gemini Key is set)."""
    stats = compute_local_batch_stats(records)
    if not records:
        raise ValueError("该合集暂无已完成的素材报告，请等待素材分析完成后再生成趋势洞察。")

    prompt = _build_trend_prompt(batch_name, records, stats)
    t0 = time.time()
    mode = str(cfg.get("analysis_mode") or "gemini_api").strip().lower()
    has_gemini_key = bool(resolve_gemini_key_pool(cfg))
    parsed: Optional[Dict[str, Any]] = None
    used_model = ""
    last_err = ""

    # 1. Gemini-First Policy: when Gemini API Key is configured and user did NOT explicitly select codex_api,
    #    use Gemini API exclusively as primary engine (never consume GPT/Codex quota!).
    if has_gemini_key and mode != "codex_api":
        gem_res = _call_gemini_text_json(prompt, cfg, timeout_sec=95.0)
        if gem_res is not None:
            parsed, used_model = gem_res
        else:
            last_err = "Gemini API 趋势聚合暂未返回有效 JSON"
    else:
        # 2. Only use Codex/GPT when user explicitly chose codex_api OR no Gemini API Key is configured.
        eff = resolve_effective_codex_config(cfg)
        if eff.get("ok"):
            for attempt, wait_s in enumerate((0, 4, 8)):
                if wait_s > 0:
                    time.sleep(wait_s)
                try:
                    if eff["wire_api"] == "responses":
                        url = f"{eff['base_url']}/responses"
                        payload: Dict[str, Any] = {
                            "model": eff["model"],
                            "input": [{"role": "user", "content": [{"type": "input_text", "text": prompt}]}],
                            "max_output_tokens": 6000,
                        }
                    else:
                        url = f"{eff['base_url']}/chat/completions"
                        payload = {
                            "model": eff["model"],
                            "messages": [{"role": "user", "content": prompt}],
                            "max_tokens": 6000,
                            "temperature": 0.25,
                        }
                    status, data, raw = _post_json_endpoint(url, eff["api_key"], payload, timeout_sec=85.0)
                    if status == 429 or status >= 500:
                        err_msg = str((data.get("error") or {}).get("message") if isinstance(data.get("error"), dict) else raw[:140])
                        last_err = f"HTTP {status}: {err_msg}"
                        continue
                    if status >= 400:
                        err_msg = str((data.get("error") or {}).get("message") if isinstance(data.get("error"), dict) else raw[:140])
                        last_err = f"HTTP {status}: {err_msg}"
                        break
                    reply = _extract_responses_text(data)
                    cand = _extract_json_from_llm_text(reply)
                    if cand:
                        parsed = cand
                        used_model = eff["model"]
                        break
                    last_err = "主模型返回非标准 JSON"
                except Exception as exc:
                    last_err = str(exc)
        else:
            last_err = str(eff.get("error") or "未配置趋势分析模型")

        # If explicit codex_api failed and Gemini Key is available, safe failover to Gemini (never spends extra GPT)
        if parsed is None and has_gemini_key:
            gem_res = _call_gemini_text_json(prompt, cfg, timeout_sec=85.0)
            if gem_res is not None:
                parsed, used_model = gem_res

    if parsed is None:
        return _build_local_fallback_trend(batch_name, records, stats, err_note=last_err)

    # Normalize & guarantee every record has a clean 1-line weekly table brief
    alloc = parsed.get("direction_allocation")
    if not isinstance(alloc, list):
        alloc = parsed.get("creative_type_distribution") if isinstance(parsed.get("creative_type_distribution"), list) else []
    dives = parsed.get("category_deep_dives")
    if not isinstance(dives, list):
        dives = []
    # Strip any external/non-batch boilerplate ideas (e.g. legacy 团队画风库/团队人物池/团队剧情库)
    for d_item in dives:
        if not isinstance(d_item, dict):
            continue
        raw_exps = d_item.get("expansion_ideas")
        if isinstance(raw_exps, list):
            cleaned_exps = []
            for ex in raw_exps:
                if not isinstance(ex, dict):
                    continue
                probe = f"{ex.get('basis') or ''} {ex.get('idea') or ''}"
                if _EXTERNAL_REF_BOILERPLATE_RE.search(probe):
                    continue
                cleaned_exps.append(ex)
            d_item["expansion_ideas"] = cleaned_exps
    # Guarantee every active direction from direction_allocation has a matching tab in category_deep_dives
    existing_dive_dirs = {str(d.get("direction") or "").strip() for d in dives if isinstance(d, dict)}
    for a in alloc:
        if not isinstance(a, dict):
            continue
        dn = str(a.get("direction") or a.get("type_name") or "").strip()
        if dn and dn not in existing_dive_dirs:
            dives.append({
                "direction": dn,
                "count": a.get("count") or len(a.get("design_ids") or []),
                "representative_ids": (a.get("design_ids") or a.get("material_ids") or [])[:4],
                "core_formula": str(a.get("why_it_works") or a.get("sub_breakdown") or f"本批归属 {dn} 的代表素材。"),
                "expansion_ideas": [],
            })
            existing_dive_dirs.add(dn)
    opts = parsed.get("effective_optimizations")
    if not isinstance(opts, list):
        opts = []
    top_vo = parsed.get("top_voiceovers")
    if not isinstance(top_vo, list):
        top_vo = []

    weekly_briefs: Dict[str, str] = _build_default_weekly_briefs(records)
    # Build per-record index so LLM briefs update record_id/material_id directly and never overwrite shared design_ids
    did_records: Dict[str, List[Dict[str, Any]]] = {}
    mid_record: Dict[str, Dict[str, Any]] = {}
    rid_record: Dict[str, Dict[str, Any]] = {}
    for rec in records:
        r_s = str(rec.get("id") or "").strip()
        m_s = str(rec.get("material_id") or "").strip()
        d_s = str(rec.get("design_id") or "").strip()
        if r_s:
            rid_record[r_s] = rec
        if m_s:
            mid_record[m_s] = rec
        if d_s:
            did_records.setdefault(d_s, []).append(rec)

    def _assign_brief_to_rec(rec_obj: Optional[Dict[str, Any]], brief_txt: str) -> None:
        if not rec_obj:
            return
        r_s = str(rec_obj.get("id") or "").strip()
        m_s = str(rec_obj.get("material_id") or "").strip()
        d_s = str(rec_obj.get("design_id") or "").strip()
        if r_s:
            weekly_briefs[r_s] = brief_txt
        if m_s:
            weekly_briefs[m_s] = brief_txt
        if d_s and len(did_records.get(d_s) or []) <= 1:
            weekly_briefs[d_s] = brief_txt

    raw_wb = parsed.get("material_weekly_briefs")
    if isinstance(raw_wb, list):
        for wb in raw_wb:
            if not isinstance(wb, dict):
                continue
            k_rid = str(wb.get("record_id") or "").strip()
            k1 = str(wb.get("design_id") or "").strip()
            k2 = str(wb.get("material_id") or "").strip()
            br = re.sub(r"[\r\n\t]+", " ", str(wb.get("brief") or "").strip())
            if not br:
                continue
            if k_rid:
                weekly_briefs[k_rid] = br
                _assign_brief_to_rec(rid_record.get(k_rid), br)
            elif k2:
                weekly_briefs[k2] = br
                _assign_brief_to_rec(mid_record.get(k2), br)
            elif k1:
                matched_recs = did_records.get(k1) or []
                if len(matched_recs) == 1:
                    _assign_brief_to_rec(matched_recs[0], br)
                elif len(matched_recs) == 0:
                    # Fallback if LLM put material_id or record_id into the design_id field
                    if k1 in mid_record:
                        _assign_brief_to_rec(mid_record[k1], br)
                    elif k1 in rid_record:
                        _assign_brief_to_rec(rid_record[k1], br)
                    else:
                        weekly_briefs[k1] = br
                # If len(matched_recs) > 1 (ambiguous shared design_id without material_id/record_id),
                # never overwrite weekly_briefs[k1] so distinct per-video briefs remain intact.

    non_vo_ids = parsed.get("non_voiceover_material_ids")
    if not isinstance(non_vo_ids, list):
        non_vo_ids = []
    risk_ids = parsed.get("risk_material_ids")
    if not isinstance(risk_ids, list):
        risk_ids = []

    return {
        "ai_powered": True,
        "engine": f"趋势聚合研判 ({used_model}) · {round(time.time() - t0, 1)}s",
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "sample_count": len(records),
        "stats": stats,
        "dominant_trend_tag": str(parsed.get("dominant_trend_tag") or "本批好素材方向与拓展总览").strip(),
        "executive_verdict": str(parsed.get("executive_verdict") or "").strip(),
        "direction_allocation": alloc,
        "category_deep_dives": dives[:6],
        "effective_optimizations": opts[:5],
        "pacing_metrics_note": str(parsed.get("pacing_metrics_note") or "").strip(),
        "top_voiceovers": top_vo[:4],
        "non_voiceover_material_ids": [str(x).strip() for x in non_vo_ids if str(x).strip()][:10],
        "non_voiceover_note": str(parsed.get("non_voiceover_note") or "").strip(),
        "material_weekly_briefs": weekly_briefs,
        "risk_material_ids": [str(x).strip() for x in risk_ids if str(x).strip()][:8],
        "risk_and_fatigue_alert": str(parsed.get("risk_and_fatigue_alert") or "").strip(),
    }
