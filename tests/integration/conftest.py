"""2단계 통합 테스트 기반: 실제 svc-ai-gateway + 합성 음성 (FR-028).

- 게이트웨이 헬스가 200이 아니면 모든 gateway 테스트를 건너뛴다.
- 합성 음성은 `say -v Yuna`로 tests/fixtures/scripts 대본에서 만들고, 시스템 임시 폴더에 캐시한다(저장소 밖).
- 키·게이트웨이 주소는 저장소 .env를 쓰고, DOCS_ROOT·AUDIO_ROOT는 테스트마다 임시 폴더(저장소 밖)를 쓴다.
- 실제 회의 녹음은 쓰지 않는다.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import httpx
import pytest
from dotenv import dotenv_values

from tests.conftest import add_end_creation_time

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "tests" / "fixtures" / "scripts"
VOICE = "Yuna"
CREATION_TIME = "2026-11-08T01:30:00Z"  # 녹음 시작 KST 10:30. creation_time에는 끝난 시각을 넣는다
CACHE = Path(tempfile.gettempdir()) / "st-test-audio"
ST = Path(sys.executable).parent / "st"


def _dotenv() -> dict:
    vals = {k: v for k, v in dotenv_values(ROOT / ".env").items() if v}
    return {k: os.path.expanduser(v) for k, v in vals.items()}


def _base_url() -> str:
    return os.environ.get("GATEWAY_BASE_URL") or _dotenv().get("GATEWAY_BASE_URL", "http://127.0.0.1:4000")


def pytest_collection_modifyitems(config, items):
    gated = [i for i in items if i.get_closest_marker("gateway") or i.get_closest_marker("gateway_manual")]
    if not gated:
        return
    try:
        ok = httpx.get(f"{_base_url()}/health/liveliness", timeout=5).status_code == 200
    except httpx.HTTPError:
        ok = False
    if not ok:
        skip = pytest.mark.skip(reason="svc-ai-gateway 헬스 확인 실패(게이트웨이를 켜고 다시 실행)")
        for i in gated:
            i.add_marker(skip)


def script_text(name: str, repeat: int = 1) -> str:
    """대본을 say 입력으로 바꾼다. 빈 줄은 2초 쉼, '#' 줄은 뺀다."""
    lines = (SCRIPTS / f"{name}.txt").read_text(encoding="utf-8").splitlines()
    paras, cur = [], []
    for ln in lines:
        if ln.startswith("#"):
            continue
        if ln.strip():
            cur.append(ln.strip())
        elif cur:
            paras.append(" ".join(cur))
            cur = []
    if cur:
        paras.append(" ".join(cur))
    body = " [[slnc 2000]] ".join(paras)
    if repeat == 1:
        return body
    return " [[slnc 2500]] ".join(f"{n}부입니다. [[slnc 1000]] {body}" for n in range(1, repeat + 1))


def synth(name: str, repeat: int = 1) -> Path:
    """합성 회의 음성(m4a)을 만들거나 캐시에서 돌려준다."""
    text = script_text(name, repeat)
    key = hashlib.sha256(f"{VOICE}|end-ceil:{CREATION_TIME}|{text}".encode()).hexdigest()[:12]
    out = CACHE / f"{name}x{repeat}-{key}.m4a"
    if out.exists():
        return out
    CACHE.mkdir(parents=True, exist_ok=True)
    aiff = out.with_suffix(".aiff")
    txt = out.with_suffix(".txt")
    txt.write_text(text, encoding="utf-8")
    subprocess.run(["say", "-v", VOICE, "-o", str(aiff), "-f", str(txt)], check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(aiff), "-c:a", "aac", "-b:a", "64k", str(out)],
                   check=True)
    add_end_creation_time(out, CREATION_TIME)
    aiff.unlink()
    txt.unlink()
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                str(out)], capture_output=True, text=True, check=True).stdout)
    assert dur > 5, f"합성 음성이 너무 짧다({dur:.2f}초). say 목소리 {VOICE} 설치를 확인한다"
    return out


@pytest.fixture(scope="session")
def short_audio() -> Path:
    return synth("short")


@pytest.fixture(scope="session")
def long_audio() -> Path:
    return synth("long", repeat=7)  # 약 21분


@pytest.fixture(scope="session")
def mid_audio() -> Path:
    return synth("long", repeat=4)  # 약 12분(구간 3개) — 이어서 처리 테스트용


@pytest.fixture
def real_env(tmp_path: Path, monkeypatch) -> dict:
    """실제 게이트웨이 설정 + 임시 데이터 루트. subprocess에 넘길 환경 변수도 돌려준다."""
    vals = _dotenv()
    docs, audio = tmp_path / "docs", tmp_path / "audio"
    docs.mkdir()
    (audio / "inbox").mkdir(parents=True)
    env = {
        "ST_NO_DOTENV": "1",
        "GATEWAY_BASE_URL": vals.get("GATEWAY_BASE_URL", "http://127.0.0.1:4000"),
        "GATEWAY_KEY_FILE": os.environ.get("GATEWAY_KEY_FILE") or vals.get("GATEWAY_KEY_FILE", ""),
        "DOCS_ROOT": str(docs),
        "AUDIO_ROOT": str(audio),
    }
    if not env["GATEWAY_KEY_FILE"]:
        pytest.skip(".env에 GATEWAY_KEY_FILE이 없다")
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    for k in ("ST_CHUNK_SECONDS", "ST_CHUNK_WINDOW", "ST_REFINE_WINDOW_SECONDS", "ST_RETRY_SLEEP_SCALE",
              "ST_MIN_FREE_GB"):
        monkeypatch.delenv(k, raising=False)
    return {"docs": docs, "audio": audio, "tmp": tmp_path, "proc_env": {**os.environ, **env}}


def run_st(real_env: dict, *args: str, timeout: float = 1800) -> subprocess.CompletedProcess:
    return subprocess.run([str(ST), *map(str, args)], env=real_env["proc_env"], capture_output=True, text=True,
                          timeout=timeout)


def last_json(proc: subprocess.CompletedProcess) -> dict:
    return json.loads(proc.stdout.strip().splitlines()[-1])


def jobs(real_env: dict) -> list[dict]:
    return [json.loads(p.read_text()) for p in sorted((real_env["audio"] / "jobs").glob("*.json"))]
