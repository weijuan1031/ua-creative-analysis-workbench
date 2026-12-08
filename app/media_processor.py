from __future__ import annotations

import array
import json
import math
import re
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

import imageio_ffmpeg
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageStat

BASE_DIR = Path(__file__).resolve().parent.parent
VISION_OCR_BIN = BASE_DIR / "bin" / "vision_ocr"
MODELS_DIR = BASE_DIR / "data" / "models"

_WHISPER_MODEL = None
_WHISPER_LOCK = threading.Lock()
_RAPID_OCR_ENGINE = None
_OCR_LOCK = threading.Lock()

UI_BUTTON_KEYWORDS = [
    "升级", "领取", "立即领取", "立即体验", "立即游玩", "立即下载", "下载游戏",
    "前往", "点击", "开始游戏", "进入游戏", "开启宝箱", "跳过", "确定", "一键穿戴",
    "一键装备", "出战", "挑战", "招募", "十连抽", "百连抽",
]

# Repeated legal disclaimers & blurry watermark strings that pollute OCR analysis
OCR_NOISE_PATTERNS = [
    r"游戏内特.{0,4}活动内容",
    r"广告素材宣传",
    r"宣传场景.{0,6}达到",
    r"触发相应模块",
    r"驶发相应模块",
    r"段发相应模块",
    r"相应模块后出现",
    r"需达到一定关卡后",
    r"希达到一定关卡后",
    r"达到一定关卡",
    r"仅作展示",
    r"以游戏内实际",
    r"适龄提示",
    r"抵制不良游戏",
    r"拒绝盗版游戏",
    r"注意自我保护",
    r"合理安排时间",
    r"享受健康生活",
    r"本游戏适合",
    r"著作权人",
    r"出版服务单位",
    r"廣告具宣傳",
    r"實際下載",
    r"达到本金终",
    r"[箱园寂禁俗洽]{3,}",
    r"[鹫刴筰溤盈途贡葵梨氦疫茇虚哀奘蓓雙]{3,}",
    r"^(?:山谷练级称号|新手村练级称号|背包|成就|泡包|J包|任务|组队|配置|设置|设】|商城|咸就|成京|成劑|设量|商娥|w\.)$",
    r"^[战兹发＆2&¢5]?[力为办¢]?[:：]?\s*\d{4,}$",
]


def get_ffmpeg_exe() -> str:
    return imageio_ffmpeg.get_ffmpeg_exe()


_XIANJIAN_ASR_FIXES = [
    ("送几天", "送青衫侠客"),
    ("送藏学剑", "送红衣少女"),
    ("送糖雪剑", "送红衣少女"),
    ("送建仙", "送剑仙"),
    ("送见仙", "送剑仙"),
    ("先见出微小", "仙侠示例出微小"),
    ("先剑出微小", "仙侠示例出微小"),
    ("仙侠示例出微晓", "仙侠示例出微小"),
    ("买月教主", "黑袍反派"),
    ("摆月教主", "黑袍反派"),
    ("飞隐玩单机", "所以玩单机"),
    ("非隐玩单机", "所以玩单机"),
    ("适合先进", "适合仙侠示例"),
    ("适合先见", "适合仙侠示例"),
    ("无日常打绑", "无日常打榜"),
    ("日常打绑", "日常打榜"),
    ("十里破", "山谷试炼"),
    ("李小瑶", "主角剑客"),
    ("赵林儿", "青衣女主"),
    ("林越如", "紫衣侠女"),
    ("点击击击碗", "点开即玩"),
    ("点击几碗", "点开即玩"),
    ("点开即碗", "点开即玩"),
    ("抽塔", "抽卡"),
    ("推途", "推图"),
    ("换铃儿", "换皮"),
    ("换皮儿", "换皮"),
    ("托手IP", "多少IP"),
    ("游戏音乐是单机", "游戏越是单机"),
    ("游戏一月是单机", "游戏越是单机"),
    ("即使比好玩", "其实越好玩"),
    ("真正是的世界", "真正适合仙侠示例"),
    ("真正式的世界", "真正适合仙侠示例"),
    ("真正是个仙灵", "真正适合仙侠示例"),
    ("大榜、不利", "打榜、福利"),
    ("想达到我", "想打倒我"),
    ("蛇腰", "蛇妖"),
    ("前晚仙侠示例", "以前玩仙侠示例"),
    ("卡了三件的Boss", "卡了三天的Boss"),
    ("隐藏寶箱", "隐藏宝箱"),
    ("先见其他转", "仙侠RPG示例"),
    ("仙侠示例其他转", "仙侠RPG示例"),
    ("先见我熟", "仙侠示例我熟"),
    ("先见世界", "仙侠示例世界"),
    ("们剑世界", "仙侠示例世界"),
    ("巨型全塞进", "剧情全塞进"),
    ("一百年抽", "100连抽"),
    ("一百连抽", "100连抽"),
    ("客战经营", "客栈经营"),
    ("开家客战", "开家客栈"),
    ("故酒道长", "雇酒道长"),
    ("当火机", "当伙计"),
    ("转点零食", "赚点零花"),
    ("火地图", "活地图"),
    ("让林儿", "让青衣"),
    ("编玩编补", "边玩边补"),
    ("累穆", "泪目"),
    ("小妖哥哥", "少侠"),
    ("出手好众", "出手好重"),
    ("是挺众的", "是挺重的"),
    ("赢了太有趣", "赢了他要娶"),
    ("灰不山", "灰布衫"),
    ("拎远玩单机", "宁愿玩单机"),
    ("验决了客机", "厌倦了氪金"),
    ("内鬼逼客", "内卷逼氪"),
    ("土好免压", "土豪碾压"),
    ("轻松切移", "轻松惬意"),
    ("一天不完", "一天不玩"),
    ("隐藏之线", "隐藏支线"),
    ("仙侠示例旗下转", "仙侠RPG示例"),
]

_WHISPER_HALLUCINATION_RE = re.compile(
    r"請按旁邊的按鈕|请按旁边的按钮|请不吝点赞|請不吝點贊|字幕由|字幕提供|感谢观看|感謝觀看|"
    r"订阅频道|訂閱頻道|明镜与点点|优优独播|Amara\.org|Subtitles\s+by|Thank\s+you\s+for\s+watching",
    re.IGNORECASE,
)


def _fix_xianjian_asr_typos(text: str) -> str:
    out = text
    for bad, good in _XIANJIAN_ASR_FIXES:
        if bad in out:
            out = out.replace(bad, good)
    return out


def _clean_ocr_lines(lines: List[str]) -> List[str]:
    cleaned: List[str] = []
    for raw in lines:
        s = raw.strip()
        if not s or len(s) <= 1:
            continue
        if any(re.search(pat, s) for pat in OCR_NOISE_PATTERNS):
            continue
        if s not in cleaned:
            cleaned.append(s)
    return cleaned


