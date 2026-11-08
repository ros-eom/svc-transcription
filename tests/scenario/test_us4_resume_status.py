"""US4: 중단된 작업 이어서 하기와 상태 확인 (FR-007, FR-021)."""

from __future__ import annotations

import json

import httpx
import pytest
from typer.testing import CliRunner

from svc_transcription.cli import app
from svc_transcription.documents import read_doc
from tests.conftest import make_m4a, make_transcript

runner = CliRunner()
PFX = "2026-11-08 1030"


def st(*args):
    return runner.invoke(app, [str(a) for a in args])


@pytest.fixture
def twelve(env, monkeypatch, tmp_path_factory):
    """5초 구간 12개가 나오는 60초 녹음."""
    monkeypatch.setenv("ST_CHUNK_SECONDS", "5")
    monkeypatch.setenv("ST_CHUNK_WINDOW", "1")
    return make_m4a(env["tmp"] / "long.m4a", 60.0)


def last_json(r):
    return json.loads(r.stdout.strip().splitlines()[-1])


def jobs(env):
    return [json.loads(p.read_text()) for p in sorted((env["audio"] / "jobs").glob("*.json"))]


@pytest.mark.scenario("US4-AS1")
def test_resume_requests_only_remaining_chunks(env, gw, twelve):
    gw.stt_handler = lambda i, d: httpx.ConnectError("down") if i == 6 else None
    r = st("transcribe", twelve, "--title", "긴회의")
    assert r.exit_code == 1
    j = jobs(env)[-1]
    assert j["status"] == "failed" and j["error"]["chunk"] == "006"
    assert j["chunks_done"] == 6 and j["chunks_total"] == 12

    # --resume 없이 다시 하면 안내하고 멈춘다
    r = st("transcribe", twelve, "--title", "긴회의")
    assert r.exit_code == 2 and "--resume" in r.output

    gw.stt_handler = None
    before = len(gw.stt_calls)
    r = st("transcribe", twelve, "--title", "긴회의", "--resume")
    assert r.exit_code == 0, r.output
    assert len(gw.stt_calls) - before == 6
    assert jobs(env)[-1]["status"] == "done" and len(jobs(env)) == 1

    d = env["docs"] / "회의" / f"{PFX} 긴회의"
    _, resumed = read_doc(d / f"{PFX} 긴회의 전사.md")
    assert st("transcribe", twelve, "--title", "긴회의", "--force").exit_code == 0
    _, fresh = read_doc(d / f"{PFX} 긴회의 전사 (2).md")
    assert resumed == fresh


@pytest.mark.scenario("US4-AS1")
def test_refine_resume_reuses_saved_windows(env, gw):
    doc = make_transcript(env["docs"], [(i * 60.0, f"문단{i}") for i in range(3)])  # 60초 구간 3개
    maps = [0]

    def fail_second_map(stage, body):
        if stage == "map":
            maps[0] += 1
            if maps[0] == 2:
                return httpx.ConnectError("ollama down")
        return None

    gw.chat_handler = fail_second_map
    assert st("refine", doc, "--template", "minutes").exit_code == 4
    gw.chat_handler = None
    before = len(gw.chat_calls)
    assert st("refine", doc, "--template", "minutes", "--resume").exit_code == 0
    stages = [c.stage for c in gw.chat_calls[before:]]
    assert stages == ["map", "map", "reduce"]


@pytest.mark.scenario("US4-AS2")
def test_status_lists_stale_refined_doc(env, gw):
    doc = make_transcript(env["docs"])
    assert st("refine", doc, "--template", "minutes").exit_code == 0
    r = st("status", "--json")
    assert last_json(r)["stale"] == []
    doc.write_text(doc.read_text().replace("합성 문단 0", "합성 문단 영"))
    r = st("status", "--json")
    stale = last_json(r)["stale"]
    assert [s["doc"] for s in stale] == [f"회의/{PFX} 주간회의/{PFX} 주간회의 회의록.md"]
    assert stale[0]["reason"] == "source_changed"
    r = st("status")
    assert r.exit_code == 0 and "다시 만들" in r.output and "회의록" in r.output


@pytest.mark.scenario("US4-AS3")
def test_status_json_shows_job_progress(env, gw, twelve):
    gw.stt_handler = lambda i, d: httpx.ConnectError("down") if i == 3 else None
    st("transcribe", twelve)
    r = st("status", "--json")
    assert r.exit_code == 0
    j = last_json(r)["jobs"][-1]
    assert j["kind"] == "transcribe" and j["status"] == "failed"
    assert (j["chunks_done"], j["chunks_total"]) == (3, 12)
    assert j["updated_at"].endswith("+09:00")
    assert "3/12" in st("status").output


@pytest.mark.scenario("EDGE-long")
def test_long_recording_reports_progress_each_chunk(env, gw, monkeypatch):
    monkeypatch.setenv("ST_CHUNK_SECONDS", "2")
    monkeypatch.setenv("ST_CHUNK_WINDOW", "0")
    src = make_m4a(env["tmp"] / "three_hours.m4a", 72.0)  # 3시간 회의의 36구간 흉내
    r = st("transcribe", src)
    assert r.exit_code == 0, r.output
    assert len(gw.stt_calls) == 36
    for k in (1, 18, 36):
        assert f"구간 {k}/36 완료" in r.output
    assert jobs(env)[-1]["chunks_done"] == 36
