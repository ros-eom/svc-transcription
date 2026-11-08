"""작업 상태 파일 AUDIO_ROOT/jobs/<job_id>.json (data-model Job, FR-007, FR-021)."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .documents import atomic_write, iso_kst, now_kst


@dataclass
class Job:
    job_id: str
    kind: str  # transcribe | refine
    audio_id: str
    status: str = "queued"  # queued | running | done | failed
    chunks_total: int = 0
    chunks_done: int = 0
    options: dict = field(default_factory=dict)
    error: dict | None = None
    metrics: dict = field(default_factory=lambda: {"chunks": {}})
    updated_at: str = ""


class JobStore:
    def __init__(self, audio_root: Path):
        self.dir = audio_root / "jobs"
        self.dir.mkdir(parents=True, exist_ok=True)

    def _path(self, job_id: str) -> Path:
        return self.dir / f"{job_id}.json"

    def save(self, job: Job) -> None:
        job.updated_at = iso_kst(now_kst())
        atomic_write(self._path(job.job_id), json.dumps(asdict(job), ensure_ascii=False, indent=1))

    def create(self, kind: str, audio_id: str, chunks_total: int, options: dict | None = None) -> Job:
        stamp = now_kst().strftime("%Y%m%d-%H%M%S")
        base = f"{stamp}-{audio_id[:6]}-{kind}"
        job_id, n = base, 2
        while self._path(job_id).exists():
            job_id = f"{base}-{n}"
            n += 1
        job = Job(job_id=job_id, kind=kind, audio_id=audio_id, chunks_total=chunks_total, options=options or {})
        self.save(job)
        return job

    def load(self, job_id: str) -> Job:
        return Job(**json.loads(self._path(job_id).read_text()))

    def list(self) -> list[Job]:
        return [Job(**json.loads(p.read_text())) for p in sorted(self.dir.glob("*.json"))]

    def start(self, job: Job) -> None:
        if job.status == "done":
            raise ValueError("완료된 작업은 다시 시작하지 않는다")
        job.status = "running"
        job.error = None
        self.save(job)

    def chunk_done(self, job: Job, chunk: str, elapsed_s: float, attempts: int) -> None:
        job.metrics.setdefault("chunks", {})[chunk] = {"elapsed_s": round(elapsed_s, 2), "attempts": attempts}
        job.chunks_done = min(job.chunks_total, job.chunks_done + 1) if job.chunks_total else job.chunks_done + 1
        self.save(job)

    def set_total(self, job: Job, total: int, done: int | None = None) -> None:
        job.chunks_total = total
        if done is not None:
            job.chunks_done = done
        self.save(job)

    def finish(self, job: Job, **metrics) -> None:
        job.status = "done"
        job.metrics.update(metrics)
        self.save(job)

    def fail(self, job: Job, error_type: str, http_status: int | None, chunk: str | int | None) -> None:
        job.status = "failed"
        job.error = {"type": error_type, "http_status": http_status, "chunk": chunk}
        self.save(job)

    def find_resumable(self, audio_id: str, kind: str, key: str | None = None) -> Job | None:
        cands = [j for j in self.list()
                 if j.audio_id == audio_id and j.kind == kind and j.status in ("failed", "running", "queued")
                 and (key is None or j.options.get("key") == key)]
        return cands[-1] if cands else None