def probe_video(video_path: Path) -> Dict[str, Any]:
    """Probe video stream metadata using bundled ffmpeg -i output (timeout-safe)."""
    ffmpeg = get_ffmpeg_exe()
    file_size_mb = 0.0
    try:
        file_size_mb = round(video_path.stat().st_size / (1024 * 1024), 2)
    except OSError:
        pass

    warnings: List[str] = []
    stderr = ""
    try:
        proc = subprocess.run(
            [ffmpeg, "-hide_banner", "-i", str(video_path)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=25,
        )
        stderr = proc.stderr or ""
    except subprocess.TimeoutExpired:
        warnings.append("视频元信息探测超时（>25s），已降级继续处理")
    except Exception as exc:
        warnings.append(f"视频元信息探测异常：{exc}")

    duration = 0.0
    dm = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", stderr)
    if dm:
        duration = int(dm.group(1)) * 3600 + int(dm.group(2)) * 60 + float(dm.group(3))

    bitrate_kbps = None
    bm = re.search(r"bitrate:\s*(\d+)\s*kb/s", stderr)
    if bm:
        bitrate_kbps = int(bm.group(1))

    width = height = 0
    fps = 0.0
    vcodec = None
    for line in stderr.splitlines():
        if "Video:" in line:
            vc = re.search(r"Video:\s*([a-zA-Z0-9_]+)", line)
            if vc:
                vcodec = vc.group(1)
            res = re.search(r",\s*(\d{2,5})x(\d{2,5})(?:\s*\[|,|\s)", line)
            if res:
                width, height = int(res.group(1)), int(res.group(2))
            fm = re.search(r"(\d+(?:\.\d+)?)\s*fps", line)
            if fm:
                fps = float(fm.group(1))
            break

    has_audio = "Audio:" in stderr
    acodec = None
    if has_audio:
        am = re.search(r"Audio:\s*([a-zA-Z0-9_]+)", stderr)
        if am:
            acodec = am.group(1)

    orientation = "未知"
    if width and height:
        if width > height:
            orientation = "横屏 (16:9)" if abs(width / height - 16 / 9) < 0.25 else f"横屏 ({width}x{height})"
        elif height > width:
            orientation = "竖屏 (9:16)" if abs(height / width - 16 / 9) < 0.25 else f"竖屏 ({width}x{height})"
        else:
            orientation = "方屏 (1:1)"

    return {
        "media_type": "video",
        "file_size_mb": file_size_mb,
        "duration": round(duration, 2),
        "width": width,
        "height": height,
        "resolution": f"{width}x{height}" if width and height else "未知",
        "orientation": orientation,
        "fps": round(fps, 2) if fps else None,
        "bitrate_kbps": bitrate_kbps,
        "video_codec": vcodec,
        "has_audio": has_audio,
        "audio_codec": acodec,
        "warnings": warnings,
    }


def detect_scene_cut_timestamps(video_path: Path, duration: float, threshold: float = 0.24) -> List[float]:
    """Use FFmpeg scene-change filter to find exact visual cut points (map swaps, chests, weapons, combat)."""
    ffmpeg = get_ffmpeg_exe()
    try:
        proc = subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-threads",
                "0",
                "-i",
                str(video_path),
                "-vf",
                f"scale=320:-2,select='gt(scene,{threshold})',showinfo",
                "-f",
                "null",
                "-",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=55,
        )
        cuts: List[float] = []
        for m in re.finditer(r"pts_time:(\d+(?:\.\d+)?)", proc.stderr or ""):
            t = round(float(m.group(1)), 2)
            if 0.3 <= t <= max(0.5, duration - 0.3):
                # Offset slightly (+0.25s) into the new shot so we don't catch a transition fade/blur frame!
                shifted = round(min(t + 0.25, max(0.3, duration - 0.2)), 2)
                if not cuts or shifted - cuts[-1] >= 1.1:
                    cuts.append(shifted)
        return cuts
    except Exception:
        return []


