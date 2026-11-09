# Research: 로컬 회의 녹음 전사·정제

Phase 0 결과. 0단계 실측(2026-11-08, M1 Pro)과 svc-ai-gateway 코드·설정 확인을 근거로 한다.

## R1. 게이트웨이 호출 방식

- **Decision**: httpx로 OpenAI 호환 경로를 직접 호출한다. STT는 `POST /v1/audio/transcriptions`(multipart,
  `model=stt`, `language=ko`, `response_format=verbose_json`), 정제는 `POST /v1/chat/completions`(`model=private`)를
  쓴다. 숨은 재시도는 없고 재시도 정책은 직접 구현한다. 클라이언트 timeout은 130초다(게이트웨이 timeout 120초 + 여유).
- **Rationale**: 게이트웨이 키는 `/v1/audio/transcriptions`와 `/v1/chat/completions`만 허용한다. 503 Retry-After,
  413, timeout마다 다르게 대응해야 한다. multipart 조립과 응답 JSON 읽기는 httpx로 충분하다.
- **Alternatives**: OpenAI SDK(`openai`). 처음에는 이것으로 정했으나 구현 중(2026-11-08) SDK 3.x가 자체 전송
  계층(`httpx2`)을 써서 respx 모킹을 우회하는 것을 확인했다. 테스트 요청이 실제 로컬 게이트웨이에 닿았다(가짜 키라
  401, 합성 사인파만 전송). 모킹 가능성(constitution VI)을 지키려고 httpx 직접 호출로 바꿨다.
  `/v1/messages`(Anthropic 형식)는 OpenAI 형식보다 이점이 없다.
- **확인된 게이트웨이 동작**: STT 응답은 response_format과 관계없이 text, language, duration, segments를
  포함한다. `private`에는 num_ctx 16384가 설정돼 있고, 캐시 no-cache·no-store를 게이트웨이가 강제한다.
  그래도 클라이언트는 `extra_body={"cache": {"no-store": True}}`를 보낸다(이중 방어, 무해함).

## R2. 전사 구간 길이와 동시성

- **Decision**: 구간 300초, 한 번에 1건씩 순차 전송한다.
- **Rationale**: 실측에서 5분 구간당 30~35초(RTF 0.104), 56분 녹음 전체 5분 52초, 실패 0건이었다.
  Whisper는 세마포어 1로 직렬 처리하고, 게이트웨이 timeout 120초에는 대기 시간이 포함되며, timeout 시
  게이트웨이가 2회 재시도해 중복 처리가 생긴다. 따라서 병렬 전송은 이득이 없다.
- **Alternatives**: 10분 구간도 약 65~70초로 timeout 안에 들어오지만, 실패 시 다시 하는 양과 여유를 고려해
  5분을 쓴다. 15분 구간은 16kHz 모노 WAV로 28.8MB가 되어 25MB 상한을 넘는다.

## R3. 구간 경계 자르기와 병합

- **Decision**: 원본을 16kHz 모노 s16 WAV로 바꾼 뒤 `ffmpeg silencedetect`(noise -35dB, 최소 0.4초)로
  무음 구간 목록을 얻는다. 목표 경계(300초 배수) ±20초 안의 가장 가까운 무음 중앙에서 자른다. 무음이 없으면
  목표 지점에서 자르고 다음 구간 앞에 1.5초를 겹친다. 병합할 때 각 segment의 시각에 구간 시작 시각을 더하고,
  겹친 구간에서는 이전 구간의 마지막 segment 끝 시각보다 먼저 시작하는 segment를 버린다.
- **Rationale**: 단어 중간에서 자르면 앞뒤 구간 모두 그 단어를 잘못 인식한다. 겹침 + 시각 기준 중복 제거는
  텍스트 비교보다 단순하고 결정적이라 테스트하기 쉽다.
- **Alternatives**: 고정 길이로 자르기(0단계 방식)는 단순하지만 경계 품질이 떨어진다. VAD 모델을 쓰면 의존성이
  커진다.

## R4. 실패 대응

- **Decision**: 503이면 Retry-After(없으면 10초)만큼 기다렸다 재시도한다(최대 6회). 413이나 timeout이면 해당
  구간을 반으로 나눠 다시 보낸다(최소 30초까지). 연결 실패면 작업을 `failed`로 기록하고 종료한다(`--resume`
  대상). 구간 결과는 받는 즉시 `chunks/NNN.json`에 원자적으로 쓴다(임시 파일 → rename).
