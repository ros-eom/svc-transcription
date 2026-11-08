"""허용 필드만 남기는 로그 (research R13, FR-025).

로그에는 식별자·길이·시간·상태만 남기고 전사·정제 본문과 키는 남기지 않는다.
"""

from __future__ import annotations

import logging
import sys

ALLOWED_EXTRAS = {"job_id", "audio_id", "chunk", "duration_s", "elapsed_s", "status", "error_type", "http_status"}
_STANDARD = set(vars(logging.makeLogRecord({})).keys()) | {"message", "asctime"}


class AllowListFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        for k in list(vars(record)):
            if k not in _STANDARD and k not in ALLOWED_EXTRAS:
                delattr(record, k)
        return True


class _Formatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        extras = " ".join(f"{k}={getattr(record, k)}" for k in sorted(ALLOWED_EXTRAS) if hasattr(record, k))
        base = f"{record.levelname.lower()}: {record.getMessage()}"
        return f"{base} {extras}".rstrip()


def get_logger() -> logging.Logger:
    log = logging.getLogger("st")
    if not any(isinstance(f, AllowListFilter) for f in log.filters):
        log.addFilter(AllowListFilter())
    if not log.handlers:
        h = logging.StreamHandler(sys.stderr)
        h.setFormatter(_Formatter())
        log.addHandler(h)
        log.setLevel(logging.INFO)
    return log


def error_summary(exc: BaseException) -> dict:
    status = getattr(exc, "http_status", None) or getattr(exc, "status_code", None)
    return {"type": type(exc).__name__, "http_status": status}


def log_exception(log: logging.Logger, exc: BaseException, **fields) -> None:
    """예외의 타입과 HTTP 상태만 기록한다. 예외 메시지(본문이 섞일 수 있음)는 남기지 않는다."""
    s = error_summary(exc)
    log.error("오류 %s (HTTP %s)", s["type"], s["http_status"],
              extra={"error_type": s["type"], "http_status": s["http_status"], **fields})
