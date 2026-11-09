"""전사 문서 → 정제 문서(회의록·요약·액션아이템) (FR-009~FR-015, FR-033, research R11·R12).

- 별칭은 private 고정. --allow-cloud일 때만 smart. 설정으로 바꿀 수 없다.
- private 실패는 LocalModelUnavailable(종료 코드 4)로 끝난다. 다른 별칭으로 넘어가지 않는다.
- 구간(map) 결과는 AUDIO_ROOT/<audio_id>/refine/<name>@v<n>/NNN.json에 남겨 --resume에 쓴다.
"""

from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import yaml

from .config import REPO_ROOT, Settings
from .documents import (KIND_KO, atomic_write, iso_kst, now_kst, read_doc, sha256_file, unique_path,
                        write_doc)
from .errors import InputError, StError
from .gateway import CLOUD_ALIAS, DEFAULT_REFINE_ALIAS, GatewayClient
from .jobs import JobStore
from .logging import error_summary, get_logger
from .sanitize import nfc, sanitize_llm_markdown
from .transcript import Paragraph, estimate_tokens, hms, parse_body, windows

TOKEN_BUDGET = 14_000  # num_ctx 16384의 여유분 (contracts/gateway-usage.md)
MAP_MAX_TOKENS = 1500
REDUCE_MAX_TOKENS = 4500  # 주제별 표 회의록(약 3,000~6,000자, 글자당 0.6토큰 + 표 기호)
_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
_TIME_RE = re.compile(r"\[\d{2}:\d{2}:\d{2}\]")
_CHECK_RE = re.compile(r"^- \[ \] \S.* · 담당: \S.* · 기한: \S.*$")
_NONE_ITEMS = {"- 없음", "-"}


@dataclass
class Template:
    name: str
    version: int
    description: str
    map_prompt: str
    reduce_prompt: str
    required_sections: list[str] = field(default_factory=list)
    overview_section: str | None = None
    checklist_section: str | None = None
    evidence_sections: list[str] = field(default_factory=list)
    # layout: topics (minutes@v3) — 주제별 표 + 후속 할 일 표
    layout: str = "sections"
    topic_columns: list[str] = field(default_factory=list)
    followup_section: str | None = None
    followup_columns: list[str] = field(default_factory=list)
    followup_groups: list[str] = field(default_factory=list)

    @property
    def ref(self) -> str:
        return f"{self.name}@v{self.version}"


@dataclass
class RefineResult:
    doc_path: Path
    job_id: str
    windows: int
    warnings: list[str]
    metrics: dict = field(default_factory=dict)


# ------------------------------------------------------------------ 템플릿


def templates_dir() -> Path:
    return REPO_ROOT / "templates"


def _sections(text: str, names: set[str] | None = None) -> dict[str, str]:
    """`## 제목` 기준으로 나눈다. names가 있으면 그 제목만 경계로 본다(코드 블록 안 예시 제목 무시)."""
    out: dict[str, str] = {}
    current = None
    for line in text.splitlines():
        m = re.match(r"^## (.+?)\s*$", line)
        if m and (names is None or m.group(1) in names):
            current = m.group(1)
            out[current] = ""
        elif current:
            out[current] += line + "\n"
    return {k: v.strip() for k, v in out.items()}


def _parse_template(path: Path) -> Template:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        raise InputError("템플릿 머리말이 없다")
    end = text.find("\n---\n", 4)
    head = yaml.safe_load(text[4:end + 1]) or {}
    secs = _sections(text[end + 5:], {"map_prompt", "reduce_prompt"})
    return Template(
        name=head["name"], version=int(head["version"]), description=head.get("description", ""),
        map_prompt=secs["map_prompt"], reduce_prompt=secs["reduce_prompt"],
        required_sections=list(head.get("required_sections") or []),
        overview_section=head.get("overview_section"), checklist_section=head.get("checklist_section"),
        evidence_sections=list(head.get("evidence_sections") or []),
        layout=head.get("layout", "sections"), topic_columns=list(head.get("topic_columns") or []),
        followup_section=head.get("followup_section"), followup_columns=list(head.get("followup_columns") or []),
        followup_groups=list(head.get("followup_groups") or []),
    )


def list_templates(tdir: Path | None = None) -> list[Template]:
    tdir = tdir or templates_dir()
    return [_parse_template(p) for p in sorted(tdir.glob("*.md"))]


def load_template(tdir: Path | None, name: str) -> Template:
    tdir = tdir or templates_dir()
    names = [t.name for t in list_templates(tdir)]
    if not _NAME_RE.match(name or "") or name not in names:
        raise InputError(f"모르는 템플릿이다 (사용 가능: {', '.join(names)})")
    return _parse_template(tdir / f"{name}.md")


