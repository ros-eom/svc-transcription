# Implementation Plan: 로컬 회의 녹음 전사·정제

**Branch**: `001-local-transcribe-refine` | **Date**: 2026-11-08 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/001-local-transcribe-refine/spec.md`

## Summary

이 Mac의 한국어 회의 녹음을 로컬 AI 게이트웨이(svc-ai-gateway)의 `stt`로 전사해 문서 폴더에 타임스탬프 전사
문서를 만들고, `private`(로컬 모델)로 회의록·요약·액션아이템을 만드는 CLI `st`를 구현한다. 녹음은 무음 경계 기준
약 5분 구간으로 나눠 순차 전송하고, 정제는 약 20분 구간 map-reduce로 한다. 데이터는 저장소 밖의 `DOCS_ROOT`·
`AUDIO_ROOT`에 파일로만 저장하며(DB 없음), 폴더·머리말 계약은 JSON Schema로 검사한다. 검증은 모킹 테스트, 실제
게이트웨이 통합 테스트, 실제 회의 인수 검증의 3단계로 하고 evaluation.md에 결과를 남긴다.

## Technical Context

**Language/Version**: Python 3.12+ (uv 관리. 시스템 Python 3.9는 쓰지 않음)

**Primary Dependencies**: openai(게이트웨이 호출), typer(CLI), watchdog(감시), pyyaml(머리말), jsonschema(계약 검사),
python-dotenv(설정). 시스템 ffmpeg/ffprobe 9.x. 개발: pytest, respx

**Storage**: 파일만. `DOCS_ROOT`(md), `AUDIO_ROOT`(음성, 구간 결과, jobs JSON). DB 없음

**Testing**: pytest. marker `scenario("USn-ASm")`로 시나리오 추적, marker `gateway`로 통합 테스트 분리

**Target Platform**: macOS 27, Apple Silicon(M1 Pro), 같은 Mac의 svc-ai-gateway(127.0.0.1:4000)

**Project Type**: CLI(단일 프로젝트)

**Performance Goals**: 1시간 녹음 전사 15분 이내(실측 약 6분), 1시간 전사의 회의록 5분 이내

**Constraints**: 게이트웨이 요청당 25MB·약 15분, timeout 120초(대기 포함), 순차 처리. `private` num_ctx 16384.
외부 네트워크는 게이트웨이 loopback만. 로그·출력에 본문·키 금지

**Scale/Scope**: 1인 사용. 회의 주 수 건, 1건 30분~3시간. 문서 수천 개 이하

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| 원칙 | 설계에서의 준수 | 판정 |
|---|---|---|
| I. 로컬 전용 처리 | 원격 호출은 `GatewayClient` 하나뿐이며 base URL이 loopback이 아니면 거부한다. 클라우드 SDK와 텔레메트리 의존성이 없다 | PASS |
| II. 회의 내용 보호 | `private` 고정 상수와 `--allow-cloud` 플래그. 로그 필드 허용 목록(R13), 출력 정화(R12), 프롬프트 구분자. 에이전트는 실데이터 본문을 읽지 않는다(quickstart 3단계) | PASS |
| III. 코드와 데이터 분리 | 경로 검사(R6), `.env`는 gitignore, 합성 음성은 테스트 시점에 생성, 비공개 정보 검사 스크립트 | PASS |
| IV. 파일이 계약이다 | contracts/folder-layout.md, frontmatter.schema.json(스키마 버전 포함), 덮어쓰기 금지, source_sha256 | PASS |
| V. 게이트웨이 제약·단순함 | 순차 전송, 구간 결과 즉시 저장, CLI만(DB·큐·서버 없음) | PASS |
| VI. 검증 가능성 | respx 모킹 테스트, `gateway` marker 분리, 시나리오 커버리지 검사, pytest + 비공개 정보 검사 통과 후 커밋 | PASS |

Phase 1 설계 후 재검토: 위반 없음. `watchdog`은 상주 서버가 아니라 사용자가 실행하는 동안만 도는 감시라 V에 해당하지 않는다.

## Project Structure

### Documentation (this feature)

```text
specs/001-local-transcribe-refine/
├── plan.md              # 이 파일
├── research.md          # Phase 0
├── data-model.md        # Phase 1
├── quickstart.md        # Phase 1 (검증 실행 안내 + 시나리오 표)
├── contracts/
│   ├── cli.md
│   ├── folder-layout.md
│   ├── frontmatter.schema.json
│   └── gateway-usage.md
├── evaluation.md        # 구현 후 (scripts/eval_report.py가 초안 생성, FR-030)
└── tasks.md             # Phase 2 (/speckit-tasks)
```

### Source Code (repository root)

```text
pyproject.toml
.env.example
templates/                    # 정제 템플릿(버전 포함)
├── minutes.md
├── summary.md
└── actions.md
src/svc_transcription/
├── cli.py                    # typer 앱: transcribe, refine, templates, watch, status, rename, doctor
├── config.py                 # .env 로드, 키 파일 읽기(repr 가림), 경로 검사(R6)
├── gateway.py                # GatewayClient: health, transcribe_chunk, chat. 재시도 정책(R4)
├── audio.py                  # ffprobe 검증, audio_id, 녹음 시각(R5), WAV 변환, silencedetect 분할(R3)
├── transcribe.py             # 전사 파이프라인: 구간 순차 전송, 병합·중복 제거, 문단화
├── titling.py                # 제목·요약 생성과 정화(R10)
├── refine.py                 # map-reduce 정제, 결과 구조 검사(R11)
├── sanitize.py               # 출력 정화(R12), 이름 정화·NFC
├── documents.py              # 이름 규칙(prefix, (n)), 머리말 쓰기·읽기, 스키마 검사, rename
├── jobs.py                   # Job 상태 파일, resume
├── watch.py                  # inbox 감시(R8)
├── doctor.py                 # 점검 항목(R6, R7)
└── logging.py                # 허용 필드 로그 필터(R13)
tests/
├── conftest.py               # scenario marker, 임시 DOCS_ROOT/AUDIO_ROOT, respx 게이트웨이 가짜
├── fixtures/scripts/*.txt    # 합성 음성용 한국어 회의 대본
├── unit/                     # 순수 함수: 분할 경계, 병합, 정화, 이름 규칙, 스키마
├── scenario/                 # US1~US5 수락 시나리오와 경계 상황(모킹)
└── integration/              # marker gateway: 실제 게이트웨이 + say 합성 음성
scripts/
├── scenario_coverage.py      # quickstart 표의 1단계 시나리오가 모두 테스트에 있는지 검사
├── eval_report.py            # junit + jobs 지표 → evaluation.md 초안(본문 없음)
└── privacy_check.sh          # 커밋 전 키·절대 경로·이메일·음성 파일 검사
```

**Structure Decision**: 단일 Python 패키지(src 레이아웃) + 저장소 루트의 `templates/`. 템플릿을 패키지 밖에 두는
이유는 사용자가 프롬프트를 고치고 버전을 올리기 쉽게 하기 위해서다. 실행 시 저장소의 `templates/`를 읽는다.

## 구현 순서 (tasks의 뼈대)

1. 기반: pyproject, config(경로 검사), logging, documents(이름·머리말·스키마), sanitize, jobs, 테스트 기반(conftest, marker)
2. US1 전사(P1): audio, gateway(STT 재시도), transcribe, titling, `st transcribe`, `st rename`
3. US2 정제(P2): templates, refine(map-reduce, 구조 검사), `st refine`, `st templates`, `--refine` 연결
4. US3 감시(P3): watch, `st watch`
5. US4 재개·상태(P4): `--resume`, `st status`
6. US5 점검(P5): doctor
7. 검증·마무리: 통합 테스트(합성 음성), scenario_coverage, eval_report, privacy_check, CLAUDE.md, README
8. 인수 검증: 실제 회의 2~3개 → evaluation.md(사용자 판정 포함)

각 단계의 시나리오 테스트를 먼저 쓰고(실패 확인) 구현한다.

## Complexity Tracking

Constitution Check 위반이 없어 기록할 항목이 없다.
