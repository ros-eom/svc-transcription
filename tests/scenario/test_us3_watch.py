"""US3: 감시 폴더에 넣기만 하면 자동 전사 (FR-020)."""

from __future__ import annotations

import shutil
import threading
import time
from pathlib import Path

import pytest

from svc_transcription import watch
from svc_transcription.config import load_settings
from tests.conftest import make_m4a

PFX = "2026-11-08 1030"


@pytest.fixture(scope="module")
def master(tmp_path_factory) -> Path:
    return make_m4a(tmp_path_factory.mktemp("w") / "m.m4a", 12.0)


@pytest.fixture(scope="module")
def masters(tmp_path_factory) -> list[Path]:
    d = tmp_path_factory.mktemp("w3")
    # 내용이 달라야 audio_id가 다르다(길이를 바꾼다)
    return [make_m4a(d / f"m{i}.m4a", 6.0 + i) for i in range(3)]


class Runner:
    """감시를 스레드로 돌리고 조건을 기다린다."""

    def __init__(self, settings, **kw):
        self.stop = threading.Event()
        self.w = watch.InboxWatcher(settings, stable_s=0.3, poll_s=0.05, **kw)
        self.t = threading.Thread(target=self.w.run, args=(self.stop,), daemon=True)

    def __enter__(self):
        self.t.start()
        return self

    def wait(self, cond, timeout=20.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if cond():
                return True
            time.sleep(0.05)
        return False

    def __exit__(self, *a):
        self.stop.set()
        self.t.join(timeout=30)
        assert not self.t.is_alive()


def transcripts(docs: Path):
    return sorted(docs.rglob("*전사.md"))


@pytest.mark.scenario("US3-AS1")
def test_picks_up_after_copy_finishes_and_moves(env, gw, master):
    s = load_settings()
    inbox = s.inbox
    data = master.read_bytes()
    with Runner(s) as r:
        target = inbox / "주간회의.m4a"
        with target.open("wb") as f:  # 천천히 복사(크기가 계속 바뀜)
            for i in range(0, len(data), len(data) // 5 + 1):
                f.write(data[i:i + len(data) // 5 + 1])
                f.flush()
                time.sleep(0.1)
        assert r.wait(lambda: transcripts(env["docs"]))
    assert (env["docs"] / "회의" / f"{PFX} 주간회의" / f"{PFX} 주간회의 전사.md").exists()
    assert not target.exists()
    assert len(list(env["audio"].glob("*/original.m4a"))) == 1
    assert not (inbox / ".rejected").exists()


@pytest.mark.scenario("US3-AS2")
def test_multiple_files_processed_one_at_a_time(env, gw, masters, monkeypatch):
    s = load_settings()
    active, overlaps, order = [0], [0], []
    real = watch.transcribe

    def tracked(*a, **kw):
        active[0] += 1
        overlaps[0] = max(overlaps[0], active[0])
        try:
            order.append(Path(a[1]).name)
            return real(*a, **kw)
        finally:
            active[0] -= 1

    monkeypatch.setattr(watch, "transcribe", tracked)
    with Runner(s) as r:
        for i, m in enumerate(masters):
            shutil.copy(m, s.inbox / f"회의{i}.m4a")
        assert r.wait(lambda: len(transcripts(env["docs"])) == 3)
    assert overlaps[0] == 1
    assert sorted(order) == ["회의0.m4a", "회의1.m4a", "회의2.m4a"]


@pytest.mark.scenario("US3-AS3")
def test_non_audio_rejected_with_reason(env, gw):
    s = load_settings()
    with Runner(s) as r:
        bad = s.inbox / "메모.m4a"
        bad.write_text("음성이 아니다")
        reason = s.inbox / ".rejected" / "메모.m4a.reason"
        assert r.wait(reason.exists)
        time.sleep(0.5)  # 다시 처리하지 않는다
    assert bad.exists()
    assert reason.read_text().strip()
    assert "음성이 아니다" not in reason.read_text()
    assert not gw.stt_calls


@pytest.mark.scenario("EDGE-partial-copy")
def test_hidden_and_partial_files_ignored(env, gw, master):
    s = load_settings()
    with Runner(s) as r:
        for name in (".주간회의.m4a", "주간회의.m4a.download", "주간회의.m4a.part", "주간회의.crdownload"):
            shutil.copy(master, s.inbox / name)
        time.sleep(1.0)
        assert not gw.stt_calls
    assert not transcripts(env["docs"])


@pytest.mark.scenario("US3-AS1")
def test_files_present_at_start_are_processed(env, gw, master):
    s = load_settings()
    shutil.copy(master, s.inbox / "미리.m4a")
    with Runner(s) as r:
        assert r.wait(lambda: transcripts(env["docs"]))


def test_watch_runs_refine_after_transcribe(env, gw, master):
    s = load_settings()
    with Runner(s, refine_templates=["minutes"]) as r:
        shutil.copy(master, s.inbox / "주간회의.m4a")
        assert r.wait(lambda: list(env["docs"].rglob("*회의록.md")))


def test_cli_watch_rejects_unknown_refine(env):
    from typer.testing import CliRunner

    from svc_transcription.cli import app

    r = CliRunner().invoke(app, ["watch", "--refine", "nope"])
    assert r.exit_code == 2
