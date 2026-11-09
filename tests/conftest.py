"""공통 테스트 기반.

- 데이터 루트(DOCS_ROOT, AUDIO_ROOT)는 pytest 임시 디렉토리(저장소 밖)를 쓴다.
- 게이트웨이는 respx로 흉내 낸다(FakeGateway). 네트워크 없이 돈다.
- 테스트 음성은 wave 모듈로 만든 사인파·무음이다. 실제 회의 녹음은 쓰지 않는다.
"""

from __future__ import annotations

import io
import json
import math
import re
import struct
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import httpx
import pytest
import respx

BASE_URL = "http://127.0.0.1:4000"
SAMPLE_RATE = 16000


# ---------------------------------------------------------------- 시나리오 marker


def pytest_collection_modifyitems(config, items):
    for item in items:
        for mark in item.iter_markers(name="scenario"):
            if not mark.args:
                raise pytest.UsageError(f"{item.nodeid}: scenario marker에 ID가 없다")


# ---------------------------------------------------------------- 테스트 음성


def make_wav(path: Path, seconds: float, silences: list[tuple[float, float]] | None = None,
             rate: int = SAMPLE_RATE) -> Path:
    """사인파(말 대신)와 무음 구간으로 된 16-bit 모노 WAV를 만든다."""
    silences = silences or []
    path.parent.mkdir(parents=True, exist_ok=True)
    n = int(seconds * rate)
    frames = bytearray()
    for i in range(n):
        t = i / rate
        silent = any(s <= t < e for s, e in silences)
        v = 0 if silent else int(9000 * math.sin(2 * math.pi * 440 * t))
        frames += struct.pack("<h", v)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(bytes(frames))
    return path


START_UTC = "2026-11-08T01:30:00Z"  # 합성 녹음의 시작 시각(KST 10:30)
_END = object()


def add_end_creation_time(path: Path, start_utc: str = START_UTC) -> Path:
    """음성 메모처럼 creation_time에 녹음이 끝난 시각(시작 + 길이)을 넣는다."""
    import math
    import subprocess
    from datetime import datetime, timedelta

    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                str(path)], capture_output=True, text=True, check=True).stdout)
    # mp4는 creation_time을 초 단위로 잘라 저장한다. 실제 녹음기처럼 끝난 시각을 다음 초로 올려 넣는다.
    end = datetime.fromisoformat(start_utc.replace("Z", "+00:00")) + timedelta(seconds=math.ceil(dur))
    tmp = path.with_name(path.stem + ".meta" + path.suffix)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(path), "-c", "copy", "-metadata",
                    f"creation_time={end.strftime('%Y-%m-%dT%H:%M:%SZ')}", str(tmp)], check=True)
    tmp.replace(path)
    return path


def make_m4a(path: Path, seconds: float, silences: list[tuple[float, float]] | None = None,
             creation_time: str | None | object = _END) -> Path:
    """make_wav 결과를 AAC m4a로 바꾼다.

    creation_time 기본값은 녹음 종료 시각(START_UTC + 길이)이라 녹음 시각이 KST 10:30이 된다.
    문자열을 주면 그대로 넣고, None이면 넣지 않는다.
    """
    import subprocess

    wav = make_wav(path.with_suffix(".src.wav"), seconds, silences)
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(wav), "-c:a", "aac", "-b:a", "64k"]
    if isinstance(creation_time, str):
        cmd += ["-metadata", f"creation_time={creation_time}"]
    subprocess.run(cmd + [str(path)], check=True)
    wav.unlink()
    if creation_time is _END:
        add_end_creation_time(path)
    return path


def wav_duration_from_bytes(data: bytes) -> float:
    start = data.find(b"RIFF")
    if start < 0:
        return 0.0
    with wave.open(io.BytesIO(data[start:]), "rb") as w:
        return w.getnframes() / w.getframerate()


# ---------------------------------------------------------------- 가짜 게이트웨이


@dataclass
class Call:
    kind: str  # "stt" | "chat" | "health"
    model: str | None = None
    stage: str | None = None
    body: dict = field(default_factory=dict)
    audio_s: float | None = None


def _default_stt(duration: float) -> dict:
    """10초마다 segment 하나. 텍스트는 구간 안 상대 시각을 담는다."""
    segs = []
    t = 0.0
    i = 0
    while t < duration - 0.01:
        end = min(duration, t + 10.0)
        segs.append({"id": i, "start": round(t, 2), "end": round(end, 2), "text": f" 말{int(t):04d}"})
        t = end
        i += 1
    return {"task": "transcribe", "language": "ko", "duration": duration,
            "text": "".join(s["text"] for s in segs), "segments": segs}


