"""정제 구간 나누기와 map-reduce 호출 수 (FR-012, R11)."""

import pytest

from svc_transcription import refine
from svc_transcription.gateway import GatewayClient
from svc_transcription.transcript import Paragraph, estimate_tokens
from tests.conftest import make_transcript


def test_windows_follow_timestamps():
    paras = [Paragraph(t, "말") for t in (0, 600, 1199, 1200, 2400, 3500)]
    wins = refine.plan_windows(paras, seconds=1200, system_prompt="s", max_tokens=1200)
    assert [[p.start for p in w] for w in wins] == [[0, 600, 1199], [1200], [2400, 3500]]


@pytest.mark.scenario("US2-AS6")
def test_window_split_when_over_budget():
    paras = [Paragraph(i * 300, "가" * 9000) for i in range(4)]  # 한 구간(1,200초) 안에 21,600토큰
    system = "지시" * 100
    wins = refine.plan_windows(paras, seconds=1200, system_prompt=system, max_tokens=1200, budget=14_000)
    assert sum(len(w) for w in wins) == 4
    assert len(wins) >= 2
    for w in wins:
        text = refine.window_text(w)
        assert estimate_tokens(system) + estimate_tokens(text) + 1200 <= 14_000


@pytest.mark.scenario("US2-AS6")
def test_map_per_window_then_one_reduce(settings, gw):
    # 1시간 분량: 60초마다 문단 → 회의록(minutes@v4)은 600초 구간 6개(설정 1,200초보다 템플릿 값이 짧다)
    doc = make_transcript(settings.docs_root, [(i * 60.0, f"문단{i}") for i in range(60)])
    settings.refine_window_seconds = 1200
    res = refine.refine(settings, doc, "minutes", client=GatewayClient(settings))
    stages = [c.stage for c in gw.chat_calls]
    assert stages == ["map"] * 6 + ["reduce"]
    assert res.windows == 6
    # 앞·중간·끝 구간이 모두 map 입력에 들어갔다
    firsts = [c.body["messages"][-1]["content"] for c in gw.chat_calls[:6]]
    assert "[00:00:00]" in firsts[0] and "[00:30:00]" in firsts[3] and "[00:59:00]" in firsts[5]