# ------------------------------------------------------------------ 구간


def window_text(paras: list[Paragraph]) -> str:
    return "\n".join(f"[{hms(p.start)}] {p.text}" for p in paras)


def _fits(paras: list[Paragraph], system_prompt: str, max_tokens: int, budget: int) -> bool:
    used = estimate_tokens(system_prompt) + estimate_tokens(window_text(paras)) + max_tokens
    return used <= budget


def _split_to_fit(paras: list[Paragraph], system_prompt: str, max_tokens: int, budget: int) -> list[list[Paragraph]]:
    if len(paras) <= 1 or _fits(paras, system_prompt, max_tokens, budget):
        return [paras]
    mid = len(paras) // 2
    return (_split_to_fit(paras[:mid], system_prompt, max_tokens, budget)
            + _split_to_fit(paras[mid:], system_prompt, max_tokens, budget))


def plan_windows(paras: list[Paragraph], seconds: float, system_prompt: str, max_tokens: int = MAP_MAX_TOKENS,
                 budget: int = TOKEN_BUDGET) -> list[list[Paragraph]]:
    """시각 기준 구간으로 나누고, 입력 예산을 넘는 구간은 문단 단위로 더 나눈다."""
    out: list[list[Paragraph]] = []
    for w in windows(paras, seconds):
        out.extend(_split_to_fit(w, system_prompt, max_tokens, budget))
    return out


# ------------------------------------------------------------------ 구조 검사


def validate_structure(text: str, tpl: Template) -> list[str]:
    """형식 문제 목록(내용은 넣지 않는다)."""
    if tpl.layout == "topics":
        return validate_topics(text, tpl)
    warnings: list[str] = []
    headings = [m.group(1).strip() for m in re.finditer(r"^## (.+)$", text, re.M)]
    missing = [s for s in tpl.required_sections if s not in headings]
    for s in missing:
        warnings.append(f"섹션 누락: {s}")
    present = [h for h in headings if h in tpl.required_sections]
    expected = [s for s in tpl.required_sections if s in present]
    if present != expected:
        warnings.append("섹션 순서가 템플릿과 다르다")
    secs = _sections(text)

    def items(name: str) -> list[str]:  # 들여쓴 하위 항목은 형식 검사에서 뺀다
        return [ln.strip() for ln in secs.get(name, "").splitlines() if ln.strip() and not ln[:1].isspace()]

    if tpl.overview_section and len(items(tpl.overview_section)) > 3:
        warnings.append(f"{tpl.overview_section}가 3줄을 넘는다")
    if tpl.checklist_section:
        bad = [ln for ln in items(tpl.checklist_section)
               if ln.startswith("-") and ln not in _NONE_ITEMS and not _CHECK_RE.match(ln)]
        if bad:
            warnings.append(f"{tpl.checklist_section} 형식 위반 {len(bad)}줄(- [ ] 할 일 · 담당 · 기한)")
    no_time = 0
    for s in tpl.evidence_sections:
        no_time += sum(1 for ln in items(s) if ln.startswith("-") and ln not in _NONE_ITEMS
                       and not _TIME_RE.search(ln))
    if no_time:
        warnings.append(f"근거 시각 없는 항목 {no_time}개")
    return warnings


# ------------------------------------------------------------------ 주제별 표 회의록(layout: topics)

_TOPIC_RE = re.compile(r"^## (\d+)\. (.+?) \[(\d{2}:\d{2}:\d{2})\]\s*$")
_SEP_RE = re.compile(r"^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")
STATUS_MARKS = ("✅", "⏳", "❓")
LEGEND = "✅ 확정 · ⏳ 다른 부서 결정 필요 · ❓ 확인 필요"
STT_NOTE = "> 음성 인식(STT) 결과로 만든 초안이다. 고유명사와 용어가 틀릴 수 있고, 애매한 곳은 ❓로 표시했다."


def _cells(line: str) -> list[str]:
    t = line.strip()
    if t.startswith("|"):
        t = t[1:]
    if t.endswith("|"):
        t = t[:-1]
    return [c.strip() for c in t.split("|")]


def _row(cells: list[str]) -> str:
    return "| " + " | ".join(cells) + " |"


def _tables(text: str) -> list[tuple[int, list[str]]]:
    """(시작 줄 번호, 표 줄들) 목록. `|`로 시작하는 연속된 줄을 표 하나로 본다."""
    out: list[tuple[int, list[str]]] = []
    cur: list[str] = []
    start = 0
    for i, line in enumerate(text.splitlines() + [""]):
        if line.lstrip().startswith("|"):
            if not cur:
                start = i
            cur.append(line)
        elif cur:
            out.append((start, cur))
            cur = []
    return out


