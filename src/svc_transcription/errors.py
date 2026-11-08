"""오류 종류와 CLI 종료 코드 (contracts/cli.md)."""

from __future__ import annotations


class StError(Exception):
    """모든 도구 오류의 기반. 메시지는 사용자에게 보여 주므로 회의 본문을 넣지 않는다."""

    exit_code = 1

    def __init__(self, message: str = "", *, http_status: int | None = None):
        super().__init__(message)
        self.http_status = http_status


class ProcessingError(StError):
    """처리 실패(게이트웨이 오류, 구간 실패). 작업은 failed로 남고 --resume 가능."""

    exit_code = 1


class InputError(StError):
    """잘못된 입력(파일 없음, 오디오 아님, 모르는 템플릿, 목적지가 DOCS_ROOT 밖)."""

    exit_code = 2


class EnvError(StError):
    """환경·설정 실패(경로 규칙 위반, 게이트웨이 헬스 실패, ffmpeg 없음)."""

    exit_code = 3


class LocalModelUnavailable(StError):
    """private 별칭을 쓸 수 없음. 클라우드로 넘어가지 않는다."""

    exit_code = 4
