"""US1: 회의 녹음을 전사 문서로 만들기 (FR-001, FR-005, FR-006, FR-016, FR-019, FR-031, FR-032).

합성 음성(사인파·무음)과 respx 게이트웨이만 쓴다. 테스트 녹음 시각은 2026-11-08T01:30:00Z = KST 10:30.
"""

from __future__ import annotations

import json
import re
import shutil
import unicodedata
from collections import namedtuple
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from svc_transcription.cli import app
from svc_transcription.documents import read_doc, validate_frontmatter, write_doc
from tests.conftest import make_m4a, stt_error

runner = CliRunner()
PFX = "2026-11-08 1030"
DURATION = 70.0
SILENCES = [(29.0, 30.5), (58.0, 59.5)]


@pytest.fixture(scope="session")
def master_m4a(tmp_path_factory) -> Path:
    return make_m4a(tmp_path_factory.mktemp("audio") / "master.m4a", DURATION, SILENCES)


@pytest.fixture
def rec(master_m4a, env) -> callable:
    """원하는 이름으로 테스트 녹음을 복사해 준다(저장소·inbox 밖의 사용자 폴더 흉내)."""
    src_dir = env["tmp"] / "downloads"
    src_dir.mkdir(exist_ok=True)

    def _make(name: str = "weekly.m4a") -> Path:
        p = src_dir / name
        shutil.copy(master_m4a, p)
        return p

    return _make


def st(*args: str):
    return runner.invoke(app, [str(a) for a in args])


def transcripts(docs: Path) -> list[Path]:
    return sorted(docs.rglob("*전사*.md"))


def times(body: str) -> list[int]:
    out = []
    for h, m, s in re.findall(r"^\[(\d\d):(\d\d):(\d\d)\]", body, re.M):
        out.append(int(h) * 3600 + int(m) * 60 + int(s))
    return out


# ---------------------------------------------------------------- US1-AS1


@pytest.mark.scenario("US1-AS1")
def test_creates_transcript_with_prefix_and_meeting_dir(env, gw, rec):
    r = st("transcribe", rec(), "--dest", "회의", "--title", "주간회의")
    assert r.exit_code == 0, r.output
    doc = env["docs"] / "회의" / f"{PFX} 주간회의" / f"{PFX} 주간회의 전사.md"
    assert doc.exists()
    fm, body = read_doc(doc)
    ts = times(body)
    assert ts and ts == sorted(ts)
    assert ts[-1] <= DURATION
    # 무음 경계에서 잘렸으므로 겹침 없이 3구간, 순차 전송
    assert len(gw.stt_calls) == 3
    assert all(c.model == "stt" for c in gw.stt_calls)


@pytest.mark.scenario("US1-AS1")
def test_prefix_like_dest_is_still_parent(env, gw, rec):
    r = st("transcribe", rec(), "--dest", f"{PFX} 폴더", "--title", "주간회의")
    assert r.exit_code == 0, r.output
    assert (env["docs"] / f"{PFX} 폴더" / f"{PFX} 주간회의" / f"{PFX} 주간회의 전사.md").exists()


@pytest.mark.scenario("US1-AS1")
def test_json_output(env, gw, rec):
    r = st("transcribe", rec(), "--title", "주간회의", "--json")
    assert r.exit_code == 0, r.output
    data = json.loads(r.stdout.strip().splitlines()[-1])
    assert data["doc"] == f"회의/{PFX} 주간회의/{PFX} 주간회의 전사.md"
    assert re.fullmatch(r"[0-9a-f]{12}", data["audio_id"])
    assert data["job_id"]
    assert data["duplicate"] is False
    assert data["metrics"]["chunks"] == 3


# ---------------------------------------------------------------- US1-AS2


@pytest.mark.scenario("US1-AS2")
def test_frontmatter_valid_and_no_abs_path(env, gw, rec):
    assert st("transcribe", rec(), "--title", "주간회의").exit_code == 0
    doc = transcripts(env["docs"])[0]
    fm, _ = read_doc(doc)
    validate_frontmatter(fm)
    assert fm["title"] == "주간회의" and fm["title_source"] == "user"
    assert fm["summary"] in ("회의 전체 요약 문장입니다.", "구간 요약 문장.")  # 구간 수에 따라 reduce 여부가 갈린다
    assert fm["recorded_at"] == "2026-11-08T10:30:00+09:00"
    assert fm["recorded_at_source"] == "metadata"
    assert fm["duration_s"] == 70
    text = doc.read_text()
    assert "/Users/" not in text and str(env["tmp"]) not in text


