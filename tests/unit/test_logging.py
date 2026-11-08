"""로그에 본문·키가 남지 않는다 (R13, FR-025)."""

import logging

import httpx
import openai

from svc_transcription import logging as stlog


def test_filter_drops_disallowed_extras(caplog):
    log = stlog.get_logger()
    with caplog.at_level(logging.INFO, logger="st"):
        log.info("구간 완료", extra={"job_id": "j", "chunk": "001", "elapsed_s": 3.2, "text": "회의 본문", "key": "k"})
    rec = caplog.records[-1]
    assert getattr(rec, "job_id") == "j"
    assert not hasattr(rec, "text")
    assert not hasattr(rec, "key")


def test_log_exception_records_type_and_status_only(caplog):
    log = stlog.get_logger()
    req = httpx.Request("POST", "http://127.0.0.1:4000/v1/chat/completions")
    resp = httpx.Response(500, request=req, json={"error": {"message": "회의 내용이 담긴 오류 본문"}})
    exc = openai.InternalServerError("회의 내용이 담긴 오류 본문", response=resp, body=None)
    with caplog.at_level(logging.INFO, logger="st"):
        stlog.log_exception(log, exc, job_id="j")
    text = caplog.text
    assert "InternalServerError" in text and "500" in text
    assert "회의 내용" not in text


def test_error_summary():
    assert stlog.error_summary(ValueError("비밀 내용")) == {"type": "ValueError", "http_status": None}
