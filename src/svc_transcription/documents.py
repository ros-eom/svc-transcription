"""문서 이름 규칙, 머리말, 스키마 검사 (contracts/folder-layout.md, FR-016~FR-019)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

import jsonschema
import yaml

from .errors import InputError, ProcessingError
from .sanitize import nfc

KST = timezone(timedelta(hours=9), "KST")
KIND_KO = {"transcript": "전사", "minutes": "회의록", "summary": "요약", "actions": "액션아이템"}
NAME_MAX_BYTES = 200
_FORBIDDEN = re.compile(r'[/\\:*?"<>|\x00-\x1f\x7f]')
PREFIX_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{4}$")
_SCHEMA_PATH = Path(__file__).parent / "schema" / "frontmatter.schema.json"


class SchemaError(ProcessingError):
    """도구가 만든 머리말이 계약을 어김(버그). 문서는 쓰지 않는다."""


def now_kst() -> datetime:
    return datetime.now(KST).replace(microsecond=0)


def iso_kst(dt: datetime) -> str:
    return dt.astimezone(KST).replace(microsecond=0).isoformat()


def prefix(dt: datetime) -> str:
    return dt.astimezone(KST).strftime("%Y-%m-%d %H%M")


def safe_name(raw: str, max_bytes: int = NAME_MAX_BYTES) -> str:
    name = _FORBIDDEN.sub("_", nfc(raw)).strip(" .")
    encoded = name.encode()
    if len(encoded) > max_bytes:
        name = encoded[:max_bytes].decode("utf-8", errors="ignore").rstrip(" .")
    return name


def doc_name(pfx: str, title: str, kind_ko: str) -> str:
    stem = safe_name(f"{pfx} {title} {kind_ko}", max_bytes=NAME_MAX_BYTES - len(".md"))
    return f"{stem}.md"


def unique_path(path: Path, force: bool) -> Path:
    if force or not path.exists():
        return path
    n = 2
    while True:
        cand = path.with_name(f"{path.stem} ({n}){path.suffix}")
        if not cand.exists():
            return cand
        n += 1


def resolve_within(root: Path, rel: str | Path) -> Path:
    """root 기준 상대 경로를 풀어 root 안인지 확인한다(상위 경로·심볼릭 링크 이탈 거부)."""
    rel = Path(nfc(str(rel)))
    if rel.is_absolute():
        raise InputError("목적지는 문서 폴더 기준 상대 경로여야 한다")
    root_r = root.resolve()
    target = (root_r / rel).resolve()
    try:
        target.relative_to(root_r)
    except ValueError:
        raise InputError("목적지가 문서 폴더 밖을 가리킨다") from None
    return target


def meeting_dir(docs_root: Path, parent: str, pfx: str, title: str) -> Path:
    base = resolve_within(docs_root, parent)
    d = base / safe_name(f"{pfx} {title}")
    return resolve_within(docs_root, d.relative_to(docs_root.resolve()))


@lru_cache(maxsize=1)
def _validator() -> jsonschema.protocols.Validator:
    schema = json.loads(_SCHEMA_PATH.read_text())
    return jsonschema.Draft202012Validator(schema)


def validate_frontmatter(fm: dict) -> None:
    errors = list(_validator().iter_errors(fm))
    if errors:
        # 오류 경로만 알린다(값에는 회의 내용이 있을 수 있다)
        where = sorted({"/".join(str(p) for p in e.absolute_path) or "(root)" for e in errors})
        raise SchemaError(f"머리말이 스키마를 어긴다: {', '.join(where)}")


def render(fm: dict, body: str) -> str:
    head = yaml.safe_dump(fm, allow_unicode=True, sort_keys=False, width=1000)
    return f"---\n{head}---\n{body}"


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".part")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def write_doc(path: Path, fm: dict, body: str, force: bool) -> Path:
    """스키마를 검사하고 덮어쓰기 규칙에 따라 문서를 쓴다. 실제로 쓴 경로를 돌려준다."""
    validate_frontmatter(fm)
    target = unique_path(path, force)
    atomic_write(target, render(fm, body))
    return target


def read_doc(path: Path) -> tuple[dict, str]:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        raise InputError("머리말이 없는 문서다")
    end = text.find("\n---\n", 4)
    if end < 0:
        raise InputError("머리말이 닫혀 있지 않다")
    fm = yaml.safe_load(text[4:end + 1]) or {}
    return fm, text[end + 5:]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()
