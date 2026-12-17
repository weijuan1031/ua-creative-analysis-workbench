from __future__ import annotations

import csv
import io
import math
import re
import xml.etree.ElementTree as ET
import zipfile
from collections import defaultdict
from datetime import datetime
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import quote, urlsplit, urlunsplit

MAX_METRICS_FILE_BYTES = 15 * 1024 * 1024     # 15 MB upload cap
MAX_METRICS_TEXT_BYTES = 8 * 1024 * 1024      # 8 MB pasted text cap
MAX_XLSX_XML_BYTES = 60 * 1024 * 1024         # 60 MB per-member decompressed XML zip-bomb guard
MAX_XLSX_TOTAL_XML_BYTES = 80 * 1024 * 1024   # 80 MB cumulative decompressed XML budget per workbook
MAX_XLSX_SHEETS = 60                          # Hard sheet count bound
MAX_XLSX_COLS = 256                           # Hard column bound preventing sparse-cell OOM DoS
MAX_XLSX_ROWS = 50000                         # Hard row bound per sheet
MAX_XLSX_TOTAL_ROWS = 100000                  # Hard cumulative row bound across all sheets
MAX_XLSX_TOTAL_CELLS = 2000000                # Hard cumulative cell bound across all sheets
MAX_XLSX_CELL_STR_LEN = 2048                  # Hard per-cell / sharedString length cap (anti-amplification OOM)
MAX_METRIC_ITEMS = 10000                      # Hard merged metric rows cap per batch import

# Ordered business categories aligned with UA creative review terminology
BUSINESS_CATEGORIES: List[str] = [
    "单机探索 / 端游实机",
    "CG混剪 / OP包装",
    "养成攻略 / 系统",
    "纯展示 · Q版微动",
    "纯展示 · 神器/图鉴",
    "剧情 / 情怀向",
    "纯展示 · 角色/立绘卡点",
    "福利 / 抽卡",
    "AIGC 测试",
    "其他长尾",
]

# Flexible column aliases supporting Zeus / MKT / Feishu (信息流 & 星广) / Excel exports
_COL_ALIASES: Dict[str, Tuple[str, ...]] = {
    "design_id": (
        "素材设计id",
        "视频设计id",
        "设计id",
        "mkt视频id",
        "视频id",
        "素材id",
        "design_id",
        "designid",
        "material_id",
        "星广素材id",
        "id",
    ),
    "name": (
        "素材设计",
        "视频设计",
        "素材名称",
        "设计名称",
        "素材名",
        "视频名称",
        "星广标题",
        "标题",
        "名称",
        "name",
    ),
    "source": ("素材来源", "来源", "渠道", "source"),
    "spend": (
        "媒体消耗",
        "头条媒体消耗",
        "渠道成本",
        "投入成本",
        "总消耗",
        "消耗",
        "广告消耗",
        "广告花费",
        "花费",
        "成本",
        "spend",
        "cost",
    ),
    "roles": (
        "去重创角数",
        "创角数",
        "小游戏创角数",
        "新增创角",
        "新增创角数",
        "去重创角",
        "注册数-小游戏创角数",
        "去重注册数",
        "新增注册数",
        "新增注册",
        "首日注册数",
        "首日注册",
        "注册数",
        "去重注册",
        "注册人数",
        "新增账号数",
        "新增账号",
        "新增用户数",
        "新增用户",
        "去重激活数",
        "新增激活数",
        "激活数",
        "新增激活",
        "激活设备数",
        "创角",
        "注册",
        "roles",
    ),
    "role_cost": (
        "去重创角单价",
        "创角单价",
        "创角成本",
        "新增注册成本",
        "去重注册成本",
        "注册成本",
        "注册单价",
        "激活成本",
        "激活单价",
        "role_cost",
    ),
    "payers": (
        "期内付费人数",
        "付费人数",
        "首次付费数",
        "至今付费人数",
        "首日付费人数",
        "新增付费人数",
        "首日新增付费人数",
        "去重付费人数",
        "付费用户数",
        "付费账号数",
        "payers",
    ),
    "pay_amt": (
        "期内付费金额",
        "付费金额",
        "期内付费",
        "当日付费",
        "新增付费金额",
        "首日付费金额",
        "首日付费",
        "至今付费金额",
        "总付费金额",
        "充值金额",
        "付费总额",
        "pay_amt",
    ),
    "pay_rate": (
        "期内付费率",
        "首日付费率",
        "付费率",
        "首次付费率",
        "至今付费率",
        "新增付费率",
        "注册付费率",
        "激活付费率",
        "首日注册付费率",
        "pay_rate",
    ),
    "arpu": (
        "期内付费arpu",
        "期内arpu",
        "首日付费arpu",
        "首日arpu",
        "付费arpu",
        "至今付费arpu",
        "期内付费arppu",
        "首日付费arppu",
        "付费arppu",
        "arppu",
        "人均付费",
        "arpu",
    ),
    "roi": (
        "期内回本率",
        "至今回本率",
        "回本率",
        "首日回本率",
        "当日付费roi",
        "首日付费roi",
        "首日roi",
        "当日roi",
        "期内roi",
        "至今roi",
        "首日回本",
        "期内回本",
        "至今回本",
        "roi",
    ),
    "ret1": (
        "次日留存率",
        "次日注册留存率",
        "次留率",
        "次留",
        "次日留存",
        "首日留存率",
        "首日留存",
        "注册次留",
        "注册次日留存",
        "注册次日留存率",
        "激活次留",
        "1日留存率",
        "1日留存",
        "d1留存率",
        "d1留存",
        "ret1",
    ),
    "ret3": (
        "3日留存率",
        "三日留存率",
        "3留率",
        "3留",
        "3日留存",
        "三日留存",
        "3日注册留存率",
        "三日注册留存率",
        "d3留存率",
        "d3留存",
        "ret3",
    ),
    "ret7": (
        "7日留存率",
        "七日留存率",
        "7留率",
        "7留",
        "7日留存",
        "七日留存",
        "7日注册留存率",
        "七日注册留存率",
        "d7留存率",
        "d7留存",
        "ret7",
    ),
    "video_url": ("星广链接", "链接", "视频链接", "原片链接", "素材链接", "video_url", "url"),
}


def _is_blank_or_placeholder(val: Any) -> bool:
    if val is None:
        return True
    s = str(val).strip().lower()
    return (not s) or s in ("-", "--", "—", "–", "none", "n/a", "nan", "null")


def _safe_float(val: Any) -> float:
    if val is None or isinstance(val, bool):
        return 0.0
    if isinstance(val, (int, float)):
        num = float(val)
        return num if (math.isfinite(num) and abs(num) <= 1e12) else 0.0
    s = (
        str(val)
        .strip()
        .replace(",", "")
        .replace("¥", "")
        .replace("￥", "")
        .replace("%", "")
        .replace("％", "")
    )
    if not s or s.lower() in (
        "-",
        "--",
        "—",
        "–",
        "none",
        "n/a",
        "nan",
        "+nan",
        "-nan",
        "null",
        "inf",
        "+inf",
        "-inf",
        "infinity",
        "+infinity",
        "-infinity",
    ):
        return 0.0
    try:
        num = float(s)
    except ValueError:
        return 0.0
    return num if (math.isfinite(num) and abs(num) <= 1e12) else 0.0


def _safe_pct(val: Any, allow_gt_100: bool = True, plain_pct_gt1: bool = False) -> float:
    """Convert either decimal ratio (0.382 -> 38.2) or percentage string ('38.2%' -> 38.2) into 0..N percentage."""
    if val is None or isinstance(val, bool):
        return 0.0
    raw = str(val).strip()
    if _is_blank_or_placeholder(raw):
        return 0.0
    if "%" in raw or "％" in raw:
        num = _safe_float(raw)
        if num <= 0:
            return 0.0
        return round(num if allow_gt_100 else min(100.0, num), 2)
    num = _safe_float(raw)
    if num <= 0:
        return 0.0
    # In Excel/CSV UA exports without '%', ratios like 0.382 (38.2%) are stored as decimals.
    # For retention (0..100%) or detected plain-percentage ROI tables, values > 1.0 are already percentages (e.g. 28.5 -> 28.5%).
    if not allow_gt_100:
        return round(num * 100.0, 2) if num <= 1.0 else round(min(100.0, num), 2)
    if plain_pct_gt1:
        return round(num * 100.0, 2) if num <= 1.0 else round(num, 2)
    return round(num * 100.0, 2)


def _sanitize_video_url(raw_url: str) -> str:
    """Keep strictly HTTPS video URLs (encoding non-ASCII path characters safely); reject javascript:/data:/http:."""
    s = str(raw_url or "").strip()
    if not s:
        return ""
    try:
        u = urlsplit(s)
        if (u.scheme or "").lower() != "https" or not (u.hostname or "").strip():
            return ""
        if u.username or u.password:
            return ""
        if ".." in (u.path or "").split("/"):
            return ""
        host = u.hostname.strip().lower().rstrip(".")
        # Keep official Zeus CDN, MKT vshow links, or standard HTTPS video links
        if (
            host != "cdn.example.com"
            and not (host == "mkt.example.com" and (u.path or "").lower().startswith("/material/vshow/"))
            and not (u.path or "").lower().endswith((".mp4", ".mov", ".webm", ".m4v"))
        ):
            return ""
        enc_path = quote(u.path or "", safe="/:@!$&'()*+,;=-._~")
        return urlunsplit((u.scheme, u.netloc, enc_path, u.query, u.fragment))
    except Exception:
        return ""