- **Rationale**: 게이트웨이 계약(대기 4건 초과 시 503 Retry-After 10, 25MB 초과 413)에 맞춘다.

## R5. 녹음 시각(날짜·시각 prefix)

- **Decision**: `ffprobe`의 `format_tags.creation_time`(UTC)을 KST로 바꿔 쓴다. 없으면 파일 생성 시각(birth),
  그것도 없으면 수정 시각을 쓴다. 출처를 머리말 `recorded_at_source`에 기록한다.
- **Rationale**: 0단계 파일은 `creation_time=2026-11-06T08:26:17Z`(KST 17:26)를 가졌다. 반면 수정 시각은 복사한
  시각(11-08)이라 회의 날짜와 달랐다. 메타데이터를 우선해야 하는 근거다.
- **인수 검증 결과(2026-11-09, T064)**: 음성 메모 앱의 creation_time은 녹음 **종료** 시각이다. 0단계 파일은
  creation_time KST 17:26, 길이 55:54였고 사용자가 녹음 시작을 16:30쯤으로 확인했다. 그래서 `creation_time - duration`을
  초 단위로 반올림해 시작 시각으로 쓴다. birth·mtime에는 보정하지 않는다(복사 시각이라 어차피 녹음 시각이 아니다).

## R6. 경로 안전 검사

- **Decision**: 시작할 때마다 다음을 검사하고 하나라도 어기면 거부한다.
  - `DOCS_ROOT`와 `AUDIO_ROOT`를 `resolve()`한 경로가 저장소 루트 안에 있음
  - 두 경로가 같거나 한쪽이 다른 쪽 안에 있음
  - `AUDIO_ROOT`가 `~/Library/Mobile Documents`나 `~/Library/CloudStorage` 아래에 있음
  - iCloud "데스크탑 및 문서" 동기화가 켜져 있고(`~/Library/Mobile Documents/com~apple~CloudDocs/Documents`
    존재) `AUDIO_ROOT`가 `~/Desktop`이나 `~/Documents` 아래에 있음
  - 목적지는 `(DOCS_ROOT / dest).resolve()`가 `DOCS_ROOT.resolve()` 아래인지 확인한다(심볼릭 링크 포함).
- **Rationale**: constitution I·III. 동기화 클라이언트는 모두 이 두 위치를 쓴다.

## R7. 백업 점검

- **Decision**: `tmutil destinationinfo`의 출력이 "No destinations configured"이면 경고로 표시한다. 대상이 있으면
  `tmutil isexcluded AUDIO_ROOT`로 제외 여부를 확인한다. 실패해도 다른 기능은 막지 않는다.
- **Rationale**: 2026-11-08 기준 이 Mac에는 백업 대상이 없다. 원본 음성은 유일한 사본이다.

## R8. 감시 폴더

- **Decision**: `watchdog`(macOS FSEvents)로 `AUDIO_ROOT/inbox`의 생성·이동 이벤트를 받는다. 파일 크기가 2초
  간격으로 두 번 같아질 때까지 기다린 뒤 큐에 넣고, 단일 작업자가 순서대로 처리한다. 시작할 때 이미 있는
  파일도 큐에 넣는다. 숨김 파일과 `.download`·`.part` 같은 임시 확장자는 무시한다.
- **Alternatives**: 주기적 폴링만 써도 되지만 FSEvents가 반응이 빠르고 의존성도 가볍다.

## R9. 문서 머리말과 스키마 검사

- **Decision**: 머리말은 `PyYAML`의 `safe_dump(allow_unicode=True, sort_keys=False)`로 쓰고 `safe_load`로 읽는다.
  스키마는 JSON Schema(draft 2020-12)로 `contracts/frontmatter.schema.json`에 두고 `jsonschema`로 검사한다.
  도구가 문서를 쓸 때마다 검사한다.
- **Rationale**: 모델이 만든 제목·요약에 콜론이나 따옴표가 있어도 safe_dump가 안전하게 따옴표 처리한다.

## R10. 제목·요약 생성

