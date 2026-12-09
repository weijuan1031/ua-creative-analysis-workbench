"""40-User Fair Priority Round-Robin Task Queue with Non-Blocking In-Flight Coalescing.

Design goals for 40 concurrent creative/UA colleagues:
1. Fast Lane Priority: Single-video diagnostics (priority=0) jump ahead of bulk batch jobs (priority=1).
2. Per-User Fair Round-Robin: Within each priority tier, users alternate 1-for-1 so one person submitting
   50 videos NEVER starves colleagues submitting 1-5 videos.
3. Non-Blocking In-Flight Coalescing: If multiple colleagues submit the exact same verified SHA256 asset
   concurrently (non-private), only the leader hits Gemini API while followers park in-memory WITHOUT
   occupying any worker thread! When the leader completes with an AI-powered record, followers re-enter
   fast lane to clone isolated records in milliseconds. On leader failure (or non-AI fallback), only ONE
   successor is promoted to avoid thundering-herd retries.
4. Dynamic Worker Concurrency: Defaults to 6 workers (XIANJIAN_WORKERS, range 1..12) with GPU lock for Ollama.
5. Strictly Scoped Job Visibility: Unauthenticated/global summary NEVER leaks active job IDs, and
   get_active_local_media_names() protects in-flight uploads from retention/orphan deletion.
"""
from __future__ import annotations

import logging
import math
import os
import threading
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Set, Tuple


def _is_coalesceable_record(record: Any) -> bool:
    """Only PUBLIC, automated AI-powered records may be coalesced across users; never propagate private/team/manual/fallback records."""
    if not isinstance(record, dict):
        return False
    if str(record.get("visibility") or "").strip().lower() != "public":
        return False
    rep = record.get("report")
    if not isinstance(rep, dict):
        return False
    if rep.get("ai_powered") is not True:
        return False
    if str(rep.get("analysis_source") or "") not in ("gemini_api", "codex_api", "remote_ollama"):
        return False
    segs = rep.get("segments")
    if not isinstance(segs, list) or len(segs) == 0:
        return False
    return True


