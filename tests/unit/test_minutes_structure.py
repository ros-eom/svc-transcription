"""회의록 구조 검사 (FR-033, R11): minutes@v3 주제별 표 형식(Confluence 붙여넣기용)."""

import pytest

from svc_transcription import refine
from tests.conftest import VALID_MINUTES

MINUTES = refine.load_template(refine.templates_dir(), "minutes")


def check(text):
    return refine.validate_structure(text, MINUTES)


def test_minutes_template_v3_is_topic_layout():
    assert MINUTES.version == 4 and MINUTES.ref == "minutes@v4"
    assert MINUTES.layout == "topics"
    assert MINUTES.topic_columns == ["구분", "세부 정책"]
    assert MINUTES.followup_columns == ["구분", "내용", "담당", "기한"]
    assert MINUTES.followup_groups == ["다른 부서 결정", "상대가 넘겨줄 것", "우리가 할 것", "다시 확인할 것"]
    for mark in ("✅", "⏳", "❓"):
        assert mark in MINUTES.map_prompt
    # 모델은 주제 묶기만 짧게 답한다(게이트웨이 timeout 120초). 표는 프로그램이 조립한다.
    assert '"ids"' in MINUTES.reduce_prompt
    assert refine.MERGE_MAX_TOKENS <= 800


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


NOTE_A = """주제: 일정 [00:00:10]
- 배포 일정: ✅ 다음 주 화요일에 배포한다
- 배경: 지난 배포 | 2건 지연
후속:
- 우리가 할 것 / 배포 준비 / ? / 다음 주 월요일
"""
NOTE_B = """**주제:** 배포 일정 다시 보기 [00:21:00]
- 배포 일정: ✅ 다음 주 화요일에 배포한다
- 롤백 기준: ⏳ 운영팀이 정한다
주제: 예산
- 추가 예산을 어떻게 할지 이야기함
후속:
- 확인 필요 / ❓ 예산 금액 / ? / ?
- 없음
"""


def test_parse_map_notes():
    topics, follows = refine.parse_map_notes(NOTE_B, window_start=1260.0)
    assert [(t.name, t.time) for t in topics] == [("배포 일정 다시 보기", "00:21:00"), ("예산", "00:21:00")]
    assert topics[0].rows == [("배포 일정", "✅ 다음 주 화요일에 배포한다"), ("롤백 기준", "⏳ 운영팀이 정한다")]
    assert topics[1].rows == [("내용", "추가 예산을 어떻게 할지 이야기함")]
    assert follows == [("다시 확인할 것", "❓ 예산 금액", "?", "?")]


def test_assemble_merges_topics_keeps_all_rows_and_passes_check():
    ta, fa = refine.parse_map_notes(NOTE_A, 0.0)
    tb, fb = refine.parse_map_notes(NOTE_B, 1260.0)
    topics = ta + tb
    body = refine.assemble_minutes(topics, fa + fb, [[0, 1], [2]], ["배포 일정", "예산"], MINUTES)
    assert check(body) == []
    assert body.index("## 1. 배포 일정 [00:00:10]") < body.index("## 2. 예산 [00:21:00]")
    assert body.count("| 배포 일정 | ✅ 다음 주 화요일에 배포한다 |") == 1  # 같은 행은 한 번
    assert "| 롤백 기준 | ⏳ 운영팀이 정한다 |" in body
    assert "| 배경 | 지난 배포 · 2건 지연 |" in body  # 칸 안의 | 는 · 로
    follow = body[body.index("## 후속 할 일"):]
    assert follow.index("우리가 할 것") < follow.index("다시 확인할 것")  # 구분 순서


def test_merge_groups_repairs_model_answer():
    topics = [refine.Topic("a", "00:00:01", []), refine.Topic("b", "00:00:02", []), refine.Topic("a", "00:20:00", [])]
    groups, names = refine.merge_groups('{"topics": [{"name": "A", "ids": [1, 1, 9]}]}', topics)
    assert sorted(i for g in groups for i in g) == [0, 1, 2]  # 빠진 번호는 따로, 중복·없는 번호는 버린다
    assert groups[0] == [0] and names[0] == "A"
    g2, n2 = refine.merge_groups("JSON 아님", topics)
    assert sorted(map(sorted, g2)) == [[0, 2], [1]]  # 실패하면 같은 이름끼리 묶는다


@pytest.mark.scenario("US2-AS5")
def test_unparseable_map_notes_saved_with_warnings(settings, gw):
    from svc_transcription.gateway import GatewayClient
    from svc_transcription.documents import read_doc
    from tests.conftest import make_transcript

    gw.chat_handler = lambda stage, body: "형식이 틀린 결과" if stage == "map" else None
    doc = make_transcript(settings.docs_root)
    res = refine.refine(settings, doc, "minutes", client=GatewayClient(settings))
    fm, _ = read_doc(res.doc_path)
    assert fm["warnings"]


# ---------------------------------------------------------------- T064 평가에서 나온 map 출력 흔들림(합성 예)

MESSY_NOTE = """주제: 출장비 규정 [00:01:00]
- 구분: 숙박비 · 상태: ✅ · 내용: 1박 상한은 12만 원이다.
- 구분: 문제점: 내용
- ✅ 문제점: 영수증 누락이 잦다.
- 출장비 규정: 교통비는 실비로 정산한다.
- 내용: 정산 양식을 새로 만든다.
- 담당: 총무팀
- 기한: 다음 달
- (구분): (상태) (내용)
주제: (주제 이름) [00:02:00]
- 배경: 설명
후속:
- 다른 부서 결정: 단가 정의, 상대가 넘겨줄 것: 단가 정의, 우리가 할 것: 단가 정의
- 우리가 할 것 / 출장 신청 화면을 만든다 / ? / ?
"""


def test_parse_strips_label_echo_and_placeholders():
    topics, follows = refine.parse_map_notes(MESSY_NOTE, 0.0)
    assert [t.name for t in topics] == ["출장비 규정"]  # 자리 표시 주제는 버린다
    rows = topics[0].rows
    assert ("숙박비", "✅ 1박 상한은 12만 원이다.") in rows  # "구분: · 상태: · 내용:" 이름표를 걷어낸다
    assert ("문제점", "✅ 영수증 누락이 잦다.") in rows  # 상태가 구분 앞에 와도 내용 앞으로
    assert ("내용", "교통비는 실비로 정산한다.") in rows  # 주제 이름을 구분으로 쓴 경우
    assert all(c not in ("내용", "(상태) (내용)") and "구분" not in label for label, c in rows)
    assert not any(label in ("담당", "기한") for label, _ in rows)
    # 주제 안에 섞인 "내용/담당/기한"은 후속 할 일로 옮기고, 템플릿을 그대로 따라 쓴 줄은 버린다
    assert ("다시 확인할 것", "정산 양식을 새로 만든다.", "총무팀", "다음 달") in follows
    assert ("우리가 할 것", "출장 신청 화면을 만든다", "?", "?") in follows
    assert len(follows) == 2


def test_minutes_v3_uses_ten_minute_windows():
    assert MINUTES.window_seconds == 600
    assert refine.window_seconds_for(MINUTES, 1200) == 600
    assert refine.window_seconds_for(MINUTES, 60) == 60  # 테스트·튜닝 값이 더 짧으면 그것을 쓴다


def test_map_prompt_has_concrete_example_and_policy_tone():
    assert "예시" in MINUTES.map_prompt and "한다" in MINUTES.map_prompt
    assert "(구분)" not in MINUTES.map_prompt  # 자리 표시를 그대로 따라 쓰지 않게 괄호 자리 표시를 쓰지 않는다
