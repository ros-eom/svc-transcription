# Contract: `st` CLI (v1)

모든 명령은 `.env`(또는 환경 변수)에서 `GATEWAY_BASE_URL`, `GATEWAY_KEY_FILE`, `DOCS_ROOT`, `AUDIO_ROOT`를 읽는다.
경로 검사(FR-023)에 실패하면 `doctor`를 뺀 모든 명령은 시작하지 않고 종료 코드 3으로 끝난다.

출력 규칙: 사람이 읽는 한국어 진행 출력은 stderr에, `--json`일 때 결과 JSON은 stdout에 쓴다. 출력에는 전사·정제
본문과 키를 넣지 않는다(FR-025).

## 종료 코드

| 코드 | 의미 |
|---|---|
| 0 | 성공 |
| 1 | 처리 실패(게이트웨이 오류, 구간 실패 등). 작업은 `failed`로 남고 `--resume` 가능 |
| 2 | 잘못된 입력(파일 없음, 오디오 아님, 모르는 템플릿, 목적지가 DOCS_ROOT 밖) |
| 3 | 환경·설정 실패(경로 규칙 위반, 게이트웨이 헬스 실패, ffmpeg 없음) |
| 4 | 로컬 모델 사용 불가(`private` 실패, 클라우드로 넘어가지 않음) |

## `st transcribe <audio> [옵션]`

| 옵션 | 설명 |
|---|---|
| `--dest <path>` | DOCS_ROOT 기준 상위 폴더. 기본 `회의`. 회의 디렉토리 `<prefix> <제목>`은 그 아래에 도구가 만든다 |
| `--title <text>` | 이름의 `<제목>` 부분. prefix는 자동으로 붙는다 |
| `--refine <template>` | 전사가 끝나면 이어서 정제(여러 번 지정 가능) |
| `--resume` | 같은 녹음의 `failed` 작업을 이어서 처리 |
| `--force` | 같은 녹음이 이미 전사돼 있어도 다시 전사(새 이름 ` (n)`) |
| `--json` | 결과(문서 경로, audio_id, job_id, 지표)를 stdout JSON으로 |

동작: 입력 검증 → audio_id 계산 → 중복이면 기존 문서를 알리고 종료(0) → 원본 복사 → 구간 분할 → 순차 전사 →
병합 → 제목·요약 생성(실패해도 계속) → 문서 저장(스키마 검사) → 작업 `done`.

## `st refine <transcript.md> --template <name> [옵션]`

| 옵션 | 설명 |
|---|---|
| `--template` | `minutes` / `summary` / `actions` (필수) |
| `--allow-cloud` | 이번 실행에 한해 `smart` 별칭 사용 허용 |
| `--force` | 같은 이름의 정제 문서를 덮어씀 |
| `--resume` | 실패한 정제 작업을 이어서(완료된 구간 재사용) |
| `--json` | |

## `st copy <문서.md>`

`DOCS_ROOT` 안 문서의 머리말을 뺀 본문을 클립보드(`pbcopy`)에 복사한다. Confluence 편집기에 붙여 넣는 용도다.
진행 출력(stderr)에는 글자 수만 쓰고 본문은 쓰지 않는다. `DOCS_ROOT` 밖이면 종료 코드 2, 클립보드 명령이 없으면 3.
테스트는 `ST_CLIPBOARD_CMD`로 클립보드 명령을 바꾼다.

## `st templates`

사용 가능한 템플릿 이름, 버전, 설명을 보여 준다.

## `st watch`

`AUDIO_ROOT/inbox`를 감시하며 새 녹음을 하나씩 `transcribe`한다(기본 dest). Ctrl-C로 끝낸다.
옵션: `--refine <template>`(전사 후 이어서 정제).

## `st status [--json]`

- 작업: job_id, kind, status, 진행률(chunks_done/total), updated_at
- 다시 만들 필요: `source_sha256`이 현재 전사와 다른 정제 문서 목록

## `st rename <transcript.md 또는 디렉토리> --title <새 제목>`

prefix를 유지한 채 디렉토리와 그 안 문서 이름, 정제 문서의 `source` 링크, 머리말 `title`(`title_source: user`)을 바꾼다.

## `st doctor [--json]`

항목별 `PASS` / `WARN` / `FAIL`과 조치 한 줄을 보여 준다.

| 항목 | FAIL/WARN 조건 |
|---|---|
| gateway | `/health/liveliness`가 200이 아님(FAIL) |
| key | 키 파일이 없거나 권한이 600보다 넓음(FAIL) |
| ffmpeg | ffmpeg·ffprobe가 없음(FAIL). 버전 표시 |
| paths | 저장소 안, 서로 겹침, AUDIO_ROOT가 동기화 경로 안(FAIL) |
| backup | Time Machine 대상 없음 또는 AUDIO_ROOT 제외됨(WARN) |
| disk | 남은 공간 5GB 미만(WARN) |

종료 코드: FAIL이 있으면 3, 아니면 0.
