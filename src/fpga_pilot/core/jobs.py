"""Asynchronous background job manager for long-running FPGA EDA tasks."""

from __future__ import annotations

import threading
import time
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Callable

from fpga_pilot.models import JobRecord, utc_now_iso


class JobContext:
    """Passed into background worker functions to stream stage progress and log lines."""

    def __init__(self, manager: JobManager, job_id: str) -> None:
        self._manager = manager
        self.job_id = job_id

    def update(self, *, progress_pct: int | None = None, stage: str | None = None, log_line: str | None = None) -> None:
        self._manager._update_job(
            self.job_id,
            progress_pct=progress_pct,
            stage=stage,
            log_line=log_line,
        )


class JobManager:
    """Thread-safe async executor and tracker for synthesis, implementation, and simulation jobs."""

    def __init__(self, max_workers: int = 2, max_log_lines: int = 80) -> None:
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="fpga-job")
        self._lock = threading.Lock()
        self._jobs: dict[str, JobRecord] = {}
        self._futures: dict[str, Future[Any]] = {}
        self._start_mono: dict[str, float] = {}
        self._max_log_lines = max_log_lines

    def submit(
        self,
        kind: str,
        fn: Callable[[JobContext], dict[str, Any]],
        *,
        project_name: str | None = None,
        wait: bool = False,
    ) -> JobRecord:
        job_id = f"job-{uuid.uuid4().hex[:10]}"
        record = JobRecord(
            job_id=job_id,
            kind=kind,
            project_name=project_name,
            status="queued",
            progress_pct=0,
            stage="queued",
        )
        with self._lock:
            self._jobs[job_id] = record

        def _runner() -> dict[str, Any]:
            ctx = JobContext(self, job_id)
            start = time.monotonic()
            with self._lock:
                self._start_mono[job_id] = start
                rec = self._jobs[job_id]
                rec.status = "running"
                rec.started_at = utc_now_iso()
                rec.stage = "running"
                rec.progress_pct = 5
            try:
                result = fn(ctx)
                elapsed = round(time.monotonic() - start, 3)
                with self._lock:
                    rec = self._jobs[job_id]
                    rec.status = "succeeded"
                    rec.progress_pct = 100
                    rec.stage = "completed"
                    rec.finished_at = utc_now_iso()
                    rec.elapsed_sec = elapsed
                    rec.result = result
                return result
            except Exception as exc:
                elapsed = round(time.monotonic() - start, 3)
                with self._lock:
                    rec = self._jobs[job_id]
                    rec.status = "failed"
                    rec.stage = "failed"
                    rec.finished_at = utc_now_iso()
                    rec.elapsed_sec = elapsed
                    rec.error = str(exc)
                    rec.log_tail.append(f"ERROR: {exc}")
                    rec.log_tail = rec.log_tail[-self._max_log_lines :]
                return {"error": str(exc)}

        fut = self._executor.submit(_runner)
        with self._lock:
            self._futures[job_id] = fut

        if wait:
            fut.result()

        return self.get(job_id)  # type: ignore[return-value]

    def _update_job(
        self,
        job_id: str,
        *,
        progress_pct: int | None = None,
        stage: str | None = None,
        log_line: str | None = None,
    ) -> None:
        with self._lock:
            rec = self._jobs.get(job_id)
            if not rec:
                return
            if progress_pct is not None:
                rec.progress_pct = max(0, min(100, progress_pct))
            if stage is not None:
                rec.stage = stage
            if log_line is not None:
                rec.log_tail.append(log_line)
                if len(rec.log_tail) > self._max_log_lines:
                    rec.log_tail = rec.log_tail[-self._max_log_lines :]
            if job_id in self._start_mono and rec.status == "running":
                rec.elapsed_sec = round(time.monotonic() - self._start_mono[job_id], 3)

    def get(self, job_id: str) -> JobRecord | None:
        with self._lock:
            rec = self._jobs.get(job_id)
            if not rec:
                return None
            if rec.status == "running" and job_id in self._start_mono:
                rec.elapsed_sec = round(time.monotonic() - self._start_mono[job_id], 3)
            return rec.model_copy(deep=True)

    def list_jobs(self, limit: int = 20) -> list[JobRecord]:
        with self._lock:
            records = list(self._jobs.values())
            for rec in records:
                if rec.status == "running" and rec.job_id in self._start_mono:
                    rec.elapsed_sec = round(time.monotonic() - self._start_mono[rec.job_id], 3)
            return [r.model_copy(deep=True) for r in reversed(records[-limit:])]

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False)