# ---------------------------------------------------------------- US1-AS3


@pytest.mark.scenario("US1-AS3")
def test_default_dest_and_filename_title(env, gw, rec):
    assert st("transcribe", rec("weekly.m4a")).exit_code == 0
    assert (env["docs"] / "회의" / f"{PFX} weekly" / f"{PFX} weekly 전사.md").exists()


# ---------------------------------------------------------------- US1-AS4


@pytest.mark.scenario("US1-AS4")
def test_duplicate_skips_stt_and_force_adds_suffix(env, gw, rec):
    src = rec()
    assert st("transcribe", src, "--title", "주간회의").exit_code == 0
    n = len(gw.stt_calls)
    r = st("transcribe", src, "--title", "주간회의")
    assert r.exit_code == 0
    assert len(gw.stt_calls) == n
    assert f"{PFX} 주간회의 전사.md" in r.output
    r = st("transcribe", src, "--title", "주간회의", "--force")
    assert r.exit_code == 0, r.output
    assert len(gw.stt_calls) > n
    d = env["docs"] / "회의" / f"{PFX} 주간회의"
    assert (d / f"{PFX} 주간회의 전사 (2).md").exists()


# ---------------------------------------------------------------- US1-AS5


@pytest.mark.scenario("US1-AS5")
def test_model_title_goes_to_frontmatter_only(env, gw, rec):
    assert st("transcribe", rec("새로운 녹음 27.m4a")).exit_code == 0
    doc = env["docs"] / "회의" / f"{PFX} 새로운 녹음 27" / f"{PFX} 새로운 녹음 27 전사.md"
    fm, _ = read_doc(doc)
    assert fm["title"] == "테스트 회의 제목"
    assert fm["title_source"] == "model"
    assert fm["summary"]
    chats = gw.chat_calls
    assert chats and all(c.model == "private" for c in chats)
    assert all(c.body.get("cache") == {"no-store": True} for c in chats)
    assert any("<transcript>" in m["content"] for c in chats for m in c.body["messages"])


@pytest.mark.scenario("EDGE-title-fallback")
def test_private_failure_falls_back_to_filename(env, gw, rec):
    gw.chat_handler = lambda stage, body: httpx.ConnectError("ollama down")
    r = st("transcribe", rec("새로운 녹음 27.m4a"))
    assert r.exit_code == 0, r.output
    fm, _ = read_doc(transcripts(env["docs"])[0])
    assert fm["title"] == "새로운 녹음 27"
    assert fm["title_source"] == "filename"
    assert fm["summary"] == ""


# ---------------------------------------------------------------- US1-AS6


@pytest.mark.scenario("US1-AS6")
def test_rename_keeps_prefix_and_updates_links(env, gw, rec):
    assert st("transcribe", rec(), "--title", "주간회의").exit_code == 0
    old_dir = env["docs"] / "회의" / f"{PFX} 주간회의"
    old_doc = old_dir / f"{PFX} 주간회의 전사.md"
    write_doc(old_dir / f"{PFX} 주간회의 회의록.md", {
        "schema": "st/refined@1", "type": "minutes", "title": "주간회의 회의록",
        "source": f"[[{PFX} 주간회의 전사]]", "source_sha256": "0" * 64, "template": "minutes@v1",
        "model": "private", "windows": 1, "created_at": "2026-11-08T11:00:00+09:00"}, "본문\n", force=False)

    r = st("rename", old_doc, "--title", "기획 회의")
    assert r.exit_code == 0, r.output
    new_dir = env["docs"] / "회의" / f"{PFX} 기획 회의"
    assert not old_dir.exists()
    fm, _ = read_doc(new_dir / f"{PFX} 기획 회의 전사.md")
    assert fm["title"] == "기획 회의" and fm["title_source"] == "user"
    rfm, _ = read_doc(new_dir / f"{PFX} 기획 회의 회의록.md")
    assert rfm["source"] == f"[[{PFX} 기획 회의 전사]]"
    # 다시 같은 녹음을 넣으면 바뀐 문서를 알려 준다(recording.json 갱신)
    r = st("transcribe", rec(), "--title", "x")
    assert f"{PFX} 기획 회의 전사.md" in r.output


