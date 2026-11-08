"""평가 보고서 생성 (FR-030).

입력: .reports/*.xml(junit), AUDIO_ROOT/jobs/*.json(작업 지표), quickstart.md 시나리오 표.
출력: specs/001-local-transcribe-refine/evaluation.md

전사·정제 문서는 열지 않는다. 문서 제목도 쓰지 않는다(회의 내용일 수 있다). audio_id와 지표만 쓴다.

    uv run python scripts/eval_report.py [--audio-root <경로>] [--out <경로>]
"""

from __future__ import annotations

import argparse
import json
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

from scenario_coverage import collected_by_node, table_ids  # noqa: E402

FEATURE = ROOT / "specs" / "001-local-transcribe-refine"
KST = timezone(timedelta(hours=9))
STAGE_FILES = {1: ["unit.xml"], 2: ["gateway.xml", "manual.xml"]}
MARK = {"passed": "✅", "failed": "❌", "skipped": "⏭", None: "—"}


# ------------------------------------------------------------------ 테스트 결과


def junit_results(path: Path) -> dict[str, str]:
    """nodeid → passed/failed/skipped."""
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for tc in ET.parse(path).getroot().iter("testcase"):
        cls, name = tc.get("classname", ""), tc.get("name", "")
        nodeid = cls.replace(".", "/") + ".py::" + name
        if tc.find("failure") is not None or tc.find("error") is not None:
            out[nodeid] = "failed"
        elif tc.find("skipped") is not None:
            out[nodeid] = "skipped"
        else:
            out[nodeid] = "passed"
    return out


def combine(results: list[str]) -> str | None:
    if not results:
        return None
    if "failed" in results:
        return "failed"
    if all(r == "skipped" for r in results):
        return "skipped"
    return "passed"


def scenario_results(stage: int, node_ids: dict[str, set[str]]) -> dict[str, str | None]:
    res: dict[str, str] = {}
    for f in STAGE_FILES[stage]:
        res.update(junit_results(ROOT / ".reports" / f))
    by_sid: dict[str, list[str]] = {}
    for nodeid, sids in node_ids.items():
        base = nodeid.split("[")[0]
        hits = [v for k, v in res.items() if k == nodeid or k.split("[")[0] == base]
        for sid in sids:
            by_sid.setdefault(sid, []).extend(hits)
    return {sid: combine(v) for sid, v in by_sid.items()}


# ------------------------------------------------------------------ 작업 지표


def load_jobs(audio_root: Path) -> list[dict]:
    d = audio_root / "jobs"
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(d.glob("*.json"))] if d.exists() else []


def job_rows(jobs: list[dict]) -> tuple[list[dict], list[dict]]:
    tr, rf = [], []
    for j in jobs:
        m = j.get("metrics", {})
        chunks = m.get("chunks", {})
        if j["kind"] == "transcribe":
            per = [c.get("elapsed_s", 0) for c in chunks.values()] if isinstance(chunks, dict) else []
            dur = m.get("duration_s")
            el = m.get("elapsed_s")
            tr.append({
                "job": j["job_id"], "audio_id": j["audio_id"], "status": j["status"],
                "duration_s": dur, "chunks": j.get("chunks_total"), "elapsed_s": el,
                "max_chunk_s": max(per) if per else None,
                "rtf": round(el / dur, 3) if el and dur else None,
                "retries": sum(max(0, c.get("attempts", 1) - 1) for c in chunks.values()) if isinstance(chunks, dict) else 0,
                "title_source": m.get("title_source"),
            })
        elif j["kind"] == "refine":
            rf.append({"job": j["job_id"], "audio_id": j["audio_id"], "status": j["status"],
                       "template": j.get("options", {}).get("template"), "windows": m.get("windows"),
                       "elapsed_s": m.get("elapsed_s"), "warnings": m.get("warnings"), "alias": m.get("alias")})
    return tr, rf


