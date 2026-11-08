"""시나리오 커버리지 검사 (FR-027).

quickstart.md의 "시나리오 → 검증 단계 표"에서 1단계(✓) 시나리오 ID를 읽고, pytest 수집 결과의
scenario(...) 표시와 비교한다. 1단계 시나리오 중 테스트가 없는 것이 있으면 목록을 보여 주고 1로 끝난다.

    uv run python scripts/scenario_coverage.py [--json]
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
QUICKSTART = ROOT / "specs" / "001-local-transcribe-refine" / "quickstart.md"


def expand(raw: str) -> list[str]:
    """`US5-AS1~3` → US5-AS1, US5-AS2, US5-AS3."""
    m = re.fullmatch(r"(US\d+-AS)(\d+)~(\d+)", raw)
    if m:
        return [f"{m.group(1)}{i}" for i in range(int(m.group(2)), int(m.group(3)) + 1)]
    return [raw]


def table_ids() -> dict[str, list[bool]]:
    """ID → [1단계, 2단계, 3단계] 표시."""
    out: dict[str, list[bool]] = {}
    in_table = False
    for line in QUICKSTART.read_text(encoding="utf-8").splitlines():
        if line.startswith("## 시나리오"):
            in_table = True
            continue
        if in_table and line.startswith("## "):
            break
        if not in_table or not line.startswith("|") or line.startswith("|---") or "시나리오 |" in line:
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        sid = cells[0].split()[0]
        stages = ["✓" in c for c in cells[1:4]]
        for i in expand(sid):
            out[i] = stages
    return out


class _Collector:
    def __init__(self):
        self.ids: dict[str, set[str]] = {}
        self.by_node: dict[str, set[str]] = {}

    def pytest_collection_modifyitems(self, items):
        for item in items:
            kind = "gateway" if item.get_closest_marker("gateway") or item.get_closest_marker("gateway_manual") else "unit"
            for mark in item.iter_markers(name="scenario"):
                for a in mark.args:
                    self.ids.setdefault(a, set()).add(kind)
                    self.by_node.setdefault(item.nodeid, set()).add(a)


def _collect() -> _Collector:
    c = _Collector()
    code = pytest.main(["--collect-only", "-q", "-m", "", "-p", "no:cacheprovider", "--rootdir", str(ROOT),
                        str(ROOT / "tests")], plugins=[c])
    if code not in (0, 5):
        raise SystemExit(f"pytest 수집 실패(code {code})")
    return c


def collected() -> dict[str, set[str]]:
    return _collect().ids


def collected_by_node() -> dict[str, set[str]]:
    """nodeid → scenario ID 집합."""
    return _collect().by_node


def main() -> int:
    table = table_ids()
    have = collected()
    missing1 = [i for i, st in table.items() if st[0] and "unit" not in have.get(i, set())]
    missing2 = [i for i, st in table.items() if st[1] and "gateway" not in have.get(i, set())]
    unknown = sorted(set(have) - set(table))
    report = {"stage1_missing": missing1, "stage2_missing": missing2, "unknown_ids": unknown,
              "stage1_total": sum(1 for s in table.values() if s[0])}
    if "--json" in sys.argv:
        print(json.dumps(report, ensure_ascii=False))
    else:
        print(f"\n1단계 시나리오 {report['stage1_total']}개 중 테스트 없음 {len(missing1)}개: {', '.join(missing1) or '-'}")
        print(f"2단계(통합) 표시 없음 {len(missing2)}개: {', '.join(missing2) or '-'}")
        if unknown:
            print(f"표에 없는 scenario ID: {', '.join(unknown)}")
    return 1 if missing1 or unknown else 0


if __name__ == "__main__":
    sys.exit(main())