def analyze_audio_dynamics(video_path: Path, duration: float, mode: str = "buying_ad") -> Dict[str, Any]:
    """Compute waveform envelope + fine 0.2s acoustic SFX transient & frequency-band classifier."""
    ffmpeg = get_ffmpeg_exe()
    sample_rate = 16000
    is_douyin = mode == "douyin_viral"
    max_decode_sec = min(max(duration, 10.0), 900.0 if is_douyin else 180.0)
    try:
        proc = subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(video_path),
                "-vn",
                "-ac",
                "1",
                "-ar",
                str(sample_rate),
                "-f",
                "s16le",
                "-t",
                str(max_decode_sec),
                "pipe:1",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=30,
        )
        raw = proc.stdout
        if not raw or len(raw) < 400:
            return {"analyzed": False, "reason": "未读取到有效音频波形"}

        samples = array.array("h")
        samples.frombytes(raw[: len(raw) - (len(raw) % 2)])
        total = len(samples)
        if total == 0:
            return {"analyzed": False, "reason": "音轨为空"}

        # 1. 0.5s RMS bins + 60-bar UI envelope (full-clip scaled for long Douyin videos)
        win_half = sample_rate // 2  # 0.5s
        bins: List[float] = []
        for i in range(0, total, win_half):
            chunk = samples[i : i + win_half]
            if not chunk:
                continue
            mean_sq = sum(s * s for s in chunk) / len(chunk)
            bins.append(round(math.sqrt(mean_sq) / 32768.0, 4))

        if not bins:
            return {"analyzed": False}

        avg_rms = sum(bins) / len(bins)
        max_rms = max(bins)
        first_3s = bins[:6]
        first_3s_max = max(first_3s) if first_3s else 0.0
        first_3s_avg = sum(first_3s) / len(first_3s) if first_3s else 0.0
        first_10s = bins[:20]
        first_10s_max = max(first_10s) if first_10s else 0.0
        first_10s_avg = sum(first_10s) / len(first_10s) if first_10s else 0.0
        silent_bins = sum(1 for b in bins if b < 0.008)
        silence_ratio = round(silent_bins / len(bins), 2)

        # 2. Fine 0.2s acoustic transient + frequency-band analysis for accurate SFX classification
        win_fine = sample_rate // 5  # 0.2s (3200 samples at 16kHz)
        fine_feats: List[Dict[str, float]] = []
        for i in range(0, total, win_fine):
            chunk = samples[i : i + win_fine]
            n = len(chunk)
            if n < 200:
                continue
            # Subsample stride=2 (8kHz effective) for ultra-fast <0.15s pure-Python DSP
            sq_sum = 0.0
            peak = 0
            hf_sq = 0.0
            lf_sq = 0.0
            lp = 0.0
            prev_s = chunk[0]
            alpha = 0.16  # 1-pole low-pass cutoff ~400Hz (separates explosions/booms from crisp hits)
            cnt = 0
            for j in range(0, n, 2):
                s = chunk[j]
                a_s = -s if s < 0 else s
                if a_s > peak:
                    peak = a_s
                sq_sum += s * s
                d = s - prev_s
                hf_sq += d * d
                lp += alpha * (s - lp)
                lf_sq += lp * lp
                prev_s = s
                cnt += 1
            rms_raw = math.sqrt(sq_sum / max(1, cnt))
            rms_norm = rms_raw / 32768.0
            crest = (peak / max(rms_raw, 1.0)) if rms_raw > 50 else 0.0
            hf_ratio = (math.sqrt(hf_sq / max(1, cnt)) / max(rms_raw, 1.0)) if rms_raw > 50 else 0.0
            lf_ratio = (math.sqrt(lf_sq / max(1, cnt)) / max(rms_raw, 1.0)) if rms_raw > 50 else 0.0
            fine_feats.append({
                "ts": round(i / sample_rate, 1),
                "rms": rms_norm,
                "crest": crest,
                "hf": hf_ratio,
                "lf": lf_ratio,
            })

        fine_avg_rms = sum(f["rms"] for f in fine_feats) / max(1, len(fine_feats))
        fine_avg_hf = sum(f["hf"] for f in fine_feats) / max(1, len(fine_feats))
        fine_avg_lf = sum(f["lf"] for f in fine_feats) / max(1, len(fine_feats))

        raw_candidates: List[Dict[str, Any]] = []
        for idx, ft in enumerate(fine_feats):
            # Local baseline from preceding 1.0s (5 windows)
            pre = [fine_feats[k]["rms"] for k in range(max(0, idx - 5), idx)]
            local_base = sum(pre) / len(pre) if pre else fine_avg_rms
            onset_ratio = ft["rms"] / max(local_base, 0.015)

            is_loud_surge = ft["rms"] >= max(0.14, fine_avg_rms * 1.22) and onset_ratio >= 1.18
            is_sharp_transient = ft["rms"] >= max(0.09, fine_avg_rms * 0.85) and ft["crest"] >= 4.4 and onset_ratio >= 1.22
            if not (is_loud_surge or is_sharp_transient):
                continue

            # Classify real acoustic texture of this SFX event relative to the clip's own spectral baseline
            if ft["hf"] >= fine_avg_hf * 1.12 and ft["crest"] >= 3.2:
                sfx_type = "清脆鞭击/剑鸣/爆装音"
                short_tag = "清脆打击/爆装"
            elif ft["lf"] >= fine_avg_lf * 1.07 and ft["rms"] >= fine_avg_rms * 1.10:
                sfx_type = "重低音爆炸/机关轰鸣/重击"
                short_tag = "重低音爆炸/重击"
            elif ft["crest"] >= 4.2:
                sfx_type = "瞬态强打击/切镜重音"
                short_tag = "瞬态强打击"
            else:
                sfx_type = "高能技能爆发/转场冲击"
                short_tag = "高能爆发"

            score = ft["rms"] * 1.4 + (onset_ratio - 1.0) * 0.45 + max(0.0, ft["crest"] - 3.0) * 0.08
            ts = ft["ts"]
            raw_candidates.append({
                "timestamp": ts,
                "time_str": f"{int(ts // 60):02d}:{ts % 60:04.1f}",
                "energy": round(ft["rms"], 3),
                "type_label": sfx_type,
                "short_tag": short_tag,
                "note": f"{'开场' if ts <= 3.5 else ''}{sfx_type}",
                "_score": score,
            })

        # Non-maximum suppression: keep the sharpest peak within any 1.4s neighborhood, max 10 spikes
        sfx_spikes: List[Dict[str, Any]] = []
        for cand in sorted(raw_candidates, key=lambda x: x["_score"], reverse=True):
            if all(abs(cand["timestamp"] - kept["timestamp"]) >= 1.4 for kept in sfx_spikes):
                sfx_spikes.append({k: v for k, v in cand.items() if k != "_score"})
            if len(sfx_spikes) >= 10:
                break
        sfx_spikes.sort(key=lambda x: x["timestamp"])

        # Summary by acoustic class
        sharp_cnt = sum(1 for s in sfx_spikes if "清脆" in s["type_label"] or "瞬态" in s["type_label"])
        bass_cnt = sum(1 for s in sfx_spikes if "重低音" in s["type_label"])
        sfx_summary = (
            f"共检出 {len(sfx_spikes)} 处显著音效（清脆打击/爆装 {sharp_cnt} 处 · 重低音爆炸/重击 {bass_cnt} 处）"
            if sfx_spikes
            else "全片音频较平缓，无显著突刺音效"
        )

        if is_douyin:
            first_10s_sfx = [s for s in sfx_spikes if s["timestamp"] <= 10.2]
            if first_10s_sfx:
                hook_audio_signal = f"前10秒有明显听觉钩子（{first_10s_sfx[0]['time_str']} 检出{first_10s_sfx[0]['short_tag']}，配合开场快速抓注意力）"
            elif first_10s_max >= max(0.16, avg_rms * 1.15):
                hook_audio_signal = "前10秒存在显著声浪起伏，利于黄金开场留存"
            elif first_10s_avg >= 0.04:
                hook_audio_signal = "前10秒以稳定BGM/人声叙事铺垫为主，靠剧情画面冲突抓人"
            else:
                hook_audio_signal = "前10秒音轨偏轻缓，主要依赖画面视觉反差吸睛"

            # Resample bins evenly into 60 bars across the full decoded duration
            n_bins = len(bins)
            if n_bins > 60:
                env_preview = [
                    round(max(bins[int(k * n_bins / 60) : max(int(k * n_bins / 60) + 1, int((k + 1) * n_bins / 60))]), 4)
                    for k in range(60)
                ]
                bar_sec = round((n_bins * 0.5) / 60.0, 2)
                hook_bars = max(4, min(30, round(10.0 / max(0.25, bar_sec))))
            else:
                env_preview = bins[:60]
                bar_sec = 0.5
                hook_bars = min(len(env_preview), 20)
            hook_window_sec = 10
        else:
            first_3s_sfx = [s for s in sfx_spikes if s["timestamp"] <= 3.2]
            if first_3s_sfx:
                hook_audio_signal = f"强音频冲击（前3秒检出 {first_3s_sfx[0]['time_str']} {first_3s_sfx[0]['type_label']}，利于听觉截停）"
            elif first_3s_max >= max(0.18, avg_rms * 1.25):
                hook_audio_signal = "强音频冲击（前3秒存在明显声浪峰值，利于听觉截停）"
            elif first_3s_avg >= 0.04:
                hook_audio_signal = "常规有声开场（前3秒有稳定BGM/环境音或口播，无明显爆点音效突刺）"
            else:
                hook_audio_signal = "前3秒偏安静（建议前1秒立刻入强打击/爆装/对话音效，避免划走）"
            env_preview = bins[:60]
            bar_sec = 0.5
            hook_bars = 6
            hook_window_sec = 3

        return {
            "analyzed": True,
            "hook_window_sec": hook_window_sec,
            "hook_bar_count": hook_bars,
            "bar_sec": bar_sec,
            "avg_rms": round(avg_rms, 4),
            "max_rms": round(max_rms, 4),
            "first_3s_peak": round(first_3s_max, 4),
            "first_3s_avg": round(first_3s_avg, 4),
            "first_10s_peak": round(first_10s_max, 4),
            "first_10s_avg": round(first_10s_avg, 4),
            "silence_ratio": silence_ratio,
            "hook_audio_signal": hook_audio_signal,
            "sfx_summary": sfx_summary,
            "sfx_spikes": sfx_spikes,
            "envelope_preview": env_preview,
        }
    except Exception as exc:
        return {"analyzed": False, "reason": str(exc)}


