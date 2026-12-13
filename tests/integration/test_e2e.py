"""2단계 통합 테스트: 실제 게이트웨이 + 합성 음성 (FR-028, FR-024, SC-004).

실행: uv run pytest -m gateway --junitxml=.reports/gateway.xml
내용은 합성 대본이다. 문서 본문 대신 머리말·구조·지표를 확인한다.
"""

from __future__ import annotations

import json
import re
import shutil
import signal
import subprocess
import time
from datetime import datetime, timedelta, timezone

import pytest

from svc_transcription import refine as rf
from svc_transcription.audio import probe
from svc_transcription.documents import read_doc, validate_frontmatter
from tests.integration.conftest import ST, jobs, last_json, run_st

pytestmark = pytest.mark.gateway
KST = timezone(timedelta(hours=9))


def _expected_start(path) -> datetime:
    """녹음 시작 시각 보정 규칙: creation_time(종료 시각) - 길이, 초 반올림, KST."""
    info = probe(path)
    end = datetime.fromisoformat(info.creation_time.replace("Z", "+00:00"))
    start = end - timedelta(seconds=info.duration)
    return (start + timedelta(microseconds=500_000)).replace(microsecond=0).astimezone(KST)


def _remote_peers(pid: int) -> list[str]:
    """프로세스가 연 네트워크 연결의 상대 주소 목록."""
    out = subprocess.run(["lsof", "-a", "-p", str(pid), "-i", "-n", "-P", "-F", "n"], capture_output=True,
                         text=True).stdout
    peers = []
    for line in out.splitlines():
        if line.startswith("n") and "->" in line:
            peers.append(line[1:].split("->", 1)[1])
    return peers


def _is_loopback(peer: str) -> bool:
    host = peer.rsplit(":", 1)[0].strip("[]")
    return host in ("127.0.0.1", "::1", "localhost")


@pytest.mark.scenario("US1-AS1")
@pytest.mark.scenario("US1-AS2")
@pytest.mark.scenario("US1-AS5")
@pytest.mark.scenario("US2-AS1")
@pytest.mark.scenario("US2-AS5")
@pytest.mark.scenario("SC-003")
def test_short_transcribe_and_minutes_in_one_command(real_env, short_audio):
    src = real_env["tmp"] / "short.m4a"
    shutil.copy(short_audio, src)
    start = _expected_start(src)
    pfx = start.strftime("%Y-%m-%d %H%M")
    p = run_st(real_env, "transcribe", src, "--refine", "minutes", "--json")
    assert p.returncode == 0, p.stderr[-2000:]
    data = last_json(p)
    d = real_env["docs"] / "회의" / f"{pfx} short"
    tdoc = d / f"{pfx} short 전사.md"
    mdoc = d / f"{pfx} short 회의록.md"
    assert data["doc"] == f"회의/{pfx} short/{pfx} short 전사.md"
    fm, body = read_doc(tdoc)
    validate_frontmatter(fm)
    assert fm["title_source"] in ("model", "filename") and fm["title"]
    assert fm["recorded_at"] == start.isoformat()
    times = [int(h) * 3600 + int(m) * 60 + int(s) for h, m, s in re.findall(r"^\[(\d\d):(\d\d):(\d\d)\]", body, re.M)]
    assert times and times == sorted(times) and times[-1] <= fm["duration_s"]
    mfm, mbody = read_doc(mdoc)
    validate_frontmatter(mfm)
    assert mfm["model"] == "private" and mfm["template"] == "minutes@v4"
    tpl = rf.load_template(None, "minutes")
    assert rf.validate_structure(mbody, tpl) == mfm.get("warnings", [])
    assert data["refined"][0]["warnings"] == len(mfm.get("warnings", []))


def test_long_transcription_chunk_times_under_gateway_timeout(real_env, long_audio):
    src = real_env["tmp"] / "long.m4a"
    shutil.copy(long_audio, src)
    p = run_st(real_env, "transcribe", src, "--title", "긴합성회의", "--json")
    assert p.returncode == 0, p.stderr[-2000:]
    job = jobs(real_env)[-1]
    per_chunk = [c["elapsed_s"] for c in job["metrics"]["chunks"].values()]
    assert len(per_chunk) >= 4
    assert max(per_chunk) < 120
    m = last_json(p)["metrics"]
    assert m["duration_s"] > 1200
    # 1,200초 구간 2개 이상으로 정제(US2-AS6의 2단계 관찰값)
    doc = real_env["docs"] / last_json(p)["doc"]
    r = run_st(real_env, "refine", doc, "--template", "minutes", "--json")
    assert r.returncode == 0, r.stderr[-2000:]
    assert last_json(r)["windows"] >= 2


@pytest.mark.scenario("US4-AS1")
def test_kill_then_resume_and_loopback_only(real_env, mid_audio):
    src = real_env["tmp"] / "mid.m4a"
    shutil.copy(mid_audio, src)
    proc = subprocess.Popen([str(ST), "transcribe", str(src), "--title", "중단회의"], env=real_env["proc_env"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    peers: list[str] = []
    deadline = time.monotonic() + 600
    try:
        while time.monotonic() < deadline:
            peers += _remote_peers(proc.pid)
            js = jobs(real_env)
            if js and js[-1]["chunks_done"] >= 2:
                break
            assert proc.poll() is None, "중단 전에 끝났다"
            time.sleep(0.5)
        else:
            pytest.fail("2구간이 끝나지 않았다")
    finally:
        proc.kill()
        proc.wait()
    assert peers, "연결을 관찰하지 못했다"
    assert all(_is_loopback(p) for p in peers), f"loopback이 아닌 연결: {sorted(set(peers))}"

    aid = jobs(real_env)[-1]["audio_id"]
    chunk_dir = real_env["audio"] / aid / "chunks"
    done = {p.name: p.stat().st_mtime for p in chunk_dir.glob("*.json")}
    assert len(done) >= 2
    r = run_st(real_env, "transcribe", src, "--title", "중단회의", "--resume", "--json")
    assert r.returncode == 0, r.stderr[-2000:]
    for name, mtime in done.items():  # 끝난 구간은 다시 요청하지 않았다(SC-005)
        assert (chunk_dir / name).stat().st_mtime == mtime
    assert jobs(real_env)[-1]["status"] == "done"


@pytest.mark.scenario("US5-AS1")
def test_doctor_pass_path(real_env):
    p = run_st(real_env, "doctor", "--json")
    checks = {c["name"]: c["level"] for c in json.loads(p.stdout)["checks"]}
    for name in ("gateway", "key", "ffmpeg", "paths"):
        assert checks[name] == "PASS", checks
    assert p.returncode == 0


@pytest.mark.scenario("US3-AS1")
def test_watch_one_file(real_env, short_audio):
    proc = subprocess.Popen([str(ST), "watch"], env=real_env["proc_env"], stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE, text=True)
    try:
        time.sleep(1.0)
        target = real_env["audio"] / "inbox" / "watch.m4a"
        shutil.copy(short_audio, target)
        deadline = time.monotonic() + 600
        while time.monotonic() < deadline and not list(real_env["docs"].rglob("*전사.md")):
            assert proc.poll() is None, proc.stderr.read()[-2000:]
            time.sleep(0.5)
        assert list(real_env["docs"].rglob("*전사.md"))
        assert not target.exists()
    finally:
        proc.send_signal(signal.SIGINT)
        try:
            code = proc.wait(timeout=60)
        except subprocess.TimeoutExpired:
            proc.kill()
            raise
    assert code == 0