VALID_MINUTES = """## 1. 일정 [00:00:10]

| 구분 | 세부 정책 |
|---|---|
| 배포 일정 | ✅ 다음 주 화요일에 배포한다 |
| 배경 | 지난 배포에서 2건이 늦었다 |

## 2. 예산 [00:00:20]

| 구분 | 세부 정책 |
|---|---|
| 추가 예산 | ⏳ 재무팀이 정한다 |
| 금액 | ❓ 300만 원인지 다시 확인한다 |

## 후속 할 일

| 구분 | 내용 | 담당 | 기한 |
|---|---|---|---|
| 다른 부서 결정 | ⏳ 추가 예산 승인 | 재무팀 | ? |
| 우리가 할 것 | 배포 준비 | ? | 다음 주 월요일 |
| 다시 확인할 것 | ❓ 예산 금액 | ? | ? |
"""

# minutes@v3 map 단계(구간 정리) 응답 예시: 주제 2개, 후속 할 일 2개
MAP_NOTE = """주제: 일정 [00:00:10]
- 배포 일정: ✅ 다음 주 화요일에 배포한다
- 배경: 지난 배포에서 2건이 늦었다
주제: 예산 [00:00:20]
- 추가 예산: ⏳ 재무팀이 정한다
- 금액: ❓ 300만 원인지 다시 확인한다
후속:
- 다른 부서 결정 / ⏳ 추가 예산 승인 / 재무팀 / ?
- 우리가 할 것 / 배포 준비 / ? / 다음 주 월요일
"""

# 체크리스트 형식(actions 템플릿 등)의 기본 reduce 응답
VALID_CHECKLIST = """## 액션아이템
- [ ] 배포 준비 · 담당: ? · 기한: ? [00:00:30]
"""


def _topic_ids(body: dict, name: str) -> list[int]:
    import re as _re

    user = body["messages"][-1]["content"]
    return [int(m.group(1)) for m in _re.finditer(r"^(\d+)\. (.+?) \[", user, _re.M) if m.group(2) == name]


def _default_chat(stage: str | None, body: dict) -> str:
    if stage == "title":
        return json.dumps({"title": "테스트 회의 제목"}, ensure_ascii=False)
    if stage == "summary-map":
        return "구간 요약 문장."
    if stage == "summary-reduce":
        return "회의 전체 요약 문장입니다."
    system = body["messages"][0]["content"]
    if stage == "map":
        return MAP_NOTE if "주제:" in system else "- 요점 [00:00:10]"
    if stage == "reduce":
        if '"ids"' in system:  # minutes@v3 주제 묶기: 같은 이름끼리 묶는다
            return json.dumps({"topics": [{"name": "일정", "ids": [i for i in _topic_ids(body, "일정")]},
                                          {"name": "예산", "ids": [i for i in _topic_ids(body, "예산")]}]},
                              ensure_ascii=False)
        return VALID_CHECKLIST
    return "응답"


class FakeGateway:
    """respx 위에 올린 svc-ai-gateway 흉내."""

    def __init__(self, router: respx.MockRouter):
        self.router = router
        self.calls: list[Call] = []
        # 테스트가 바꿀 수 있는 동작
        self.stt_handler: Callable[[int, float], httpx.Response | dict | Exception] | None = None
        self.chat_handler: Callable[[str | None, dict], httpx.Response | str | Exception] | None = None
        self.health_status = 200
        self._stt_count = 0
        router.get("/health/liveliness").mock(side_effect=self._health)
        router.post("/v1/audio/transcriptions").mock(side_effect=self._stt)
        router.post("/v1/chat/completions").mock(side_effect=self._chat)

    # -- 조회 도우미
    @property
    def stt_calls(self) -> list[Call]:
        return [c for c in self.calls if c.kind == "stt"]

    @property
    def chat_calls(self) -> list[Call]:
        return [c for c in self.calls if c.kind == "chat"]

    # -- 핸들러
    def _health(self, request):
        self.calls.append(Call("health"))
        return httpx.Response(self.health_status, json={"status": "ok"})

    def _stt(self, request: httpx.Request):
        data = request.content
        model = _form_field(data, "model")
        duration = wav_duration_from_bytes(data)
        self.calls.append(Call("stt", model=model, audio_s=duration,
                               body={"language": _form_field(data, "language"),
                                     "response_format": _form_field(data, "response_format"),
                                     "authorization": request.headers.get("authorization")}))
        idx = self._stt_count
        self._stt_count += 1
        result = self.stt_handler(idx, duration) if self.stt_handler else None
        if result is None:  # 핸들러가 None이면 기본 응답
            result = _default_stt(duration)
        if isinstance(result, Exception):
            raise result
        if isinstance(result, httpx.Response):
            return result
        return httpx.Response(200, json=result)

    def _chat(self, request: httpx.Request):
        body = json.loads(request.content)
        system = " ".join(m.get("content", "") for m in body.get("messages", []) if m.get("role") == "system")
        m = re.search(r"단계:\s*([a-z-]+)", system)
        stage = m.group(1) if m else None
        self.calls.append(Call("chat", model=body.get("model"), stage=stage, body=body))
        result = self.chat_handler(stage, body) if self.chat_handler else None
        if result is None:
            result = _default_chat(stage, body)
        if isinstance(result, Exception):
            raise result
        if isinstance(result, httpx.Response):
            return result
        return httpx.Response(200, json={
            "id": "x", "object": "chat.completion", "created": 0, "model": body.get("model"),
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": result}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20},
        })