# ---------------------------------------------------------------- EDGE


@pytest.mark.scenario("EDGE-corrupt")
def test_corrupt_file_exit_2(env, gw):
    p = env["tmp"] / "bad.m4a"
    p.write_text("not audio")
    r = st("transcribe", p)
    assert r.exit_code == 2
    assert not gw.stt_calls


@pytest.mark.scenario("EDGE-dest-escape")
def test_dest_parent_escape_exit_2(env, gw, rec):
    assert st("transcribe", rec(), "--dest", "../x").exit_code == 2
    assert not gw.stt_calls


@pytest.mark.scenario("EDGE-dest-escape")
def test_dest_symlink_escape_exit_2(env, gw, rec):
    outside = env["tmp"] / "outside"
    outside.mkdir()
    (env["docs"] / "link").symlink_to(outside)
    assert st("transcribe", rec(), "--dest", "link").exit_code == 2
    assert not list(outside.iterdir())


@pytest.mark.scenario("EDGE-nfd")
def test_nfd_filename_produces_nfc_names(env, gw, rec):
    nfd = unicodedata.normalize("NFD", "주간회의.m4a")
    assert st("transcribe", rec(nfd)).exit_code == 0
    for p in env["docs"].rglob("*"):
        assert p.name == unicodedata.normalize("NFC", p.name)
    assert (env["docs"] / "회의" / f"{PFX} 주간회의" / f"{PFX} 주간회의 전사.md").exists()


@pytest.mark.scenario("EDGE-disk")
def test_insufficient_disk_refuses_before_start(env, gw, rec, monkeypatch):
    Usage = namedtuple("Usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda p: Usage(10**9, 10**9 - 1000, 1000))
    r = st("transcribe", rec())
    assert r.exit_code == 3
    assert not gw.stt_calls
    assert not transcripts(env["docs"])


@pytest.mark.scenario("US1-AS1")
def test_original_copied_and_left_in_place(env, gw, rec):
    src = rec()
    r = st("transcribe", src, "--json")
    assert r.exit_code == 0
    aid = json.loads(r.stdout.strip().splitlines()[-1])["audio_id"]
    assert src.exists()
    adir = env["audio"] / aid
    assert (adir / "original.m4a").exists()
    rec_json = json.loads((adir / "recording.json").read_text())
    assert rec_json["source_name"] == "weekly.m4a"
    assert rec_json["transcripts"] == [f"회의/{PFX} weekly/{PFX} weekly 전사.md"]
    # 병합 후 wav는 지우고 json은 남긴다
    assert not list(adir.glob("chunks/*.wav")) and not (adir / "work.wav").exists()
    assert len(list(adir.glob("chunks/*.json"))) == 3
    assert (adir / "segments.json").exists()


@pytest.mark.scenario("EDGE-413")
def test_413_splits_chunk_in_half(env, gw, rec, monkeypatch):
    monkeypatch.setenv("ST_CHUNK_SECONDS", "70")  # 구간 하나(70초) → 반(35초)씩 다시
    gw.stt_handler = lambda i, d: stt_error(413) if i == 0 else None
    r = st("transcribe", rec(), "--json")
    assert r.exit_code == 0, r.output
    aid = json.loads(r.stdout.strip().splitlines()[-1])["audio_id"]
    names = sorted(p.name for p in (env["audio"] / aid / "chunks").glob("*.json"))
    assert names == ["000a.json", "000b.json"]
    assert [round(c.audio_s) for c in gw.stt_calls] == [70, 35, 36]  # 뒤 반쪽은 1.5초 겹쳐 36.5초
    fm, body = read_doc(transcripts(env["docs"])[0])
    assert times(body) == sorted(times(body))


@pytest.mark.scenario("EDGE-503")
def test_gateway_down_marks_job_failed(env, gw, rec):
    gw.stt_handler = lambda i, d: httpx.ConnectError("refused")
    r = st("transcribe", rec())
    assert r.exit_code == 1
    jobs = [json.loads(p.read_text()) for p in (env["audio"] / "jobs").glob("*.json")]
    assert jobs and jobs[-1]["status"] == "failed"
    assert jobs[-1]["error"]["chunk"] == "000"
    assert not transcripts(env["docs"])
