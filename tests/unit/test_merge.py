"""구간 병합과 문단화 (R3, FR-003, FR-004)."""

import pytest

from svc_transcription import transcript


def seg(s, e, t):
    return {"start": s, "end": e, "text": t}


@pytest.mark.scenario("US1-AS1")
def test_merge_offsets_by_chunk_start():
    pieces = [
        (0.0, 0.0, [seg(0, 10, "가"), seg(10, 28.5, "나")]),
        (28.5, 0.0, [seg(0, 10, "다")]),
    ]
    merged = transcript.merge_segments(pieces)
    assert [(m["start"], m["end"], m["text"]) for m in merged] == [(0, 10, "가"), (10, 28.5, "나"), (28.5, 38.5, "다")]


def test_merge_drops_duplicates_in_overlap():
    # 두 번째 구간은 28.5초부터 시작(1.5초 겹침). 앞 구간 마지막 segment는 30.0초에 끝남
    pieces = [
        (0.0, 0.0, [seg(0, 20, "앞"), seg(20, 30, "경계 문장")]),
        (28.5, 1.5, [seg(0, 1.4, "경계 문장 일부"), seg(1.5, 10, "뒤")]),
    ]
    merged = transcript.merge_segments(pieces)
    assert [m["text"] for m in merged] == ["앞", "경계 문장", "뒤"]


def test_paragraphs_split_on_gap_and_length():
    segs = [seg(0, 5, "a"), seg(5.5, 10, "b"), seg(13, 20, "c"), seg(20, 70, "d"), seg(70, 75, "e")]
    paras = transcript.paragraphs(segs, gap=2.0, max_len=60.0)
    assert [(p.start, p.text) for p in paras] == [(0, "a b"), (13, "c d"), (70, "e")]


@pytest.mark.scenario("US1-AS1")
def test_render_and_parse_body_round_trip():
    paras = [transcript.Paragraph(0, "첫 문단"), transcript.Paragraph(3725.4, "둘째 문단")]
    body = transcript.render_body(paras)
    assert body == "[00:00:00] 첫 문단\n\n[01:02:05] 둘째 문단\n"
    back = transcript.parse_body(body)
    assert [(p.start, p.text) for p in back] == [(0, "첫 문단"), (3725, "둘째 문단")]


@pytest.mark.scenario("EDGE-silence")
def test_empty_transcript_body():
    assert transcript.render_body([]) == "(인식된 말 없음)\n"
    assert transcript.parse_body("(인식된 말 없음)\n") == []


def test_windows_group_by_time():
    paras = [transcript.Paragraph(t, f"p{t}") for t in (0, 500, 1199, 1200, 2500)]
    wins = transcript.windows(paras, seconds=1200)
    assert [[p.start for p in w] for w in wins] == [[0, 500, 1199], [1200], [2500]]


def test_estimate_tokens():
    assert transcript.estimate_tokens("가" * 1000) == 600
