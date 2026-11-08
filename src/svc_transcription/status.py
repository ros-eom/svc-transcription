"""작업 상태와 다시 만들어야 할 정제 문서 (FR-021)."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path

from .config import Settings
from .documents import read_doc, sha256_file
from .errors import InputError
from .jobs import JobStore
from .sanitize import nfc

JOB_FIELDS = ("job_id", "kind", "audio_id", "status", "chunks_done", "chunks_total", "updated_at", "error")


def _rel(settings: Settings, p: Path) -> str:
    return p.resolve().relative_to(settings.docs_root.resolve()).as_posix()


def stale_docs(settings: Settings) -> list[dict]:
    root = settings.docs_root
    out: list[dict] = []
    for doc in sorted(root.rglob("*.md")):
        if any(part.startswith(".") for part in doc.relative_to(root).parts):
            continue
        try:
            fm, _ = read_doc(doc)
        except (InputError, UnicodeDecodeError, ValueError):
            continue
        if not isinstance(fm, dict) or fm.get("schema") != "st/refined@1":
            continue
        link = str(fm.get("source", ""))
        name = nfc(link[2:-2]) if link.startswith("[[") and link.endswith("]]") else ""
        src = doc.parent / f"{name}.md"
        if not name or not src.is_file():
            hits = sorted(p for p in root.rglob("*.md") if nfc(p.stem) == name) if name else []
            src = hits[0] if hits else None
        if src is None:
            out.append({"doc": _rel(settings, doc), "source": None, "reason": "source_missing"})
        elif sha256_file(src) != fm.get("source_sha256"):
            out.append({"doc": _rel(settings, doc), "source": _rel(settings, src), "reason": "source_changed"})
    return out


def collect(settings: Settings) -> dict:
    jobs = [{k: asdict(j)[k] for k in JOB_FIELDS} for j in JobStore(settings.audio_root).list()]
    return {"jobs": jobs, "stale": stale_docs(settings)}