- **Decision**: 제목은 전사 본문 앞부분 최대 약 10,000자를 `private`에 보내 JSON(`{"title"}`)으로 받는다. 요약은
  회의 전체를 반영하도록 1,200초 구간마다 2~3문장으로 정리(map)한 뒤 300자 이내로 합친다(reduce). 1시간 회의면
  호출 4~5번, 약 1분이다. 제목은 `response_format={"type":"json_object"}`(Ollama format=json으로 전달됨)로 받는다. 파싱이 실패하면 한 번 다시
  요청하고, 또 실패하면 파일 이름으로 대신한다. 정화 규칙은 줄바꿈 제거, 마크다운·HTML 기호 제거, NFC 정규화,
  제목 60자·요약 300자로 자르기다.
- **Rationale**: 1시간 전사 전체(약 13,000토큰)는 16k 한도에 가깝다. 제목에는 앞부분이면 충분하다. 요약을 앞부분으로만 만들면 1시간 회의의 앞 약 17분만 반영되므로 구간 정리를 거친다
  (analyze U1).

## R11. 정제 구간 크기와 결과 구조 검사

- **Decision**: 구간 1,200초(약 5,000토큰, 응답 약 20초)씩 map하고 reduce한다. 회의록 결과는 마크다운 제목(`## 개요`
  … `## 참석자`)의 순서와 존재, 액션아이템 줄의 `- [ ]` 형식, 논의·결정·액션아이템 항목의 `[hh:mm:ss]`를 검사한다.
  어긋나면 1회 다시 요청하고, 여전히 어긋나면 머리말 `warnings`에 기록한 채 저장한다.
- **Rationale**: 실측에서 40분 구간(9,461토큰)도 잘리지 않았지만, 8B 모델은 긴 입력에서 중간 내용을 놓치기 쉽다.
  20분 구간이면 1시간 회의가 3구간이고 reduce 입력도 작다.

## R12. 출력 정화

- **Decision**: 저장 전 LLM 출력에서 외부 URL 이미지(`!\[...\]\((https?|//)...\)`)를 대체 텍스트로 바꾸고, raw HTML
  태그를 제거한다(`<br>` 포함). 외부 링크(`[t](https://...)`)는 텍스트만 남긴다.
- **Rationale**: Obsidian은 외부 이미지를 자동으로 불러오므로 내용이 URL로 샐 수 있다(constitution II).

## R13. 로그와 키

- **Decision**: 표준 `logging`에 허용 필드만 남기는 필터를 둔다(job_id, audio_id, chunk, duration_s, elapsed_s,
  status, error_type). 예외 메시지는 타입과 HTTP 상태만 기록한다. 키는 `GATEWAY_KEY_FILE`에서 읽어 메모리에만 둔다.
  `repr`에서 키를 가리는 설정 객체를 쓴다.

## R14. 테스트 전략과 합성 음성

- **Decision**:
  - ① 단위·시나리오 테스트(`tests/unit`, `tests/scenario`): 게이트웨이를 `respx`로 모킹한다. 네트워크가 없어도
    통과해야 한다. 각 테스트에 `@pytest.mark.scenario("US1-AS2")` 표시를 붙인다.
  - ② 통합 테스트(`tests/integration`, marker `gateway`): 실제 게이트웨이를 쓴다. `/health/liveliness`가 실패하면
    건너뛴다. 합성 음성은 `say -v Yuna`(한국어. Eddy는 이 Mac에서 0.01초짜리 빈 음성을 내서 쓰지 않는다, 2026-11-08 확인)로 `tests/fixtures/scripts/*.txt` 대본에서 테스트 시점에 만들고,
    pytest 캐시 디렉토리에 둔다(저장소에 음성을 커밋하지 않음). 20분 음성은 대본 문장과 1~3초 무음을 이어 만든다.
  - ③ 인수 검증: 실제 회의 2~3개를 `st transcribe`·`st refine`으로 처리하고, `scripts/eval_report.py`가 작업
    지표(jobs/*.json)와 pytest 결과(junit xml)를 모아 `evaluation.md` 초안을 만든다. 내용 판정은 사용자가 채운다.
- **Rationale**: FR-027~030, constitution VI.

## R15. 패키징

- **Decision**: `pyproject.toml`(uv, `requires-python >=3.12`), 패키지 `src/svc_transcription`, 콘솔 스크립트 `st = "svc_transcription.cli:app"`. 시스템
  Python은 3.9라서 uv가 3.12를 관리한다. 의존성은 httpx, typer, watchdog, pyyaml, jsonschema, python-dotenv,
  개발용은 pytest, respx.
