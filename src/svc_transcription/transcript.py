"""구간 병합, 문단화, 전사 본문 형식 (research R3, FR-003, FR-004)."""

from __future__ import annotations

import re
from dataclasses import dataclass

EMPTY_BODY = "(인식된 말 없음)"
TOKENS_PER_CHAR = 0.6
_LINE = re.compile(r"^\[(\d{2}):(\d{2}):(\d{2})\]\s?(.*)$")


@dataclass
class Paragraph:
    start: float
    text: str


def merge_segments(pieces: list[tuple[float, float, list[dict]]]) -> list[dict]:
    """pieces = [(구간 시작, 겹침 길이, segments)]. 시각을 원본 기준으로 바꾸고 겹친 곳의 중복을 없앤다."""
    merged: list[dict] = []
    for offset, overlap, segs in pieces:
        last_end = merged[-1]["end"] if merged else 0.0
        for s in segs:
            text = (s.get("text") or "").strip()
            if not text:
                continue
            start = round(offset + float(s["start"]), 2)
            end = round(offset + float(s["end"]), 2)
            if overlap > 0 and start < last_end:
                continue
            merged.append({"start": start, "end": end, "text": text})
    return merged


def paragraphs(segments: list[dict], gap: float = 2.0, max_len: float = 60.0) -> list[Paragraph]:
    paras: list[Paragraph] = []
    texts: list[str] = []
    p_start = p_end = 0.0
    for s in segments:
        if texts and (s["start"] - p_end > gap or s["end"] - p_start > max_len):
            paras.append(Paragraph(p_start, " ".join(texts)))
            texts = []
        if not texts:
            p_start = s["start"]
        texts.append(s["text"])
        p_end = s["end"]
    if texts:
        paras.append(Paragraph(p_start, " ".join(texts)))
    return paras


def hms(seconds: float) -> str:
    t = int(seconds)
    return f"{t // 3600:02d}:{t % 3600 // 60:02d}:{t % 60:02d}"


def render_body(paras: list[Paragraph]) -> str:
    if not paras:
        return f"{EMPTY_BODY}\n"
    return "\n\n".join(f"[{hms(p.start)}] {p.text}" for p in paras) + "\n"


def parse_body(body: str) -> list[Paragraph]:
    out: list[Paragraph] = []
    for line in body.splitlines():
        m = _LINE.match(line.strip())
        if m:
            h, mi, s, text = m.groups()
            out.append(Paragraph(int(h) * 3600 + int(mi) * 60 + int(s), text.strip()))
        elif line.strip() and out and line.strip() != EMPTY_BODY:
            out[-1].text += " " + line.strip()  # 사용자가 문단 안에서 줄을 바꾼 경우
    return out


def windows(paras: list[Paragraph], seconds: float) -> list[list[Paragraph]]:
    groups: dict[int, list[Paragraph]] = {}
    for p in paras:
        groups.setdefault(int(p.start // seconds), []).append(p)
    return [groups[k] for k in sorted(groups)]


def as_text(paras: list[Paragraph]) -> str:
    return "\n".join(f"[{hms(p.start)}] {p.text}" for p in paras)


def estimate_tokens(text: str) -> int:
    return int(round(len(text) * TOKENS_PER_CHAR))
