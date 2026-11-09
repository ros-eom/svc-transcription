"""회의록 구조 검사 (FR-033, R11): minutes@v3 주제별 표 형식(Confluence 붙여넣기용)."""

import pytest

from svc_transcription import refine
from tests.conftest import VALID_MINUTES

MINUTES = refine.load_template(refine.templates_dir(), "minutes")


def check(text):
    return refine.validate_structure(text, MINUTES)


def test_minutes_template_v3_is_topic_layout():
    assert MINUTES.version == 3 and MINUTES.ref == "minutes@v3"
    assert MINUTES.layout == "topics"
    assert MINUTES.topic_columns == ["구분", "세부 정책"]
    assert MINUTES.followup_columns == ["구분", "내용", "담당", "기한"]
    assert MINUTES.followup_groups == ["다른 부서 결정", "상대가 넘겨줄 것", "우리가 할 것", "다시 확인할 것"]
    for mark in ("✅", "⏳", "❓"):
        assert mark in MINUTES.map_prompt and mark in MINUTES.reduce_prompt
    assert refine.REDUCE_MAX_TOKENS >= 4000


@pytest.mark.scenario("US2-AS5")
def test_valid_minutes_has_no_warnings():
    assert check(VALID_MINUTES) == []


@pytest.mark.scenario("US2-AS5")
def test_topic_heading_needs_number_and_time():
    w = check(VALID_MINUTES.replace("## 2. 예산 [00:00:20]", "## 예산"))
    assert any("주제 제목" in x for x in w)


@pytest.mark.scenario("US2-AS5")
def test_topic_without_table_warns():
    text = VALID_MINUTES.replace("| 추가 예산 | ⏳ 재무팀이 정한다 |\n| 금액 | ❓ 300만 원인지 다시 확인한다 |\n", "")
    text = text.replace("## 2. 예산 [00:00:20]\n\n| 구분 | 세부 정책 |\n|---|---|\n", "## 2. 예산 [00:00:20]\n\n- 예산 이야기\n")
    assert any("표 없는 주제" in x for x in check(text))


@pytest.mark.scenario("US2-AS5")
def test_followup_section_required_and_last():
    no_follow = VALID_MINUTES[:VALID_MINUTES.index("## 후속 할 일")]
    assert any("후속 할 일" in x for x in check(no_follow))
    moved = VALID_MINUTES.replace("## 1. 일정", "## 후속 할 일 TMP").replace("## 후속 할 일\n", "## 1. 일정 [00:00:10]\n")
    assert check(moved)


def test_followup_group_values():
    text = VALID_MINUTES.replace("| 우리가 할 것 | 배포 준비", "| 기타 | 배포 준비")
    assert any("구분" in x for x in check(text))


def test_no_h1_and_no_checklist():
    assert any("제목(#)" in x for x in check("# 회의록\n\n" + VALID_MINUTES))
    assert any("체크리스트" in x for x in check(VALID_MINUTES + "\n- [ ] 할 일\n"))


def test_normalize_tables_fixes_column_counts():
    raw = "| 구분 | 세부 정책 |\n|---|---|\n| a | ✅ x | y | z |\n| b |\n"
    out = refine.normalize_tables(raw)
    rows = out.splitlines()
    assert rows[2] == "| a | ✅ x / y / z |"
    assert rows[3] == "| b |  |"
    assert check(VALID_MINUTES.replace("| 배경 | 지난 배포에서 2건이 늦었다 |", "| 배경 | 지난 | 배포 |")) != []
    assert check(refine.normalize_tables(VALID_MINUTES.replace("| 배경 | 지난 배포에서 2건이 늦었다 |",
                                                               "| 배경 | 지난 | 배포 |"))) == []


def test_meeting_header_from_metadata():
    head = refine.meeting_header({"recorded_at": "2026-11-06T16:30:23+09:00", "duration_s": 3353.57}, VALID_MINUTES)
    assert "| 일시 | 2026-11-06 16:30~17:26 (56분) |" in head
    assert "| 참석자 |  |" in head
    assert "| 주제 | 일정, 예산 |" in head
    assert "✅ 확정 · ⏳ 다른 부서 결정 필요 · ❓ 확인 필요" in head
    assert "음성 인식" in head


def test_topic_metrics():
    m = refine.section_item_counts(VALID_MINUTES, MINUTES)
    assert m == {"주제": 2, "✅": 1, "⏳": 2, "❓": 2, "후속 할 일": 3}


def test_warnings_contain_no_content():
    text = VALID_MINUTES.replace("## 2. 예산 [00:00:20]", "## 비밀 프로젝트")
    assert all("비밀" not in x for x in check(text))


@pytest.mark.scenario("US2-AS5")
def test_retry_once_then_save_with_warnings(settings, gw):
    from svc_transcription.gateway import GatewayClient
    from svc_transcription.documents import read_doc
    from tests.conftest import make_transcript

    gw.chat_handler = lambda stage, body: "## 개요\n- 형식이 틀린 결과" if stage == "reduce" else None
    doc = make_transcript(settings.docs_root)
    res = refine.refine(settings, doc, "minutes", client=GatewayClient(settings))
    assert [c.stage for c in gw.chat_calls].count("reduce") == 2
    fm, _ = read_doc(res.doc_path)
    assert fm["warnings"]
