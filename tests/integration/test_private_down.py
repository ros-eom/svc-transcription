"""2단계 수동 테스트: 로컬 모델(Ollama)을 끈 상태 (FR-011, US2-AS3).

사용자가 Ollama를 멈춘 뒤 이 테스트만 실행한다(quickstart.md 2단계 참고).
    uv run pytest -m gateway_manual tests/integration/test_private_down.py
"""

from __future__ import annotations

import pytest

from tests.conftest import make_transcript
from tests.integration.conftest import run_st

pytestmark = pytest.mark.gateway_manual


@pytest.mark.scenario("US2-AS3")
def test_refine_exits_4_when_private_down(real_env):
    doc = make_transcript(real_env["docs"])
    p = run_st(real_env, "refine", doc, "--template", "minutes")
    assert p.returncode == 4, f"exit {p.returncode}: Ollama가 켜져 있는지 확인(이 테스트는 꺼진 상태 전제)"
    assert "클라우드로 넘기지 않았다" in p.stderr
    assert not list(doc.parent.glob("*회의록*.md"))