def normalize_tables(text: str) -> str:
    """작은 모델의 표 흔들림을 고친다: 구분선 다시 쓰기, 남는 칸은 마지막 칸에 ` / `로 합치고 모자란 칸은 채운다."""
    out: list[str] = []
    rows: list[str] = []

    def flush() -> None:
        if not rows:
            return
        n = len(_cells(rows[0]))
        out.append(_row(_cells(rows[0])))
        out.append("|" + "|".join(["---"] * n) + "|")
        for r in rows[1:]:
            if _SEP_RE.match(r.strip()):
                continue
            c = _cells(r)
            if len(c) > n:
                c = c[:n - 1] + [" / ".join(x for x in c[n - 1:] if x)]
            out.append(_row(c + [""] * (n - len(c))))
        rows.clear()

    for line in text.splitlines():
        if line.lstrip().startswith("|"):
            rows.append(line)
        else:
            flush()
            out.append(line)
    flush()
    return "\n".join(out) + ("\n" if text.endswith("\n") else "")


def _topic_blocks(text: str, tpl: Template) -> tuple[list[tuple[str, str]], list[str], str | None, list[str]]:
    """(주제 제목, 본문) 목록, 형식이 틀린 `##` 제목들, 후속 할 일 본문, `##` 제목 순서."""
    topics: list[tuple[str, str]] = []
    bad: list[str] = []
    follow: str | None = None
    order: list[str] = []
    cur: list[str] | None = None
    kind = None
    for line in text.splitlines():
        if line.startswith("## "):
            m = _TOPIC_RE.match(line)
            if m:
                kind, cur = "topic", []
                topics.append((m.group(2).strip(), ""))
                order.append("topic")
            elif line[3:].strip() == tpl.followup_section:
                kind, cur = "follow", []
                follow = ""
                order.append("follow")
            else:
                kind, cur = "bad", None
                bad.append(line)
                order.append("bad")
            continue
        if kind == "topic":
            topics[-1] = (topics[-1][0], topics[-1][1] + line + "\n")
        elif kind == "follow":
            follow = (follow or "") + line + "\n"
    return topics, bad, follow, order


def _table_rows(block: str, columns: list[str]) -> list[list[str]] | None:
    """block 안에서 머리가 columns인 표의 데이터 행. 없으면 None."""
    for _, rows in _tables(block):
        if _cells(rows[0]) == columns:
            return [_cells(r) for r in rows[1:] if not _SEP_RE.match(r.strip())]
    return None


def validate_topics(text: str, tpl: Template) -> list[str]:
    warnings: list[str] = []
    if re.search(r"^# ", text, re.M):
        warnings.append("제목(#)을 쓰지 않는다")
    if re.search(r"^\s*- \[[ xX]\]", text, re.M):
        warnings.append("체크리스트 대신 후속 할 일 표를 쓴다")
    topics, bad, follow, order = _topic_blocks(text, tpl)
    if bad:
        warnings.append(f"주제 제목 형식 위반 {len(bad)}개(## 번호. 주제 [hh:mm:ss])")
    if not topics:
        warnings.append("주제 섹션이 없다")
    no_table = sum(1 for _, b in topics if _table_rows(b, tpl.topic_columns) is None)
    if no_table:
        warnings.append(f"표 없는 주제 {no_table}개(| {' | '.join(tpl.topic_columns)} |)")
    if follow is None:
        warnings.append(f"섹션 누락: {tpl.followup_section}")
    else:
        if order and order[-1] != "follow":
            warnings.append(f"{tpl.followup_section}은 마지막 섹션이어야 한다")
        rows = _table_rows(follow, tpl.followup_columns)
        if rows is None and follow.strip() and follow.strip() != "- 없음":
            warnings.append(f"{tpl.followup_section} 표 형식 위반(| {' | '.join(tpl.followup_columns)} |)")
        elif rows:
            badg = sum(1 for r in rows if r and r[0] not in tpl.followup_groups)
            if badg:
                warnings.append(f"{tpl.followup_section} 구분 값 위반 {badg}행")
    wrong = 0
    for _, rows in _tables(text):
        n = len(_cells(rows[0]))
        wrong += sum(1 for r in rows[1:] if not _SEP_RE.match(r.strip()) and len(_cells(r)) != n)
    if wrong:
        warnings.append(f"표 열 수 위반 {wrong}행")
    return warnings


