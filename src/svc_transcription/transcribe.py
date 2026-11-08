"""녹음 → 전사 문서 (FR-001~FR-007, FR-016~FR-019, FR-031, research R3·R4·R5).

순서: 입력 검증 → 중복 확인 → 디스크·게이트웨이 확인 → 원본 보관 → 변환·분할 → 순차 전사(구간 결과 즉시 저장)
→ 병합 → 제목·요약 → 문서 저장 → 정리.
진행 출력에는 지표와 경로만 넣고 전사 본문은 넣지 않는다.
"""

from __future__ import annotations

import json
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import audio, titling
from .config import Settings
from .documents import (atomic_write, doc_name, iso_kst, meeting_dir, now_kst, prefix, resolve_within,
                        write_doc)
from .errors import EnvError, InputError, StError
from .gateway import ChunkTooLarge, GatewayClient
from .jobs import JobStore
from .logging import error_summary, get_logger
from .sanitize import nfc, sanitize_title
from .transcript import merge_segments, paragraphs, render_body

MIN_SPLIT_S = 30.0
SPLIT_OVERLAP_S = 1.5
DISK_FACTOR = 3  # 변환 WAV + 구간 WAV + 여유
FALLBACK_TITLE = "회의"


@dataclass
class TranscribeResult:
    doc_path: Path
    audio_id: str
    job_id: str | None
    duplicate: bool
    metrics: dict = field(default_factory=dict)


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _save_json(path: Path, data: dict) -> None:
    atomic_write(path, json.dumps(data, ensure_ascii=False, indent=1))


def rel_doc(settings: Settings, path: Path) -> str:
    return path.resolve().relative_to(settings.docs_root.resolve()).as_posix()


def _existing_transcripts(settings: Settings, rec: dict) -> list[str]:
    return [t for t in rec.get("transcripts", []) if (settings.docs_root / t).is_file()]