def _col_letters_to_idx(col_ref: str) -> int:
    """Convert Excel column letters (e.g. 'A'->0, 'Z'->25, 'AA'->26) to zero-based index."""
    idx = 0
    for ch in col_ref:
        if "A" <= ch <= "Z":
            idx = idx * 26 + (ord(ch) - ord("A") + 1)
        elif "a" <= ch <= "z":
            idx = idx * 26 + (ord(ch) - ord("a") + 1)
    return max(0, idx - 1)


def _read_zip_xml_safe(
    zf: zipfile.ZipFile,
    member: str,
    xml_budget: Optional[List[int]] = None,
) -> ET.Element:
    info = zf.getinfo(member)
    if info.file_size > MAX_XLSX_XML_BYTES:
        raise ValueError(f"表格内部文件过大（>{MAX_XLSX_XML_BYTES // (1024 * 1024)}MB），已拒绝解析。")
    remaining = MAX_XLSX_XML_BYTES
    if xml_budget is not None:
        if xml_budget[0] <= 0:
            raise ValueError(f"工作簿累计解压体积超过 {MAX_XLSX_TOTAL_XML_BYTES // (1024 * 1024)}MB 安全上限，已拒绝解析。")
        remaining = min(remaining, xml_budget[0])
    with zf.open(member, "r") as fh:
        raw = fh.read(remaining + 1)
    if len(raw) > remaining:
        raise ValueError(f"工作簿累计解压体积超过安全上限（{MAX_XLSX_TOTAL_XML_BYTES // (1024 * 1024)}MB），已拒绝解析。")
    if xml_budget is not None:
        xml_budget[0] -= len(raw)
    raw_up = raw.upper()
    if (
        b"<!DOCTYPE" in raw_up
        or b"<!ENTITY" in raw_up
        or b"<\x00!\x00D\x00O\x00C" in raw_up
        or b"\x00<\x00!\x00D\x00O\x00C" in raw_up
    ):
        raise ValueError("表格 XML 包含非法实体声明，已拦截。")
    return ET.fromstring(raw)


def _parse_xlsx_pct_style_indices(
    zf: zipfile.ZipFile,
    names: Set[str],
    xml_budget: Optional[List[int]] = None,
) -> Set[int]:
    """Parse xl/styles.xml to find 0-based cellXfs indices whose numFmtId is a percentage format."""
    if "xl/styles.xml" not in names:
        return set()
    try:
        st_root = _read_zip_xml_safe(zf, "xl/styles.xml", xml_budget=xml_budget)
    except ValueError:
        raise
    except Exception:
        return set()

    pct_fmt_ids: Set[int] = {9, 10}  # Built-in OOXML percentage formats: 0%, 0.00%
    for nf in st_root.iter():
        if nf.tag.endswith("}numFmt") or nf.tag == "numFmt":
            fid_s = (nf.attrib.get("numFmtId") or "").strip()
            code = nf.attrib.get("formatCode") or ""
            if fid_s.isdigit():
                cleaned = re.sub(r'"[^"]*"', "", code)
                cleaned = re.sub(r"\\.", "", cleaned)
                if "%" in cleaned:
                    pct_fmt_ids.add(int(fid_s))

    pct_xf_indices: Set[int] = set()
    for el in st_root.iter():
        if el.tag.endswith("}cellXfs") or el.tag == "cellXfs":
            xf_idx = 0
            for ch in el:
                if ch.tag.endswith("}xf") or ch.tag == "xf":
                    nf_s = (ch.attrib.get("numFmtId") or "").strip()
                    if nf_s.isdigit() and int(nf_s) in pct_fmt_ids:
                        pct_xf_indices.add(xf_idx)
                    xf_idx += 1
            break
    return pct_xf_indices


def _collect_bounded_text(el: ET.Element, max_len: int = MAX_XLSX_CELL_STR_LEN) -> str:
    parts: List[str] = []
    acc = 0
    for t in el.iter():
        if t.tag.endswith("}t") or t.tag == "t":
            chunk = t.text or ""
            if not chunk:
                continue
            rem = max_len - acc
            if rem <= 0:
                break
            if len(chunk) > rem:
                parts.append(chunk[:rem])
                acc = max_len
                break
            parts.append(chunk)
            acc += len(chunk)
    return "".join(parts)


def _parse_xlsx_sheet_xml(
    zf: zipfile.ZipFile,
    sheet_member: str,
    shared_strings: List[str],
    pct_style_indices: Optional[Set[int]] = None,
    xml_budget: Optional[List[int]] = None,
    row_budget: Optional[List[int]] = None,
    cell_budget: Optional[List[int]] = None,
) -> List[List[str]]:
    """Parse one worksheet XML into a bounded 2D list of strings preserving column positions & % styles."""
    sh_root = _read_zip_xml_safe(zf, sheet_member, xml_budget=xml_budget)
    rows: List[List[str]] = []
    for row_el in sh_root.iter():
        if not (row_el.tag.endswith("}row") or row_el.tag == "row"):
            continue
        if len(rows) >= MAX_XLSX_ROWS:
            raise ValueError(f"单表行数超过安全上限（>{MAX_XLSX_ROWS} 行），已拒绝解析。")
        if row_budget is not None:
            if row_budget[0] <= 0:
                raise ValueError(f"工作簿累计行数超过安全上限（>{MAX_XLSX_TOTAL_ROWS} 行），请拆分后导入。")
            row_budget[0] -= 1
        row_cells: Dict[int, str] = {}
        next_col = 0
        for c_el in row_el:
            if not (c_el.tag.endswith("}c") or c_el.tag == "c"):
                continue
            ref = c_el.attrib.get("r", "")
            m_col = re.match(r"([A-Za-z]+)", ref)
            if m_col and len(m_col.group(1)) > 4:
                raise ValueError(f"表格列坐标超过安全上限（>{MAX_XLSX_COLS} 列），已拒绝解析。")
            col_idx = _col_letters_to_idx(m_col.group(1)) if m_col else next_col
            if col_idx >= MAX_XLSX_COLS:
                raise ValueError(f"表格列坐标超过安全上限（>{MAX_XLSX_COLS} 列），已拒绝解析。")
            next_col = col_idx + 1
            if cell_budget is not None:
                if cell_budget[0] <= 0:
                    raise ValueError(f"工作簿累计单元格数超过安全上限（>{MAX_XLSX_TOTAL_CELLS}），请拆分后导入。")
                cell_budget[0] -= 1
            ctype = c_el.attrib.get("t", "")
            val_str = ""
            if ctype == "s":
                v_el = next((ch for ch in c_el if ch.tag.endswith("}v") or ch.tag == "v"), None)
                if v_el is not None and v_el.text is not None:
                    try:
                        s_idx = int(v_el.text.strip())
                        val_str = shared_strings[s_idx] if 0 <= s_idx < len(shared_strings) else ""
                    except ValueError:
                        val_str = ""
            elif ctype == "inlineStr":
                val_str = _collect_bounded_text(c_el, MAX_XLSX_CELL_STR_LEN)
            else:
                v_el = next((ch for ch in c_el if ch.tag.endswith("}v") or ch.tag == "v"), None)
                if v_el is not None and v_el.text is not None:
                    val_str = v_el.text.strip()[:MAX_XLSX_CELL_STR_LEN]
                    if pct_style_indices and ctype in ("", "n") and val_str:
                        s_attr = (c_el.attrib.get("s") or "").strip()
                        if s_attr.isdigit() and int(s_attr) in pct_style_indices:
                            try:
                                fnum = float(val_str)
                                if math.isfinite(fnum) and abs(fnum) <= 1e12:
                                    val_str = f"{round(fnum * 100.0, 4):g}%"
                            except ValueError:
                                pass
            row_cells[col_idx] = val_str
        if row_cells:
            max_c = max(row_cells.keys())
            rows.append([row_cells.get(i, "") for i in range(max_c + 1)])
        else:
            rows.append([])
    return rows


def _iter_xlsx_sheets(raw_bytes: bytes, target_sheet_name: str = ""):
    """Streaming OOXML (.xlsx) sheet generator enforcing cumulative XML/row/cell budgets (zero multi-sheet RAM retention)."""
    xml_budget = [MAX_XLSX_TOTAL_XML_BYTES]
    row_budget = [MAX_XLSX_TOTAL_ROWS]
    cell_budget = [MAX_XLSX_TOTAL_CELLS]
    with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
        names = set(zf.namelist())
        shared_strings: List[str] = []
        if "xl/sharedStrings.xml" in names:
            ss_root = _read_zip_xml_safe(zf, "xl/sharedStrings.xml", xml_budget=xml_budget)
            for si in ss_root.iter():
                if si.tag.endswith("}si") or si.tag == "si":
                    shared_strings.append(_collect_bounded_text(si, MAX_XLSX_CELL_STR_LEN))

        pct_style_indices = _parse_xlsx_pct_style_indices(zf, names, xml_budget=xml_budget)

        sheet_entries: List[Tuple[str, str]] = []
        if "xl/workbook.xml" in names and "xl/_rels/workbook.xml.rels" in names:
            try:
                wb_root = _read_zip_xml_safe(zf, "xl/workbook.xml", xml_budget=xml_budget)
                rels_root = _read_zip_xml_safe(zf, "xl/_rels/workbook.xml.rels", xml_budget=xml_budget)
                rel_map: Dict[str, str] = {}
                for rel in rels_root.iter():
                    if rel.tag.endswith("}Relationship") or rel.tag == "Relationship":
                        rid = rel.attrib.get("Id", "")
                        tgt = rel.attrib.get("Target", "")
                        if rid and tgt:
                            rel_map[rid] = tgt
                for sh in wb_root.iter():
                    if sh.tag.endswith("}sheet") or sh.tag == "sheet":
                        sname = (sh.attrib.get("name") or "").strip() or f"Sheet{len(sheet_entries) + 1}"
                        rid = ""
                        for ak, av in sh.attrib.items():
                            if ak.endswith("}id") or ak == "r:id":
                                rid = av
                                break
                        tgt = rel_map.get(rid, "")
                        if tgt:
                            norm = tgt.lstrip("/")
                            if not norm.startswith("xl/"):
                                norm = "xl/" + norm
                            if norm in names:
                                sheet_entries.append((sname, norm))
                                if len(sheet_entries) >= MAX_XLSX_SHEETS:
                                    break
            except ValueError:
                raise
            except Exception:
                sheet_entries = []

        if not sheet_entries:
            cands = sorted(n for n in names if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))
            if not cands:
                raise ValueError("Excel 文件中未找到有效工作表（请确认为标准 .xlsx 格式）。")
            sheet_entries = [(f"Sheet{i + 1}", m) for i, m in enumerate(cands[:MAX_XLSX_SHEETS])]

        total_sheets = len(sheet_entries)
        req_sheet = (target_sheet_name or "").strip()
        if req_sheet:
            sheet_entries = [e for e in sheet_entries if e[0] == req_sheet]
            if not sheet_entries:
                raise ValueError(f"未在工作簿中找到名为「{req_sheet}」的工作表。")

        for sname, member in sheet_entries:
            grid = _parse_xlsx_sheet_xml(
                zf,
                member,
                shared_strings,
                pct_style_indices=pct_style_indices,
                xml_budget=xml_budget,
                row_budget=row_budget,
                cell_budget=cell_budget,
            )
            yield sname, grid, total_sheets