def meeting_header(tfm: dict, result: str) -> str:
    """회의 정보 표(일시는 녹음 메타데이터로, 주제는 결과의 주제 제목으로)와 음성 인식 안내. 모델이 쓰지 않는다."""
    start = datetime.fromisoformat(str(tfm["recorded_at"]))
    dur = float(tfm.get("duration_s") or 0)
    end = start + timedelta(seconds=dur)
    end_s = end.strftime("%H:%M") if end.date() == start.date() else end.strftime("%Y-%m-%d %H:%M")
    when = f"{start.strftime('%Y-%m-%d %H:%M')}~{end_s} ({round(dur / 60)}분)"
    topics = [m.group(2).strip().replace("|", "·") for m in map(_TOPIC_RE.match, result.splitlines()) if m]
    rows = [["항목", "내용"], ["일시", when], ["참석자", ""], ["주제", ", ".join(topics)], ["표기", LEGEND]]
    table = [_row(rows[0]), "|---|---|"] + [_row(r) for r in rows[1:]]
    return "\n".join(table) + "\n\n" + STT_NOTE + "\n"


def section_item_counts(text: str, tpl: Template) -> dict[str, int]:
    """섹션별 항목 수(`- 없음` 제외). 내용 없이 분량을 보는 지표."""
    if tpl.layout == "topics":
        topics, _, follow, _ = _topic_blocks(text, tpl)
        cells = [r[1] for _, b in topics for r in (_table_rows(b, tpl.topic_columns) or []) if len(r) > 1]
        follow_rows = _table_rows(follow or "", tpl.followup_columns) or []
        counts = {"주제": len(topics)}
        for mark in STATUS_MARKS:
            counts[mark] = sum(c.count(mark) for c in cells) + sum(r[1].count(mark) for r in follow_rows if len(r) > 1)
        counts[tpl.followup_section or "후속"] = len(follow_rows)
        return counts
    secs = _sections(text)
    return {s: sum(1 for ln in secs.get(s, "").splitlines()
                   if ln.startswith("-") and ln.strip() not in _NONE_ITEMS and ln.strip() != "-")
            for s in tpl.required_sections}


_BARE_TIME = re.compile(r"[\[(（]?\b(\d{1,2}):(\d{2}):(\d{2})\b[\])）]?")


def normalize_items(text: str) -> str:
    """작은 모델의 흔한 형식 흔들림을 고친다: `*` 목록 → `-`, 대괄호 없는 시각 → `[hh:mm:ss]`."""
    out = []
    for line in text.splitlines():
        line = re.sub(r"^(\s*)[*•]\s+", r"\1- ", line)
        if line.lstrip().startswith("-"):
            line = _BARE_TIME.sub(lambda m: f"[{int(m.group(1)):02d}:{m.group(2)}:{m.group(3)}]", line)
        out.append(line)
    return "\n".join(out)


def _clean(text: str) -> str:
    return normalize_tables(normalize_items(sanitize_llm_markdown(_strip_fence(text))))


