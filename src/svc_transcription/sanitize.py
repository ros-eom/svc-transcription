"""LLM 출력과 이름 정화 (research R12, FR-014, FR-016, FR-031)."""

from __future__ import annotations

import re
import unicodedata

TITLE_MAX = 60
SUMMARY_MAX = 300

_EXT_IMAGE = re.compile(r"!\[([^\]]*)\]\(\s*(?:https?:)?//[^)]*\)")
_EXT_LINK = re.compile(r"(?<!!)\[([^\]]+)\]\(\s*(?:https?:)?//[^)]*\)")
_SCRIPT = re.compile(r"<(script|style)\b[^>]*>.*?</\1\s*>", re.I | re.S)
_TAG = re.compile(r"</?[A-Za-z][^>]*>")
_PREFIX_LIKE = re.compile(r"^\d{4}-\d{2}-\d{2}(?: \d{4})?\s+")


def nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def sanitize_llm_markdown(text: str) -> str:
    """외부 이미지·외부 링크·HTML을 없앤다. 내부 [[링크]]와 체크리스트는 둔다."""
    text = nfc(text)
    text = _SCRIPT.sub("", text)
    text = _EXT_IMAGE.sub(lambda m: m.group(1), text)
    text = _EXT_LINK.sub(lambda m: m.group(1), text)
    text = _TAG.sub("", text)
    return text


def _plain(text: str) -> str:
    text = sanitize_llm_markdown(text)
    text = re.sub(r"[#*_`>|~]", "", text)
    text = re.sub(r"^\s*[-+]\s+", "", text, flags=re.M)
    text = re.sub(r"[\r\n\t]+", " ", text)
    text = re.sub(r"[\x00-\x1f\x7f]", "", text)
    text = re.sub(r"\s{2,}", " ", text)
    return text.strip().strip('"\'“”‘’').strip()


def sanitize_title(text: str) -> str:
    out = _PREFIX_LIKE.sub("", _plain(text))
    return out[:TITLE_MAX].rstrip()


def sanitize_summary(text: str) -> str:
    return _plain(text)[:SUMMARY_MAX].rstrip()
