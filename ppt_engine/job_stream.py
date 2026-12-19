"""Granular SSE Job Event Bus with persistence, refresh recovery & failed-page retry."""
from __future__ import annotations

import asyncio
import json
import threading
import time
import uuid
from pathlib import Path
from typing import Any, AsyncIterator, Optional

from .models_v2 import JobProgressEvent, JobStage
from .storage import _atomic_write_text


class JobEventBus:
    """Thread-safe & asyncio-friendly job tracker powering both polling and SSE."""

    def __init__(self, state_file: Optional[Path] = None) -> None:
        self._lock = threading.RLock()
        self._jobs: dict[str, JobProgressEvent] = {}
        self._subscribers: dict[str, list[tuple[asyncio.AbstractEventLoop, asyncio.Queue]]] = {}
        self._state_file = state_file
        if self._state_file and self._state_file.exists():
            self._load_persisted()

    def _load_persisted(self) -> None:
        try:
            raw = json.loads(self._state_file.read_text(encoding="utf-8"))
            for jid, payload in raw.items():
                evt = JobProgressEvent.model_validate(payload)
                if evt.status in ("queued", "running"):
                    evt.status = "failed"
                    evt.error = "服务重启导致任务中断，请点击「仅重试失败页」继续。"
                self._jobs[jid] = evt
        except Exception:
            pass

    def _prune_memory(self, max_keep: int = 100) -> None:
        if len(self._jobs) <= max_keep:
            return
        keep_ids = {
            j.job_id
            for j in sorted(
                self._jobs.values(),
                key=lambda x: (1 if x.status in ("queued", "running") else 0, x.timestamp),
                reverse=True,
            )[:max_keep]
        }
        self._jobs = {k: v for k, v in self._jobs.items() if k in keep_ids}

    def _compact_for_persist(self, evt: JobProgressEvent) -> dict[str, Any]:
        """Strip oversized full project snapshots before persisting to jobs_state.json."""
        data = evt.model_dump()
        res = data.get("result")
        if isinstance(res, dict) and "project" in res:
            data["result"] = {k: v for k, v in res.items() if k != "project"}
        return data

    def _persist(self) -> None:
        if not self._state_file:
            return
        self._prune_memory(100)
        recent = sorted(self._jobs.values(), key=lambda j: j.timestamp, reverse=True)[:100]
        payload = {j.job_id: self._compact_for_persist(j) for j in recent}
        _atomic_write_text(self._state_file, json.dumps(payload, ensure_ascii=False), mode=0o600)

    def create_job(self, kind: str, project_id: str, total: int = 0, message: str = "任务已入队") -> JobProgressEvent:
        jid = f"job_{uuid.uuid4().hex[:10]}"
        evt = JobProgressEvent(
            job_id=jid,
            project_id=project_id,
            kind=kind,
            status="queued",
            stage="queued",
            done=0,
            total=total,
            message=message,
        )
        with self._lock:
            self._jobs[jid] = evt
            self._persist()
        return evt

    def publish(
        self,
        job_id: str,
        *,
        status: Optional[str] = None,
        stage: Optional[JobStage] = None,
        done: Optional[int] = None,
        total: Optional[int] = None,
        page_id: Optional[str] = None,
        page_num: Optional[int] = None,
        message: Optional[str] = None,
        failed_page_id: Optional[str] = None,
        failed_page_ids: Optional[list[str]] = None,
        result: Optional[dict[str, Any]] = None,
        error: Optional[str] = None,
        persist: bool = True,
    ) -> JobProgressEvent:
        with self._lock:
            cur = self._jobs[job_id]
            failed_list = list(cur.failed_page_ids)
            if failed_page_id and failed_page_id not in failed_list:
                failed_list.append(failed_page_id)
            if failed_page_ids:
                for fid in failed_page_ids:
                    if fid and fid not in failed_list:
                        failed_list.append(fid)

            nxt = cur.model_copy(
                update={
                    "status": status or cur.status,
                    "stage": stage or cur.stage,
                    "done": cur.done if done is None else done,
                    "total": cur.total if total is None else total,
                    "page_id": page_id if page_id is not None else cur.page_id,
                    "page_num": page_num if page_num is not None else cur.page_num,
                    "message": cur.message if message is None else message,
                    "failed_page_ids": failed_list,
                    "result": cur.result if result is None else result,
                    "error": cur.error if error is None else error,
                    "timestamp": time.time(),
                }
            )
            self._jobs[job_id] = nxt
            if persist:
                self._persist()
            subs = list(self._subscribers.get(job_id, []))

        for loop, queue in subs:
            try:
                loop.call_soon_threadsafe(queue.put_nowait, nxt)
            except RuntimeError:
                pass
        return nxt

    def get(self, job_id: str) -> Optional[JobProgressEvent]:
        with self._lock:
            return self._jobs.get(job_id)

    def list_project_jobs(self, project_id: str, active_only: bool = False) -> list[JobProgressEvent]:
        with self._lock:
            out = [j for j in self._jobs.values() if j.project_id == project_id]
        if active_only:
            out = [j for j in out if j.status in ("queued", "running")]
        out.sort(key=lambda j: j.timestamp, reverse=True)
        return out

    async def stream_sse(self, job_id: str, heartbeat_seconds: float = 15.0) -> AsyncIterator[str]:
        """Yield Server-Sent Events formatted lines until job finishes."""
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[JobProgressEvent] = asyncio.Queue()

        with self._lock:
            cur = self._jobs.get(job_id)
            if cur is None:
                yield f"event: error\ndata: {json.dumps({'error': 'job_not_found'})}\n\n"
                return
            self._subscribers.setdefault(job_id, []).append((loop, queue))

        try:
            yield f"event: progress\ndata: {cur.model_dump_json()}\n\n"
            if cur.status in ("completed", "failed", "partial"):
                return

            while True:
                try:
                    evt = await asyncio.wait_for(queue.get(), timeout=heartbeat_seconds)
                    yield f"event: progress\ndata: {evt.model_dump_json()}\n\n"
                    if evt.status in ("completed", "failed", "partial"):
                        break
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            with self._lock:
                subs = self._subscribers.get(job_id, [])
                self._subscribers[job_id] = [(lp, q) for lp, q in subs if q is not queue]