class SingleTaskQueue:
    """Fair multi-user concurrent task pool (keeps class name SingleTaskQueue for full backward compatibility)."""

    def __init__(self, max_workers: Optional[int] = None) -> None:
        raw_w = max_workers if max_workers is not None else int(os.environ.get("XIANJIAN_WORKERS", "6") or "6")
        self._max_workers = max(1, min(12, raw_w))
        self._cond = threading.Condition()
        self._ollama_gpu_lock = threading.Lock()

        self._jobs: Dict[str, Dict[str, Any]] = {}
        self._order: List[str] = []
        self._active_job_ids: List[str] = []

        # Fair round-robin queues per priority tier (0 = single fast lane / coalesced clone, 1 = bulk batch)
        self._rr_users: Dict[int, Deque[str]] = {0: deque(), 1: deque()}
        self._user_queues: Dict[Tuple[int, str], Deque[str]] = {}

        # Non-blocking in-flight deduplication:
        # dedup_key -> {"leader_job_id": str, "followers": List[str], "promotions": int}
        self._inflight_dedup: Dict[str, Dict[str, Any]] = {}

        self._runner: Optional[
            Callable[[Dict[str, Any], Callable[[int, str, Optional[Dict[str, Any]]], None]], Dict[str, Any]]
        ] = None
        self._on_job_failed: Optional[Callable[[Dict[str, Any], str], None]] = None
        self._workers: List[threading.Thread] = [
            threading.Thread(target=self._loop, daemon=True, name=f"workbench-worker-{i + 1}")
            for i in range(self._max_workers)
        ]
        self._started = False

    def start(
        self,
        runner: Callable[[Dict[str, Any], Callable[[int, str, Optional[Dict[str, Any]]], None]], Dict[str, Any]],
        on_job_failed: Optional[Callable[[Dict[str, Any], str], None]] = None,
    ) -> None:
        self._runner = runner
        self._on_job_failed = on_job_failed
        if not self._started:
            self._started = True
            for w in self._workers:
                w.start()

    def _enqueue_fair_locked(self, job_id: str, priority: int, owner_key: str) -> None:
        prio = 0 if int(priority) <= 0 else 1
        bucket_key = (prio, owner_key)
        q = self._user_queues.get(bucket_key)
        if q is None:
            q = deque()
            self._user_queues[bucket_key] = q
        if not q:
            self._rr_users[prio].append(owner_key)
        q.append(job_id)

    def _pop_next_fair_locked(self) -> Optional[str]:
        for prio in (0, 1):
            rr = self._rr_users[prio]
            while rr:
                owner_key = rr.popleft()
                bucket_key = (prio, owner_key)
                q = self._user_queues.get(bucket_key)
                if not q:
                    self._user_queues.pop(bucket_key, None)
                    continue
                job_id = q.popleft()
                if q:
                    rr.append(owner_key)
                else:
                    self._user_queues.pop(bucket_key, None)
                job = self._jobs.get(job_id)
                if job and job.get("status") == "queued":
                    return job_id
        return None

    def _prune_finished_jobs_locked(self, max_jobs: int = 400) -> None:
        """Evict only finished (completed/failed) jobs when history exceeds max_jobs; NEVER evict active/waiting."""
        if len(self._order) <= max_jobs:
            return
        to_remove = len(self._order) - max_jobs
        active_set = set(self._active_job_ids)
        new_order: List[str] = []
        removed = 0
        for jid in self._order:
            job = self._jobs.get(jid)
            is_finished = job is None or (
                jid not in active_set
                and job.get("status") in ("completed", "failed")
            )
            if removed < to_remove and is_finished:
                self._jobs.pop(jid, None)
                removed += 1
            else:
                new_order.append(jid)
        self._order = new_order

    def submit(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        job_id = "job_" + uuid.uuid4().hex[:10]
        now = time.time()
        owner_id = str(payload.get("owner_user_id") or "").strip() or "_anon_"
        priority = 0 if not str(payload.get("batch_id") or "").strip() else 1
        dedup_key = str(payload.get("dedup_key") or "").strip()

        job = {
            "job_id": job_id,
            "owner_user_id": owner_id,
            "priority": priority,
            "dedup_key": dedup_key,
            "status": "queued",
            "percent": 2,
            "stage": f"已进入 {self._max_workers} 路公平并发池，等待分配通道…",
            "batch_current": 0,
            "batch_total": 0,
            "retry_count": 0,
            "created_ts": now,
            "started_ts": None,
            "finished_ts": None,
            "error": None,
            "record": None,
            "payload": dict(payload),
        }
        with self._cond:
            self._jobs[job_id] = job
            self._order.append(job_id)
            self._enqueue_fair_locked(job_id, priority, owner_id)
            self._prune_finished_jobs_locked(max_jobs=400)
            self._cond.notify()
        return self.get_public_state(job_id) or {"job_id": job_id, "status": "queued"}

    def retry_job(self, old_job_id: str) -> Optional[Dict[str, Any]]:
        with self._cond:
            old = self._jobs.get(old_job_id)
            if not old:
                return None
            payload = dict(old.get("payload") or {})
            payload.pop("_coalesced_source_record", None)
        return self.submit(payload)

    def get_job_owner(self, job_id: str) -> Optional[str]:
        with self._cond:
            job = self._jobs.get(job_id)
            if not job:
                return None
            return str(job.get("owner_user_id") or "")

    def get_job_meta(self, job_id: str) -> Optional[Dict[str, Any]]:
        """Return lightweight ownership/batch metadata for authorization checks (e.g. bind_batch_item)."""
        with self._cond:
            job = self._jobs.get(job_id)
            if not job:
                return None
            payload = job.get("payload") or {}
            return {
                "job_id": job["job_id"],
                "owner_user_id": str(job.get("owner_user_id") or ""),
                "submitted_by_user_id": str(payload.get("submitted_by_user_id") or ""),
                "batch_id": str(payload.get("batch_id") or "").strip(),
                "status": str(job.get("status") or ""),
            }

    def get_active_local_media_names(self) -> Set[str]:
        """Return basenames of all local upload MP4s referenced by queued/running/waiting/failed jobs."""
        names: Set[str] = set()
        with self._cond:
            for job in self._jobs.values():
                if job.get("status") not in ("queued", "processing", "waiting_coalesce", "failed"):
                    continue
                payload = job.get("payload") or {}
                for k in ("local_media_path", "cached_local_file"):
                    raw_p = str(payload.get(k) or "").strip()
                    if raw_p:
                        bn = Path(raw_p).name
                        if bn:
                            names.add(bn)
        return names

    def get_queue_summary(self, *, owner_user_id: Optional[str] = None) -> Dict[str, Any]:
        with self._cond:
            queued_jobs = [j for j in self._jobs.values() if j["status"] in ("queued", "waiting_coalesce")]
            running_jobs = [self._jobs[jid] for jid in self._active_job_ids if jid in self._jobs]
            active_users = {
                str(j.get("owner_user_id") or "")
                for j in (queued_jobs + running_jobs)
                if j.get("owner_user_id") and j.get("owner_user_id") != "_anon_"
            }
            out: Dict[str, Any] = {
                "running": len(running_jobs),
                "max_workers": self._max_workers,
                "queued": len(queued_jobs),
                "active_users_count": len(active_users),
                "active_job_id": None,
                "active_job_ids": [],
            }
            # SECURITY (P0-1): NEVER expose global active job IDs when caller is unauthenticated!
            if owner_user_id:
                mine_active = [
                    j["job_id"]
                    for j in running_jobs + queued_jobs
                    if str(j.get("owner_user_id") or "") == owner_user_id
                ]
                out["my_running"] = sum(
                    1 for j in running_jobs if str(j.get("owner_user_id") or "") == owner_user_id
                )
                out["my_queued"] = sum(
                    1 for j in queued_jobs if str(j.get("owner_user_id") or "") == owner_user_id
                )
                out["active_job_id"] = mine_active[0] if mine_active else None
                out["active_job_ids"] = mine_active
            return out

    def _estimate_ahead_locked(self, target_job: Dict[str, Any]) -> int:
        if target_job["status"] != "queued":
            return 0
        t_prio = int(target_job.get("priority", 1))
        t_owner = str(target_job.get("owner_user_id") or "_anon_")
        t_id = target_job["job_id"]
        ahead = 0
        for prio in range(0, t_prio):
            for (p, _), q in self._user_queues.items():
                if p == prio:
                    ahead += len(q)
        own_q = self._user_queues.get((t_prio, t_owner))
        my_pos_in_own = 0
        if own_q:
            for idx, jid in enumerate(own_q):
                if jid == t_id:
                    my_pos_in_own = idx
                    break
        for (p, owner), q in self._user_queues.items():
            if p != t_prio:
                continue
            if owner == t_owner:
                ahead += my_pos_in_own
            else:
                ahead += min(len(q), my_pos_in_own + 1)
        return ahead

    def get_public_state(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._cond:
            job = self._jobs.get(job_id)
            if not job:
                return None
            raw_status = str(job["status"])
            public_status = "processing" if raw_status == "waiting_coalesce" else raw_status
            ahead = self._estimate_ahead_locked(job)
            eta_sec = 0
            if raw_status == "queued":
                waves = max(1, math.ceil((ahead + 1) / max(1, self._max_workers)))
                eta_sec = waves * 16

            now = time.time()
            end_ts = job["finished_ts"] or now
            start_ref = job["started_ts"] or job["created_ts"]
            elapsed = round(max(0.0, end_ts - start_ref), 1)
            total_wait = round(max(0.0, end_ts - job["created_ts"]), 1)

            return {
                "job_id": job["job_id"],
                "owner_user_id": job["owner_user_id"],
                "priority": job["priority"],
                "status": public_status,
                "queue_ahead": ahead,
                "eta_sec": eta_sec,
                "percent": job["percent"],
                "stage": job["stage"],
                "batch_current": job["batch_current"],
                "batch_total": job["batch_total"],
                "retry_count": job["retry_count"],
                "elapsed_sec": elapsed,
                "total_sec": total_wait,
                "error": job["error"],
                "can_retry": raw_status == "failed",
                "record": job["record"],
            }

    def wait_for_result(self, job_id: str, timeout: float = 300.0) -> Optional[Dict[str, Any]]:
        deadline = time.time() + timeout
        while time.time() < deadline:
            st = self.get_public_state(job_id)
            if not st or st["status"] in ("completed", "failed"):
                return st
            time.sleep(0.35)
        return self.get_public_state(job_id)

    def _release_followers_after_leader_locked(
        self,
        dedup_key: str,
        leader_slot: Dict[str, Any],
        *,
        coalesce_record: Optional[Dict[str, Any]],
    ) -> None:
        """Hand off parked followers without blocking any worker thread.

        - If leader produced a valid AI-powered record, wake all followers into priority=0 fast lane with
          `_coalesced_source_record` so they clone isolated records in milliseconds.
        - Otherwise (failure or non-AI fallback), promote ONLY ONE successor as the new leader (preventing
          thundering-herd duplicate Gemini calls) while keeping remaining followers parked on the new leader.
        """
        followers: List[str] = [fid for fid in leader_slot.get("followers", []) if fid in self._jobs]
        leader_slot["followers"] = []

        if coalesce_record is not None:
            if self._inflight_dedup.get(dedup_key) is leader_slot:
                self._inflight_dedup.pop(dedup_key, None)
            for fid in followers:
                fjob = self._jobs.get(fid)
                if not fjob or fjob.get("status") != "waiting_coalesce":
                    continue
                fjob["payload"]["_coalesced_source_record"] = coalesce_record
                fjob["status"] = "queued"
                fjob["percent"] = 85
                fjob["stage"] = "主任务已完成，正在极速生成隔离副本…"
                self._enqueue_fair_locked(fid, 0, str(fjob.get("owner_user_id") or "_anon_"))
            if followers:
                self._cond.notify_all()
            return

        # Leader failed or returned non-AI fallback: promote at most ONE successor as next leader
        promotions = int(leader_slot.get("promotions", 0))
        if followers and promotions < 3:
            next_leader = followers[0]
            rest = followers[1:]
            next_job = self._jobs.get(next_leader)
            if next_job and next_job.get("status") == "waiting_coalesce":
                leader_slot["leader_job_id"] = next_leader
                leader_slot["followers"] = rest
                leader_slot["promotions"] = promotions + 1
                next_job["status"] = "queued"
                next_job["percent"] = 8
                next_job["stage"] = "前序同素材任务未产出完整 AI 报告，正在自动接棒独立分析…"
                self._enqueue_fair_locked(
                    next_leader,
                    int(next_job.get("priority", 1)),
                    str(next_job.get("owner_user_id") or "_anon_"),
                )
                self._cond.notify()
                return

        # No followers left or max promotions reached: clear slot and release any remaining followers individually
        if self._inflight_dedup.get(dedup_key) is leader_slot:
            self._inflight_dedup.pop(dedup_key, None)
        for fid in followers:
            fjob = self._jobs.get(fid)
            if not fjob or fjob.get("status") != "waiting_coalesce":
                continue
            fjob["dedup_key"] = ""
            fjob["payload"].pop("dedup_key", None)
            fjob["status"] = "queued"
            fjob["percent"] = 6
            fjob["stage"] = "改为独立通道重新分析…"
            self._enqueue_fair_locked(
                fid,
                int(fjob.get("priority", 1)),
                str(fjob.get("owner_user_id") or "_anon_"),
            )
        if followers:
            self._cond.notify_all()

    def _loop(self) -> None:
        while True:
            leader_slot: Optional[Dict[str, Any]] = None
            is_leader = False
            dedup_key = ""
            with self._cond:
                job_id = self._pop_next_fair_locked()
                while job_id is None:
                    self._cond.wait(timeout=1.0)
                    job_id = self._pop_next_fair_locked()

                job = self._jobs.get(job_id)
                if not job:
                    continue

                payload = dict(job["payload"])
                dedup_key = str(job.get("dedup_key") or "").strip()

                # Non-blocking coalescing: if another worker is already leading this exact dedup_key,
                # park this follower in memory and IMMEDIATELY free this worker thread for other colleagues!
                if dedup_key and not payload.get("_coalesced_source_record"):
                    existing_slot = self._inflight_dedup.get(dedup_key)
                    if existing_slot is not None:
                        if existing_slot.get("leader_job_id") == job_id:
                            # Promoted successor taking over leadership!
                            leader_slot = existing_slot
                            is_leader = True
                        else:
                            job["status"] = "waiting_coalesce"
                            job["started_ts"] = job.get("started_ts") or time.time()
                            job["percent"] = 25
                            job["stage"] = "检测到同一素材正在分析，已进入免占通道合并等待…"
                            if job_id not in existing_slot["followers"]:
                                existing_slot["followers"].append(job_id)
                            continue
                    else:
                        leader_slot = {
                            "leader_job_id": job_id,
                            "followers": [],
                            "promotions": 0,
                        }
                        self._inflight_dedup[dedup_key] = leader_slot
                        is_leader = True

                if job_id not in self._active_job_ids:
                    self._active_job_ids.append(job_id)
                job["status"] = "processing"
                job["started_ts"] = job.get("started_ts") or time.time()
                job["percent"] = max(5, int(job.get("percent") or 5))
                if not payload.get("_coalesced_source_record"):
                    job["stage"] = "并发通道已接管，开始解析视频…"

            def _progress_cb(percent: int, stage: str, extra: Optional[Dict[str, Any]] = None) -> None:
                with self._cond:
                    j = self._jobs.get(job_id)
                    if not j:
                        return
                    j["percent"] = max(j["percent"], min(99, int(percent)))
                    j["stage"] = stage
                    if extra:
                        if "batch_current" in extra:
                            j["batch_current"] = extra["batch_current"]
                        if "batch_total" in extra:
                            j["batch_total"] = extra["batch_total"]
                        if "retry_count" in extra:
                            j["retry_count"] = extra["retry_count"]

            needs_gpu_serial = bool(
                payload.get("require_ollama") or str(payload.get("engine_override") or "") == "remote_ollama"
            )
            coalesce_out: Optional[Dict[str, Any]] = None
            try:
                assert self._runner is not None
                if needs_gpu_serial:
                    with self._ollama_gpu_lock:
                        record = self._runner(payload, _progress_cb)
                else:
                    record = self._runner(payload, _progress_cb)
                if is_leader and _is_coalesceable_record(record):
                    coalesce_out = record
                with self._cond:
                    j = self._jobs.get(job_id)
                    if j:
                        j["status"] = "completed"
                        j["percent"] = 100
                        j["stage"] = "分析完成"
                        j["finished_ts"] = time.time()
                        j["record"] = record
            except Exception as exc:
                err_str = str(exc)
                with self._cond:
                    j = self._jobs.get(job_id)
                    if j:
                        j["status"] = "failed"
                        j["stage"] = f"分析失败：{err_str}"
                        j["error"] = err_str
                        j["finished_ts"] = time.time()
                if self._on_job_failed is not None:
                    try:
                        self._on_job_failed(payload, err_str)
                    except Exception as cb_exc:
                        logging.getLogger("xianjian.queue").warning("on_job_failed callback error for %s: %s", job_id, cb_exc)
            finally:
                with self._cond:
                    if is_leader and leader_slot is not None and dedup_key:
                        self._release_followers_after_leader_locked(
                            dedup_key,
                            leader_slot,
                            coalesce_record=coalesce_out,
                        )
                    if job_id in self._active_job_ids:
                        self._active_job_ids.remove(job_id)
                    self._prune_finished_jobs_locked(max_jobs=400)
