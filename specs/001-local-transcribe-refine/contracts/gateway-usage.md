# Contract: svc-ai-gateway 사용 규칙 (클라이언트 측)

게이트웨이가 제공하는 계약을 이 서비스가 어떻게 쓰는지 정한다. 게이트웨이 계약이 바뀌면 이 문서를 먼저 고친다.

| 항목 | 값 |
|---|---|
| Base URL | `GATEWAY_BASE_URL` (기본 `http://127.0.0.1:4000`, loopback만 허용) |
| 인증 | `Authorization: Bearer <GATEWAY_KEY_FILE 내용>` |
| 헬스 | `GET /health/liveliness` (인증 없음) |
| 사용 경로 | `POST /v1/audio/transcriptions`, `POST /v1/chat/completions` |
| 사용 별칭 | `stt`, `private` (`--allow-cloud`일 때만 `smart`) |

## STT

- 요청: multipart, `model=stt`, `language=ko`, `response_format=verbose_json`, `file=<NNN.wav>`(16kHz 모노 s16, 약 300초, 약 9.6MB)
- 응답: `{text, language, duration, segments[{start, end, text, ...}]}`
- 한 번에 1건. timeout 130초.
- 503 → Retry-After(없으면 10초) 후 재시도(최대 6회). 413·timeout → 구간을 반으로 나눠 재시도(최소 30초).
  연결 실패 → 작업 failed.

## Chat (정제, 제목·요약)

- `model=private`, `extra_body={"cache": {"no-store": true}}`, `temperature=0.2`
- 제목·요약: `response_format={"type":"json_object"}`, 입력은 전사 앞부분 최대 약 10,000자
- 정제 map: 구간당 전사 약 20분(약 5,000토큰), `max_tokens=1500`. reduce: 구간 결과 모음, `max_tokens=2000`. minutes@v4는 10분 구간으로 map하고, reduce에서 주제 묶기 JSON만 받는다(`max_tokens=600`, json_object). 표는 프로그램이 조립한다. 게이트웨이 timeout 120초(초과 시 2회 재시도)라 한 호출의 출력은 약 2,000토큰 이하로 둔다
- 입력 예산: system + 입력 + max_tokens ≤ 14,000토큰(num_ctx 16384의 여유분). 한국어는 글자당 약 0.6토큰으로 추정한다.
- `private` 실패(연결, 5xx, 모델 없음) → 다른 별칭으로 바꾸지 않고 종료 코드 4.

## 하지 않는 것

- `/v1/responses`, provider 패스스루, files, batches, 관리 경로 호출
- 직접 모델 이름(`anthropic/...`, `ollama/...`) 사용
- 병렬 요청
