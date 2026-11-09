# svc-transcription

이 Mac의 한국어 회의 녹음을 로컬 svc-ai-gateway로 전사하고, 로컬 모델로 회의록·요약·액션아이템을 만드는 CLI(`st`). 사람용 설명은 README.md, 설계는 specs/001-local-transcribe-refine/.

## Commands
- 실행: `uv run st <transcribe|refine|copy|templates|watch|status|rename|doctor>` (설정은 `.env`, `.env.example` 참고)
- 1단계 테스트(모킹): `uv run pytest` — 기본 addopts가 `gateway`·`gateway_manual`을 뺀다
- 2단계 통합(실제 게이트웨이 + `say -v Yuna` 합성 음성): `uv run pytest -m gateway --junitxml=.reports/gateway.xml`. Ollama를 끈 수동 테스트는 `-m gateway_manual`
- 시나리오 커버리지: `uv run python scripts/scenario_coverage.py` (quickstart.md 표의 1단계 ID마다 `scenario(...)` 테스트가 있어야 통과)
- 평가 보고서: `uv run python scripts/eval_report.py` → specs/001-…/evaluation.md
- 커밋 전: `bash scripts/privacy_check.sh` (홈 경로·이메일·토큰·저장소 안 음성 파일 검사). `.githooks/pre-commit`이 자동 실행한다. 새 클론은 `git config core.hooksPath .githooks`

## Conventions
- **에이전트는 실제 회의 전사·회의록 본문을 읽지 않는다**(`cat`, Read, grep 포함). 읽은 내용은 Anthropic으로 전송된다. 지표(`st status --json`, jobs/*.json의 metrics)만 확인하고 내용 품질은 사용자가 판단한다. 두 루트 밖(pytest 임시 폴더 등)의 합성 테스트 문서는 읽어도 된다. `.claude/hooks/block-meeting-content.py`(PreToolUse)가 DOCS_ROOT·AUDIO_ROOT 읽기를 막는다(jobs/ 제외).
- 실제 회의 녹음은 대화에 첨부하지 않고 `~/st-data/audio/inbox/`에 둔다. 저장소 안에는 어떤 음성도 두지 않는다(tests/fixtures 제외).
- 게이트웨이 키, 로컬 절대 경로(`/Users/…`), 이메일을 커밋하지 않는다. `.env.example`에는 `~` 표기만 쓴다.
- 오류·로그 메시지에 전사 본문, 키, 응답 본문을 넣지 않는다. 로그는 `logging.ALLOWED_EXTRAS`의 필드만 남긴다.
- 새 수락 시나리오나 경계 상황을 추가하면 quickstart.md 표에 ID를 넣고 테스트에 `@pytest.mark.scenario("<ID>")`를 붙인다.
- 문서와 사용자 대상 출력은 한국어로 쓴다. 진행 출력은 stderr, `--json` 결과는 stdout.

## Architecture Decisions
- 정제 기본 별칭은 `gateway.DEFAULT_REFINE_ALIAS = "private"` 상수다. 설정·환경 변수로 바꿀 수 있게 만들지 않는다. 클라우드(`smart`)는 `--allow-cloud`일 때만. `private` 실패는 종료 코드 4이며 다른 별칭으로 넘어가지 않는다.
- 게이트웨이는 httpx로 직접 호출한다. openai SDK 3.x는 자체 전송 계층(`httpx2`)을 써서 respx 모킹을 우회하고 테스트 요청이 실제 게이트웨이에 닿는다(research R1).
- STT는 5분 구간을 한 번에 1건씩 보낸다. Whisper가 직렬(세마포어 1)이고 게이트웨이 timeout 120초에 대기 시간이 포함된다. 병렬화하지 않는다. 503은 Retry-After 후 재시도, 413·timeout은 구간을 반으로 나눈다(최소 30초).
- 정제는 시간 구간 map → reduce다. 로컬 모델 컨텍스트로는 1시간 전사를 한 번에 넣으면 출력 여유가 없다. 구간 길이와 입력 예산은 `config.py`·`refine.TOKEN_BUDGET` 상수가 원본이다.
- 문서 이름의 날짜 prefix(`YYYY-MM-DD HHmm`, 녹음 시각 KST)는 필수이고 LLM 출력으로 파일 이름·경로를 정하지 않는다. 모델 제목은 머리말 `title`에만 쓴다.
- LLM 출력은 저장 전에 외부 이미지·외부 링크·HTML을 없앤다(Obsidian이 외부 이미지를 불러와 내용이 샐 수 있다). 전사는 `<transcript>`, 구간 결과는 `<notes>` 구분자로 감싼다.
- 폴더 구조와 머리말 스키마(contracts/folder-layout.md, frontmatter.schema.json)는 나중에 웹하드·동기화가 기대는 공개 계약이다. 바꾸면 버전을 올린다. `src/svc_transcription/schema/`의 스키마는 contracts 사본이며 테스트가 같음을 검사한다.
- 1단계는 로컬 전용이다. DB·큐·클라우드 저장소·웹 UI를 넣지 않는다(2단계에서 따로 정한다).

## Environment
- 필수: `brew install ffmpeg`(시스템 ffmpeg/ffprobe), uv(Python 3.12; 시스템 Python은 3.9).
- `.env`: `GATEWAY_BASE_URL`(loopback만 허용), `GATEWAY_KEY_FILE`(svc-ai-gateway가 발급, 권한 600), `DOCS_ROOT`, `AUDIO_ROOT`. 두 루트는 저장소 밖·서로 겹치지 않음·AUDIO_ROOT는 iCloud/CloudStorage 밖이어야 하고, 어기면 doctor 외 모든 명령이 종료 코드 3으로 멈춘다.
- 테스트 튜닝용 환경 변수: `ST_CHUNK_SECONDS`, `ST_CHUNK_WINDOW`, `ST_REFINE_WINDOW_SECONDS`, `ST_RETRY_SLEEP_SCALE`, `ST_MIN_FREE_GB`, `ST_NO_DOTENV`, `ST_CLIPBOARD_CMD`(`st copy`의 클립보드 명령).
- 합성 음성은 `say -v Yuna`로 만든다. Eddy는 이 Mac에서 빈 음성(0.01초)을 내고, Whisper는 빈 소리에서 문장을 지어낸다.

## Repo Etiquette
- 커밋: Conventional Commits 접두(`feat:`, `fix:`, `docs:`, `test:`) + 한국어 본문.
- 기능 작업은 speckit 순서(specify → clarify → plan → tasks → implement)를 따르고 specs/<번호>-<이름>/에 남긴다.
