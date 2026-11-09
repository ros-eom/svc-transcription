"""음성 검증·식별자·녹음 시각·구간 분할 (R3, R5, FR-002, FR-003, FR-005)."""

import hashlib
import os
from datetime import datetime

import pytest

from svc_transcription import audio
from svc_transcription.documents import KST
from svc_transcription.errors import InputError
from tests.conftest import make_m4a, make_wav


@pytest.mark.scenario("EDGE-corrupt")
def test_probe_rejects_non_audio(tmp_path):
    p = tmp_path / "notes.m4a"
    p.write_text("이건 음성이 아니다")
    with pytest.raises(InputError):
        audio.probe(p)


@pytest.mark.scenario("EDGE-corrupt")
def test_probe_rejects_empty(tmp_path):
    p = tmp_path / "empty.m4a"
    p.write_bytes(b"")
    with pytest.raises(InputError):
        audio.probe(p)


def test_probe_rejects_missing(tmp_path):
    with pytest.raises(InputError):
        audio.probe(tmp_path / "none.wav")


def test_probe_reads_duration_and_creation_time(tmp_path):
    p = make_m4a(tmp_path / "a.m4a", 3.0, creation_time="2026-11-06T08:26:17Z")
    info = audio.probe(p)
    assert abs(info.duration - 3.0) < 0.2
    assert info.creation_time == "2026-11-06T08:26:17.000000Z"


def test_audio_id_is_sha256_prefix(tmp_path):
    p = tmp_path / "x.bin"
    p.write_bytes(b"hello")
    assert audio.audio_id(p) == hashlib.sha256(b"hello").hexdigest()[:12]


def test_recorded_at_metadata_is_end_time(tmp_path):
    """음성 메모의 creation_time은 녹음이 끝난 시각이다(T064 인수 검증). 길이를 빼서 시작 시각을 쓴다."""
    p = make_m4a(tmp_path / "a.m4a", 1.0, creation_time="2026-11-06T08:26:17Z")
    info = audio.ProbeInfo(duration=3353.57, creation_time="2026-11-06T08:26:17Z")
    dt, source = audio.recorded_at(p, info)
    assert source == "metadata"
    assert dt == datetime(2026, 11, 6, 16, 30, 23, tzinfo=KST)


def test_recorded_at_rounds_to_nearest_second(tmp_path):
    p = make_m4a(tmp_path / "a.m4a", 1.0, creation_time=None)
    info = audio.ProbeInfo(duration=2.6, creation_time="2026-11-08T01:30:03Z")
    dt, _ = audio.recorded_at(p, info)
    assert dt == datetime(2026, 11, 8, 10, 30, 0, tzinfo=KST)


def test_recorded_at_falls_back_to_file_time(tmp_path):
    p = make_m4a(tmp_path / "a.m4a", 1.0, creation_time=None)
    ts = datetime(2026, 1, 2, 3, 4, 5, tzinfo=KST).timestamp()
    os.utime(p, (ts, ts))
    dt, source = audio.recorded_at(p, audio.probe(p))
    assert source in ("birth", "mtime")
    assert dt.tzinfo is not None


def test_detect_silences(tmp_path):
    w = make_wav(tmp_path / "s.wav", 10.0, silences=[(4.0, 5.0)])
    sil = audio.detect_silences(w)
    assert len(sil) == 1
    s, e = sil[0]
    assert abs(s - 4.0) < 0.1 and abs(e - 5.0) < 0.1


def test_plan_cuts_at_silence_near_boundary():
    plan = audio.plan_chunks(90.0, silences=[(28.0, 29.0), (61.0, 62.0)], target=30, window=4, overlap=1.5)
    assert [round(c.start, 2) for c in plan] == [0.0, 28.5, 61.5]
    assert all(c.overlap == 0 for c in plan)
    assert plan[-1].end == 90.0


def test_plan_hard_cut_with_overlap_when_no_silence():
    plan = audio.plan_chunks(70.0, silences=[(10.0, 11.0)], target=30, window=4, overlap=1.5)
    assert [c.start for c in plan] == [0.0, 28.5, 58.5]
    assert [c.end for c in plan] == [30.0, 60.0, 70.0]
    assert [c.overlap for c in plan] == [0, 1.5, 1.5]


def test_plan_single_chunk_for_short_audio():
    plan = audio.plan_chunks(20.0, silences=[], target=30, window=4)
    assert len(plan) == 1 and plan[0].end == 20.0


def test_cut_produces_chunk_files(tmp_path):
    w = make_wav(tmp_path / "w.wav", 12.0)
    plan = audio.plan_chunks(12.0, [], target=5, window=1, overlap=1.0)
    paths = audio.cut(w, plan, tmp_path / "chunks")
    assert [p.name for p in paths] == ["000.wav", "001.wav", "002.wav"]
    assert abs(audio.probe(paths[0]).duration - 5.0) < 0.1


@pytest.mark.scenario("EDGE-corrupt")
def test_probe_rejects_too_short(tmp_path):
    with pytest.raises(InputError):
        audio.probe(make_wav(tmp_path / "blip.wav", 0.3))
