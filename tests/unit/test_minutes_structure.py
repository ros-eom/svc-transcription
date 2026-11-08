"""회의록 구조 검사 (FR-033, R11)."""

import pytest

from svc_transcription import refine
from tests.conftest import VALID_MINUTES

MINUTES = refine.load_template(refine.templates_dir(), "minutes")


def check(text):
    return refine.validate_structure(text, MINUTES)


@pytest.mark.scenario("US2-AS5")
def test_valid_minutes_has_no_warnings():
    assert check(VALID_MINUTES) == []


@pytest.mark.scenario("US2-AS5")
def test_missing_and_out_of_order_sections():
    text = VALID_MINUTES.replace("## 결정 사항", "## 결정").replace("## 참석자\n-\n", "")
    w = check(text)
    assert any("결정 사항" in x for x in w) and any("참석자" in x for x in w)
    swapped = VALID_MINUTES.replace("## 개요", "## TMP").replace("## 주요 논의", "## 개요").replace("## TMP", "## 주요 논의")
    assert any("순서" in x for x in check(swapped))


def test_overview_max_three_lines():
    text = VALID_MINUTES.replace("- 둘째 줄\n", "- 둘째 줄\n- 셋째\n- 넷째\n")
    assert any("개요" in x for x in check(text))


def test_action_items_must_be_checklist():
    text = VALID_MINUTES.replace("- [ ] 배포 준비 · 담당: ? · 기한: ? [00:00:30]", "- 배포 준비 [00:00:30]")
    assert any("액션아이템" in x for x in check(text))


def test_items_need_evidence_time():
    text = VALID_MINUTES.replace("- 일정 논의 [00:00:10]", "- 일정 논의")
    assert any("근거 시각" in x for x in check(text))


def test_warnings_contain_no_content():
    text = VALID_MINUTES.replace("- 일정 논의 [00:00:10]", "- 비밀 프로젝트 논의")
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
    assert res.warnings == fm["warnings"]


def test_normalize_items_fixes_bullets_and_bare_times():
    text = "## 주요 논의\n* 일정 논의 00:01:02\n- 예산 (0:02:03)\n- 이미 맞음 [00:03:04]\n개요 1:00:00 문장"
    out = refine.normalize_items(text)
    assert out.splitlines()[1] == "- 일정 논의 [00:01:02]"
    assert out.splitlines()[2] == "- 예산 [00:02:03]"
    assert out.splitlines()[3] == "- 이미 맞음 [00:03:04]"
    assert out.splitlines()[4] == "개요 1:00:00 문장"  # 목록이 아닌 줄은 건드리지 않는다
