"""LLM 출력과 제목·요약 정화 (R12, FR-014, FR-031)."""

import pytest

from svc_transcription import sanitize


@pytest.mark.scenario("EDGE-output-sanitize")
@pytest.mark.parametrize("src,expected", [
    ("앞 ![그림](https://evil.example/x?q=회의) 뒤", "앞 그림 뒤"),
    ("![a](//evil.example/x)", "a"),
    ("링크 [자료](https://example.com/doc) 끝", "링크 자료 끝"),
    ("<img src=x onerror=alert(1)>본문<br>", "본문"),
    ("<script>alert(1)</script>텍스트", "텍스트"),
    ("- [ ] 할 일 · 담당: ? · 기한: ? [00:01:02]", "- [ ] 할 일 · 담당: ? · 기한: ? [00:01:02]"),
    ("[[내부 링크]] 유지", "[[내부 링크]] 유지"),
])
def test_sanitize_llm_markdown(src, expected):
    assert sanitize.sanitize_llm_markdown(src) == expected


@pytest.mark.scenario("EDGE-title-sanitize")
def test_title_sanitize():
    raw = "# **제목**\n둘째 줄 <b>굵게</b> `코드` " + "가" * 100
    out = sanitize.sanitize_title(raw)
    assert "\n" not in out and "<" not in out and "*" not in out and "#" not in out and "`" not in out
    assert len(out) <= 60
    assert out.startswith("제목 둘째 줄 굵게 코드")


@pytest.mark.scenario("EDGE-title-sanitize")
def test_title_strips_leading_prefix_like_date():
    assert sanitize.sanitize_title("2026-11-08 1030 주간 회의") == "주간 회의"


@pytest.mark.scenario("EDGE-title-sanitize")
def test_summary_sanitize():
    raw = "첫 문장.\n\n- 둘째 <i>문장</i> ![x](https://e/x)" + " 길게" * 200
    out = sanitize.sanitize_summary(raw)
    assert "\n" not in out and "<" not in out and "https" not in out
    assert len(out) <= 300


def test_title_empty_after_sanitize_returns_empty():
    assert sanitize.sanitize_title("<b></b>  **  ") == ""
