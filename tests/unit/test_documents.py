"""이름 규칙, 머리말, 스키마 (FR-016~FR-018, contracts/folder-layout.md)."""

import filecmp
import unicodedata
from datetime import datetime
from pathlib import Path

import pytest

from svc_transcription import documents
from svc_transcription.documents import KST

REPO = Path(__file__).resolve().parents[2]


def _transcript_fm(**over):
    fm = {
        "schema": "st/transcript@1", "type": "transcript", "title": "주간 회의", "title_source": "model",
        "summary": "요약", "audio_id": "4d3a7470cfbf", "recorded_at": "2026-11-08T10:30:00+09:00",
        "recorded_at_source": "metadata", "duration_s": 3353, "language": "ko", "model": "stt",
        "created_at": "2026-11-08T19:00:00+09:00",
    }
    fm.update(over)
    return fm


def test_prefix_is_kst_date_time():
    dt = datetime(2026, 11, 8, 1, 30, tzinfo=KST)
    assert documents.prefix(dt) == "2026-11-08 0130"


def test_prefix_converts_utc_to_kst():
    from datetime import timezone

    dt = datetime(2026, 11, 6, 8, 26, 17, tzinfo=timezone.utc)
    assert documents.prefix(dt) == "2026-11-06 1726"


def test_doc_name():
    assert documents.doc_name("2026-11-08 1030", "주간회의", "전사") == "2026-11-08 1030 주간회의 전사.md"


@pytest.mark.parametrize("raw,expected", [
    ('a/b\\c:d*e?f"g<h>i|j', "a_b_c_d_e_f_g_h_i_j"),
    ("  ..제목..  ", "제목"),
    ("줄\n바꿈\t탭", "줄_바꿈_탭"),
])
def test_safe_name(raw, expected):
    assert documents.safe_name(raw) == expected


def test_safe_name_truncates_to_byte_limit():
    name = documents.safe_name("가" * 200, max_bytes=60)
    assert len(name.encode()) <= 60
    assert name == "가" * 20


@pytest.mark.scenario("EDGE-nfd")
def test_nfd_becomes_nfc():
    nfd = unicodedata.normalize("NFD", "새로운 녹음")
    out = documents.safe_name(nfd)
    assert out == unicodedata.normalize("NFC", "새로운 녹음")
    assert unicodedata.is_normalized("NFC", out)


@pytest.mark.scenario("US2-AS2")
def test_unique_path_adds_suffix_and_force(tmp_path):
    p = tmp_path / "2026-11-08 1030 a 회의록.md"
    assert documents.unique_path(p, force=False) == p
    p.write_text("x")
    assert documents.unique_path(p, force=False).name == "2026-11-08 1030 a 회의록 (2).md"
    (tmp_path / "2026-11-08 1030 a 회의록 (2).md").write_text("x")
    assert documents.unique_path(p, force=False).name == "2026-11-08 1030 a 회의록 (3).md"
    assert documents.unique_path(p, force=True) == p


def test_frontmatter_round_trip(tmp_path):
    p = tmp_path / "x.md"
    fm = _transcript_fm(title='콜론: "따옴표" 포함')
    documents.write_doc(p, fm, "[00:00:00] 본문\n", force=False)
    got_fm, body = documents.read_doc(p)
    assert got_fm == fm
    assert body == "[00:00:00] 본문\n"


def test_write_doc_does_not_overwrite(tmp_path):
    p = tmp_path / "x.md"
    first = documents.write_doc(p, _transcript_fm(), "a\n", force=False)
    second = documents.write_doc(p, _transcript_fm(), "b\n", force=False)
    assert first == p and second.name == "x (2).md"
    assert documents.read_doc(p)[1] == "a\n"


@pytest.mark.parametrize("bad", [
    {"title": "2026-11-08 1030 주간 회의"},
    {"summary": "경로 /Users/someone/x"},
    {"extra": 1},
    {"audio_id": "XYZ"},
])
def test_schema_rejects(tmp_path, bad):
    with pytest.raises(documents.SchemaError):
        documents.write_doc(tmp_path / "x.md", _transcript_fm(**bad), "a\n", force=False)
    assert not (tmp_path / "x.md").exists()


def test_packaged_schema_matches_contract():
    contract = REPO / "specs/001-local-transcribe-refine/contracts/frontmatter.schema.json"
    packaged = REPO / "src/svc_transcription/schema/frontmatter.schema.json"
    assert filecmp.cmp(contract, packaged, shallow=False)


def test_sha256_file(tmp_path):
    p = tmp_path / "a"
    p.write_bytes(b"abc")
    assert documents.sha256_file(p) == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
