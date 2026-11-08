"""게이트웨이 STT 호출과 재시도 정책 (R1, R4, FR-003, FR-008)."""

import httpx
import pytest

from svc_transcription import gateway
from svc_transcription.errors import EnvError
from tests.conftest import make_wav, stt_error


@pytest.fixture
def chunk(tmp_path):
    return make_wav(tmp_path / "000.wav", 3.0)


def client(settings, sleeps=None):
    settings.retry_sleep_scale = 1.0
    return gateway.GatewayClient(settings, sleep=(sleeps.append if sleeps is not None else lambda s: None))


def test_request_shape(settings, gw, chunk):
    res, attempts = client(settings).transcribe_chunk(chunk)
    call = gw.stt_calls[0]
    assert call.model == "stt"
    assert call.body["language"] == "ko"
    assert call.body["response_format"] == "verbose_json"
    assert call.body["authorization"] == "Bearer test-key-not-real"
    assert attempts == 1
    assert res["segments"] and abs(res["duration"] - 3.0) < 0.01


@pytest.mark.scenario("EDGE-503")
def test_503_waits_retry_after_then_succeeds(settings, gw, chunk):
    sleeps = []
    gw.stt_handler = lambda i, d: stt_error(503, "7") if i < 2 else None or {"duration": d, "segments": [], "text": ""}
    res, attempts = client(settings, sleeps).transcribe_chunk(chunk)
    assert attempts == 3
    assert sleeps == [7.0, 7.0]


@pytest.mark.scenario("EDGE-503")
def test_503_default_wait_and_give_up(settings, gw, chunk):
    sleeps = []
    gw.stt_handler = lambda i, d: stt_error(503)
    with pytest.raises(gateway.GatewayUnavailable):
        client(settings, sleeps).transcribe_chunk(chunk)
    assert len(gw.stt_calls) == 6
    assert sleeps == [10.0] * 5


@pytest.mark.scenario("EDGE-413")
def test_413_raises_chunk_too_large(settings, gw, chunk):
    gw.stt_handler = lambda i, d: stt_error(413)
    with pytest.raises(gateway.ChunkTooLarge):
        client(settings).transcribe_chunk(chunk)


@pytest.mark.scenario("EDGE-timeout")
def test_timeout_raises_chunk_too_large(settings, gw, chunk):
    gw.stt_handler = lambda i, d: httpx.ReadTimeout("timeout")
    with pytest.raises(gateway.ChunkTooLarge):
        client(settings).transcribe_chunk(chunk)
    assert len(gw.stt_calls) == 1  # SDK 자체 재시도 없음


def test_connection_error_is_gateway_unavailable(settings, gw, chunk):
    gw.stt_handler = lambda i, d: httpx.ConnectError("refused")
    with pytest.raises(gateway.GatewayUnavailable):
        client(settings).transcribe_chunk(chunk)


def test_auth_rejected_is_env_error(settings, gw, chunk):
    gw.stt_handler = lambda i, d: stt_error(401)
    with pytest.raises(EnvError):
        client(settings).transcribe_chunk(chunk)


def test_client_settings(settings):
    c = client(settings)
    assert c.http.timeout.read == 130
    assert "test-key-not-real" not in repr(c)


def test_unmocked_request_never_reaches_network(settings, gw, chunk):
    """respx가 가로채지 못하는 전송 계층을 쓰면 실제 게이트웨이에 닿는다. 그 회귀를 막는다."""
    client(settings).transcribe_chunk(chunk)
    assert len(gw.stt_calls) == 1


def test_requests_are_sequential(settings, gw, chunk):
    c = client(settings)
    for _ in range(3):
        c.transcribe_chunk(chunk)
    assert len(gw.stt_calls) == 3  # 동기 호출만 제공(동시 요청 API 없음)


def test_health(settings, gw):
    assert client(settings).health() is True
    gw.health_status = 500
    assert client(settings).health() is False


def test_default_refine_alias_is_constant():
    assert gateway.DEFAULT_REFINE_ALIAS == "private"
