# Data Model: 로컬 회의 녹음 전사·정제

DB는 없다. 모든 엔티티는 파일이다. 위치 규칙은 [contracts/folder-layout.md](contracts/folder-layout.md),
머리말 스키마는 [contracts/frontmatter.schema.json](contracts/frontmatter.schema.json)이 원본이다.

## Recording (녹음) — `AUDIO_ROOT/<audio_id>/`

| 필드 | 설명 | 규칙 |
|---|---|---|
| audio_id | 원본 파일 내용 sha256의 앞 12자(hex) | 식별자. 같은 내용 = 같은 녹음(FR-006) |
| original | `original.<ext>` | 명령 입력은 복사, inbox 입력은 이동(FR-005) |
| source_name | 원래 파일 이름(NFC) | `recording.json`에 저장 |
| recorded_at | 녹음 시작 시각(KST, ISO 8601) | R5 우선순위: creation_time(종료 시각) − 길이 → birth → mtime |
| recorded_at_source | `metadata` / `birth` / `mtime` | |
| duration_s | 길이(초) | ffprobe |
| segments | `segments.json` | 병합된 전체 segment(시각 보정 완료) |

`recording.json`에는 위 필드와 `transcripts: [문서 상대 경로]`를 둔다. 문서 상대 경로는 `DOCS_ROOT` 기준이다.

## Chunk (전사 구간) — `AUDIO_ROOT/<audio_id>/chunks/`

| 필드 | 설명 |
|---|---|
| index | 0부터 시작하는 3자리 번호(`NNN`) |
| start_s / end_s | 원본 기준 시작·끝 시각 |
| overlap_s | 앞 구간과 겹친 길이(무음 경계면 0, 아니면 1.5) |
| wav | `NNN.wav` (병합 후 삭제) |
| result | `NNN.json`: 게이트웨이 응답 + `_metrics`(elapsed_s, attempts) |

나눠서 다시 보낸 구간은 `NNNa`, `NNNb`처럼 접미사를 붙인다.

## Transcript (전사 문서) — `DOCS_ROOT/<dir>/<prefix> <제목> 전사.md`

머리말:

| 필드 | 필수 | 설명 |
|---|---|---|
| schema | ✓ | `st/transcript@1` |
| type | ✓ | `transcript` |
| title | ✓ | 모델 제목(60자 이내, prefix 없음) 또는 파일 이름 |
| title_source | ✓ | `model` / `filename` / `user` |
| summary | ✓ | 모델 요약(300자 이내), 없으면 빈 문자열 |
| audio_id | ✓ | Recording 참조 |
| recorded_at | ✓ | KST ISO 8601 |
| duration_s | ✓ | 정수 초 |
| language | ✓ | `ko` |
| model | ✓ | `stt` |
| created_at | ✓ | 생성 시각(KST) |

본문: `[hh:mm:ss] 문단` 줄의 나열. 2초 넘는 쉼 또는 약 60초마다 문단을 나눈다. 인식된 말이 없으면 `(인식된 말 없음)`.

## RefinedDocument (정제 문서) — `DOCS_ROOT/<dir>/<prefix> <제목> <종류>.md`

| 필드 | 필수 | 설명 |
|---|---|---|
| schema | ✓ | `st/refined@1` |
| type | ✓ | `minutes` / `summary` / `actions` |
| title | ✓ | `<전사 title> <종류 한글명>` (전사 제목 60자 + 종류명이라 스키마 상한은 80자) |
| source | ✓ | `[[<전사 문서 이름(확장자 제외)>]]` |
| source_sha256 | ✓ | 출처 전사 파일 내용 sha256(전체 64자) |
| template | ✓ | `<name>@v<n>` |
| model | ✓ | 사용한 별칭(`private`, 또는 `--allow-cloud` 시 `smart`) |
| windows | ✓ | 정제 구간 수 |
| created_at | ✓ | |
| warnings | | 구조 검사 경고 목록 |

종류 한글명: minutes → 회의록, summary → 요약, actions → 액션아이템.

## Job (작업) — `AUDIO_ROOT/jobs/<job_id>.json`

| 필드 | 설명 |
|---|---|
| job_id | `YYYYMMDD-HHMMSS-<audio_id 앞 6자>-<kind>` |
| kind | `transcribe` / `refine` |
| audio_id | |
| status | `queued` → `running` → `done` 또는 `failed` |
| chunks_total / chunks_done | 진행률(정제는 windows 기준) |
| options | dest, title, template, force, allow_cloud |
| error | `{type, http_status, chunk}` (본문 없음) |
| metrics | 구간별 elapsed_s, 총 elapsed_s, 재시도 횟수 |
| updated_at | |

상태 전이: `queued → running`(시작), `running → done`(병합·문서 저장 완료), `running → failed`(복구 불가 오류),
`failed → running`(`--resume`). `done`인 작업은 다시 실행하지 않는다. 다시 하려면 `--force`로 새 작업을 만든다.

## Template (템플릿) — 저장소 `templates/<name>.md`

| 필드 | 설명 |
|---|---|
| name | `minutes` / `summary` / `actions` |
| version | 정수. 프롬프트를 바꾸면 올린다 |
| map_prompt | 구간 정리 지시(전사 구간을 `<transcript>` 구분자로 감쌈) |
| reduce_prompt | 최종 정리 지시 |
| required_sections | 결과 구조 검사용 섹션 목록(minutes는 FR-033의 6개) |

## 관계

- Recording 1 — N Transcript (보통 1, `--force`로 다시 전사하면 추가)
- Transcript 1 — N RefinedDocument (`source`, `source_sha256`)
- Recording·RefinedDocument 1 — N Job
- `st status`의 "다시 만들 필요"는 `sha256(현재 전사 파일) != RefinedDocument.source_sha256`인 경우다.
