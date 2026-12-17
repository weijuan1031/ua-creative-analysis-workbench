"""Team annotations (comments & tags) + cross-batch performance metrics lookup for internal materials."""
from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .auth import can_edit_entity, can_view_entity, can_view_record, get_team_label, is_admin_user
from .batch_metrics import _effective_roles, _safe_float, detect_whale_outlier
from .db import db_get_record, db_list_batches, db_log_audit, db_write_tx, get_conn

ALLOWED_TAG_COLORS = {"blue", "green", "orange", "purple", "red", "teal", "gray"}

PRESET_MATERIAL_TAGS: List[Dict[str, str]] = [
    {"tag": "可复用钩子", "color": "blue"},
    {"tag": "前3秒吸睛", "color": "blue"},
    {"tag": "口播很强", "color": "purple"},
    {"tag": "转化好", "color": "green"},
    {"tag": "高消耗跑量", "color": "green"},
    {"tag": "适合翻拍", "color": "teal"},
    {"tag": "可换前贴", "color": "teal"},
    {"tag": "画面优质", "color": "blue"},
    {"tag": "痛点精准", "color": "purple"},
    {"tag": "待优化", "color": "orange"},
    {"tag": "大R慎参考", "color": "red"},
]


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def ensure_material_notes_tables() -> None:
    """Idempotently ensure material_tags and material_comments tables exist."""
    with db_write_tx() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS material_tags (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                record_id TEXT NOT NULL,
                tag TEXT NOT NULL,
                color TEXT NOT NULL DEFAULT 'blue',
                created_by_user_id TEXT NOT NULL DEFAULT '',
                created_by_name TEXT NOT NULL DEFAULT '',
                created_by_team TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                UNIQUE(record_id, tag)
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_mat_tags_rec ON material_tags(record_id)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS material_comments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                record_id TEXT NOT NULL,
                user_id TEXT NOT NULL DEFAULT '',
                user_name TEXT NOT NULL DEFAULT '',
                user_team TEXT NOT NULL DEFAULT '',
                content TEXT NOT NULL,
                tags_json TEXT NOT NULL DEFAULT '[]',
                timecode_sec REAL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_mat_comments_rec ON material_comments(record_id, created_at DESC)")


def _clean_tag_text(raw: Any) -> str:
    s = re.sub(r"[\r\n\t]+", " ", str(raw or "")).strip()
    s = re.sub(r"\s+", " ", s)
    if s.startswith("#"):
        s = s.lstrip("#").strip()
    return s[:24]


def _clean_tag_color(raw: Any, tag_text: str = "") -> str:
    c = str(raw or "").strip().lower()
    if c in ALLOWED_TAG_COLORS:
        return c
    for item in PRESET_MATERIAL_TAGS:
        if item["tag"] == tag_text:
            return item["color"]
    return "blue"


def _can_delete_annotation(user: Dict[str, Any], author_user_id: str, record: Optional[Dict[str, Any]]) -> bool:
    if not user:
        return False
    if is_admin_user(user):
        return True
    uid = str(user.get("id") or "")
    if uid and author_user_id and uid == author_user_id:
        return True
    if record and can_edit_entity(user, record):
        return True
    return False


def _row_to_tag_dict(
    row: Any,
    *,
    viewer_user: Optional[Dict[str, Any]] = None,
    record: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    team = str(row["created_by_team"] or "")
    author_uid = str(row["created_by_user_id"] or "")
    return {
        "id": int(row["id"]),
        "record_id": str(row["record_id"]),
        "tag": str(row["tag"]),
        "color": str(row["color"] or "blue"),
        "created_by_user_id": author_uid,
        "created_by_name": str(row["created_by_name"] or ""),
        "created_by_team": team,
        "created_by_team_label": get_team_label(team) if team else "",
        "created_at": str(row["created_at"] or ""),
        "can_delete": _can_delete_annotation(viewer_user or {}, author_uid, record) if viewer_user else False,
    }


def _row_to_comment_dict(
    row: Any,
    *,
    viewer_user: Optional[Dict[str, Any]] = None,
    record: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    team = str(row["user_team"] or "")
    author_uid = str(row["user_id"] or "")
    try:
        tags = json.loads(row["tags_json"] or "[]")
        if not isinstance(tags, list):
            tags = []
    except Exception:
        tags = []
    tc = row["timecode_sec"]
    return {
        "id": int(row["id"]),
        "record_id": str(row["record_id"]),
        "user_id": author_uid,
        "user_name": str(row["user_name"] or ""),
        "user_team": team,
        "user_team_label": get_team_label(team) if team else "",
        "content": str(row["content"] or ""),
        "tags": [str(t) for t in tags if str(t).strip()],
        "timecode_sec": round(float(tc), 1) if tc is not None else None,
        "created_at": str(row["created_at"] or ""),
        "updated_at": str(row["updated_at"] or ""),
        "can_delete": _can_delete_annotation(viewer_user or {}, author_uid, record) if viewer_user else False,
    }


def get_record_annotations(
    record_id: str,
    *,
    viewer_user: Optional[Dict[str, Any]] = None,
    record: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    ensure_material_notes_tables()
    conn = get_conn()
    tag_rows = conn.execute(
        "SELECT * FROM material_tags WHERE record_id = ? ORDER BY id ASC",
        (record_id,),
    ).fetchall()
    comment_rows = conn.execute(
        "SELECT * FROM material_comments WHERE record_id = ? ORDER BY id DESC LIMIT 100",
        (record_id,),
    ).fetchall()
    tags = [_row_to_tag_dict(r, viewer_user=viewer_user, record=record) for r in tag_rows]
    comments = [_row_to_comment_dict(r, viewer_user=viewer_user, record=record) for r in comment_rows]
    return {
        "record_id": record_id,
        "tags": tags,
        "comments": comments,
        "comment_count": len(comments),
        "latest_comment": comments[0] if comments else None,
        "preset_tags": PRESET_MATERIAL_TAGS,
    }


def get_annotations_summary_map(
    record_ids: Sequence[str],
    *,
    viewer_user: Optional[Dict[str, Any]] = None,
    records_by_id: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Dict[str, Any]]:
    clean_ids = sorted({str(rid or "").strip() for rid in record_ids if str(rid or "").strip()})
    if not clean_ids:
        return {}
    ensure_material_notes_tables()
    conn = get_conn()
    out: Dict[str, Dict[str, Any]] = {
        rid: {"tags": [], "comment_count": 0, "latest_comment": None, "recent_comments": []}
        for rid in clean_ids
    }
    rec_map = records_by_id or {}

    # Chunk IN queries safely under SQLite parameter limit
    chunk_size = 400
    for i in range(0, len(clean_ids), chunk_size):
        chunk = clean_ids[i : i + chunk_size]
        ph = ",".join("?" for _ in chunk)
        for r in conn.execute(
            f"SELECT * FROM material_tags WHERE record_id IN ({ph}) ORDER BY id ASC",
            chunk,
        ).fetchall():
            rid = str(r["record_id"])
            if rid in out:
                out[rid]["tags"].append(
                    _row_to_tag_dict(r, viewer_user=viewer_user, record=rec_map.get(rid))
                )
        for r in conn.execute(
            f"SELECT * FROM material_comments WHERE record_id IN ({ph}) ORDER BY id DESC",
            chunk,
        ).fetchall():
            rid = str(r["record_id"])
            if rid in out:
                out[rid]["comment_count"] += 1
                if len(out[rid]["recent_comments"]) < 3:
                    cd = _row_to_comment_dict(r, viewer_user=viewer_user, record=rec_map.get(rid))
                    out[rid]["recent_comments"].append(cd)
                    if out[rid]["latest_comment"] is None:
                        out[rid]["latest_comment"] = cd
    return out


def add_material_tag(
    record_id: str,
    tag_raw: str,
    color_raw: str,
    user: Dict[str, Any],
) -> Dict[str, Any]:
    ensure_material_notes_tables()
    tag = _clean_tag_text(tag_raw)
    if not tag:
        raise HTTPException(status_code=400, detail="标签内容不能为空")
    color = _clean_tag_color(color_raw, tag)
    now = _now_str()
    with db_write_tx() as conn:
        existing = conn.execute(
            "SELECT * FROM material_tags WHERE record_id = ? AND tag = ?",
            (record_id, tag),
        ).fetchone()
        if existing is None:
            conn.execute(
                """
                INSERT INTO material_tags (
                    record_id, tag, color,
                    created_by_user_id, created_by_name, created_by_team, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record_id,
                    tag,
                    color,
                    str(user.get("id") or ""),
                    str(user.get("display_name") or user.get("username") or ""),
                    str(user.get("team_group") or ""),
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM material_tags WHERE record_id = ? AND tag = ?",
                (record_id, tag),
            ).fetchone()
        else:
            row = existing
    db_log_audit(str(user.get("id") or ""), "add_material_tag", record_id, tag)
    return _row_to_tag_dict(row, viewer_user=user)


def delete_material_tag(
    record_id: str,
    tag_id: int,
    user: Dict[str, Any],
    record: Optional[Dict[str, Any]] = None,
) -> bool:
    ensure_material_notes_tables()
    conn = get_conn()
    row = conn.execute(
        "SELECT * FROM material_tags WHERE id = ? AND record_id = ?",
        (tag_id, record_id),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="未找到该标签")
    if not _can_delete_annotation(user, str(row["created_by_user_id"] or ""), record):
        raise HTTPException(status_code=403, detail="仅标签创建者、素材所有者或管理员可删除")
    with db_write_tx() as wconn:
        wconn.execute("DELETE FROM material_tags WHERE id = ? AND record_id = ?", (tag_id, record_id))
    db_log_audit(str(user.get("id") or ""), "delete_material_tag", record_id, str(row["tag"]))
    return True


def add_material_comment(
    record_id: str,
    content_raw: str,
    user: Dict[str, Any],
    *,
    tags: Optional[List[str]] = None,
    timecode_sec: Optional[float] = None,
) -> Dict[str, Any]:
    ensure_material_notes_tables()
    content = str(content_raw or "").strip()
    if not content:
        raise HTTPException(status_code=400, detail="评论内容不能为空")
    content = content[:1000]
    clean_tags: List[str] = []
    for t in tags or []:
        ct = _clean_tag_text(t)
        if ct and ct not in clean_tags:
            clean_tags.append(ct)
    tc_val: Optional[float] = None
    if timecode_sec is not None:
        try:
            f = float(timecode_sec)
            if 0.0 <= f <= 36000.0:
                tc_val = round(f, 1)
        except Exception:
            tc_val = None
    now = _now_str()
    uid = str(user.get("id") or "")
    uname = str(user.get("display_name") or user.get("username") or "")
    uteam = str(user.get("team_group") or "")
    with db_write_tx() as conn:
        cur = conn.execute(
            """
            INSERT INTO material_comments (
                record_id, user_id, user_name, user_team,
                content, tags_json, timecode_sec, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record_id,
                uid,
                uname,
                uteam,
                content,
                json.dumps(clean_tags, ensure_ascii=False),
                tc_val,
                now,
                now,
            ),
        )
        new_id = int(cur.lastrowid)
        for ct in clean_tags:
            conn.execute(
                """
                INSERT OR IGNORE INTO material_tags (
                    record_id, tag, color,
                    created_by_user_id, created_by_name, created_by_team, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (record_id, ct, _clean_tag_color("", ct), uid, uname, uteam, now),
            )
        row = conn.execute("SELECT * FROM material_comments WHERE id = ?", (new_id,)).fetchone()
    db_log_audit(uid, "add_material_comment", record_id, content[:80])
    return _row_to_comment_dict(row, viewer_user=user)


def delete_material_comment(
    record_id: str,
    comment_id: int,
    user: Dict[str, Any],
    record: Optional[Dict[str, Any]] = None,
) -> bool:
    ensure_material_notes_tables()
    conn = get_conn()
    row = conn.execute(
        "SELECT * FROM material_comments WHERE id = ? AND record_id = ?",
        (comment_id, record_id),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="未找到该评论")
    if not _can_delete_annotation(user, str(row["user_id"] or ""), record):
        raise HTTPException(status_code=403, detail="仅评论作者、素材所有者或管理员可删除")
    with db_write_tx() as wconn:
        wconn.execute("DELETE FROM material_comments WHERE id = ? AND record_id = ?", (comment_id, record_id))
    db_log_audit(str(user.get("id") or ""), "delete_material_comment", record_id, str(comment_id))
    return True


def _normalize_perf_row(
    row: Dict[str, Any],
    *,
    source_batch_id: str = "",
    source_batch_name: str = "",
    source_file: str = "",
    uploaded_at: str = "",
    is_fallback: bool = True,
) -> Dict[str, Any]:
    eff_roles = _effective_roles(row)
    eff_spend = max(0.0, _safe_float(row.get("spend")))
    eff_rc = max(0.0, _safe_float(row.get("role_cost")))
    if eff_rc <= 0 and eff_roles > 0 and eff_spend > 0:
        eff_rc = round(eff_spend / eff_roles, 1)
    row_norm = {
        **row,
        "roles": eff_roles,
        "role_cost": eff_rc,
    }
    is_w, w_reason = detect_whale_outlier(row_norm)
    return {
        "spend": round(eff_spend, 2),
        "roles": int(round(eff_roles)),
        "role_cost": round(eff_rc, 1),
        "payers": int(round(max(0.0, _safe_float(row.get("payers"))))),
        "pay_amt": round(max(0.0, _safe_float(row.get("pay_amt"))), 2),
        "pay_rate_pct": round(max(0.0, _safe_float(row.get("pay_rate_pct"))), 2),
        "arpu": round(max(0.0, _safe_float(row.get("arpu"))), 1),
        "ret1_pct": round(max(0.0, _safe_float(row.get("ret1_pct"))), 2),
        "ret3_pct": round(max(0.0, _safe_float(row.get("ret3_pct"))), 2),
        "ret7_pct": round(max(0.0, _safe_float(row.get("ret7_pct"))), 2),
        "roi_pct": round(max(0.0, _safe_float(row.get("roi_pct"))), 2),
        "is_whale": bool(row.get("is_whale")) if "is_whale" in row else bool(is_w),
        "outlier_reason": str(row.get("outlier_reason") or w_reason or ""),
        "video_url": str(row.get("video_url") or ""),
        "metrics_source_batch_id": source_batch_id,
        "metrics_source_batch": source_batch_name,
        "metrics_source_file": source_file,
        "metrics_uploaded_at": uploaded_at,
        "is_fallback_metrics": is_fallback,
    }


def build_visible_perf_lookup(
    viewer_user: Optional[Dict[str, Any]],
    *,
    allow_admin_audit: bool = False,
    exclude_batch_id: str = "",
) -> Dict[str, Dict[str, Any]]:
    """Build a design_id -> latest normalized perf_metrics map across all metrics tables the viewer can see."""
    conn = get_conn()
    store_rows = conn.execute(
        "SELECT batch_id, filename, uploaded_at, rows_json FROM batch_metrics_store ORDER BY uploaded_at DESC"
    ).fetchall()
    if not store_rows:
        return {}
    batches = {str(b.get("id") or ""): b for b in db_list_batches()}
    by_did: Dict[str, Dict[str, Any]] = {}
    for sr in store_rows:
        bid = str(sr["batch_id"] or "")
        if not bid or (exclude_batch_id and bid == exclude_batch_id):
            continue
        b = batches.get(bid)
        if not b:
            continue
        if viewer_user is not None and not can_view_entity(viewer_user, b, allow_admin_audit=allow_admin_audit):
            continue
        try:
            rows = json.loads(sr["rows_json"] or "[]")
        except Exception:
            rows = []
        if not isinstance(rows, list):
            continue
        bname = str(b.get("name") or "")
        fname = str(sr["filename"] or "")
        uat = str(sr["uploaded_at"] or "")
        for r in rows:
            if not isinstance(r, dict):
                continue
            did = str(r.get("design_id") or "").strip()
            if not did or did in by_did:
                continue
            by_did[did] = _normalize_perf_row(
                r,
                source_batch_id=bid,
                source_batch_name=bname,
                source_file=fname,
                uploaded_at=uat,
                is_fallback=True,
            )
    return by_did


def match_perf_from_lookup(
    entity: Dict[str, Any],
    lookup: Dict[str, Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    if not lookup or not isinstance(entity, dict):
        return None
    for ck in (entity.get("design_id"), entity.get("material_id"), entity.get("video_id"), entity.get("raw_query")):
        ck_s = str(ck or "").strip()
        if ck_s and ck_s in lookup:
            return lookup[ck_s]
    return None


def enrich_batch_items_with_notes_and_fallback_perf(
    public_items: List[Dict[str, Any]],
    *,
    batch_id: str,
    viewer_user: Optional[Dict[str, Any]],
    allow_admin_audit: bool = False,
    records_by_id: Optional[Dict[str, Dict[str, Any]]] = None,
) -> None:
    """Attach annotations summary to every batch item (strictly no cross-batch fallback metrics)."""
    rec_ids = [str(it.get("record_id") or "").strip() for it in public_items if it.get("record_id") and not it.get("restricted")]
    notes_map = get_annotations_summary_map(rec_ids, viewer_user=viewer_user, records_by_id=records_by_id)
    for it in public_items:
        if it.get("restricted"):
            continue
        rid = str(it.get("record_id") or "").strip()
        if rid and rid in notes_map:
            it["annotations"] = notes_map[rid]
        else:
            it["annotations"] = {"tags": [], "comment_count": 0, "latest_comment": None, "recent_comments": []}


class MaterialTagCreatePayload(BaseModel):
    tag: str = Field(..., min_length=1, max_length=32)
    color: str = Field(default="blue", max_length=16)


class MaterialCommentCreatePayload(BaseModel):
    content: str = Field(..., min_length=1, max_length=1200)
    tags: List[str] = Field(default_factory=list)
    timecode_sec: Optional[float] = None


class BatchAnnotationsQueryPayload(BaseModel):
    record_ids: List[str] = Field(default_factory=list)


def register_material_notes_routes(
    app: FastAPI,
    *,
    require_user_fn: Callable[[Request], Dict[str, Any]],
    get_batch_granted_ids_fn: Callable[[Dict[str, Any]], Set[str]],
) -> None:
    """Mount REST endpoints for internal material tags and comments onto the FastAPI app."""
    ensure_material_notes_tables()

    def _require_viewable_record(request: Request, record_id: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        user = require_user_fn(request)
        rec = db_get_record(record_id)
        if not rec:
            raise HTTPException(status_code=404, detail="未找到该素材记录")
        granted = get_batch_granted_ids_fn(user)
        if not can_view_record(user, rec, batch_granted_ids=granted, allow_admin_audit=True):
            raise HTTPException(status_code=403, detail="无权限访问该素材的评论与标签")
        return user, rec

    @app.get("/api/records/{record_id}/annotations")
    def api_get_record_annotations(record_id: str, request: Request) -> JSONResponse:
        user, rec = _require_viewable_record(request, record_id)
        data = get_record_annotations(record_id, viewer_user=user, record=rec)
        return JSONResponse({"ok": True, **data})

    @app.post("/api/records/annotations/batch")
    def api_batch_get_annotations(payload: BatchAnnotationsQueryPayload, request: Request) -> JSONResponse:
        user = require_user_fn(request)
        granted = get_batch_granted_ids_fn(user)
        allowed_ids: List[str] = []
        rec_map: Dict[str, Dict[str, Any]] = {}
        for rid in (payload.record_ids or [])[:200]:
            rid_s = str(rid or "").strip()
            if not rid_s or rid_s in rec_map:
                continue
            rec = db_get_record(rid_s)
            if rec and can_view_record(user, rec, batch_granted_ids=granted, allow_admin_audit=True):
                allowed_ids.append(rid_s)
                rec_map[rid_s] = rec
        summary_map = get_annotations_summary_map(allowed_ids, viewer_user=user, records_by_id=rec_map)
        return JSONResponse({"ok": True, "items": summary_map, "preset_tags": PRESET_MATERIAL_TAGS})

    @app.post("/api/records/{record_id}/tags")
    def api_add_material_tag(record_id: str, payload: MaterialTagCreatePayload, request: Request) -> JSONResponse:
        user, rec = _require_viewable_record(request, record_id)
        tag_obj = add_material_tag(record_id, payload.tag, payload.color, user)
        full = get_record_annotations(record_id, viewer_user=user, record=rec)
        return JSONResponse({"ok": True, "tag": tag_obj, **full})

    @app.delete("/api/records/{record_id}/tags/{tag_id}")
    def api_delete_material_tag(record_id: str, tag_id: int, request: Request) -> JSONResponse:
        user, rec = _require_viewable_record(request, record_id)
        delete_material_tag(record_id, tag_id, user, record=rec)
        full = get_record_annotations(record_id, viewer_user=user, record=rec)
        return JSONResponse({"ok": True, **full})

    @app.post("/api/records/{record_id}/comments")
    def api_add_material_comment(record_id: str, payload: MaterialCommentCreatePayload, request: Request) -> JSONResponse:
        user, rec = _require_viewable_record(request, record_id)
        comment_obj = add_material_comment(
            record_id,
            payload.content,
            user,
            tags=payload.tags,
            timecode_sec=payload.timecode_sec,
        )
        full = get_record_annotations(record_id, viewer_user=user, record=rec)
        return JSONResponse({"ok": True, "comment": comment_obj, **full})

    @app.delete("/api/records/{record_id}/comments/{comment_id}")
    def api_delete_material_comment(record_id: str, comment_id: int, request: Request) -> JSONResponse:
        user, rec = _require_viewable_record(request, record_id)
        delete_material_comment(record_id, comment_id, user, record=rec)
        full = get_record_annotations(record_id, viewer_user=user, record=rec)
        return JSONResponse({"ok": True, **full})