def fmt(v) -> str:
    return "—" if v is None else str(v)


# ------------------------------------------------------------------ 보고서


def build(audio_root: Path) -> str:
    table = table_ids()
    node_ids = collected_by_node()
    s1, s2 = scenario_results(1, node_ids), scenario_results(2, node_ids)
    tr, rf = job_rows(load_jobs(audio_root))
    done_tr = [t for t in tr if t["status"] == "done"]
    done_rf = [r for r in rf if r["status"] == "done"]

    L: list[str] = []
    L.append("# Evaluation: 로컬 회의 녹음 전사·정제 (001)")
    L.append("")
    L.append(f"생성: {datetime.now(KST).strftime('%Y-%m-%d %H:%M')} KST · `scripts/eval_report.py`가 만들었다. "
             "회의 내용(본문·제목)은 담지 않는다. 빈칸(`(사용자)`)은 사용자가 채운다.")
    L.append("")
    L.append("## 1. 시나리오별 결과")
    L.append("")
    L.append("| 시나리오 | 1단계(모킹) | 2단계(통합) | 3단계(인수) |")
    L.append("|---|---|---|---|")
    failures: list[str] = []
    for sid, stages in table.items():
        c1 = MARK[s1.get(sid)] if stages[0] else ""
        c2 = MARK[s2.get(sid)] if stages[1] else ""
        c3 = ("관찰 " + ("있음" if done_tr else "없음") + " · (사용자)") if stages[2] else ""
        if stages[0] and s1.get(sid) != "passed":
            failures.append(f"{sid}: 1단계 {s1.get(sid) or '결과 없음'}")
        if stages[1] and s2.get(sid) not in ("passed",):
            failures.append(f"{sid}: 2단계 {s2.get(sid) or '결과 없음'}")
        L.append(f"| {sid} | {c1} | {c2} | {c3} |")
    L.append("")

    L.append("## 2. 성공 기준(SC)")
    L.append("")
    L.append("| SC | 측정값 | 판정 |")
    L.append("|---|---|---|")
    hour = [t for t in done_tr if (t["duration_s"] or 0) >= 3600]
    if hour:
        worst = max(hour, key=lambda t: t["elapsed_s"] or 0)
        L.append(f"| SC-001 1시간 전사 ≤15분 | 최대 {worst['elapsed_s']}초(녹음 {worst['duration_s']}초, "
                 f"{len(hour)}건) | {'PASS' if (worst['elapsed_s'] or 0) <= 900 else 'FAIL'} |")
        ids = {t["audio_id"] for t in hour}
        hr = [r for r in done_rf if r["audio_id"] in ids and (r["template"] or "").startswith("minutes")]
        if hr:
            w = max(hr, key=lambda r: r["elapsed_s"] or 0)
            L.append(f"| SC-002 회의록 ≤5분 | 최대 {w['elapsed_s']}초({len(hr)}건) | "
                     f"{'PASS' if (w['elapsed_s'] or 0) <= 300 else 'FAIL'} |")
        else:
            L.append("| SC-002 회의록 ≤5분 | 1시간 이상 녹음의 회의록 작업 없음 | 미측정 |")
    else:
        L.append("| SC-001 1시간 전사 ≤15분 | 1시간 이상 녹음 작업 없음 | 미측정 |")
        L.append("| SC-002 회의록 ≤5분 | 1시간 이상 녹음 작업 없음 | 미측정 |")

    def verdict(*sids: str, stage2: bool = False) -> str:
        rs = [s1.get(s) for s in sids] + ([s2.get(s) for s in sids] if stage2 else [])
        rs = [r for r in rs if r is not None]
        return "PASS" if rs and all(r == "passed" for r in rs) else ("FAIL" if "failed" in rs else "미측정")

    L.append(f"| SC-003 명령 2개 이내 | `st transcribe … --refine minutes` 한 번(테스트) | {verdict('SC-003', stage2=True)} |")
    L.append(f"| SC-004 외부 전송 0건 | 실행 중 lsof 원격 연결이 loopback뿐(2단계), 게이트웨이 주소 loopback 강제 | "
             f"{verdict('US4-AS1', stage2=True)} |")
    L.append(f"| SC-005 재처리 0건 | --resume 시 끝난 구간 재요청 없음(1·2단계) | {verdict('US4-AS1', stage2=True)} |")
    L.append(f"| SC-006 덮어쓰기 0건 | ` (n)` 규칙·--force만 덮어씀(1단계) | {verdict('US2-AS2', 'US1-AS4')} |")
    L.append("| SC-007 경계 누락·중복 0건 | 병합 테스트 통과, 실제 회의는 사용자 검수 | (사용자) |")
    L.append(f"| SC-008 doctor 100% | 잘못된 설정별 판정(1단계) | {verdict('US5-AS1', 'US5-AS2', 'US5-AS3')} |")
    L.append("| SC-009 쓸 만한 회의록 | 사용자 판정 | (사용자) |")
    complete = not failures
    L.append(f"| SC-010 보고서 완결 | 자동 테스트 시나리오 실패 {len(failures)}건 | "
             f"{'PASS(사용자 칸 제외)' if complete else 'FAIL'} |")
    L.append("")

    L.append("## 3. 인수 검증 작업 지표")
    L.append("")
    if tr:
        L.append("| 작업 | audio_id | 상태 | 녹음(초) | 구간 | 소요(초) | 최대 구간(초) | RTF | 재시도 | 제목 출처 |")
        L.append("|---|---|---|---|---|---|---|---|---|---|")
        for t in tr:
            L.append(f"| {t['job']} | {t['audio_id']} | {t['status']} | {fmt(t['duration_s'])} | {fmt(t['chunks'])} | "
                     f"{fmt(t['elapsed_s'])} | {fmt(t['max_chunk_s'])} | {fmt(t['rtf'])} | {t['retries']} | "
                     f"{fmt(t['title_source'])} |")
    else:
        L.append("전사 작업 없음.")
    L.append("")
    if rf:
        L.append("| 작업 | audio_id | 상태 | 템플릿 | 별칭 | 구간 | 소요(초) | 형식 경고 |")
        L.append("|---|---|---|---|---|---|---|---|")
        for r in rf:
            L.append(f"| {r['job']} | {r['audio_id']} | {r['status']} | {fmt(r['template'])} | {fmt(r['alias'])} | "
                     f"{fmt(r['windows'])} | {fmt(r['elapsed_s'])} | {fmt(r['warnings'])} |")
    else:
        L.append("정제 작업 없음.")
    L.append("")

    L.append("## 4. 실패와 후속 작업")
    L.append("")
    L.extend(f"- {f}" for f in failures) if failures else L.append("- 자동 테스트 실패 없음.")
    L.append("")
    L.append("## 5. 사용자 판정")
    L.append("")
    L.append("- SC-007 경계 누락·중복: (사용자)")
    L.append("- SC-009 회의록 품질(손질해서 쓸 만한가): (사용자)")
    L.append("- 녹음기 creation_time이 녹음 시작인지 끝인지(R5): (사용자)")
    L.append("- 고유명사 오류 경향(Whisper 용어집 검토용): (사용자)")
    L.append("")
    return "\n".join(L)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--audio-root", type=Path, default=None)
    ap.add_argument("--out", type=Path, default=FEATURE / "evaluation.md")
    a = ap.parse_args()
    audio_root = a.audio_root
    if audio_root is None:
        from svc_transcription.config import load_settings

        audio_root = load_settings().audio_root
    a.out.write_text(build(audio_root), encoding="utf-8")
    print(f"작성: {a.out.relative_to(ROOT) if a.out.is_relative_to(ROOT) else a.out.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