def transcribe(settings: Settings, src: Path, *, parent: str = "회의", title: str | None = None,
               force: bool = False, resume: bool = False, move: bool = False,
               client: GatewayClient | None = None,
               progress: Callable[[str], None] = lambda m: None) -> TranscribeResult:
    log = get_logger()
    src = Path(src)
    if src.suffix.lower() not in audio.AUDIO_EXTS:
        raise InputError("지원하지 않는 음성 확장자다")
    info = audio.probe(src)
    resolve_within(settings.docs_root, parent)  # 목적지 이탈은 아무것도 하기 전에 거부
    if title is not None and not nfc(title).strip():
        raise InputError("제목이 비어 있다")

    aid = audio.audio_id(src)
    adir = settings.audio_root / aid
    rec_path = adir / "recording.json"
    rec = _load_json(rec_path) if rec_path.exists() else {}

    existing = _existing_transcripts(settings, rec)
    if existing and not force:
        if move:
            src.unlink(missing_ok=True)
        return TranscribeResult(settings.docs_root / existing[0], aid, None, duplicate=True)

    need = DISK_FACTOR * audio.WAV_BYTES_PER_S * info.duration
    if shutil.disk_usage(settings.audio_root).free < need:
        raise EnvError(f"디스크 공간이 부족하다(필요 약 {need / 1e9:.1f}GB)")

    client = client or GatewayClient(settings)
    if not client.health():
        raise EnvError("게이트웨이 헬스 확인 실패(svc-ai-gateway가 켜져 있는지 확인)")

    # 원본 보관: 명령 입력은 복사, inbox 입력은 이동(FR-005)
    rec_at, rec_src = audio.recorded_at(src, info)
    adir.mkdir(parents=True, exist_ok=True)
    original = adir / f"original{src.suffix.lower()}"
    if not original.exists():
        if move:
            shutil.move(str(src), original)
        else:
            shutil.copy2(src, original)
    elif move and src.resolve() != original.resolve():
        src.unlink(missing_ok=True)
    rec = {
        "audio_id": aid,
        "source_name": nfc(src.name),
        "original": original.name,
        "recorded_at": iso_kst(rec_at),
        "recorded_at_source": rec_src,
        "duration_s": round(info.duration, 2),
        "transcripts": rec.get("transcripts", []),
    }
    _save_json(rec_path, rec)

    # 작업 상태
    store = JobStore(settings.audio_root)
    prev = store.find_resumable(aid, "transcribe")
    if prev and not (resume or force):
        raise InputError("같은 녹음의 끝나지 않은 작업이 있다. --resume으로 이어서 하거나 --force로 다시 시작한다")
    chunk_dir = adir / "chunks"
    if force and not resume:
        shutil.rmtree(chunk_dir, ignore_errors=True)
        (adir / "plan.json").unlink(missing_ok=True)
    options = {"dest": parent, "title": title, "force": force}
    job = prev if prev else store.create("transcribe", aid, 0, options)
    store.start(job)

    t0 = time.monotonic()
    current = "-"
    try:
        work = adir / "work.wav"
        progress("음성 변환 중")
        audio.to_wav16k(original, work)
        plan_path = adir / "plan.json"
        if plan_path.exists():
            plan = [audio.ChunkPlan(**c) for c in _load_json(plan_path)["chunks"]]
        else:
            silences = audio.detect_silences(work)
            plan = audio.plan_chunks(info.duration, silences, settings.chunk_seconds, settings.chunk_window)
            _save_json(plan_path, {"chunks": [c.__dict__ for c in plan]})
        done_before = sum(1 for c in plan if (chunk_dir / f"{c.name}.json").exists())
        store.set_total(job, len(plan), done_before)

        pieces: list[tuple[float, float, list[dict]]] = []
        for c in plan:
            current = c.name
            c_t0 = time.monotonic()
            got, attempts, fresh = _run_piece(client, work, chunk_dir, c.name, c.start, c.end, c.overlap)
            pieces.extend(got)
            if fresh:
                elapsed = time.monotonic() - c_t0
                store.chunk_done(job, c.name, elapsed, attempts)
                progress(f"구간 {c.index + 1}/{len(plan)} 완료 ({elapsed:.1f}초)")
                log.info("구간 완료", extra={"job_id": job.job_id, "chunk": c.name,
                                             "elapsed_s": round(elapsed, 2)})
        current = "merge"
        merged = merge_segments(pieces)
        _save_json(adir / "segments.json", {"audio_id": aid, "segments": merged})
        paras = paragraphs(merged)

        current = "title"
        progress("제목·요약 생성 중")
        model_title, summary = titling.generate(client, paras, settings.refine_window_seconds,
                                                want_title=title is None)
        name_title = nfc(title).strip() if title is not None else nfc(src.stem)
        if title is not None:
            fm_title, fm_source = sanitize_title(name_title) or FALLBACK_TITLE, "user"
        elif model_title:
            fm_title, fm_source = model_title, "model"
        else:
            fm_title, fm_source = sanitize_title(name_title) or FALLBACK_TITLE, "filename"

        current = "write"
        pfx = prefix(rec_at)
        mdir = meeting_dir(settings.docs_root, parent, pfx, name_title)
        fm = {
            "schema": "st/transcript@1",
            "type": "transcript",
            "title": fm_title,
            "title_source": fm_source,
            "summary": summary,
            "audio_id": aid,
            "recorded_at": iso_kst(rec_at),
            "recorded_at_source": rec_src,
            "duration_s": int(round(info.duration)),
            "language": "ko",
            "model": "stt",
            "created_at": iso_kst(now_kst()),
        }
        written = write_doc(mdir / doc_name(pfx, name_title, "전사"), fm, render_body(paras), force=False)

        rec["transcripts"] = [*_existing_transcripts(settings, rec), rel_doc(settings, written)]
        _save_json(rec_path, rec)
        for w in chunk_dir.glob("*.wav"):
            w.unlink()
        work.unlink(missing_ok=True)

        elapsed = time.monotonic() - t0
        metrics = {
            "chunks": len(plan),
            "elapsed_s": round(elapsed, 2),
            "duration_s": round(info.duration, 2),
            "segments": len(merged),
            "paragraphs": len(paras),
            "chars": sum(len(p.text) for p in paras),
            "title_source": fm_source,
        }
        store.finish(job, **{k: v for k, v in metrics.items() if k != "chunks"})
        return TranscribeResult(written, aid, job.job_id, duplicate=False, metrics=metrics)
    except StError as e:
        s = error_summary(e)
        store.fail(job, s["type"], s["http_status"], current)
        raise
    except BaseException as e:
        store.fail(job, type(e).__name__, None, current)
        raise


def _run_piece(client: GatewayClient, work: Path, chunk_dir: Path, name: str, start: float, end: float,
               overlap: float) -> tuple[list[tuple[float, float, list[dict]]], int, bool]:
    """구간 하나를 전사한다(이미 결과가 있으면 재사용). 413·timeout이면 반으로 나눈다(NNNa, NNNb).

    (pieces, 시도 횟수, 새로 전사했는지).
    """
    jpath = chunk_dir / f"{name}.json"
    if jpath.exists():
        return [(start, overlap, _load_json(jpath).get("segments") or [])], 0, False
    split_mark = chunk_dir / f"{name}.split"
    if not split_mark.exists():
        wav = audio.cut_range(work, start, end, chunk_dir / f"{name}.wav")
        c_t0 = time.monotonic()
        try:
            res, attempts = client.transcribe_chunk(wav)
        except ChunkTooLarge:
            if (end - start) / 2 < MIN_SPLIT_S:
                raise
            split_mark.touch()
            wav.unlink(missing_ok=True)
        else:
            res["_metrics"] = {"elapsed_s": round(time.monotonic() - c_t0, 2), "attempts": attempts}
            res["_range"] = {"start": start, "end": end, "overlap": overlap}
            _save_json(jpath, res)
            wav.unlink(missing_ok=True)
            return [(start, overlap, res.get("segments") or [])], attempts, True
    mid = round((start + end) / 2, 3)
    a, na, _ = _run_piece(client, work, chunk_dir, f"{name}a", start, mid, overlap)
    b, nb, _ = _run_piece(client, work, chunk_dir, f"{name}b", mid - SPLIT_OVERLAP_S, end, SPLIT_OVERLAP_S)
    return a + b, na + nb, True
