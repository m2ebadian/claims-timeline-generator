# Background pipeline runs (issue #39): one run at a time per case, in a thread, with progress
# (documents done / total) and a cancel that stops before the next model call. Kept in memory,
# so it only works with a single server process, like the case locks in storage.py.

import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable

from timeline_pipeline.extraction.extract import RunCancelled


@dataclass
class Job:
    case_id: str
    state: str = "running"  # running | done | failed | cancelled
    done: int = 0
    total: int = 0
    current: str = ""  # the document being read now
    stage: str = "starting"  # starting | extracting | assembling | saving
    error: str | None = None
    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    finished_at: datetime | None = None
    cancel: threading.Event = field(default_factory=threading.Event, repr=False)

    def status(self) -> dict:
        return {
            "case_id": self.case_id, "state": self.state, "done": self.done, "total": self.total,
            "current": self.current, "stage": self.stage, "error": self.error,
            "cancel_requested": self.cancel.is_set(),
            "started_at": self.started_at.isoformat(),
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
        }

    def progress(self, done: int, total: int, filename: str) -> None:
        # called by extract_case before each document; raising here stops the run between documents
        if self.cancel.is_set():
            raise RunCancelled("cancelled by the reviewer")
        self.done, self.total, self.current = done, total, filename
        self.stage = "extracting" if done < total else "assembling"


class JobRunning(Exception):
    pass


_jobs: dict[str, Job] = {}
_guard = threading.Lock()


def get(case_id: str) -> Job | None:
    with _guard:
        return _jobs.get(case_id)


def start(case_id: str, work: Callable[[Job], None], run_in_thread: bool = True) -> Job:
    """Start work(job) for a case. Raises JobRunning if the case already has a running job.
    work sets nothing on success; an exception marks the job failed (or cancelled)."""
    with _guard:
        old = _jobs.get(case_id)
        if old is not None and old.state == "running":
            raise JobRunning(case_id)
        job = Job(case_id=case_id)
        _jobs[case_id] = job

    def target():
        try:
            work(job)
            job.state = "cancelled" if job.cancel.is_set() else "done"
        except RunCancelled:
            job.state = "cancelled"
        except Exception as e:  # shown to the reviewer; HTTP-style errors carry a detail
            job.state = "failed"
            job.error = getattr(e, "detail", None) or f"{type(e).__name__}: {e}"
        finally:
            job.finished_at = datetime.now(timezone.utc)

    if run_in_thread:
        threading.Thread(target=target, name=f"run-{case_id}", daemon=True).start()
    else:  # tests
        target()
    return job


def cancel(case_id: str) -> Job | None:
    job = get(case_id)
    if job is not None and job.state == "running":
        job.cancel.set()
    return job


def forget(case_id: str) -> None:
    with _guard:
        _jobs.pop(case_id, None)
