from __future__ import annotations

import os
import queue
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional


class SingleTaskQueue:
    """Multi-worker concurrent task pool for Cloud Vision APIs (GPT + Gemini), with automatic GPU lock for Ollama."""

    def __init__(self, max_workers: Optional[int] = None) -> None:
        raw_w = max_workers if max_workers is not None else int(os.environ.get("XIANJIAN_WORKERS", "4") or "4")
        self._max_workers = max(1, min(8, raw_w))
        self._q: "queue.Queue[str]" = queue.Queue()
        self._lock = threading.Lock()
        self._ollama_gpu_lock = threading.Lock()
        self._jobs: Dict[str, Dict[str, Any]] = {}
        self._order: List[str] = []
        self._active_job_ids: List[str] = []
        self._runner: Optional[Callable[[Dict[str, Any], Callable[[int, str, Optional[Dict[str, Any]]], None]], Dict[str, Any]]] = None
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

    def _prune_finished_jobs_locked(self, max_jobs: int = 120) -> None:
        """Evict only finished (completed/failed) jobs when history exceeds max_jobs; NEVER evict queued/running jobs."""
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
        job = {
            "job_id": job_id,
            "status": "queued",
            "percent": 2,
            "stage": f"已进入 {self._max_workers} 路并发诊断池，正在分配通道…",
            "batch_current": 0,
            "batch_total": 0,
            "retry_count": 0,
            "created_ts": now,
            "started_ts": None,
            "finished_ts": None,
            "error": None,
            "record": None,
            "payload": payload,
        }
        with self._lock:
            self._jobs[job_id] = job
            self._order.append(job_id)
            self._prune_finished_jobs_locked(max_jobs=120)
        self._q.put(job_id)
        return self.get_public_state(job_id)

    def retry_job(self, old_job_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            old = self._jobs.get(old_job_id)
            if not old:
                return None
            payload = dict(old.get("payload") or {})
        return self.submit(payload)

    def get_queue_summary(self) -> Dict[str, Any]:
        with self._lock:
            queued = sum(1 for j in self._jobs.values() if j["status"] == "queued")
            running = len(self._active_job_ids)
            return {
                "running": running,
                "max_workers": self._max_workers,
                "queued": queued,
                "active_job_id": self._active_job_ids[0] if self._active_job_ids else None,
                "active_job_ids": list(self._active_job_ids),
            }

    def get_public_state(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return None
            ahead = 0
            if job["status"] == "queued":
                older_queued = 0
                for jid in self._order:
                    if jid == job_id:
                        break
                    other = self._jobs.get(jid)
                    if other and other["status"] == "queued":
                        older_queued += 1
                if len(self._active_job_ids) >= self._max_workers:
                    ahead = older_queued + 1
                else:
                    ahead = older_queued

            now = time.time()
            end_ts = job["finished_ts"] or now
            start_ref = job["started_ts"] or job["created_ts"]
            elapsed = round(max(0.0, end_ts - start_ref), 1)
            total_wait = round(max(0.0, end_ts - job["created_ts"]), 1)

            return {
                "job_id": job["job_id"],
                "status": job["status"],
                "queue_ahead": ahead,
                "percent": job["percent"],
                "stage": job["stage"],
                "batch_current": job["batch_current"],
                "batch_total": job["batch_total"],
                "retry_count": job["retry_count"],
                "elapsed_sec": elapsed,
                "total_sec": total_wait,
                "error": job["error"],
                "can_retry": job["status"] == "failed",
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

    def _loop(self) -> None:
        while True:
            job_id = self._q.get()
            with self._lock:
                job = self._jobs.get(job_id)
                if not job:
                    self._q.task_done()
                    continue
                if job_id not in self._active_job_ids:
                    self._active_job_ids.append(job_id)
                job["status"] = "processing"
                job["started_ts"] = time.time()
                job["percent"] = 5
                job["stage"] = "并发通道已接管，开始解析视频…"
                payload = dict(job["payload"])

            def _progress_cb(percent: int, stage: str, extra: Optional[Dict[str, Any]] = None) -> None:
                with self._lock:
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
            try:
                assert self._runner is not None
                if needs_gpu_serial:
                    with self._ollama_gpu_lock:
                        record = self._runner(payload, _progress_cb)
                else:
                    record = self._runner(payload, _progress_cb)
                with self._lock:
                    j = self._jobs.get(job_id)
                    if j:
                        j["status"] = "completed"
                        j["percent"] = 100
                        j["stage"] = "分析完成"
                        j["finished_ts"] = time.time()
                        j["record"] = record
            except Exception as exc:
                err_str = str(exc)
                with self._lock:
                    j = self._jobs.get(job_id)
                    if j:
                        j["status"] = "failed"
                        j["stage"] = f"分析失败：{err_str}"
                        j["error"] = err_str
                        j["finished_ts"] = time.time()
                if self._on_job_failed is not None:
                    try:
                        self._on_job_failed(payload, err_str)
                    except Exception:
                        pass
            finally:
                with self._lock:
                    if job_id in self._active_job_ids:
                        self._active_job_ids.remove(job_id)
                    self._prune_finished_jobs_locked(max_jobs=120)
                self._q.task_done()
