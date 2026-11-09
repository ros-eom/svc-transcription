"""음성 검증, 식별자, 녹음 시각, 무음 경계 분할 (research R3, R5, FR-002, FR-003, FR-005).

ffmpeg/ffprobe는 시스템 것을 쓴다. 오류 메시지에 경로와 내용을 넣지 않는다.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .documents import KST
from .errors import EnvError, InputError

AUDIO_EXTS = {".m4a", ".mp3", ".wav", ".aac", ".flac", ".ogg", ".opus", ".webm", ".mp4", ".caf", ".aiff", ".aif"}
SAMPLE_RATE = 16000
MIN_DURATION_S = 1.0  # 이보다 짧으면 Whisper가 빈 소리에서 문장을 지어내기 쉽다(2026-11-08 확인)
WAV_BYTES_PER_S = SAMPLE_RATE * 2  # 16-bit 모노


@dataclass
class ProbeInfo:
    duration: float
    creation_time: str | None


@dataclass
class ChunkPlan:
    index: int
    start: float
    end: float
    overlap: float

    @property
    def name(self) -> str:
        return f"{self.index:03d}"


def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, check=False)
    except FileNotFoundError:
        raise EnvError(f"{cmd[0]}를 찾을 수 없다(brew install ffmpeg)") from None


def probe(path: Path) -> ProbeInfo:
    path = Path(path)
    if not path.is_file():
        raise InputError("음성 파일이 없다")
    if path.stat().st_size == 0:
        raise InputError("빈 파일이다")
    r = _run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)])
    if r.returncode != 0:
        raise InputError("음성 파일로 읽을 수 없다")
    data = json.loads(r.stdout or "{}")
    if not any(s.get("codec_type") == "audio" for s in data.get("streams", [])):
        raise InputError("오디오 스트림이 없다")
    fmt = data.get("format", {})
    try:
        duration = float(fmt.get("duration") or 0)
    except ValueError:
        duration = 0.0
    if duration <= 0:
        raise InputError("음성 길이를 알 수 없다")
    if duration < MIN_DURATION_S:
        raise InputError("음성이 너무 짧다(1초 미만)")
    tags = {k.lower(): v for k, v in (fmt.get("tags") or {}).items()}
    return ProbeInfo(duration=duration, creation_time=tags.get("creation_time"))


def audio_id(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()[:12]


def _parse_utc(value: str) -> datetime | None:
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    if dt.year < 1990:  # 녹음기 기본값(1904, 1970 등)은 믿지 않는다
        return None
    return dt


def _round_second(dt: datetime) -> datetime:
    return (dt + timedelta(microseconds=500_000)).replace(microsecond=0)


def recorded_at(path: Path, info: ProbeInfo) -> tuple[datetime, str]:
    """녹음 시작 시각(KST)과 출처. creation_time → birth → mtime (R5).

    음성 메모의 creation_time은 녹음이 끝난 시각이라(T064 인수 검증) 길이를 빼서 시작 시각을 구한다.
    """
    if info.creation_time:
        end = _parse_utc(info.creation_time)
        if end:
            start = end - timedelta(seconds=info.duration or 0)
            return _round_second(start.astimezone(KST)), "metadata"
    st = os.stat(path)
    birth = getattr(st, "st_birthtime", None)
    if birth:
        return datetime.fromtimestamp(birth, KST).replace(microsecond=0), "birth"
    return datetime.fromtimestamp(st.st_mtime, KST).replace(microsecond=0), "mtime"


def to_wav16k(src: Path, dst: Path) -> Path:
    dst.parent.mkdir(parents=True, exist_ok=True)
    r = _run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE),
              "-c:a", "pcm_s16le", str(dst)])
    if r.returncode != 0:
        raise InputError("음성을 변환할 수 없다")
    return dst


_SIL_START = re.compile(r"silence_start:\s*(-?[\d.]+)")
_SIL_END = re.compile(r"silence_end:\s*(-?[\d.]+)")


def detect_silences(wav: Path, noise_db: int = -35, min_d: float = 0.4) -> list[tuple[float, float]]:
    r = _run(["ffmpeg", "-v", "info", "-nostats", "-i", str(wav), "-af",
              f"silencedetect=noise={noise_db}dB:d={min_d}", "-f", "null", "-"])
    out: list[tuple[float, float]] = []
    start: float | None = None
    for line in r.stderr.splitlines():
        m = _SIL_START.search(line)
        if m:
            start = max(0.0, float(m.group(1)))
            continue
        m = _SIL_END.search(line)
        if m and start is not None:
            out.append((start, float(m.group(1))))
            start = None
    return out


def plan_chunks(duration: float, silences: list[tuple[float, float]], target: float = 300,
                window: float = 20, overlap: float = 1.5) -> list[ChunkPlan]:
    """목표 경계 ±window 안의 무음 가운데서 자른다. 무음이 없으면 그대로 자르고 다음 구간을 overlap만큼 겹친다."""
    centers = [(s + e) / 2 for s, e in silences]
    plan: list[ChunkPlan] = []
    start, ov = 0.0, 0.0
    cut_from = 0.0  # 직전 자른 지점(다음 목표 경계의 기준)
    while duration - cut_from > target + window:
        boundary = cut_from + target
        near = [c for c in centers if abs(c - boundary) <= window and c > cut_from + window]
        if near:
            cut = min(near, key=lambda c: abs(c - boundary))
            plan.append(ChunkPlan(len(plan), round(start, 3), round(cut, 3), ov))
            start, ov = cut, 0.0
        else:
            cut = boundary
            plan.append(ChunkPlan(len(plan), round(start, 3), round(cut, 3), ov))
            start, ov = cut - overlap, overlap
        cut_from = cut
    plan.append(ChunkPlan(len(plan), round(start, 3), duration, ov))
    return plan


def cut_range(wav: Path, start: float, end: float, dst: Path) -> Path:
    dst.parent.mkdir(parents=True, exist_ok=True)
    r = _run(["ffmpeg", "-v", "error", "-y", "-i", str(wav), "-ss", f"{start:.3f}", "-to", f"{end:.3f}",
              "-ac", "1", "-ar", str(SAMPLE_RATE), "-c:a", "pcm_s16le", str(dst)])
    if r.returncode != 0:
        raise InputError("음성 구간을 자를 수 없다")
    return dst


def cut(wav: Path, plan: list[ChunkPlan], out_dir: Path) -> list[Path]:
    return [cut_range(wav, c.start, c.end, out_dir / f"{c.name}.wav") for c in plan]
