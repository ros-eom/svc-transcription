"""작업 상태 파일 (FR-007, FR-021, data-model Job)."""

import json
import re

import pytest

from svc_transcription import jobs


def test_job_id_format(tmp_path):
    store = jobs.JobStore(tmp_path)
    job = store.create("transcribe", "4d3a7470cfbf", chunks_total=3, options={"dest": "회의"})
    assert re.fullmatch(r"\d{8}-\d{6}-4d3a74-transcribe", job.job_id)
    assert job.status == "queued"
    assert (tmp_path / "jobs" / f"{job.job_id}.json").exists()


def test_transitions_and_resume(tmp_path):
    store = jobs.JobStore(tmp_path)
    job = store.create("transcribe", "4d3a7470cfbf", chunks_total=2)
    store.start(job)
    assert job.status == "running"
    store.fail(job, error_type="APIConnectionError", http_status=None, chunk=1)
    assert job.status == "failed"
    assert job.error == {"type": "APIConnectionError", "http_status": None, "chunk": 1}
    found = store.find_resumable("4d3a7470cfbf", "transcribe")
    assert found is not None and found.job_id == job.job_id
    store.start(found)
    store.finish(found)
    assert found.status == "done"
    assert store.find_resumable("4d3a7470cfbf", "transcribe") is None


def test_cannot_restart_done_job(tmp_path):
    store = jobs.JobStore(tmp_path)
    job = store.create("refine", "4d3a7470cfbf", chunks_total=1)
    store.start(job)
    store.finish(job)
    with pytest.raises(ValueError):
        store.start(job)


def test_progress_and_metrics_saved(tmp_path):
    store = jobs.JobStore(tmp_path)
    job = store.create("transcribe", "4d3a7470cfbf", chunks_total=2)
    store.start(job)
    store.chunk_done(job, "000", elapsed_s=30.5, attempts=1)
    data = json.loads((tmp_path / "jobs" / f"{job.job_id}.json").read_text())
    assert data["chunks_done"] == 1
    assert data["metrics"]["chunks"]["000"] == {"elapsed_s": 30.5, "attempts": 1}


def test_atomic_write_leaves_no_temp(tmp_path):
    store = jobs.JobStore(tmp_path)
    store.create("transcribe", "4d3a7470cfbf", chunks_total=1)
    leftovers = [p for p in (tmp_path / "jobs").iterdir() if not p.name.endswith(".json")]
    assert leftovers == []


def test_list_jobs(tmp_path):
    store = jobs.JobStore(tmp_path)
    store.create("transcribe", "aaaaaaaaaaaa", chunks_total=1)
    store.create("refine", "bbbbbbbbbbbb", chunks_total=1)
    assert {j.kind for j in store.list()} == {"transcribe", "refine"}