def _form_field(data: bytes, name: str) -> str | None:
    m = re.search(rb'name="' + name.encode() + rb'"\r\n\r\n([^\r]*)\r\n', data)
    return m.group(1).decode() if m else None


def stt_error(status: int, retry_after: str | None = None) -> httpx.Response:
    headers = {"retry-after": retry_after} if retry_after else {}
    return httpx.Response(status, json={"error": {"message": "x"}}, headers=headers)


# ---------------------------------------------------------------- fixtures


@pytest.fixture
def roots(tmp_path: Path) -> dict[str, Path]:
    docs = tmp_path / "data" / "docs"
    audio = tmp_path / "data" / "audio"
    docs.mkdir(parents=True)
    (audio / "inbox").mkdir(parents=True)
    key = tmp_path / "secrets" / "client.key"
    key.parent.mkdir()
    key.write_text("test-key-not-real\n")
    key.chmod(0o600)
    return {"docs": docs, "audio": audio, "key": key, "tmp": tmp_path}


@pytest.fixture
def env(roots, monkeypatch):
    """테스트용 설정. .env는 읽지 않고, 구간 길이는 짧게 줄인다."""
    monkeypatch.setenv("ST_NO_DOTENV", "1")
    monkeypatch.setenv("GATEWAY_BASE_URL", BASE_URL)
    monkeypatch.setenv("GATEWAY_KEY_FILE", str(roots["key"]))
    monkeypatch.setenv("DOCS_ROOT", str(roots["docs"]))
    monkeypatch.setenv("AUDIO_ROOT", str(roots["audio"]))
    monkeypatch.setenv("ST_CHUNK_SECONDS", "30")
    monkeypatch.setenv("ST_CHUNK_WINDOW", "4")
    monkeypatch.setenv("ST_REFINE_WINDOW_SECONDS", "60")
    monkeypatch.setenv("ST_RETRY_SLEEP_SCALE", "0")
    monkeypatch.setenv("ST_MIN_FREE_GB", "0")
    return roots


@pytest.fixture
def settings(env):
    from svc_transcription.config import load_settings

    return load_settings()


@pytest.fixture
def gw():
    with respx.mock(base_url=BASE_URL, assert_all_called=False) as router:
        yield FakeGateway(router)


# ---------------------------------------------------------------- 합성 전사 문서


def make_transcript(docs: Path, paras: list[tuple[float, str]] | None = None, *, parent: str = "회의",
                    pfx: str = "2026-11-08 1030", title: str = "주간회의", audio_id: str = "a1b2c3d4e5f6") -> Path:
    """정제 테스트용 전사 문서를 계약대로 만든다(내용은 합성)."""
    from svc_transcription.documents import write_doc
    from svc_transcription.transcript import Paragraph, render_body

    paras = paras if paras is not None else [(i * 60.0, f"합성 문단 {i}입니다.") for i in range(5)]
    fm = {
        "schema": "st/transcript@1", "type": "transcript", "title": title, "title_source": "user",
        "summary": "", "audio_id": audio_id, "recorded_at": "2026-11-08T10:30:00+09:00",
        "recorded_at_source": "metadata", "duration_s": int(paras[-1][0]) + 30 if paras else 0,
        "language": "ko", "model": "stt", "created_at": "2026-11-08T11:00:00+09:00",
    }
    path = docs / parent / f"{pfx} {title}" / f"{pfx} {title} 전사.md"
    body = render_body([Paragraph(s, t) for s, t in paras])
    return write_doc(path, fm, body, force=False)