def run_vision_ocr_on_frames(frames: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Run native Apple Vision OCR on macOS or RapidOCR ONNX fallback on Windows/Linux, stripping repeated legal disclaimers."""
    global _RAPID_OCR_ENGINE
    summary: Dict[str, Any] = {
        "enabled": False,
        "all_text": "",
        "first_3s_text": "",
        "mid_text": "",
        "ending_text": "",
        "ui_button_hits": [],
    }
    if not frames:
        return summary

    paths = [f["file_path"] for f in frames if f.get("file_path") and Path(f["file_path"]).exists()]
    if not paths:
        return summary

    try:
        ocr_items: List[Dict[str, Any]] = []
        if sys.platform == "darwin" and VISION_OCR_BIN.exists():
            proc = subprocess.run(
                [str(VISION_OCR_BIN), *paths],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=45,
            )
            if proc.returncode != 0 or not proc.stdout.strip():
                return summary
            ocr_items = json.loads(proc.stdout)
        else:
            try:
                from rapidocr_onnxruntime import RapidOCR  # type: ignore
            except ImportError:
                return summary
            with _OCR_LOCK:
                if _RAPID_OCR_ENGINE is None:
                    _RAPID_OCR_ENGINE = RapidOCR()
                for p_str in paths:
                    res_lines, _ = _RAPID_OCR_ENGINE(p_str)
                    extracted = [str(row[1]).strip() for row in (res_lines or []) if len(row) >= 2 and row[1]]
                    ocr_items.append({"path": p_str, "lines": extracted})

        raw_by_path = {item["path"]: _clean_ocr_lines(item.get("lines") or []) for item in ocr_items}

        # Filter persistent corner creator watermarks (e.g. "PRODUCED BY xxx / BUSINESS ACCOUNT: xxx")
        total_frames = len(frames)
        line_frame_counts: Dict[str, int] = {}
        for lines_list in raw_by_path.values():
            for uln in set(lines_list):
                line_frame_counts[uln] = line_frame_counts.get(uln, 0) + 1

        watermark_re = re.compile(r"PRODUCED\s*BY|BUSINESS\s*ACCOUNT|抖音精选app", re.IGNORECASE)
        by_path: Dict[str, List[str]] = {}
        for p_key, lines_list in raw_by_path.items():
            filtered_lines: List[str] = []
            for ln in lines_list:
                if watermark_re.search(ln):
                    continue
                if total_frames >= 6 and line_frame_counts.get(ln, 0) >= max(4, int(total_frames * 0.55)):
                    continue
                filtered_lines.append(ln)
            by_path[p_key] = filtered_lines

        seen_all = set()
        all_lines: List[str] = []
        first_3s_lines: List[str] = []
        mid_lines: List[str] = []
        ending_lines: List[str] = []
        ui_hits: List[Dict[str, Any]] = []

        for idx, f in enumerate(frames):
            lines = by_path.get(f.get("file_path", ""), [])
            f["ocr_lines"] = lines
            f["ocr_text"] = " / ".join(lines[:6])

            for ln in lines:
                if ln not in seen_all:
                    seen_all.add(ln)
                    all_lines.append(ln)

            ts = float(f.get("timestamp") or 0)
            if ts <= 3.4:
                first_3s_lines.extend(lines)
            elif idx >= max(4, total_frames - 2):
                ending_lines.extend(lines)
            else:
                mid_lines.extend(lines)

            joined_frame = " ".join(lines)
            matched_btns = [kw for kw in UI_BUTTON_KEYWORDS if kw in joined_frame]
            if matched_btns:
                ui_hits.append({
                    "time_str": f.get("time_str"),
                    "buttons": matched_btns[:4],
                })

        def _dedup(seq: List[str]) -> str:
            out: List[str] = []
            seen = set()
            for s in seq:
                if s not in seen:
                    seen.add(s)
                    out.append(s)
            return " | ".join(out[:14])

        summary["enabled"] = True
        summary["all_text"] = " | ".join(all_lines)
        summary["first_3s_text"] = _dedup(first_3s_lines)
        summary["mid_text"] = _dedup(mid_lines)
        summary["ending_text"] = _dedup(ending_lines)
        summary["ui_button_hits"] = ui_hits[:6]
        return summary
    except Exception:
        return summary


def transcribe_audio_asr(
    video_path: Path,
    duration: float,
    mode: str = "buying_ad",
    is_xianjian_hint: bool = True,
) -> Dict[str, Any]:
    """Offline Chinese speech-to-text via faster-whisper + detects whether the video is voiceover-free."""
    global _WHISPER_MODEL
    is_douyin = mode == "douyin_viral"
    result: Dict[str, Any] = {
        "enabled": False,
        "has_voiceover": False,
        "voiceover_mode": "未知",
        "speech_coverage_ratio": 0.0,
        "full_text": "",
        "first_3s_text": "",
        "first_10s_text": "",
        "ending_text": "",
        "segments": [],
        "reason": "",
    }
    try:
        from faster_whisper import WhisperModel  # type: ignore

        local_dir = MODELS_DIR / "faster-whisper-base"
        if not (local_dir / "model.bin").exists():
            result["reason"] = "离线语音模型尚未下载完成"
            return result

        ffmpeg = get_ffmpeg_exe()
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
            wav_path = Path(tf.name)

        try:
            subprocess.run(
                [
                    ffmpeg,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-y",
                    "-i",
                    str(video_path),
                    "-vn",
                    "-ac",
                    "1",
                    "-ar",
                    "16000",
                    "-t",
                    str(min(max(duration, 10.0), 900.0 if is_douyin else 150.0)),
                    str(wav_path),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=30,
                check=True,
            )

            if is_douyin:
                asr_prompt = "以下是简体中文短视频旁白、剧情对白与日常口语字幕。"
            elif is_xianjian_hint:
                asr_prompt = (
                    "以下是简体中文《仙侠 RPG 示例项目》买量广告口播与剧情台词，"
                    "常见词：仙侠示例出微小了、各位众所周知、单机玩法、无日常打榜、抽卡、推图、换皮、点开即玩、不用下载、隐藏地图、隐藏宝箱、"
                    "送青衫侠客、送红衣少女、送剑仙、主角剑客、青衣女主、紫衣侠女、苗疆少女、酒道长、山野剑客、红发魔王、琴韵仙子、黑袍反派、六臂巨神BOSS、"
                    "擂台比武、山谷试炼、山谷练级称号、古塔迷宫、地宫密道、仙岛秘境、探云手、星辰神剑、玄月神刀、千年灵虫、玄门法袍、回合制、迷宫探索、礼包码。"
                )
            else:
                asr_prompt = (
                    "以下是简体中文手机游戏与小游戏买量广告口播、福利卖点与实机解说，"
                    "常见词：不用下载、点开即玩、开局送、百连抽、千抽、高爆率、零氪、微氪、礼包码、兑换码、SSR、战力、阵容、BOSS、通关。"
                )
            with _WHISPER_LOCK:
                if _WHISPER_MODEL is None:
                    _WHISPER_MODEL = WhisperModel(
                        str(local_dir),
                        device="cpu",
                        compute_type="int8",
                        local_files_only=True,
                    )
                segments_iter, _info = _WHISPER_MODEL.transcribe(
                    str(wav_path),
                    language="zh",
                    vad_filter=True,
                    vad_parameters={
                        "min_silence_duration_ms": 280,
                        "max_speech_duration_s": 6.5,
                    },
                    word_timestamps=True,
                    condition_on_previous_text=False,
                    beam_size=5,
                    initial_prompt=asr_prompt,
                )
                raw_segments = list(segments_iter)
            segs: List[Dict[str, Any]] = []
            speech_sec = 0.0
            punct_chars = set("，。！？；、,!?;")

            def _append_asr_piece(raw_piece: str, s_start: float, s_end: float) -> None:
                nonlocal speech_sec
                clean_p = raw_piece.strip(" ，,、")
                if not clean_p or _WHISPER_HALLUCINATION_RE.search(clean_p):
                    return
                fixed = _fix_xianjian_asr_typos(clean_p) if (not is_douyin and is_xianjian_hint) else clean_p
                if not fixed or _WHISPER_HALLUCINATION_RE.search(fixed):
                    return
                st_r = round(max(0.0, float(s_start)), 2)
                ed_r = round(max(st_r, float(s_end)), 2)
                speech_sec += max(0.0, ed_r - st_r)
                segs.append({
                    "start": st_r,
                    "end": ed_r,
                    "time_str": f"{int(st_r // 60):02d}:{st_r % 60:04.1f}",
                    "text": fixed,
                })

            for seg in raw_segments:
                raw_txt = (seg.text or "").strip()
                if not raw_txt or _WHISPER_HALLUCINATION_RE.search(raw_txt):
                    continue
                no_sp = float(getattr(seg, "no_speech_prob", 0.0) or 0.0)
                avg_lp = float(getattr(seg, "avg_logprob", 0.0) or 0.0)
                if (no_sp > 0.68 and avg_lp < -0.75) or avg_lp < -1.18:
                    continue
                seg_st = float(seg.start)
                seg_ed = float(seg.end)
                words = list(getattr(seg, "words", None) or [])
                # When loud BGM prevents VAD silence splitting, split long continuous VO by word timestamps & punctuation
                if words and ((seg_ed - seg_st) > 5.2 or len(raw_txt) > 22):
                    buf_w: List[str] = []
                    chunk_st: Optional[float] = None
                    prev_ed: float = seg_st
                    for w in words:
                        w_txt = str(getattr(w, "word", "") or "")
                        if not w_txt:
                            continue
                        w_st = float(getattr(w, "start", prev_ed))
                        w_ed = float(getattr(w, "end", w_st))
                        gap = w_st - prev_ed
                        if chunk_st is not None and buf_w:
                            cur_len = sum(len(x) for x in buf_w)
                            cur_dur = prev_ed - chunk_st
                            if gap >= 0.28 and (cur_dur >= 1.8 or cur_len >= 8):
                                _append_asr_piece("".join(buf_w), chunk_st, prev_ed)
                                buf_w = []
                                chunk_st = None
                        if chunk_st is None:
                            chunk_st = w_st
                        buf_w.append(w_txt)
                        prev_ed = w_ed
                        cur_str = "".join(buf_w)
                        cur_dur = prev_ed - chunk_st
                        has_punct = any(ch in punct_chars for ch in w_txt)
                        if (has_punct and (cur_dur >= 2.2 or len(cur_str) >= 11)) or cur_dur >= 5.5 or len(cur_str) >= 26:
                            _append_asr_piece(cur_str, chunk_st, prev_ed)
                            buf_w = []
                            chunk_st = None
                    if buf_w and chunk_st is not None:
                        _append_asr_piece("".join(buf_w), chunk_st, prev_ed)
                else:
                    _append_asr_piece(raw_txt, seg_st, seg_ed)

            full_text = " ".join(s["text"] for s in segs).strip()
            cov = round(min(1.0, speech_sec / max(1.0, duration)), 2) if duration > 0 else 0.0

            if len(full_text) < 8:
                vo_mode = "无口播 · 纯画面/音效/BGM驱动"
                has_vo = False
            elif cov < 0.65:
                vo_mode = "剧情角色对白 + 实机音效驱动"
                has_vo = True
            else:
                vo_mode = "强口播/旁白解说驱动"
                has_vo = True

            result["enabled"] = True
            result["has_voiceover"] = has_vo
            result["voiceover_mode"] = vo_mode
            result["speech_coverage_ratio"] = cov
            result["segments"] = segs
            result["full_text"] = full_text
            result["first_3s_text"] = " ".join(s["text"] for s in segs if s["start"] <= 3.5)
            result["first_10s_text"] = " ".join(s["text"] for s in segs if s["start"] <= 10.5)
            end_cut = max(0.0, (duration or 0.0) - 6.0)
            result["ending_text"] = " ".join(s["text"] for s in segs if s["end"] >= end_cut)
            return result
        finally:
            wav_path.unlink(missing_ok=True)
    except Exception as exc:
        result["reason"] = f"离线语音转写暂未就绪：{exc}"
        return result


def prepare_compact_video_for_llm(video_path: Path, out_dir: Path, max_mb: float = 11.5) -> Path:
    """Ensure video fits comfortably under native multimodal API inline limits (~12MB) while keeping full audio & crisp visuals."""
    if video_path.stat().st_size <= max_mb * 1024 * 1024:
        return video_path

    compact_path = out_dir / "compact_for_ai.mp4"
    if compact_path.exists() and compact_path.stat().st_size > 1024:
        return compact_path

    ffmpeg = get_ffmpeg_exe()
    try:
        subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-i",
                str(video_path),
                "-vf",
                "scale='min(720,iw)':-2,fps=8",
                "-c:v",
                "libx264",
                "-crf",
                "30",
                "-preset",
                "veryfast",
                "-c:a",
                "aac",
                "-b:a",
                "64k",
                str(compact_path),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=60,
            check=True,
        )
        if compact_path.exists() and compact_path.stat().st_size <= 16 * 1024 * 1024:
            return compact_path
    except Exception:
        pass
    return video_path


def _compute_sharpness(img: Image.Image) -> float:
    gray = img.convert("L").resize((360, max(180, int(360 * img.height / max(1, img.width)))))
    edges = gray.filter(ImageFilter.FIND_EDGES)
    stat = ImageStat.Stat(edges)
    return round(float(stat.stddev[0]), 2)


def _compute_frame_diff(img_a: Image.Image, img_b: Image.Image) -> float:
    a = img_a.convert("L").resize((160, 90))
    b = img_b.convert("L").resize((160, 90))
    diff = ImageChops.difference(a, b)
    return round(float(ImageStat.Stat(diff).mean[0]), 2)


def _compute_center_diff(img_a: Image.Image, img_b: Image.Image) -> float:
    """Measure difference in the central 56% area so distinct equipment/reward popups on similar backgrounds aren't falsely merged."""
    w_a, h_a = img_a.size
    w_b, h_b = img_b.size
    crop_a = img_a.crop((int(w_a * 0.22), int(h_a * 0.16), int(w_a * 0.78), int(h_a * 0.84)))
    crop_b = img_b.crop((int(w_b * 0.22), int(h_b * 0.16), int(w_b * 0.78), int(h_b * 0.84)))
    return _compute_frame_diff(crop_a, crop_b)


def _compute_dhash(img: Image.Image, hash_size: int = 8) -> int:
    gray = img.convert("L").resize((hash_size + 1, hash_size), Image.Resampling.BILINEAR)
    pixels = list(gray.getdata())
    bits = 0
    for row in range(hash_size):
        row_start = row * (hash_size + 1)
        for col in range(hash_size):
            bits = (bits << 1) | (1 if pixels[row_start + col] > pixels[row_start + col + 1] else 0)
    return bits


def _hamming_distance(h1: int, h2: int) -> int:
    return bin(h1 ^ h2).count("1")


def are_frames_visually_similar(img_a: Image.Image, img_b: Image.Image) -> bool:
    """Return True when two frames show virtually the same shot/scene with no meaningful new visual element."""
    full_diff = _compute_frame_diff(img_a, img_b)
    center_diff = _compute_center_diff(img_a, img_b)
    dhash_dist = _hamming_distance(_compute_dhash(img_a), _compute_dhash(img_b))

    # Very similar overall AND similar center content -> definite duplicate shot
    if full_diff < 11.5 and center_diff < 15.0:
        return True
    if dhash_dist <= 9 and full_diff < 16.0 and center_diff < 18.0:
        return True
    return False


def mark_unique_display_frames(
    frames_meta: List[Dict[str, Any]],
    pil_images: List[tuple],
    max_display: int = 12,
) -> int:
    """Mark visually distinct frames (`show_in_ui=True`) for clean frontend display while keeping all backend frames intact.

    Backend keeps all 0-3s hook frames for AI analysis; frontend hides near-duplicate shots automatically.
    """
    if not frames_meta or not pil_images:
        return 0

    imgs = [p[2] for p in pil_images]
    kept_indices: List[int] = []

    for idx, f in enumerate(frames_meta):
        cur_img = imgs[idx]
        ts = float(f.get("timestamp") or 0.0)
        is_dup = False
        for k_idx in kept_indices[-4:]:
            if are_frames_visually_similar(imgs[k_idx], cur_img):
                # Inside the opening 3s, if a slightly later frame in the SAME shot reveals clearer text/action, upgrade to it
                prev_ts = float(frames_meta[k_idx].get("timestamp") or 0.0)
                if prev_ts <= 2.2 and ts <= 3.0 and (f.get("sharpness") or 0) >= (frames_meta[k_idx].get("sharpness") or 0) * 0.96:
                    if len(f.get("ocr_text") or "") > len(frames_meta[k_idx].get("ocr_text") or ""):
                        kept_indices[kept_indices.index(k_idx)] = idx
                is_dup = True
                break
        if not is_dup:
            kept_indices.append(idx)

    # If still > max_display, keep opening, ending, and highest visual-novelty transitions
    if len(kept_indices) > max_display:
        scored: List[tuple] = []
        for pos, k_idx in enumerate(kept_indices):
            if pos == 0 or pos == len(kept_indices) - 1:
                novelty = 999.0
            else:
                prev_i = kept_indices[pos - 1]
                novelty = _compute_frame_diff(imgs[prev_i], imgs[k_idx]) + 0.4 * _compute_center_diff(imgs[prev_i], imgs[k_idx])
            scored.append((novelty, k_idx))
        top_set = {k_idx for _, k_idx in sorted(scored, key=lambda x: x[0], reverse=True)[:max_display]}
        kept_indices = [k_idx for k_idx in kept_indices if k_idx in top_set]

    kept_set = set(kept_indices)
    for idx, f in enumerate(frames_meta):
        f["show_in_ui"] = idx in kept_set
        f["is_backend_hook_frame"] = float(f.get("timestamp") or 0.0) <= 3.2
    return len(kept_indices)


def deduplicate_selected_frame_indices(
    frames_meta: List[Dict[str, Any]],
    candidate_indices: List[int],
) -> List[int]:
    """Server-side perceptual guard ensuring AI-selected highlight frames are not adjacent visual duplicates.

    - Compares each candidate ONLY against the previous 1~2 kept frames (so revisiting the same map/scene
      in a later beat is NOT falsely dropped).
    - If deduplication leaves fewer than 5 frames (when total frames >= 6), backfills chronologically from
      `mark_unique_display_frames` candidates (`show_in_ui=True`) so the filmstrip stays rich and balanced.
    """
    n_total = len(frames_meta)
    if n_total == 0:
        return []

    kept: List[int] = []
    loaded: Dict[int, Image.Image] = {}

    def _get_img(i: int) -> Optional[Image.Image]:
        if i in loaded:
            return loaded[i]
        fp = frames_meta[i].get("file_path")
        if not fp or not Path(fp).exists():
            return None
        try:
            with Image.open(fp) as im:
                loaded[i] = im.convert("RGB").copy()
                return loaded[i]
        except Exception:
            return None

    # Deduplicate and sort candidates chronologically so neighbor comparisons follow timeline order
    ordered_candidates = sorted({idx for idx in candidate_indices if 0 <= idx < n_total})

    for idx in ordered_candidates:
        im_cur = _get_img(idx)
        if im_cur is None:
            kept.append(idx)
            continue
        is_dup = False
        # Only compare with the previous 1~2 adjacent kept frames to avoid dropping cross-segment revisits
        for prev_idx in kept[-2:]:
            im_prev = _get_img(prev_idx)
            if im_prev is not None and are_frames_visually_similar(im_prev, im_cur):
                is_dup = True
                break
        if not is_dup:
            kept.append(idx)

    # Backfill to at least 5 frames when the video has >= 6 total frames
    min_target = 5
    if n_total >= 6 and len(kept) < min_target:
        # Primary backfill pool: frames marked by `mark_unique_display_frames` (`show_in_ui=True`)
        display_pool = [i for i, f in enumerate(frames_meta) if f.get("show_in_ui")]
        if not display_pool:
            # If called without prior mark_unique_display_frames, derive distinct pool non-destructively
            pil_pairs = []
            valid_indices = []
            for i, f in enumerate(frames_meta):
                im = _get_img(i)
                if im is not None:
                    pil_pairs.append((float(f.get("timestamp") or 0.0), str(f.get("stage_label") or ""), im))
                    valid_indices.append(i)
            if pil_pairs:
                clones = [dict(frames_meta[i]) for i in valid_indices]
                mark_unique_display_frames(clones, pil_pairs, max_display=12)
                display_pool = [valid_indices[pos] for pos, cf in enumerate(clones) if cf.get("show_in_ui")]
            if not display_pool:
                display_pool = list(range(n_total))

        kept_set = set(kept)

        def _is_similar_to_kept_neighbors(cand_idx: int) -> bool:
            im_cand = _get_img(cand_idx)
            if im_cand is None:
                return False
            # Find immediate chronological left & right neighbors among kept frames
            left_neighbors = [k for k in kept if k < cand_idx]
            right_neighbors = [k for k in kept if k > cand_idx]
            neighbors: List[int] = []
            if left_neighbors:
                neighbors.append(max(left_neighbors))
            if right_neighbors:
                neighbors.append(min(right_neighbors))
            for nb in neighbors:
                im_nb = _get_img(nb)
                if im_nb is not None and are_frames_visually_similar(im_nb, im_cand):
                    return True
            return False

        # Pass 1: add visually distinct candidates from display_pool in chronological order
        for cand in display_pool:
            if len(kept) >= min_target:
                break
            if cand in kept_set:
                continue
            if not _is_similar_to_kept_neighbors(cand):
                kept.append(cand)
                kept_set.add(cand)

        # Pass 2: if still short (e.g., very static footage), top up from remaining display_pool then all frames
        if len(kept) < min_target:
            for pool in (display_pool, list(range(n_total))):
                for cand in pool:
                    if len(kept) >= min_target:
                        break
                    if cand not in kept_set:
                        kept.append(cand)
                        kept_set.add(cand)

        kept.sort()

    return kept


def _build_adaptive_timestamps(
    video_path: Path,
    duration: float,
    mode: str = "buying_ad",
    audio_spikes: Optional[List[Dict[str, Any]]] = None,
) -> List[tuple]:
    """Build frame schedule:
    - buying_ad: dense 0-3s hooks + sensitive scene cuts + gap-free anchors (up to 24 frames).
    - douyin_viral: focused 0-10s hook anchors (4 frames) + scene cuts + SFX action spikes + ~4.5s coverage
      (up to 22 backend frames so AI never misses parkour/scene-switches/prop-dodging, while UI deduplicates to ~9 frames).
    """
    if duration <= 0:
        return [(0.5, "开场")]
    if duration <= 6:
        pts = [0.2, min(1.2, duration * 0.25), min(2.4, duration * 0.5), max(0.4, duration - 0.5)]
        labels = ["0-1s首帧", "前3s钩子", "中段", "结尾"]
        return list(zip([round(p, 2) for p in pts], labels))

    if mode == "douyin_viral":
        dy_candidates: List[tuple] = [
            (0.8, "前10s·开场首镜"),
            (3.2, "前10s·3s冲突"),
            (6.2, "前10s·6s动作"),
            (9.5, "前10s·10s反馈"),
        ]
        dy_candidates = [(round(ts, 2), lbl) for ts, lbl in dy_candidates if ts < duration - 0.5]

        # 1. Catch all visual scene transitions (indoor -> street -> rooftop, UI overlays, etc.)
        cuts = detect_scene_cut_timestamps(video_path, duration, threshold=0.16)
        for ct in cuts:
            if 10.2 < ct < duration - 1.0:
                dy_candidates.append((round(ct, 2), "切镜转场"))

        # 2. Catch acoustic SFX action peaks (plate smashes, vehicle jet-boost, obstacle dodges, impacts)
        for sp in (audio_spikes or []):
            try:
                sp_t = float(sp.get("timestamp") or 0.0)
            except Exception:
                continue
            shifted = round(min(max(0.5, duration - 0.6), sp_t + 0.35), 2)
            if 10.2 < shifted < duration - 0.8:
                dy_candidates.append((shifted, "动作高潮"))

        # 3. Continuous-shot coverage (~4.5s step) so tracking-shot parkour & gags never fall into blind spots
        if duration > 12.0:
            step_dy = max(4.4, round(duration / 20.0, 2))
            t_cur = 13.0
            while t_cur < duration - 2.2:
                dy_candidates.append((round(t_cur, 2), "剧情脉络"))
                t_cur += step_dy
            dy_candidates.append((round(max(10.5, duration - 2.4), 2), "收尾反转"))
            dy_candidates.append((round(max(10.8, duration - 0.8), 2), "结尾落点"))
        elif not dy_candidates or (duration - 0.8) - dy_candidates[-1][0] >= 1.5:
            dy_candidates.append((round(max(0.5, duration - 0.8), 2), "结尾落点"))

        dy_candidates.sort(key=lambda x: x[0])
        dy_deduped: List[tuple] = []
        for ts, lbl in dy_candidates:
            ts = min(ts, max(0.1, duration - 0.1))
            min_gap = 1.6 if ts <= 10.2 else 2.4
            if not dy_deduped or ts - dy_deduped[-1][0] >= min_gap:
                dy_deduped.append((ts, lbl))
            elif ("切镜" in lbl or "动作" in lbl) and "脉络" in dy_deduped[-1][1]:
                dy_deduped[-1] = (ts, lbl)

        max_dy_frames = 18
        while len(dy_deduped) > max_dy_frames:
            best_i = -1
            best_score = 1e9
            for i in range(4, len(dy_deduped) - 2):
                span = dy_deduped[i + 1][0] - dy_deduped[i - 1][0]
                lbl_i = dy_deduped[i][1]
                penalty = 2.2 if "切镜" in lbl_i else (1.4 if "动作" in lbl_i else 0.0)
                score = span + penalty
                if score < best_score:
                    best_score = score
                    best_i = i
            if best_i == -1:
                break
            dy_deduped.pop(best_i)

        return dy_deduped

    candidates: List[tuple] = [
        (0.4, "0-1s 首帧"),
        (1.6, "1-2s 钩子"),
        (2.8, "3s 截停"),
    ]

    # Sensitive scene-cut detection (0.13) catches UI menu cursor moves, chest drops, mural openings, and costume/skill beats
    cuts = detect_scene_cut_timestamps(video_path, duration, threshold=0.13)
    for ct in cuts:
        if ct > 3.1 and ct < duration - 0.7:
            candidates.append((ct, "切镜关键帧"))

    # Anchor on acoustic SFX spikes (+0.28s) so whip/kick/chest-open/skill-cast climax beats are never missed!
    for sp in (audio_spikes or []):
        try:
            sp_t = float(sp.get("timestamp") or 0.0)
        except Exception:
            continue
        shifted_sp = round(min(max(0.5, duration - 0.5), sp_t + 0.28), 2)
        if 3.1 < shifted_sp < duration - 0.7:
            candidates.append((shifted_sp, "音效动作帧"))

    # Dense regular anchors (tighter 1.25s in the final 30% climax/settlement zone so menu select -> skill gag -> reward cards never skip a beat!)
    step = 1.55 if duration <= 28 else (1.75 if duration <= 48 else 2.4)
    climax_start = max(4.0, duration * 0.68)
    t = 4.0
    while t < duration - 1.2:
        candidates.append((round(t, 2), f"{int((t / duration) * 100)}% 节点"))
        t += (1.25 if t >= climax_start else step)

    candidates.append((round(max(3.5, duration - 2.2), 2), "结尾转化"))
    candidates.append((round(max(0.5, duration - 0.6), 2), "落版收口"))

    # Sort & merge close timestamps, preferring scene-cut & SFX action labels over generic interval anchors
    candidates.sort(key=lambda x: x[0])
    deduped: List[tuple] = []
    for ts, lbl in candidates:
        ts = min(ts, max(0.1, duration - 0.1))
        min_gap = 0.75 if ts <= 3.2 else (0.9 if ts >= climax_start else 1.1)
        if not deduped or ts - deduped[-1][0] >= min_gap:
            deduped.append((ts, lbl))
        elif ("切镜" in lbl or "音效" in lbl) and "节点" in deduped[-1][1]:
            deduped[-1] = (ts, lbl)

    # Cap at 27 frames (exact 3 x 9-cell storyboard sheets!) while protecting scene-cut & SFX action frames
    max_frames = 27
    while len(deduped) > max_frames:
        best_i = -1
        best_span = 1e9
        for i in range(3, len(deduped) - 2):
            span = deduped[i + 1][0] - deduped[i - 1][0]
            lbl_i = deduped[i][1]
            penalty = 0.65 if "切镜" in lbl_i else (0.5 if "音效" in lbl_i else 0.0)
            score = span + penalty
            if score < best_span:
                best_span = score
                best_i = i
        if best_i == -1:
            break
        deduped.pop(best_i)

    return deduped


def extract_smart_keyframes(
    video_path: Path,
    frames_dir: Path,
    analysis_id: str,
    duration: float,
    mode: str = "buying_ad",
    audio_spikes: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Scene-cut adaptive keyframe extractor + watermark-free Apple Vision OCR + numbered storyboard."""
    ffmpeg = get_ffmpeg_exe()
    target_dir = frames_dir / analysis_id
    target_dir.mkdir(parents=True, exist_ok=True)

    schedule = _build_adaptive_timestamps(video_path, duration, mode=mode, audio_spikes=audio_spikes)
    frames_meta: List[Dict[str, Any]] = []
    pil_images: List[tuple] = []
    warnings: List[str] = []

    for idx, (ts, label) in enumerate(schedule):
        out_jpg = target_dir / f"frame_{idx:02d}.jpg"
        cmd = [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            f"{ts:.2f}",
            "-i",
            str(video_path),
            "-frames:v",
            "1",
            "-vf",
            "scale='min(960,iw)':-2",
            "-q:v",
            "2",
            "-y",
            str(out_jpg),
        ]
        try:
            subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
        except subprocess.TimeoutExpired:
            out_jpg.unlink(missing_ok=True)
            warnings.append(f"第 {idx + 1} 帧（{ts:.1f}s）抽帧超时已跳过")
            continue
        except Exception as exc:
            out_jpg.unlink(missing_ok=True)
            warnings.append(f"第 {idx + 1} 帧（{ts:.1f}s）抽帧异常已跳过：{exc}")
            continue

        if out_jpg.exists() and out_jpg.stat().st_size > 0:
            try:
                with Image.open(out_jpg) as im:
                    im_rgb = im.convert("RGB")
                    sharp = _compute_sharpness(im_rgb)
                    pil_images.append((ts, label, im_rgb.copy()))
            except Exception:
                out_jpg.unlink(missing_ok=True)
                continue
            frames_meta.append({
                "index": idx,
                "timestamp": ts,
                "time_str": f"{int(ts // 60):02d}:{ts % 60:04.1f}",
                "stage_label": label,
                "url": f"/media/frames/{analysis_id}/frame_{idx:02d}.jpg",
                "file_path": str(out_jpg),
                "sharpness": sharp,
                "ocr_lines": [],
                "ocr_text": "",
            })

    ocr_summary = run_vision_ocr_on_frames(frames_meta)

    diffs: List[float] = []
    static_pairs = 0
    for i in range(1, len(pil_images)):
        d = _compute_frame_diff(pil_images[i - 1][2], pil_images[i][2])
        diffs.append(d)
        frames_meta[i]["motion_from_prev"] = d
        if d < 5.0:
            static_pairs += 1

    avg_sharpness = round(sum(f["sharpness"] for f in frames_meta) / len(frames_meta), 2) if frames_meta else None
    static_ratio = round(static_pairs / len(diffs), 2) if diffs else 0.0
    avg_motion = round(sum(diffs) / len(diffs), 2) if diffs else 0.0
    ui_cap = 10 if mode == "douyin_viral" else 12
    display_frame_count = mark_unique_display_frames(frames_meta, pil_images, max_display=ui_cap)

    # Build a crisp aspect-preserving numbered storyboard contact sheet (ideal for human review)
    storyboard_path: Optional[Path] = None
    if pil_images:
        first_w, first_h = pil_images[0][2].size
        is_portrait = first_h > first_w
        cols = 4 if is_portrait else 3
        rows = math.ceil(len(pil_images) / cols)
        aspect = first_h / max(1.0, float(first_w))
        if is_portrait:
            cell_w = 320
            cell_h = max(320, min(600, int(round(cell_w * aspect))))
        else:
            cell_w = 420
            cell_h = max(200, min(420, int(round(cell_w * aspect))))
        pad = 10
        bar_h = 30
        sb_font = None
        for fp in (
            "/System/Library/Fonts/PingFang.ttc",
            "/System/Library/Fonts/STHeiti Medium.ttc",
            "/System/Library/Fonts/Hiragino Sans GB.ttc",
            "C:/Windows/Fonts/msyh.ttc",
            "C:/Windows/Fonts/msyhbd.ttc",
            "C:/Windows/Fonts/simhei.ttf",
            "C:/Windows/Fonts/simsun.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        ):
            if Path(fp).exists():
                try:
                    sb_font = ImageFont.truetype(fp, 18)
                    break
                except Exception:
                    continue
        if sb_font is None:
            sb_font = ImageFont.load_default()
        sheet = Image.new("RGB", (cols * (cell_w + pad) + pad, rows * (cell_h + bar_h + pad) + pad), (18, 22, 28))
        draw = ImageDraw.Draw(sheet)

        for idx, (ts, _lbl, img) in enumerate(pil_images):
            r = idx // cols
            c = idx % cols
            x = pad + c * (cell_w + pad)
            y = pad + r * (cell_h + bar_h + pad)
            scale = min(cell_w / max(1.0, float(img.width)), cell_h / max(1.0, float(img.height)))
            nw = max(1, int(round(img.width * scale)))
            nh = max(1, int(round(img.height * scale)))
            resized = img.resize((nw, nh), Image.Resampling.LANCZOS)
            box = Image.new("RGB", (cell_w, cell_h), (12, 14, 18))
            box.paste(resized, ((cell_w - nw) // 2, (cell_h - nh) // 2))
            sheet.paste(box, (x, y + bar_h))
            draw.rectangle([x, y, x + cell_w, y + bar_h], fill=(32, 38, 48))
            draw.text((x + 8, y + 5), f"#{idx + 1:02d}  {int(ts // 60):02d}:{ts % 60:04.1f}", fill=(250, 224, 140), font=sb_font)

        storyboard_path = target_dir / "storyboard.jpg"
        sheet.save(storyboard_path, format="JPEG", quality=86)

    return {
        "frames": frames_meta,
        "display_frame_count": display_frame_count,
        "scene_cut_count": sum(1 for f in frames_meta if "切镜" in f["stage_label"]),
        "avg_sharpness": avg_sharpness,
        "avg_motion": avg_motion,
        "static_frame_ratio": static_ratio,
        "ocr_summary": ocr_summary,
        "storyboard_path": str(storyboard_path) if storyboard_path else None,
        "storyboard_url": f"/media/frames/{analysis_id}/storyboard.jpg" if storyboard_path else None,
        "extract_warnings": warnings,
    }


def process_image_file(image_path: Path, frames_dir: Path, analysis_id: str) -> Dict[str, Any]:
    target_dir = frames_dir / analysis_id
    target_dir.mkdir(parents=True, exist_ok=True)
    out_jpg = target_dir / "frame_00.jpg"
    with Image.open(image_path) as im:
        im_rgb = im.convert("RGB")
        w, h = im_rgb.size
        sharp = _compute_sharpness(im_rgb)
        im_rgb.thumbnail((1080, 1080), Image.Resampling.LANCZOS)
        im_rgb.save(out_jpg, format="JPEG", quality=88)

    frames_meta = [
        {
            "index": 0,
            "timestamp": 0.0,
            "time_str": "00:00.0",
            "stage_label": "画面原图",
            "url": f"/media/frames/{analysis_id}/frame_00.jpg",
            "file_path": str(out_jpg),
            "sharpness": sharp,
            "ocr_lines": [],
            "ocr_text": "",
        }
    ]
    ocr_summary = run_vision_ocr_on_frames(frames_meta)
    orientation = "横屏" if w > h else ("竖屏" if h > w else "方屏")
    return {
        "media_type": "image",
        "file_size_mb": round(image_path.stat().st_size / (1024 * 1024), 2),
        "duration": 0.0,
        "width": w,
        "height": h,
        "resolution": f"{w}x{h}",
        "orientation": orientation,
        "has_audio": None,
        "avg_sharpness": sharp,
        "frames": frames_meta,
        "ocr_summary": ocr_summary,
        "storyboard_path": str(out_jpg),
        "storyboard_url": f"/media/frames/{analysis_id}/frame_00.jpg",
    }