def _parse_xlsx_rows(raw_bytes: bytes) -> List[List[str]]:
    """Backward-compatible single first-sheet reader."""
    for _, grid, _ in _iter_xlsx_sheets(raw_bytes):
        return grid
    return []


def _parse_delimited_text(text: str) -> List[List[str]]:
    """Parse pasted Feishu/Excel TSV or CSV text cleanly (handles RFC4180 quoted multiline cells)."""
    if not text or not text.strip():
        return []
    sample_lines = [ln for ln in text.splitlines()[:12] if ln.strip()]
    tab_hits = sum(ln.count("\t") for ln in sample_lines)
    comma_hits = sum(ln.count(",") for ln in sample_lines)
    delimiter = "\t" if tab_hits >= max(1, comma_hits // 2) else ","
    rows: List[List[str]] = []
    for row in csv.reader(io.StringIO(text), delimiter=delimiter):
        if len(rows) >= MAX_XLSX_ROWS:
            raise ValueError(f"表格行数超过安全上限（>{MAX_XLSX_ROWS} 行），已拒绝解析。")
        if len(row) > MAX_XLSX_COLS:
            row = row[:MAX_XLSX_COLS]
        rows.append([str(c)[:MAX_XLSX_CELL_STR_LEN] for c in row])
    return rows


def _parse_csv_rows(raw_bytes: bytes) -> List[List[str]]:
    text = ""
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            text = raw_bytes.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if not text:
        text = raw_bytes.decode("utf-8", errors="replace")
    return _parse_delimited_text(text)


def _sanitize_pasted_rows(pasted_rows: Any) -> List[List[str]]:
    if not isinstance(pasted_rows, list):
        return []
    if len(pasted_rows) > MAX_XLSX_ROWS:
        raise ValueError(f"粘贴行数超过安全上限（>{MAX_XLSX_ROWS} 行），请缩小选区后重试。")
    out: List[List[str]] = []
    for r in pasted_rows:
        if isinstance(r, list):
            out.append([str(c if c is not None else "")[:MAX_XLSX_CELL_STR_LEN] for c in r[:MAX_XLSX_COLS]])
        else:
            out.append([])
    return out


def _match_header_map(header_row: List[str]) -> Dict[str, int]:
    norm_cols = [
        re.sub(r"[\(（][%％元人个][\)）]$|[%％]$", "", re.sub(r"\s+", "", str(c or "").strip().lower()))
        for c in header_row
    ]
    col_map: Dict[str, int] = {}
    for field, aliases in _COL_ALIASES.items():
        found_idx = -1
        for al in aliases:
            al_n = al.lower()
            for idx, cname in enumerate(norm_cols):
                if cname == al_n:
                    found_idx = idx
                    break
            if found_idx >= 0:
                break
        if found_idx >= 0:
            col_map[field] = found_idx
    return col_map


def _detect_block_title_above(grid: List[List[str]], header_idx: int, fallback_idx: int) -> str:
    """Look 1-2 rows above a detected sub-table header for a section title like 'IOS' or '小游戏'."""
    for back in (1, 2):
        r_idx = header_idx - back
        if r_idx < 0:
            break
        row = grid[r_idx]
        non_empty = [str(c or "").strip() for c in row if str(c or "").strip()]
        if not non_empty:
            continue
        if len(non_empty) <= 2:
            cand = " / ".join(non_empty)
            # Ignore pure numeric IDs or long material titles
            if len(cand) <= 32 and not re.fullmatch(r"[\d.,%¥￥\s-]+", cand):
                return cand
        break
    return f"数据区块 {fallback_idx + 1}"


def _effective_roles(row: Dict[str, Any]) -> float:
    """Return explicit roles when present, or recover integer roles from payers / pay_rate_pct (or spend / role_cost)."""
    roles = max(0.0, _safe_float(row.get("roles")))
    if roles > 0:
        return roles
    payers = max(0.0, _safe_float(row.get("payers")))
    pay_rate = max(0.0, _safe_float(row.get("pay_rate_pct")))
    if payers > 0 and pay_rate > 0:
        est = round(payers / (pay_rate / 100.0))
        if est >= 1:
            return float(est)
    spend = max(0.0, _safe_float(row.get("spend")))
    role_cost = max(0.0, _safe_float(row.get("role_cost")))
    if spend > 0 and role_cost > 0:
        est = round(spend / role_cost)
        if est >= 1:
            return float(est)
    return 0.0


def _weighted_pct(rows: List[Dict[str, Any]], field: str) -> float:
    """Compute roles-weighted average for a percentage metric, falling back cleanly to spend-weighted or simple mean."""
    pos = [r for r in rows if float(r.get(field) or 0.0) > 0]
    if not pos:
        return 0.0
    known_roles_rows = [
        r for r in rows if float(r.get("roles") or 0.0) > 0 and float(r.get("spend") or 0.0) > 0
    ]
    avg_rc = (
        sum(float(r["spend"]) for r in known_roles_rows) / sum(float(r["roles"]) for r in known_roles_rows)
        if known_roles_rows
        else 0.0
    )
    w_sum = 0.0
    w_tot = 0.0
    for r in pos:
        v = float(r.get(field) or 0.0)
        w = float(r.get("roles") or 0.0)
        if w <= 0:
            sp = float(r.get("spend") or 0.0)
            w = (sp / avg_rc) if (avg_rc > 0 and sp > 0) else sp
        if w > 0:
            w_sum += v * w
            w_tot += w
    if w_tot > 0:
        return round(w_sum / w_tot, 1)
    return round(sum(float(r.get(field) or 0.0) for r in pos) / len(pos), 1)


def _accumulate_retention(
    ret_acc: Dict[str, Dict[str, List[float]]],
    did: str,
    roles: float,
    ret1: float,
    ret3: float,
    ret7: float,
    spend: float = 0.0,
) -> None:
    acc = ret_acc.setdefault(did, {"ret1": [0.0, 0.0], "ret3": [0.0, 0.0], "ret7": [0.0, 0.0]})
    weight = roles if roles > 0 else spend
    if weight > 0:
        if ret1 > 0:
            acc["ret1"][0] += ret1 * weight
            acc["ret1"][1] += weight
        if ret3 > 0:
            acc["ret3"][0] += ret3 * weight
            acc["ret3"][1] += weight
        if ret7 > 0:
            acc["ret7"][0] += ret7 * weight
            acc["ret7"][1] += weight


def _finalize_retention(
    prev: Dict[str, Any],
    ret_acc: Dict[str, Dict[str, List[float]]],
    did: str,
    ret1: float,
    ret3: float,
    ret7: float,
) -> None:
    acc = ret_acc.get(did) or {}
    for key, field, new_v in (("ret1", "ret1_pct", ret1), ("ret3", "ret3_pct", ret3), ("ret7", "ret7_pct", ret7)):
        w_sum, r_sum = acc.get(key, [0.0, 0.0])
        if r_sum > 0:
            prev[field] = round(w_sum / r_sum, 2)
        elif prev.get(field, 0.0) <= 0 and new_v > 0:
            prev[field] = new_v


def _parse_block_rows(
    data_rows: List[List[str]],
    col_map: Dict[str, int],
    header_row: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    def _cell(row: List[str], field: str) -> str:
        idx = col_map.get(field, -1)
        return str(row[idx]).strip() if 0 <= idx < len(row) else ""

    has_payers_col = "payers" in col_map
    has_pay_amt_col = "pay_amt" in col_map

    # Detect whether `%`-less ROI cells in this block are already on a 0..100+ plain-percentage scale
    roi_header_has_pct = False
    if header_row is not None and "roi" in col_map:
        r_idx = col_map["roi"]
        if 0 <= r_idx < len(header_row):
            h_txt = str(header_row[r_idx] or "")
            if "%" in h_txt or "％" in h_txt:
                roi_header_has_pct = True
    sibling_plain_pct_gt1 = False
    pctless_roi_gt15 = False
    for row in data_rows:
        if not sibling_plain_pct_gt1:
            for sf in ("ret1", "ret3", "ret7", "pay_rate"):
                if sf in col_map:
                    sc = _cell(row, sf)
                    if sc and "%" not in sc and "％" not in sc and _safe_float(sc) > 1.0:
                        sibling_plain_pct_gt1 = True
                        break
        if not pctless_roi_gt15 and "roi" in col_map:
            rc = _cell(row, "roi")
            if rc and "%" not in rc and "％" not in rc and _safe_float(rc) > 15.0:
                pctless_roi_gt15 = True
        if sibling_plain_pct_gt1 and pctless_roi_gt15:
            break
    roi_plain_pct_gt1 = roi_header_has_pct or sibling_plain_pct_gt1 or pctless_roi_gt15

    merged_by_id: Dict[str, Dict[str, Any]] = {}
    ret_acc: Dict[str, Dict[str, List[float]]] = {}

    for row in data_rows:
        raw_did = _cell(row, "design_id")
        if not raw_did or raw_did in ("合计", "汇总", "总计", "小计", "0"):
            continue
        did = re.sub(r"\.0+$", "", raw_did).strip()[:64]
        if not did or did == "0" or not re.search(r"\d", did):
            continue
        spend = _safe_float(_cell(row, "spend"))
        if spend <= 0:
            continue

        roles = max(0.0, _safe_float(_cell(row, "roles")))
        raw_payers_cell = _cell(row, "payers") if has_payers_col else ""
        raw_pay_amt_cell = _cell(row, "pay_amt") if has_pay_amt_col else ""
        payers_missing = (not has_payers_col) or _is_blank_or_placeholder(raw_payers_cell)
        pay_amt_missing = (not has_pay_amt_col) or _is_blank_or_placeholder(raw_pay_amt_cell)

        payers = max(0.0, _safe_float(raw_payers_cell)) if not payers_missing else 0.0
        pay_amt = max(0.0, _safe_float(raw_pay_amt_cell)) if not pay_amt_missing else 0.0
        ret1 = _safe_pct(_cell(row, "ret1"), allow_gt_100=False)
        ret3 = _safe_pct(_cell(row, "ret3"), allow_gt_100=False)
        ret7 = _safe_pct(_cell(row, "ret7"), allow_gt_100=False)
        raw_pay_rate = _safe_pct(_cell(row, "pay_rate"), allow_gt_100=False)
        raw_arpu = max(0.0, round(_safe_float(_cell(row, "arpu")), 1))

        # For `%`-less ROI strings: if explicit pay_amt > 0 and spend > 0, trust pay_amt / spend * 100
        if (not pay_amt_missing) and pay_amt > 0 and spend > 0:
            raw_roi = round((pay_amt / spend * 100.0), 2)
        else:
            raw_roi = _safe_pct(_cell(row, "roi"), allow_gt_100=True, plain_pct_gt1=roi_plain_pct_gt1)

        if (pay_amt_missing or pay_amt <= 0) and raw_roi > 0 and spend > 0:
            pay_amt = round(spend * raw_roi / 100.0, 2)
        if payers <= 0 and payers_missing:
            if pay_amt > 0 and raw_arpu > 0:
                payers = max(1.0, round(pay_amt / raw_arpu, 1))
            elif roles > 0 and raw_pay_rate > 0:
                payers = round(roles * raw_pay_rate / 100.0, 1)

        if (not payers_missing) and roles > 0:
            pay_rate = round((payers / roles * 100.0), 2)
        elif raw_pay_rate > 0:
            pay_rate = raw_pay_rate
        elif roles > 0 and payers > 0:
            pay_rate = round((payers / roles * 100.0), 2)
        else:
            pay_rate = 0.0

        if (not pay_amt_missing) and (not payers_missing) and payers > 0:
            arpu = round((pay_amt / payers), 1)
        elif raw_arpu > 0:
            arpu = raw_arpu
        elif payers > 0 and pay_amt > 0:
            arpu = round((pay_amt / payers), 1)
        else:
            arpu = 0.0

        if (not pay_amt_missing) and spend > 0 and pay_amt > 0:
            roi = round((pay_amt / spend * 100.0), 2)
        elif raw_roi > 0:
            roi = raw_roi
        elif spend > 0 and pay_amt > 0:
            roi = round((pay_amt / spend * 100.0), 2)
        else:
            roi = 0.0

        raw_role_cost = max(0.0, round(_safe_float(_cell(row, "role_cost")), 1))
        if roles <= 0:
            if payers > 0 and pay_rate > 0:
                roles = float(max(1, round(payers / (pay_rate / 100.0))))
            elif spend > 0 and raw_role_cost > 0:
                roles = float(max(1, round(spend / raw_role_cost)))

        role_cost = round((spend / roles), 1) if roles > 0 else raw_role_cost
        vurl = _sanitize_video_url(_cell(row, "video_url")[:2048])[:2048]
        name = _cell(row, "name")[:300]
        src = _cell(row, "source")[:120]

        _accumulate_retention(ret_acc, did, roles, ret1, ret3, ret7, spend=spend)

        if did in merged_by_id:
            prev = merged_by_id[did]
            prev_spend_before = float(prev.get("spend") or 0.0)
            prev_pr_before = float(prev.get("pay_rate_pct") or 0.0)
            prev["spend"] = round(prev["spend"] + spend, 2)
            prev["roles"] = round(prev["roles"] + roles, 1)
            prev["payers"] = round(prev["payers"] + payers, 1)
            prev["pay_amt"] = round(prev["pay_amt"] + pay_amt, 2)
            if not prev["name"] and name:
                prev["name"] = name
            if not prev["source"] and src:
                prev["source"] = src
            if not prev["video_url"] and vurl:
                prev["video_url"] = vurl
            prev["role_cost"] = round(prev["spend"] / prev["roles"], 1) if prev["roles"] > 0 else 0.0
            if prev["roles"] > 0:
                prev["pay_rate_pct"] = round(prev["payers"] / prev["roles"] * 100.0, 2)
            elif pay_rate > 0 or prev_pr_before > 0:
                pr_w = (prev_pr_before * prev_spend_before if prev_pr_before > 0 else 0.0) + (
                    pay_rate * spend if pay_rate > 0 else 0.0
                )
                pr_d = (prev_spend_before if prev_pr_before > 0 else 0.0) + (spend if pay_rate > 0 else 0.0)
                prev["pay_rate_pct"] = round(pr_w / pr_d, 2) if pr_d > 0 else max(prev_pr_before, pay_rate)
            else:
                prev["pay_rate_pct"] = 0.0
            prev["arpu"] = round(prev["pay_amt"] / prev["payers"], 1) if prev["payers"] > 0 else 0.0
            prev["roi_pct"] = round(prev["pay_amt"] / prev["spend"] * 100.0, 2) if prev["spend"] > 0 else 0.0
            _finalize_retention(prev, ret_acc, did, ret1, ret3, ret7)
            continue

        merged_by_id[did] = {
            "design_id": did,
            "name": name,
            "source": src,
            "spend": round(spend, 2),
            "roles": round(roles, 1),
            "role_cost": role_cost,
            "payers": round(payers, 1),
            "pay_amt": round(pay_amt, 2),
            "pay_rate_pct": pay_rate,
            "arpu": arpu,
            "roi_pct": roi,
            "ret1_pct": ret1,
            "ret3_pct": ret3,
            "ret7_pct": ret7,
            "video_url": vurl,
        }

    rows_out = sorted(merged_by_id.values(), key=lambda x: -x["spend"])[:MAX_METRIC_ITEMS]
    for r in rows_out:
        is_whale, reason = detect_whale_outlier(r)
        r["is_whale"] = is_whale
        r["outlier_reason"] = reason
    return rows_out


def extract_metric_blocks_from_grid(grid: List[List[str]], sheet_name: str = "") -> List[Dict[str, Any]]:
    """Detect one or more UA metric sub-tables inside a single sheet or pasted clipboard grid (e.g. IOS + 小游戏)."""
    if not grid:
        return []
    header_positions: List[Tuple[int, Dict[str, int]]] = []
    for i, row in enumerate(grid):
        if not row or not any(str(c or "").strip() for c in row):
            continue
        cm = _match_header_map(row)
        if "design_id" in cm and "spend" in cm:
            header_positions.append((i, cm))

    blocks: List[Dict[str, Any]] = []
    for b_idx, (h_i, cm) in enumerate(header_positions):
        next_h = header_positions[b_idx + 1][0] if b_idx + 1 < len(header_positions) else len(grid)
        # Stop 1 row early if the row right before next_h is a title row for the next block
        end_i = next_h
        if b_idx + 1 < len(header_positions) and end_i - 1 > h_i:
            prev_non_empty = [str(c or "").strip() for c in grid[end_i - 1] if str(c or "").strip()]
            if 0 < len(prev_non_empty) <= 2:
                end_i -= 1
        parsed = _parse_block_rows(grid[h_i + 1 : end_i], cm, header_row=grid[h_i])
        if not parsed:
            continue
        label = _detect_block_title_above(grid, h_i, len(blocks))
        matched_headers = [str(grid[h_i][idx]).strip() for idx in sorted(set(cm.values())) if idx < len(grid[h_i])]
        blocks.append({
            "block_id": f"b{len(blocks)}",
            "sheet_name": sheet_name,
            "label": label,
            "header_row_num": h_i + 1,
            "row_count": len(parsed),
            "total_spend": round(sum(r["spend"] for r in parsed), 2),
            "matched_columns": matched_headers[:8],
            "rows": parsed,
        })
    return blocks


def _merge_metric_rows(row_lists: List[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    merged: Dict[str, Dict[str, Any]] = {}
    ret_acc: Dict[str, Dict[str, List[float]]] = {}
    for rows in row_lists:
        for r in rows:
            did = str(r.get("design_id") or "").strip()[:64]
            if not did:
                continue
            r_spend = max(0.0, _safe_float(r.get("spend")))
            r_roles = _effective_roles(r)
            r_payers = max(0.0, _safe_float(r.get("payers")))
            r_pay_amt = max(0.0, _safe_float(r.get("pay_amt")))
            r_pay_rate = max(0.0, _safe_float(r.get("pay_rate_pct")))
            r_ret1 = max(0.0, _safe_float(r.get("ret1_pct")))
            r_ret3 = max(0.0, _safe_float(r.get("ret3_pct")))
            r_ret7 = max(0.0, _safe_float(r.get("ret7_pct")))
            r_name = str(r.get("name") or "").strip()[:300]
            r_src = str(r.get("source") or "").strip()[:120]
            r_vurl = str(r.get("video_url") or "").strip()[:2048]

            _accumulate_retention(ret_acc, did, r_roles, r_ret1, r_ret3, r_ret7, spend=r_spend)

            if did not in merged:
                row_copy = dict(r)
                row_copy["design_id"] = did
                row_copy["name"] = r_name
                row_copy["source"] = r_src
                row_copy["video_url"] = r_vurl
                row_copy["spend"] = round(r_spend, 2)
                row_copy["roles"] = round(r_roles, 1)
                row_copy["role_cost"] = round(r_spend / r_roles, 1) if r_roles > 0 else max(0.0, _safe_float(r.get("role_cost")))
                row_copy["payers"] = round(r_payers, 1)
                row_copy["pay_amt"] = round(r_pay_amt, 2)
                row_copy["ret1_pct"] = r_ret1
                row_copy["ret3_pct"] = r_ret3
                row_copy["ret7_pct"] = r_ret7
                merged[did] = row_copy
            else:
                prev = merged[did]
                prev_spend_before = float(prev.get("spend") or 0.0)
                prev_pr_before = float(prev.get("pay_rate_pct") or 0.0)
                prev["spend"] = round(prev["spend"] + r_spend, 2)
                prev["roles"] = round(prev["roles"] + r_roles, 1)
                prev["payers"] = round(prev["payers"] + r_payers, 1)
                prev["pay_amt"] = round(prev["pay_amt"] + r_pay_amt, 2)
                if not prev.get("name") and r_name:
                    prev["name"] = r_name
                if not prev.get("source") and r_src:
                    prev["source"] = r_src
                if not prev.get("video_url") and r_vurl:
                    prev["video_url"] = r_vurl
                prev["role_cost"] = round(prev["spend"] / prev["roles"], 1) if prev["roles"] > 0 else 0.0
                if prev["roles"] > 0:
                    prev["pay_rate_pct"] = round(prev["payers"] / prev["roles"] * 100.0, 2)
                elif r_pay_rate > 0 or prev_pr_before > 0:
                    pr_w = (prev_pr_before * prev_spend_before if prev_pr_before > 0 else 0.0) + (
                        r_pay_rate * r_spend if r_pay_rate > 0 else 0.0
                    )
                    pr_d = (prev_spend_before if prev_pr_before > 0 else 0.0) + (r_spend if r_pay_rate > 0 else 0.0)
                    prev["pay_rate_pct"] = round(pr_w / pr_d, 2) if pr_d > 0 else max(prev_pr_before, r_pay_rate)
                else:
                    prev["pay_rate_pct"] = 0.0
                prev["arpu"] = round(prev["pay_amt"] / prev["payers"], 1) if prev["payers"] > 0 else 0.0
                prev["roi_pct"] = round(prev["pay_amt"] / prev["spend"] * 100.0, 2) if prev["spend"] > 0 else 0.0
                _finalize_retention(prev, ret_acc, did, r_ret1, r_ret3, r_ret7)
    out = sorted(merged.values(), key=lambda x: -x["spend"])[:MAX_METRIC_ITEMS]
    for r in out:
        is_w, reason = detect_whale_outlier(r)
        r["is_whale"] = is_w
        r["outlier_reason"] = reason
    return out


def _iter_sheets_from_source(
    *,
    filename: str = "",
    raw_bytes: bytes = b"",
    pasted_text: str = "",
    pasted_rows: Any = None,
    target_sheet_name: str = "",
):
    """Streaming source sheet iterator yielding (sheet_name, grid, total_sheet_count) without holding all sheets in RAM."""
    if pasted_rows:
        grid = _sanitize_pasted_rows(pasted_rows)
        if not grid:
            raise ValueError("粘贴的表格数据为空。")
        yield ("飞书/剪贴板粘贴", grid, 1)
        return
    if pasted_text and pasted_text.strip():
        if len(pasted_text.encode("utf-8", errors="ignore")) > MAX_METRICS_TEXT_BYTES:
            raise ValueError(f"粘贴文本超过 {MAX_METRICS_TEXT_BYTES // (1024 * 1024)}MB 安全上限，请缩小选区。")
        grid = _parse_delimited_text(pasted_text)
        if not grid:
            raise ValueError("未能从粘贴文本中解析出有效表格行。")
        yield ("飞书/剪贴板粘贴", grid, 1)
        return
    if not raw_bytes:
        raise ValueError("上传的表格文件为空。")
    if len(raw_bytes) > MAX_METRICS_FILE_BYTES:
        raise ValueError(f"表格文件超过 {MAX_METRICS_FILE_BYTES // (1024 * 1024)}MB 安全上限。")
    fname_l = (filename or "").strip().lower()
    if fname_l.endswith(".xlsx") or raw_bytes[:2] == b"PK":
        yield from _iter_xlsx_sheets(raw_bytes, target_sheet_name=target_sheet_name)
        return
    if fname_l.endswith(".csv") or fname_l.endswith(".tsv") or fname_l.endswith(".txt"):
        yield (filename or "CSV", _parse_csv_rows(raw_bytes), 1)
        return
    raise ValueError("仅支持 .xlsx / .csv 文件或直接从飞书表格复制粘贴（旧版 .xls 请另存为 .xlsx）。")


def inspect_metrics_source(
    *,
    filename: str = "",
    raw_bytes: bytes = b"",
    pasted_text: str = "",
    pasted_rows: Any = None,
    batch_dids: Optional[set] = None,
) -> Dict[str, Any]:
    """Stream-inspect all sheets and sub-table blocks without persisting or retaining raw grids in memory."""
    b_dids = batch_dids or set()
    sheets_out: List[Dict[str, Any]] = []
    best_sheet_name = ""
    best_score = (-1, -1, -1.0)

    for sname, grid, _ in _iter_sheets_from_source(
        filename=filename,
        raw_bytes=raw_bytes,
        pasted_text=pasted_text,
        pasted_rows=pasted_rows,
    ):
        blocks = extract_metric_blocks_from_grid(grid, sheet_name=sname)
        b_summaries: List[Dict[str, Any]] = []
        sheet_matched = 0
        sheet_rows = 0
        sheet_spend = 0.0
        for blk in blocks:
            dids_in_blk = {str(r["design_id"]) for r in blk["rows"]}
            matched_cnt = len(dids_in_blk & b_dids) if b_dids else 0
            sheet_matched = max(sheet_matched, matched_cnt)
            sheet_rows += blk["row_count"]
            sheet_spend += blk["total_spend"]
            b_summaries.append({
                "block_id": blk["block_id"],
                "label": blk["label"],
                "header_row_num": blk["header_row_num"],
                "row_count": blk["row_count"],
                "total_spend": blk["total_spend"],
                "matched_batch_count": matched_cnt,
                "matched_columns": blk["matched_columns"],
            })
        if b_summaries:
            sheets_out.append({
                "sheet_name": sname,
                "block_count": len(b_summaries),
                "total_rows": sheet_rows,
                "total_spend": round(sheet_spend, 2),
                "max_matched_batch_count": sheet_matched,
                "blocks": b_summaries,
            })
            score = (sheet_matched, sheet_rows, sheet_spend)
            if score > best_score:
                best_score = score
                best_sheet_name = sname

    if not sheets_out:
        raise ValueError(
            "未在表头中识别到「视频设计ID / 素材设计ID / mkt视频ID」与「消耗 / 投入成本 / 渠道成本」列，请确认连同表头行一起复制或检查表格格式。"
        )
    return {
        "default_sheet": best_sheet_name or sheets_out[0]["sheet_name"],
        "sheets": sheets_out,
    }


def parse_metrics_selection(
    *,
    filename: str = "",
    raw_bytes: bytes = b"",
    pasted_text: str = "",
    pasted_rows: Any = None,
    sheet_name: str = "",
    block_ids: Optional[List[str]] = None,
) -> Tuple[List[Dict[str, Any]], str]:
    """Parse only the user-selected sheet (and block(s)), returning (normalized_rows, display_source_label)."""
    req_sheet = (sheet_name or "").strip()
    chosen_sheet = ""
    chosen_blocks: List[Dict[str, Any]] = []
    best_sheet_score = (-1, -1.0)
    total_sheets = 1

    for sname, grid, tot in _iter_sheets_from_source(
        filename=filename,
        raw_bytes=raw_bytes,
        pasted_text=pasted_text,
        pasted_rows=pasted_rows,
        target_sheet_name=req_sheet,
    ):
        total_sheets = tot
        blks = extract_metric_blocks_from_grid(grid, sheet_name=sname)
        if blks:
            if req_sheet:
                chosen_sheet = sname
                chosen_blocks = blks
                break
            score = (
                sum(int(b.get("row_count") or 0) for b in blks),
                sum(float(b.get("total_spend") or 0.0) for b in blks),
            )
            if score > best_sheet_score:
                best_sheet_score = score
                chosen_sheet = sname
                chosen_blocks = blks

    if not chosen_blocks:
        if req_sheet:
            raise ValueError(f"在工作表「{req_sheet}」中未找到有效的投放数据表头与消耗记录。")
        raise ValueError("未在表头中识别到「视频设计ID / 素材设计ID / mkt视频ID」与「消耗 / 投入成本 / 渠道成本」列，请确认连同表头行一起复制或检查表格格式。")

    wanted = {str(x).strip() for x in (block_ids or []) if str(x).strip()}
    selected_blocks = [b for b in chosen_blocks if b["block_id"] in wanted] if wanted else chosen_blocks
    if not selected_blocks:
        raise ValueError("请至少勾选 1 个数据区块进行导入。")

    rows_out = _merge_metric_rows([b["rows"] for b in selected_blocks])
    if not rows_out:
        raise ValueError("所选区块中未解析到任何消耗 > 0 的有效素材记录。")

    blk_labels = " + ".join(b["label"] for b in selected_blocks[:3])
    base_name = filename or "飞书表格粘贴"
    if total_sheets > 1 and chosen_sheet:
        label_out = f"{base_name} · {chosen_sheet}" + (f" ({blk_labels})" if len(chosen_blocks) > 1 else "")
    elif len(chosen_blocks) > 1 or (selected_blocks and selected_blocks[0]["label"] != "数据区块 1"):
        label_out = f"{base_name} · {blk_labels}"
    else:
        label_out = base_name
    return rows_out, label_out[:120]


def parse_metrics_upload(filename: str, raw_bytes: bytes) -> List[Dict[str, Any]]:
    """Backward-compatible wrapper parsing uploaded .xlsx or .csv into normalized metric rows."""
    rows, _ = parse_metrics_selection(filename=filename, raw_bytes=raw_bytes)
    return rows


def detect_whale_outlier(row: Dict[str, Any]) -> Tuple[bool, str]:
    """Flag statistical noise driven by a single/double whale or tiny role sample (safe for both mini-game & high-ARPU iOS)."""
    arpu = float(row.get("arpu") or 0.0)
    roi = float(row.get("roi_pct") or 0.0)
    roles = _effective_roles(row)
    payers = float(row.get("payers") or 0.0)
    pay_amt = float(row.get("pay_amt") or 0.0)
    if payers > 0 and payers <= 2 and arpu >= 350 and (roi >= 20.0 or arpu >= 1000):
        return True, f"仅{int(round(payers))}人充¥{int(round(pay_amt))} (ARPU ¥{int(round(arpu))})"
    if payers > 2 and (
        (arpu >= 800 and payers <= 8)
        or (arpu >= 1500 and payers <= 15)
        or (arpu >= 350 and payers <= 5 and roi >= 45.0)
    ):
        return True, f"单大R拉高 (ARPU ¥{int(round(arpu))})"
    if roi >= 150 and roles > 0 and roles < 25:
        return True, f"创角样本太小 (仅{int(round(roles))}角)"
    if roi >= 100 and payers > 0 and payers <= 3:
        return True, f"付费人数极少 (仅{int(round(payers))}人)"
    return False, ""


def classify_business_category(row: Dict[str, Any], matched_item: Optional[Dict[str, Any]] = None) -> str:
    """Classify each creative into clean UA review categories using REAL AI-watched summary first, then naming fallback."""
    n = str(row.get("name") or "")
    s = str(row.get("source") or "")
    plot = str((matched_item or {}).get("plot_summary") or "")
    flow = str((matched_item or {}).get("flow_preview") or "")
    title = str((matched_item or {}).get("title") or n)
    ai_blob = f"{plot} {flow}"

    if "AIGC" in s.upper() or "AIGC" in n.upper() or "AIGC" in title.upper():
        return "AIGC 测试"

    # 1. AI-watched visual content rules (most accurate — catches misnamed assets like 外采5 / 福利 / 抽卡立绘!)
    if ai_blob.strip():
        # Pure Q-version micro-animation
        if any(k in title for k in ("Q版", "微动")) or "Q版全家福" in ai_blob or "Q版微动" in ai_blob:
            if not any(k in ai_blob for k in ("跑图", "多场景快节奏")):
                return "纯展示 · Q版微动"
        # Pure display: artifact / weapon / retro UI stats / boss codex
        if any(k in ai_blob for k in ("仿三国杀", "复古UI属性面板", "卷轴图鉴", "图鉴流", "武器卡牌", "十大神器高频连切", "多角色神兵连切")):
            return "纯展示 · 神器/图鉴"
        # Pure display: character / portrait / CG beat-sync / AI redraw comparison (even if titled 抽卡礼包!)
        if any(k in ai_blob for k in ("AI高精立绘轮播", "国风水墨立绘秀", "经典角色立绘轮播", "经典角色轮播", "AI写实重绘", "经典立绘对比", "动态剪影", "历代主角快剪", "角色特写拔剑")):
            return "纯展示 · 角色/立绘卡点"
        # CG montage / OP trailer
        if any(k in title for k in ("CG混剪", "AI混剪", "片头OP", "快剪")):
            return "CG混剪 / OP包装"
        # Gameplay & cultivation / strategy guides
        if any(k in title for k in ("加点", "组合技", "收妖", "炼妖", "攻略", "养成")) and "神器" not in title:
            return "养成攻略 / 系统"
        # Single-player exploration / classic PC UI + dungeon/save-file/chest/battle实机
        if any(k in ai_blob for k in ("迷宫", "开箱", "存档列表", "存档载入", "端游UI", "大世界地图", "跑图", "滑屏", "一笔画解谜", "刷宝", "等级线性成长", "月河地洞探险")):
            # Exclude pure nostalgic emotional monologue videos (鲸背夕阳)
            if not any(k in ai_blob for k in ("鲸背夕阳", "鲸鱼背上", "小雪墓碑")):
                return "单机探索 / 端游实机"
        # Story / nostalgia emotional arcs
        if any(k in ai_blob for k in ("鲸背夕阳", "鲸鱼背上", "悲剧反转", "虐心名场面", "催泪", "师徒决裂", "魔化师傅", "舍身救人", "黑龙王祭祀")):
            return "剧情 / 情怀向"

    # 2. Naming fallback for unanalyzed long-tail rows (covers 仙侠Demo + 武侠Demo creative taxonomies)
    if any(k in n for k in ("Q版", "微动")):
        return "纯展示 · Q版微动"
    if any(k in n for k in ("神器", "武器", "图鉴", "黄皮纸")):
        return "纯展示 · 神器/图鉴"
    if any(k in n for k in ("加点", "组合技", "收妖", "炼妖", "攻略", "养成", "卡牌界面")):
        return "养成攻略 / 系统"
    if any(k in n for k in ("探索", "跑图", "宝箱", "小房间", "迷宫", "滑屏", "打斗", "修罗", "新手村", "高塔副本", "隐龙窟", "擂台战", "boss战", "单机", "密室")):
        return "单机探索 / 端游实机"
    if any(k in n for k in ("角色展示", "人物展示", "立绘", "CG卡点", "人物对比", "对比")):
        return "纯展示 · 角色/立绘卡点"
    if any(k in n for k in ("CG混剪", "AI混剪", "混剪", "OP", "片头", "快剪", "星广好", "过往素材")):
        return "CG混剪 / OP包装"
    if any(k in n for k in ("结局", "剧情", "回忆", "怀旧", "三个人的时光", "录屏", "河神", "女主B", "客栈结义", "仙灵岛", "烧心除妖", "怀朔", "情怀")):
        return "剧情 / 情怀向"
    if any(k in n for k in ("福利", "抽卡", "礼包", "一折服")):
        return "福利 / 抽卡"
    return "其他长尾"


def _build_category_verdict(
    cat: str,
    roi: float,
    pay_rate: float,
    ret1: float,
    arpu: float,
    spend_share: float,
    base_roi: float,
    is_ex_whale: bool,
) -> Tuple[str, str, str, str]:
    """Return (level, short_tag, short_reason, full_text) — concise & non-repetitive for quick scanning."""
    if cat == "AIGC 测试":
        tag, reason = "暂缓投放", "转化弱 · 停投观望"
        return "bad", tag, reason, f"{tag}：{reason}"
    if roi < 13.0:
        if spend_share >= 12.0:
            tag, reason = "果断缩量", "吃量多 · 回本留存双低"
        else:
            tag, reason = "暂缓投放", "回本偏弱 · 暂不扩投"
        return "bad", tag, reason, f"{tag}：{reason}"
    if cat == "单机探索 / 端游实机" or (roi >= max(28.0, base_roi + 4.0) and ret1 >= 28.0):
        if spend_share >= 12.0:
            tag, reason = "核心稳盘", "吃量足 · 留存稳"
            return "good", tag, reason, f"{tag}：{reason}"
        if spend_share < 5.0:
            tag, reason = "加量补测", "高留存欠投 · 潜力大"
            return "potential", tag, reason, f"{tag}：{reason}"
        tag, reason = "扩量衍生", "留存回本双优"
        return "good", tag, reason, f"{tag}：{reason}"
    if roi >= max(32.0, base_roi + 6.0):
        if spend_share < 1.5:
            tag, reason = "小样本高回本", "消耗偏少 · 待补量验证"
            return "potential", tag, reason, f"{tag}：{reason}"
        tag, reason = "重仓主力", "创角便宜 · ARPU高"
        return "good", tag, reason, f"{tag}：{reason}"
    if cat == "剧情 / 情怀向" and is_ex_whale and roi < base_roi:
        tag, reason = "控量挑款", "低于大盘 · 仅扩爆款"
        return "neutral", tag, reason, f"{tag}：{reason}"
    if pay_rate >= 16.0 and ret1 >= 27.0:
        if cat == "纯展示 · Q版微动" or arpu < 58.0:
            tag, reason = "提深付", "付费广 · 缺大额转化"
        elif cat == "纯展示 · 神器/图鉴" or ret1 >= 30.0:
            tag, reason = "改中后段", "次留好 · 偏浅充"
        else:
            tag, reason = "优化转化", "吸量稳 · 提中后段"
        return "potential", tag, reason, f"{tag}：{reason}"
    if roi >= base_roi:
        tag, reason = "可复刻", "跑赢大盘 · 拆头部片"
        return "good", tag, reason, f"{tag}：{reason}"
    if spend_share < 3.0:
        tag, reason = "仅看头部", "样本少 · 留存偏弱"
        return "neutral", tag, reason, f"{tag}：{reason}"
    tag, reason = "挑优复盘", "低于均值 · 拆头部片"
    return "neutral", tag, reason, f"{tag}：{reason}"


def _clean_short_video_name(raw_name: str, fallback: str, max_len: int = 10) -> str:
    s = re.sub(r"^(?:(?:武侠Demo|仙侠Demo(?:奇侠传)?)[-_\s]*)?(?:\d{6,8}[-_\s]*)+", "", raw_name or "")
    s = re.sub(r"^(?:武侠Demo|仙侠Demo)[-_\s]*", "", s)
    s = re.sub(r"（[^）]*）|\([^)]*\)", "", s)
    # Trim repeated trailing author tags like '-程丽-程丽' or '-剪辑C宇'
    s = re.sub(r"(?:[-_][\u4e00-\u9fa5]{2,4}){1,2}$", "", s.strip())
    s = s.strip("-_ ")
    if not s:
        s = re.sub(r"（[^）]*）|\([^)]*\)", "", raw_name or "").strip()
    return (s[:max_len] if s else fallback) or fallback


def _aggregate_view(
    rows: List[Dict[str, Any]],
    item_by_did: Dict[str, Dict[str, Any]],
    *,
    is_ex_whale: bool,
    whale_summary: Dict[str, Any],
) -> Dict[str, Any]:
    tot_spend = sum(r["spend"] for r in rows)
    tot_roles = sum(r["roles"] for r in rows)
    tot_payers = sum(r["payers"] for r in rows)
    tot_pay = sum(r["pay_amt"] for r in rows)

    base_roi = round((tot_pay / tot_spend * 100.0), 1) if tot_spend > 0 else 0.0
    base_pr = round((tot_payers / tot_roles * 100.0), 1) if tot_roles > 0 else _weighted_pct(rows, "pay_rate_pct")
    base_arpu = round((tot_pay / tot_payers), 1) if tot_payers > 0 else 0.0
    base_rc = round((tot_spend / tot_roles), 1) if tot_roles > 0 else 0.0
    base_ret1 = _weighted_pct(rows, "ret1_pct")
    base_ret3 = _weighted_pct(rows, "ret3_pct")

    buckets: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in rows:
        buckets[r["business_tag"]].append(r)

    categories: List[Dict[str, Any]] = []
    for cat, items in buckets.items():
        c_spend = sum(x["spend"] for x in items)
        c_roles = sum(x["roles"] for x in items)
        c_payers = sum(x["payers"] for x in items)
        c_pay = sum(x["pay_amt"] for x in items)

        c_roi = round((c_pay / c_spend * 100.0), 1) if c_spend > 0 else 0.0
        c_pr = round((c_payers / c_roles * 100.0), 1) if c_roles > 0 else _weighted_pct(items, "pay_rate_pct")
        c_arpu = round((c_pay / c_payers), 1) if c_payers > 0 else 0.0
        c_ret1 = _weighted_pct(items, "ret1_pct")
        c_ret3 = _weighted_pct(items, "ret3_pct")
        c_share = round((c_spend / tot_spend * 100.0), 1) if tot_spend > 0 else 0.0

        v_level, v_tag, v_short, v_text = _build_category_verdict(
            cat, c_roi, c_pr, c_ret1, c_arpu, c_share, base_roi, is_ex_whale
        )

        # Pick top 3 representative clickable videos (prefer items matched in workbench with thumb + good spend/ROI)
        def _rep_score(x: Dict[str, Any]) -> Tuple[int, float]:
            has_wb = 1 if x["design_id"] in item_by_did else 0
            has_vid = 1 if (has_wb or x.get("video_url")) else 0
            # For bad categories show highest spend pitfalls; for good/potential show reliable high ROI + spend
            if v_level == "bad":
                return (has_wb * 2 + has_vid, x["spend"])
            reliable_bonus = 1 if (x["roles"] >= 20 and not x["is_whale"]) else 0
            return (has_wb * 2 + has_vid + reliable_bonus, x["roi_pct"] * 0.4 + min(x["spend"], 6000) * 0.012)

        rep_sorted = sorted(items, key=_rep_score, reverse=True)[:3]
        rep_videos: List[Dict[str, Any]] = []
        for x in rep_sorted:
            wb = item_by_did.get(x["design_id"]) or {}
            short_title = _clean_short_video_name(x["name"] or wb.get("title") or "", x["design_id"], max_len=10)
            rep_videos.append({
                "design_id": x["design_id"],
                "short_name": short_title,
                "name": x["name"] or wb.get("title") or x["design_id"],
                "spend": x["spend"],
                "roles": int(round(x["roles"])),
                "role_cost": x["role_cost"],
                "payers": int(round(x["payers"])),
                "pay_amt": x["pay_amt"],
                "pay_rate_pct": x["pay_rate_pct"],
                "arpu": x["arpu"],
                "ret1_pct": x["ret1_pct"],
                "ret3_pct": x["ret3_pct"],
                "roi_pct": x["roi_pct"],
                "is_whale": x["is_whale"],
                "outlier_reason": x["outlier_reason"],
                "item_id": wb.get("item_id") or "",
                "record_id": wb.get("record_id") or "",
                "thumb_url": wb.get("thumb_url") or "",
                "local_video_url": wb.get("local_video_url") or "",
                "video_url": x.get("video_url") or "",
                "plot_summary": wb.get("plot_summary") or "",
                "flow_preview": wb.get("flow_preview") or "",
            })

        categories.append({
            "category": cat,
            "count": len(items),
            "spend": round(c_spend, 2),
            "spend_share_pct": c_share,
            "roles": int(round(c_roles)),
            "payers": int(round(c_payers)),
            "pay_rate_pct": c_pr,
            "arpu": c_arpu,
            "ret1_pct": c_ret1,
            "ret3_pct": c_ret3,
            "roi_pct": c_roi,
            "verdict_level": v_level,
            "verdict_tag": v_tag,
            "verdict_short": v_short,
            "verdict_text": v_text,
            "rep_videos": rep_videos,
        })

    # Sort: keep meaningful categories (spend_share >= 1.5% or count >= 3) by ROI descending, then pitfalls at bottom
    order_rank = {"good": 0, "potential": 1, "neutral": 2, "bad": 3}
    categories.sort(key=lambda c: (order_rank.get(c["verdict_level"], 2), -c["roi_pct"], -c["spend"]))

    # Auto-generate crisp 1-minute executive takeaways (both structured bold cards & plain fallback)
    highlights: List[str] = []
    highlight_cards: List[Dict[str, Any]] = []
    wc = whale_summary["whale_count"]
    if wc > 0:
        if is_ex_whale:
            highlights.append(
                f"剔除 {wc} 条大R/小样本（仅占 {whale_summary['whale_spend_share_pct']}% 消耗，却扛 {whale_summary['whale_pay_share_pct']}% 充值）→ 真实回本 {base_roi}%（全量 {whale_summary['raw_roi_pct']}%），ARPU ¥{int(round(base_arpu))}。"
            )
            highlight_cards.append({
                "tag": "去水分",
                "level": "info",
                "segments": [
                    {"t": "剔除 "},
                    {"t": f"{wc} 条大R", "b": True},
                    {"t": f"（占 {whale_summary['whale_spend_share_pct']}% 消耗 / "},
                    {"t": f"{whale_summary['whale_pay_share_pct']}% 充值", "b": True},
                    {"t": "）→ 真实回本 "},
                    {"t": f"{base_roi}%", "b": True, "tone": "brand"},
                    {"t": "，ARPU "},
                    {"t": f"¥{int(round(base_arpu))}", "b": True},
                ],
            })
        else:
            highlights.append(
                f"当前为全量口径（表观回本 {base_roi}%），其中 {wc} 条大R扛走 {whale_summary['whale_pay_share_pct']}% 充值，建议切「剔除大R真实口径」。"
            )
            highlight_cards.append({
                "tag": "全量口径",
                "level": "info",
                "segments": [
                    {"t": "表观回本 "},
                    {"t": f"{base_roi}%", "b": True, "tone": "brand"},
                    {"t": "，其中 "},
                    {"t": f"{wc} 条大R", "b": True},
                    {"t": " 扛走 "},
                    {"t": f"{whale_summary['whale_pay_share_pct']}% 充值", "b": True},
                    {"t": "，建议切真实口径看基准"},
                ],
            })

    goods = [c for c in categories if c["verdict_level"] == "good" and c["spend_share_pct"] >= 5.0]
    if goods:
        top_g = "、".join(f"「{c['category']}」（回本 {c['roi_pct']}% / 次留 {c['ret1_pct']}%）" for c in goods[:2])
        highlights.append(f"主力重仓：{top_g} 最稳最能跑量。")
        g_segs: List[Dict[str, Any]] = []
        for idx_g, cg in enumerate(goods[:2]):
            if idx_g > 0:
                g_segs.append({"t": "、"})
            g_segs.append({"t": cg["category"], "b": True})
            g_segs.append({"t": "（回本 "})
            g_segs.append({"t": f"{cg['roi_pct']}%", "b": True, "tone": "good"})
            if cg["ret1_pct"] >= 25.0:
                g_segs.append({"t": f" · 次留 {cg['ret1_pct']}%"})
            g_segs.append({"t": "）"})
        g_segs.append({"t": " 最稳，直接做放量底盘"})
        highlight_cards.append({"tag": "主力重仓", "level": "good", "segments": g_segs})

    pots = [c for c in categories if c["verdict_level"] == "potential"]
    if pots:
        p0 = pots[0]
        highlights.append(
            f"潜力扩测：「{p0['category']}」次留 {p0['ret1_pct']}% / 回本 {p0['roi_pct']}%，仅占 {p0['spend_share_pct']}% 消耗，加量补测。"
        )
        highlight_cards.append({
            "tag": "潜力扩测",
            "level": "potential",
            "segments": [
                {"t": p0["category"], "b": True},
                {"t": " 次留 "},
                {"t": f"{p0['ret1_pct']}%", "b": True, "tone": "brand"},
                {"t": " · 回本 "},
                {"t": f"{p0['roi_pct']}%", "b": True, "tone": "brand"},
                {"t": f"，当前仅占 {p0['spend_share_pct']}% 消耗，加量补测"},
            ],
        })

    bads = sorted([c for c in categories if c["verdict_level"] == "bad"], key=lambda x: -x["spend"])
    if bads:
        b0 = bads[0]
        highlights.append(
            f"果断止损：「{b0['category']}」吃掉 {b0['spend_share_pct']}% 消耗，回本仅 {b0['roi_pct']}%，立即缩量。"
        )
        highlight_cards.append({
            "tag": "果断止损",
            "level": "bad",
            "segments": [
                {"t": b0["category"], "b": True},
                {"t": " 吃掉 "},
                {"t": f"{b0['spend_share_pct']}% 消耗", "b": True},
                {"t": "，回本仅 "},
                {"t": f"{b0['roi_pct']}%", "b": True, "tone": "bad"},
                {"t": f" · 次留 {b0['ret1_pct']}%，立即缩量"},
            ],
        })

    return {
        "kpi": {
            "count": len(rows),
            "spend": round(tot_spend, 2),
            "roles": int(round(tot_roles)),
            "role_cost": base_rc,
            "payers": int(round(tot_payers)),
            "pay_amt": round(tot_pay, 2),
            "pay_rate_pct": base_pr,
            "arpu": base_arpu,
            "ret1_pct": base_ret1,
            "ret3_pct": base_ret3,
            "roi_pct": base_roi,
        },
        "categories": categories,
        "highlights": highlights,
        "highlight_cards": highlight_cards,
    }


def build_batch_perf_dashboard(
    batch: Dict[str, Any],
    raw_rows: List[Dict[str, Any]],
    *,
    extra_records_by_did: Optional[Dict[str, Dict[str, Any]]] = None,
    filename: str = "",
    uploaded_at: str = "",
) -> Tuple[Dict[str, Any], Dict[str, Dict[str, Any]]]:
    """Cross-join uploaded UA campaign rows with workbench batch items + history records (AI plot summaries + thumbs + local video)."""
    items = batch.get("items") or []
    item_by_did: Dict[str, Dict[str, Any]] = {}
    batch_dids = set()
    for it in items:
        for cand_k in (it.get("design_id"), it.get("video_id"), it.get("material_id"), it.get("raw_query")):
            k = str(cand_k or "").strip()
            if k and re.fullmatch(r"\d{4,24}", k):
                batch_dids.add(k)
                if k not in item_by_did:
                    item_by_did[k] = it

    # Merge any extra analyzed history records (e.g. from sibling batches like 32-item green batch!) so their thumbs, local MP4, and AI plots also work!
    for k, rec_stub in (extra_records_by_did or {}).items():
        if k and k not in item_by_did:
            item_by_did[k] = rec_stub

    enriched_rows: List[Dict[str, Any]] = []
    matched_batch_dids = set()
    ai_watched_dids = set()
    for r in raw_rows:
        did = str(r.get("design_id") or "").strip()
        wb = item_by_did.get(did)
        if did in batch_dids:
            matched_batch_dids.add(did)
        if wb and (wb.get("plot_summary") or wb.get("record_id")):
            ai_watched_dids.add(did)
        eff_roles = _effective_roles(r)
        eff_spend = max(0.0, _safe_float(r.get("spend")))
        eff_rc = max(0.0, _safe_float(r.get("role_cost")))
        if eff_rc <= 0 and eff_roles > 0 and eff_spend > 0:
            eff_rc = round(eff_spend / eff_roles, 1)
        row_norm = {
            **r,
            "roles": eff_roles,
            "role_cost": eff_rc,
        }
        is_w, w_reason = detect_whale_outlier(row_norm)
        cat = classify_business_category(row_norm, wb)
        er = {
            **row_norm,
            "is_whale": is_w,
            "outlier_reason": w_reason,
            "business_tag": cat,
        }
        enriched_rows.append(er)

    whales = [r for r in enriched_rows if r["is_whale"]]
    non_whales = [r for r in enriched_rows if not r["is_whale"]]

    raw_spend = sum(r["spend"] for r in enriched_rows)
    raw_pay = sum(r["pay_amt"] for r in enriched_rows)
    w_spend = sum(r["spend"] for r in whales)
    w_pay = sum(r["pay_amt"] for r in whales)
    ai_spend = sum(r["spend"] for r in enriched_rows if r["design_id"] in ai_watched_dids)
    whale_summary = {
        "whale_count": len(whales),
        "whale_spend": round(w_spend, 2),
        "whale_spend_share_pct": round((w_spend / raw_spend * 100.0), 1) if raw_spend > 0 else 0.0,
        "whale_pay_amt": round(w_pay, 2),
        "whale_pay_share_pct": round((w_pay / raw_pay * 100.0), 1) if raw_pay > 0 else 0.0,
        "raw_roi_pct": round((raw_pay / raw_spend * 100.0), 1) if raw_spend > 0 else 0.0,
    }

    ex_view = _aggregate_view(non_whales or enriched_rows, item_by_did, is_ex_whale=True, whale_summary=whale_summary)
    raw_view = _aggregate_view(enriched_rows, item_by_did, is_ex_whale=False, whale_summary=whale_summary)

    def _to_alert_card(x: Dict[str, Any]) -> Dict[str, Any]:
        wb = item_by_did.get(x["design_id"]) or {}
        short_title = _clean_short_video_name(x["name"] or wb.get("title") or "", x["design_id"], max_len=12)
        return {
            "design_id": x["design_id"],
            "short_name": short_title,
            "name": x["name"] or wb.get("title") or x["design_id"],
            "business_tag": x["business_tag"],
            "spend": x["spend"],
            "roles": int(round(x["roles"])),
            "role_cost": x["role_cost"],
            "payers": int(round(x["payers"])),
            "pay_amt": x["pay_amt"],
            "pay_rate_pct": x["pay_rate_pct"],
            "arpu": x["arpu"],
            "ret1_pct": x["ret1_pct"],
            "ret3_pct": x["ret3_pct"],
            "roi_pct": x["roi_pct"],
            "is_whale": x["is_whale"],
            "outlier_reason": x["outlier_reason"],
            "item_id": wb.get("item_id") or "",
            "record_id": wb.get("record_id") or "",
            "thumb_url": wb.get("thumb_url") or "",
            "local_video_url": wb.get("local_video_url") or "",
            "video_url": x.get("video_url") or "",
            "plot_summary": wb.get("plot_summary") or "",
            "flow_preview": wb.get("flow_preview") or "",
        }

    whale_alerts = [_to_alert_card(x) for x in sorted(whales, key=lambda r: -r["pay_amt"])[:8]]
    pitfalls = [
        x for x in non_whales
        if x["spend"] >= 1500 and x["roi_pct"] < 18.0
    ]
    pitfall_alerts = [_to_alert_card(x) for x in sorted(pitfalls, key=lambda r: -r["spend"])[:6]]

    # Per-item compact metrics map to attach onto batch items for card badges & sorting
    item_metrics_map: Dict[str, Dict[str, Any]] = {}
    for x in enriched_rows:
        item_metrics_map[x["design_id"]] = {
            "spend": x["spend"],
            "roles": int(round(x["roles"])),
            "role_cost": x["role_cost"],
            "payers": int(round(x["payers"])),
            "pay_amt": x["pay_amt"],
            "pay_rate_pct": x["pay_rate_pct"],
            "arpu": x["arpu"],
            "ret1_pct": x["ret1_pct"],
            "ret3_pct": x["ret3_pct"],
            "roi_pct": x["roi_pct"],
            "is_whale": x["is_whale"],
            "outlier_reason": x["outlier_reason"],
            "business_tag": x["business_tag"],
            "video_url": x.get("video_url") or "",
        }

    has_ret3 = any(float(r.get("ret3_pct") or 0.0) > 0 for r in enriched_rows)
    dashboard = {
        "filename": filename or "投放数据表",
        "uploaded_at": uploaded_at or datetime.now().strftime("%Y-%m-%d %H:%M"),
        "total_rows": len(enriched_rows),
        "matched_items_count": len(matched_batch_dids),
        "ai_watched_count": len(ai_watched_dids),
        "ai_watched_spend_pct": round((ai_spend / raw_spend * 100.0), 1) if raw_spend > 0 else 0.0,
        "batch_total_count": len(items),
        "has_ret3": has_ret3,
        **whale_summary,
        "views": {
            "ex_whale": ex_view,
            "raw": raw_view,
        },
        "whale_alerts": whale_alerts,
        "pitfall_alerts": pitfall_alerts,
    }
    return dashboard, item_metrics_map