def _strip_fence(text: str) -> str:
    t = text.strip()
    if t.startswith("```"):
        lines = t.splitlines()[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        t = "\n".join(lines)
    return t.strip()


# ------------------------------------------------------------------ 정제


def refined_name(transcript: Path, kind_ko: str) -> str:
    stem = nfc(transcript.stem)
    m = re.match(r"^(.*) 전사(?: \(\d+\))?$", stem)
    base = m.group(1) if m else stem
    return f"{base} {kind_ko}.md"


def _load_transcript(settings: Settings, path: Path) -> tuple[Path, dict, list[Paragraph]]:
    path = Path(nfc(str(path))).resolve()
    try:
        path.relative_to(settings.docs_root.resolve())
    except ValueError:
        raise InputError("전사 문서는 문서 폴더(DOCS_ROOT) 안에 있어야 한다") from None
    if not path.is_file():
        raise InputError("전사 문서가 없다")
    fm, body = read_doc(path)
    if fm.get("schema") != "st/transcript@1":
        raise InputError("전사 문서가 아니다(머리말 schema가 st/transcript@1이 아님)")
    return path, fm, parse_body(body)


def refine(settings: Settings, transcript: Path, template: str, *, allow_cloud: bool = False,
           force: bool = False, resume: bool = False, client: GatewayClient | None = None,
           progress: Callable[[str], None] = lambda m: None) -> RefineResult:
    log = get_logger()
    tpl = load_template(templates_dir(), template)
    path, tfm, paras = _load_transcript(settings, transcript)
    alias = CLOUD_ALIAS if allow_cloud else DEFAULT_REFINE_ALIAS
    client = client or GatewayClient(settings)
    src_sha = sha256_file(path)
    aid = tfm["audio_id"]

    map_system = f"단계: map\n{tpl.map_prompt}"
    reduce_system = f"단계: reduce\n{tpl.reduce_prompt}"
    wins = plan_windows(paras, settings.refine_window_seconds, map_system) if paras else [[]]
    store = JobStore(settings.audio_root)
    key = f"{tpl.ref}:{src_sha[:12]}"
    prev = store.find_resumable(aid, "refine", key=key) if resume else None
    job = prev or store.create("refine", aid, len(wins), {"template": tpl.ref, "key": key,
                                                         "allow_cloud": allow_cloud, "force": force})
    store.start(job)
    wdir = settings.audio_root / aid / "refine" / tpl.ref
    t0 = time.monotonic()
    current: str = "-"
    try:
        notes: list[tuple[float, str]] = []
        done_before = 0
        for i, w in enumerate(wins):
            current = f"{i:03d}"
            wpath = wdir / f"{i:03d}.json"
            if resume and wpath.exists():
                saved = json.loads(wpath.read_text(encoding="utf-8"))
                if saved.get("source_sha256") == src_sha and saved.get("alias") == alias:
                    notes.append((saved["start"], saved["output"]))
                    done_before += 1
                    continue
            w_t0 = time.monotonic()
            user = f"<transcript>\n{window_text(w) or '(인식된 말 없음)'}\n</transcript>"
            out = client.chat([{"role": "system", "content": map_system}, {"role": "user", "content": user}],
                              alias=alias, max_tokens=MAP_MAX_TOKENS)
            out = _clean(out)
            start = w[0].start if w else 0.0
            atomic_write(wpath, json.dumps({"window": i, "start": start, "source_sha256": src_sha,
                                            "alias": alias, "output": out}, ensure_ascii=False, indent=1))
            notes.append((start, out))
            elapsed = time.monotonic() - w_t0
            store.chunk_done(job, current, elapsed, 1)
            progress(f"구간 {i + 1}/{len(wins)} 정리 완료 ({elapsed:.1f}초)")
        store.set_total(job, len(wins), len(wins))

        current = "reduce"
        progress("최종 정리 중")
        joined = "\n\n".join(f"### 구간 {i + 1} ({hms(s)}~)\n{o}" for i, (s, o) in enumerate(notes))
        messages = [{"role": "system", "content": reduce_system},
                    {"role": "user", "content": f"<notes>\n{joined}\n</notes>"}]
        result = _clean(client.chat(messages, alias=alias, max_tokens=REDUCE_MAX_TOKENS))
        warnings = validate_structure(result, tpl)
        if warnings:
            progress("형식 문제로 한 번 더 요청")
            retry = messages + [{"role": "assistant", "content": result},
                                {"role": "user", "content": "다음 형식 문제를 고쳐 전체를 다시 작성하라: "
                                                            + "; ".join(warnings)}]
            result = _clean(client.chat(retry, alias=alias, max_tokens=REDUCE_MAX_TOKENS))
            warnings = validate_structure(result, tpl)

        current = "write"
        kind_ko = KIND_KO[tpl.name] if tpl.name in KIND_KO else tpl.name
        fm = {
            "schema": "st/refined@1",
            "type": tpl.name,
            "title": f"{tfm['title']} {kind_ko}"[:80],
            "source": f"[[{nfc(path.stem)}]]",
            "source_sha256": src_sha,
            "template": tpl.ref,
            "model": alias,
            "windows": len(wins),
            "created_at": iso_kst(now_kst()),
        }
        if warnings:
            fm["warnings"] = warnings
        target = path.parent / refined_name(path, kind_ko)
        body = result.rstrip() + "\n"
        if tpl.layout == "topics":
            body = meeting_header(tfm, result) + "\n" + body
        written = write_doc(target if force else unique_path(target, False), fm, body, force=force)
        metrics = {"windows": len(wins), "elapsed_s": round(time.monotonic() - t0, 2),
                   "warnings": len(warnings), "chars": len(result), "alias": alias,
                   "map_chars": [len(o) for _, o in notes], "section_items": section_item_counts(result, tpl)}
        store.finish(job, **metrics)
        if warnings:
            log.info("형식 경고와 함께 저장", extra={"job_id": job.job_id, "status": "warnings"})
        return RefineResult(written, job.job_id, len(wins), warnings, metrics)
    except StError as e:
        s = error_summary(e)
        store.fail(job, s["type"], s["http_status"], current)
        raise
    except BaseException as e:
        store.fail(job, type(e).__name__, None, current)
        raise
