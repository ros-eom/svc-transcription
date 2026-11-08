"""svc-ai-gateway 호출 (contracts/gateway-usage.md, research R1, R4, FR-008, FR-010, FR-024).

- httpx로 OpenAI 호환 경로를 직접 호출한다(재시도는 이 모듈이 정한 규칙만, 숨은 재시도 없음).
- 요청은 한 번에 1건(병렬 없음).
- 예외 메시지에 키, 경로, 응답 본문을 넣지 않는다.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Callable

import httpx

from .config import Settings
from .errors import EnvError, LocalModelUnavailable, ProcessingError

# 정제 기본 별칭. 설정 파일로 바꿀 수 없다(constitution I).
DEFAULT_REFINE_ALIAS = "private"
CLOUD_ALIAS = "smart"
STT_ALIAS = "stt"
STT_TIMEOUT_S = 130
CHAT_TIMEOUT_S = 300
CONNECT_TIMEOUT_S = 5
STT_MAX_TRIES = 6
DEFAULT_RETRY_AFTER_S = 10.0
NO_STORE = {"no-store": True}


class GatewayUnavailable(ProcessingError):
    """게이트웨이에 닿지 않거나 계속 바쁨. 작업은 failed로 남고 --resume 가능."""


class ChunkTooLarge(ProcessingError):
    """413 또는 timeout. 호출한 쪽이 구간을 반으로 나눠 다시 보낸다."""


def _retry_after(resp: httpx.Response) -> float:
    try:
        return float(resp.headers.get("retry-after"))
    except (TypeError, ValueError):
        return DEFAULT_RETRY_AFTER_S


class GatewayClient:
    def __init__(self, settings: Settings, sleep: Callable[[float], None] = time.sleep):
        self.settings = settings
        self.sleep = sleep
        self.base = settings.gateway_base_url.rstrip("/")
        self.http = httpx.Client(
            base_url=self.base,
            timeout=httpx.Timeout(STT_TIMEOUT_S, connect=CONNECT_TIMEOUT_S),
            headers={"Authorization": f"Bearer {settings.key}"},
        )

    def __repr__(self) -> str:
        return f"GatewayClient(base={self.base!r})"

    def close(self) -> None:
        self.http.close()

    def health(self) -> bool:
        try:
            return httpx.get(f"{self.base}/health/liveliness", timeout=CONNECT_TIMEOUT_S).status_code == 200
        except httpx.HTTPError:
            return False

    # ------------------------------------------------------------ STT

    def transcribe_chunk(self, path: Path) -> tuple[dict, int]:
        """구간 하나를 전사한다. (응답 dict, 시도 횟수)."""
        path = Path(path)
        data = {"model": STT_ALIAS, "language": "ko", "response_format": "verbose_json"}
        for attempt in range(1, STT_MAX_TRIES + 1):
            try:
                with path.open("rb") as f:
                    resp = self.http.post("/v1/audio/transcriptions", data=data,
                                          files={"file": (path.name, f, "audio/wav")})
            except httpx.ConnectTimeout:
                raise GatewayUnavailable("게이트웨이에 연결할 수 없다") from None
            except httpx.TimeoutException:
                raise ChunkTooLarge("구간 전사 시간 초과") from None
            except httpx.TransportError:
                raise GatewayUnavailable("게이트웨이에 연결할 수 없다") from None
            code = resp.status_code
            if code == 200:
                try:
                    return resp.json(), attempt
                except ValueError:
                    raise ProcessingError("전사 응답을 읽을 수 없다", http_status=code) from None
            if code == 503 and attempt < STT_MAX_TRIES:
                self.sleep(_retry_after(resp) * self.settings.retry_sleep_scale)
                continue
            if code == 503:
                raise GatewayUnavailable("게이트웨이가 계속 바쁘다(503)", http_status=503)
            if code == 413:
                raise ChunkTooLarge("구간이 너무 크다(413)", http_status=413)
            if code in (401, 403):
                raise EnvError("게이트웨이 키가 거부됐다")
            raise ProcessingError(f"전사 요청 실패({code})", http_status=code)
        raise GatewayUnavailable("전사 재시도 한도 초과")  # 도달하지 않음

    # ------------------------------------------------------------ Chat

    def chat(self, messages: list[dict], *, alias: str = DEFAULT_REFINE_ALIAS, json_mode: bool = False,
             max_tokens: int = 1200, temperature: float = 0.2) -> str:
        if alias not in (DEFAULT_REFINE_ALIAS, CLOUD_ALIAS):
            raise ValueError("허용하지 않는 별칭")
        local = alias == DEFAULT_REFINE_ALIAS
        body: dict = {"model": alias, "messages": messages, "max_tokens": max_tokens,
                      "temperature": temperature, "cache": NO_STORE}
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        try:
            resp = self.http.post("/v1/chat/completions", json=body,
                                  timeout=httpx.Timeout(CHAT_TIMEOUT_S, connect=CONNECT_TIMEOUT_S))
        except httpx.HTTPError:  # 연결 실패·timeout
            if local:
                raise LocalModelUnavailable("로컬 모델(private)에 닿지 않는다. Ollama와 게이트웨이 상태를 확인한다(클라우드로 넘기지 않았다)") from None
            raise GatewayUnavailable("게이트웨이에 연결할 수 없다") from None
        code = resp.status_code
        if code in (401, 403):
            raise EnvError("게이트웨이 키가 거부됐다")
        if code != 200:
            if local and (code >= 500 or code == 404):
                raise LocalModelUnavailable(f"로컬 모델(private) 사용 불가({code}). Ollama와 게이트웨이 상태를 확인한다(클라우드로 넘기지 않았다)", http_status=code)
            raise ProcessingError(f"정제 요청 실패({code})", http_status=code)
        try:
            choices = resp.json().get("choices") or []
            return (choices[0].get("message") or {}).get("content") or "" if choices else ""
        except (ValueError, AttributeError):
            raise ProcessingError("정제 응답을 읽을 수 없다", http_status=code) from None
