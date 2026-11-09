# Quickstart & Validation Guide: 로컬 회의 녹음 전사·정제

이 문서는 기능이 처음부터 끝까지 동작함을 증명하는 실행 안내다. 세부 규칙은 [contracts/](contracts/)와
[data-model.md](data-model.md)를 따른다. 검증은 FR-027~030의 3단계로 하고, 결과는 [evaluation.md](evaluation.md)에 남긴다.

## 0. 준비

```sh
brew install ffmpeg                  # 시스템 ffmpeg/ffprobe
uv sync                              # Python 3.12 + 의존성
cp .env.example .env                 # GATEWAY_KEY_FILE, DOCS_ROOT, AUDIO_ROOT 지정
uv run st doctor                     # gateway·key·ffmpeg·paths PASS 확인(backup은 WARN 가능)
```

## 1단계: 자동 테스트(게이트웨이 모킹, 네트워크 불필요)

```sh
uv run pytest -m "not gateway" --junitxml=.reports/unit.xml
```

기대 결과: 모두 통과. 각 테스트는 `scenario("USn-ASm")` 또는 `scenario("EDGE-…")` 표시를 가지며, 아래 시나리오 표의
1단계 열이 모두 덮여야 한다(`uv run python scripts/scenario_coverage.py`가 빠진 시나리오를 실패로 보고).

## 2단계: 통합 테스트(실제 게이트웨이 + 합성 음성)

```sh
uv run pytest -m gateway --junitxml=.reports/gateway.xml
```

- 합성 음성은 `say -v Yuna`로 테스트 시점에 만든다(저장소에 커밋하지 않음): 짧은 것(약 1분), 긴 것(약 21분).
- 게이트웨이가 꺼져 있으면 실패가 아니라 건너뜀(skip)으로 표시된다.
- 확인 항목: 전체 흐름(전사 → 회의록), 이어서 처리(중간에 프로세스를 죽인 뒤 `--resume`), Ollama를 끈 상태에서
  `st refine`이 종료 코드 4로 끝나는지(수동 단계: `ollama stop`이나 앱 종료 후 해당 테스트만 실행).

## 3단계: 인수 검증(실제 회의 2~3개)

1. 성격이 다른 실제 회의(짧은 것, 1시간 이상, 잡음·말 겹침 많은 것)를 `~/st-data/audio/inbox/`에 둔다.
2. `uv run st watch --refine minutes`를 실행해 모두 처리될 때까지 둔다(또는 파일별로 `st transcribe … --refine minutes`).
3. `uv run python scripts/eval_report.py` → `specs/001-local-transcribe-refine/evaluation.md` 초안 생성
   (pytest 결과 + jobs 지표, 회의 내용 없음).
4. 사용자가 각 회의의 전사 정확도와 회의록 품질(SC-007, SC-009)을 판정해 보고서의 빈칸을 채운다.
   에이전트는 본문을 읽지 않는다.

## 시나리오 → 검증 단계 표

| 시나리오 | 1단계(모킹) | 2단계(통합) | 3단계(인수) |
|---|---|---|---|
| US1-AS1 전사 문서 생성·시각 연속 | ✓ | ✓ | ✓ |
| US1-AS2 머리말 필드·절대 경로 없음 | ✓ | ✓ | ✓ |
| US1-AS3 기본 디렉토리(prefix + 파일 이름) | ✓ | | |
| US1-AS4 같은 녹음 중복 전사 안 함 | ✓ | | |
| US1-AS5 뜻 없는 파일 이름 → 머리말 제목·요약 | ✓ | ✓ | ✓ |
| US1-AS6 이름 바꾸기(prefix 유지, 링크 갱신) | ✓ | | |
| US2-AS1 회의록 생성·머리말 출처 | ✓ | ✓ | ✓ |
| US2-AS2 덮어쓰지 않음 ` (2)`, `--force` | ✓ | | |
| US2-AS3 로컬 모델 꺼짐 → 종료 코드 4 | ✓ | ✓(수동) | |
| US2-AS4 설정으로 클라우드 전환 불가 | ✓ | | |
| US2-AS5 회의록 구조(회의 정보 표·주제별 표·후속 할 일 표·상태 표시) | ✓ | ✓ | ✓ |
| US2-AS6 1시간 전사의 앞·중간·끝 반영 | ✓ | | ✓ |
| US2-AS7 `st copy` 머리말 뺀 본문을 클립보드로 | ✓ | | |
| SC-003 `transcribe --refine minutes` 한 번에 회의록 | ✓ | ✓ | ✓ |
| US3-AS1 수신 폴더 → 자동 전사, 파일 이동 | ✓ | ✓ | ✓ |
| US3-AS2 여러 파일 순차 처리 | ✓ | | |
| US3-AS3 오디오 아닌 파일 거부 | ✓ | | |
| US4-AS1 중단 후 이어서 처리 | ✓ | ✓ | |
| US4-AS2 전사 수정 → 정제 문서 "다시 만들 필요" | ✓ | | |
| US4-AS3 작업 상태·진행률 | ✓ | | |
| US5-AS1 doctor 모두 PASS | ✓ | ✓ | |
| US5-AS2~3 doctor 경로 FAIL·백업 WARN | ✓ | | |
| EDGE-paths | ✓ | | |
| EDGE-nfd | ✓ | | |
| EDGE-corrupt | ✓ | | |
| EDGE-silence | ✓ | | |
| EDGE-long | ✓ | | |
| EDGE-503 | ✓ | | |
| EDGE-413 | ✓ | | |
| EDGE-timeout | ✓ | | |
| EDGE-partial-copy | ✓ | | |
| EDGE-dest-escape | ✓ | | |
| EDGE-disk | ✓ | | |
| EDGE-unknown-template | ✓ | | |
| EDGE-output-sanitize | ✓ | | |
| EDGE-prompt-injection | ✓ | | |
| EDGE-title-sanitize | ✓ | | |
| EDGE-title-fallback | ✓ | | |

## 성공 기준 측정 방법

| SC | 측정 | 출처 |
|---|---|---|
| SC-001 1시간 전사 15분 이내 | 1시간 이상 회의의 transcribe 작업 총 소요 | jobs 지표(3단계) |
| SC-002 회의록 5분 이내 | 같은 회의의 refine 작업 총 소요 | jobs 지표(3단계) |
| SC-003 명령 2개 이내 | `st transcribe … --refine minutes` 한 번으로 완료되는지 | 2·3단계 실행 기록 |
| SC-004 외부 전송 0건 | 처리 중 `nettop`/`lsof`로 st 프로세스의 원격 연결이 loopback뿐인지 + 코드 검사(원격 SDK 없음) | 2·3단계 |
| SC-005 재처리 0건 | `--resume` 시 다시 요청한 구간 수 | 1·2단계 테스트 |
| SC-006 덮어쓰기 0건 | 덮어쓰기 시나리오 테스트 + 인수 기간 문서 sha 비교 | 1단계, 3단계 |
| SC-007 경계 누락·중복 0건 | 병합 테스트 + 사용자 검수 | 1단계, 3단계(사용자) |
| SC-008 doctor 100% | 잘못된 설정별 테스트 | 1단계 |
| SC-009 쓸 만한 회의록 | 사용자 판정 | 3단계(사용자) |
| SC-010 보고서 완결 | evaluation.md의 모든 시나리오·SC 칸이 채워짐 | eval_report |
