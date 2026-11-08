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


def rename_meeting(docs_root: Path, target: Path, new_title: str, audio_root: Path | None = None) -> Path:
    """회의 디렉토리와 그 안 문서 이름을 바꾼다. prefix는 유지한다(FR-032).

    전사 머리말 title(title_source: user), 정제 문서의 source 링크와 title, recording.json의 문서 경로를 함께 바꾼다.
    """
    from .sanitize import sanitize_title

    root = docs_root.resolve()
    target = Path(nfc(str(target))).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        raise InputError("문서 폴더 밖의 경로다") from None
    mdir = target if target.is_dir() else target.parent
    if not mdir.is_dir() or mdir == root:
        raise InputError("회의 디렉토리를 찾을 수 없다")
    name = nfc(mdir.name)
    pfx = name[:15]
    old_title = name[16:]
    if not PREFIX_RE.match(pfx) or not old_title:
        raise InputError("회의 디렉토리 이름이 '<YYYY-MM-DD HHmm> <제목>' 형식이 아니다")
    new_title = nfc(new_title).strip()
    if not new_title:
        raise InputError("새 제목이 비어 있다")
    new_dir = mdir.parent / safe_name(f"{pfx} {new_title}")
    if new_dir.exists() and new_dir.resolve() != mdir.resolve():
        raise InputError("같은 이름의 회의 디렉토리가 이미 있다")
    fm_title = sanitize_title(new_title) or "회의"
    old_stem, new_stem = f"{pfx} {old_title} ", safe_name(f"{pfx} {new_title}") + " "

    renames: list[tuple[Path, Path]] = []
    for doc in sorted(mdir.glob("*.md")):
        dname = nfc(doc.name)
        new_name = new_stem + dname[len(old_stem):] if dname.startswith(old_stem) else dname
        try:
            fm, body = read_doc(doc)
        except InputError:
            fm = None
        if fm and fm.get("schema") == "st/transcript@1":
            fm["title"], fm["title_source"] = fm_title, "user"
        elif fm and fm.get("schema") == "st/refined@1":
            src = str(fm.get("source", ""))
            inner = src[2:-2] if src.startswith("[[") and src.endswith("]]") else ""
            if inner.startswith(old_stem):
                fm["source"] = f"[[{new_stem}{inner[len(old_stem):]}]]"
            fm["title"] = f"{fm_title} {KIND_KO.get(fm.get('type'), '')}".strip()
        if fm and fm.get("schema") in ("st/transcript@1", "st/refined@1"):
            validate_frontmatter(fm)
            atomic_write(doc, render(fm, body))
        if new_name != dname:
            renames.append((doc, doc.with_name(new_name)))
    for old, new in renames:
        old.rename(new)
    if new_dir != mdir:
        mdir.rename(new_dir)

    if audio_root is not None:
        old_rel = mdir.relative_to(root).as_posix() + "/"
        new_rel = new_dir.relative_to(root).as_posix() + "/"
        mapping = {nfc(o.name): n.name for o, n in renames}
        for rec_path in audio_root.glob("*/recording.json"):
            rec = json.loads(rec_path.read_text(encoding="utf-8"))
            changed = False
            out = []
            for t in rec.get("transcripts", []):
                if t.startswith(old_rel):
                    fname = t[len(old_rel):]
                    t = new_rel + mapping.get(fname, fname)
                    changed = True
                out.append(t)
            if changed:
                rec["transcripts"] = out
                atomic_write(rec_path, json.dumps(rec, ensure_ascii=False, indent=1))
    return new_dir
