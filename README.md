# svc-transcription

이 Mac에 있는 한국어 회의 녹음을 **로컬에서만** 전사하고, 로컬 모델로 회의록·요약·액션아이템을 만드는 CLI(`st`)다.
음성과 전사 내용은 Mac 밖으로 나가지 않는다. 결과는 날짜가 붙은 폴더 구조의 마크다운 문서로 쌓여
Obsidian·VS Code·Finder로 열어 볼 수 있다.

```
st transcribe 녹음.m4a --refine minutes
  → 회의/2026-11-08 1030 녹음/2026-11-08 1030 녹음 전사.md
  → 회의/2026-11-08 1030 녹음/2026-11-08 1030 녹음 회의록.md
```

## 필요한 것

- macOS, [uv](https://docs.astral.sh/uv/), `brew install ffmpeg`
- 실행 중인 로컬 AI 게이트웨이([svc-ai-gateway](https://github.com/ros-eom/svc-ai-gateway)): `stt`(Whisper) 별칭과 `private`(로컬 Ollama) 별칭, 이 서비스용 클라이언트 키

## 설치

```sh
uv sync
cp .env.example .env      # 값 채우기
uv run st doctor          # gateway·key·ffmpeg·paths가 PASS인지 확인
```

`.env` 항목:

| 이름 | 설명 |
|---|---|
| `GATEWAY_BASE_URL` | 게이트웨이 주소. loopback(127.0.0.1, localhost, ::1)만 허용 |
| `GATEWAY_KEY_FILE` | 게이트웨이 클라이언트 키 파일(권한 600) |
| `DOCS_ROOT` | 문서가 쌓이는 폴더(기본 `~/st-data/docs`) |
| `AUDIO_ROOT` | 원본 음성·작업 상태·수신 폴더(기본 `~/st-data/audio`) |

두 폴더는 이 저장소 밖에 있어야 하고 서로 겹치면 안 된다. `AUDIO_ROOT`는 iCloud 등 동기화 폴더 밖에 둔다.
원본 음성의 유일한 사본이 `AUDIO_ROOT`에 있으므로 백업(Time Machine 등, 암호화 권장)에 넣는다.

## 명령

| 명령 | 하는 일 |
|---|---|
| `st transcribe <음성> [--dest 폴더] [--title 제목] [--refine minutes]` | 전사 문서를 만든다. `--refine`으로 정제까지 이어서 |
| `st refine <전사.md> --template minutes\|summary\|actions` | 정제 문서를 만든다(로컬 모델) |
| `st copy <문서.md>` | 머리말을 뺀 본문을 클립보드에 복사한다(Confluence 붙여넣기용) |
| `st templates` | 템플릿 목록과 버전 |
| `st watch [--refine minutes]` | `AUDIO_ROOT/inbox`에 넣은 녹음을 하나씩 자동 처리 |
| `st status [--json]` | 작업 진행률, 전사가 바뀌어 다시 만들어야 할 정제 문서 |
| `st rename <전사.md> --title 새제목` | 날짜 prefix를 유지한 채 회의 폴더·문서 이름과 링크를 바꾼다 |
| `st doctor` | 게이트웨이·키·ffmpeg·경로·백업·디스크 점검 |

자주 쓰는 옵션:

- `--force`: 이미 전사한 녹음을 다시 전사하거나(새 문서 ` (2)`), 같은 이름의 정제 문서를 덮어쓴다.
- `--resume`: 중단된 작업을 이어서 처리한다. 끝난 구간은 다시 요청하지 않는다.
- `--allow-cloud`(`refine`만): 이번 실행에 한해 클라우드 모델(`smart`)을 쓴다. 없으면 로컬 모델만 쓴다.
- `--json`: 결과를 stdout에 JSON으로.

종료 코드: 0 성공, 1 처리 실패(`--resume` 가능), 2 잘못된 입력, 3 환경·설정 문제, 4 로컬 모델 사용 불가.

## 만들어지는 것

```
DOCS_ROOT/
  회의/                                   # --dest (기본 `회의`)
    2026-11-08 1030 주간회의/             # <녹음 시각> <제목>
      2026-11-08 1030 주간회의 전사.md
      2026-11-08 1030 주간회의 회의록.md
AUDIO_ROOT/
  inbox/                                  # st watch 수신 폴더
  <audio_id>/original.m4a, chunks/, segments.json, refine/
  jobs/<job_id>.json
```

- 날짜 prefix는 녹음 시작 시각(KST)이다: 녹음 파일의 creation_time → 파일 생성 시각 → 수정 시각 순.
  음성 메모의 creation_time은 녹음이 끝난 시각이라 녹음 길이를 빼서 쓴다.
- `<제목>`은 `--title`, 없으면 원본 파일 이름이다. 모델이 붙인 제목과 요약은 문서 머리말(`title`, `summary`)에만 들어간다.
- 회의록(minutes@v4)은 Confluence에 붙여 넣는 표 형식이다(10분 구간으로 정리한 뒤 프로그램이 표를 조립): 회의 정보 표(일시는 녹음 시각으로 자동, 참석자는 빈칸) →
  주제별 `## 번호. 주제 [hh:mm:ss]`와 `구분 · 세부 정책` 표 → 마지막 후속 할 일 표(다른 부서 결정 / 상대가 넘겨줄 것 /
  우리가 할 것 / 다시 확인할 것). 항목 상태는 ✅ 확정 · ⏳ 다른 부서 결정 필요 · ❓ 확인 필요.
  검토한 뒤 `st copy`로 본문을 복사해 Confluence 편집기에 붙여 넣는다. 형식이 어긋나면 머리말 `warnings`에 남긴다.
- 정제 문서 머리말의 `source_sha256`으로 출처 전사가 바뀌었는지 알 수 있다(`st status`).
- 전체 규칙: [폴더·이름 계약](specs/001-local-transcribe-refine/contracts/folder-layout.md),
  [머리말 스키마](specs/001-local-transcribe-refine/contracts/frontmatter.schema.json).

## 처리 방식

- 전사: 16kHz 모노로 바꾼 뒤 약 5분 단위(무음 경계)로 잘라 **한 번에 하나씩** 게이트웨이 `stt`로 보낸다.
  구간 결과는 바로 저장해서 중단돼도 이어서 처리할 수 있다. 56분 회의 실측 약 6분.
- 정제: 약 20분 단위로 요점을 뽑은 뒤(map) 합쳐서(reduce) 회의록을 만든다. 긴 회의의 앞·중간·끝이 모두 반영된다.
- 화자 구분은 하지 않는다. 템플릿은 화자나 참석자를 지어내지 않게 지시한다.

## 개인정보와 한계

- 게이트웨이 주소는 loopback만 허용하고, 정제는 기본적으로 로컬 모델(`private`)만 쓴다. 로컬 모델을 쓸 수 없으면
  클라우드로 넘어가지 않고 종료 코드 4로 끝난다.
- 게이트웨이는 `private` 호출을 캐시에 저장하지 않으며, 이 도구도 no-store를 요청한다.
- LLM 출력의 외부 이미지·외부 링크·HTML은 저장 전에 지운다(문서를 열 때 내용이 외부로 새지 않게).
- 로그와 오류 메시지에는 전사 내용과 키를 남기지 않는다.
- 같은 사용자 계정의 다른 프로그램은 로컬 서비스와 키 파일에 접근할 수 있다(개인 Mac 신뢰 범위).
- 로컬 모델(게이트웨이 `private` = qwen3 14B)의 회의록은 초안 수준이다. 음성 인식 오류와 상태 표시를 전사와 함께 확인한다.
- 아주 짧거나(1초 미만) 소리가 없는 녹음에서는 Whisper가 문장을 지어낼 수 있다. 1초 미만은 거부한다.

## 개발

```sh
uv run pytest                                   # 1단계: 모킹 테스트
uv run pytest -m gateway                        # 2단계: 실제 게이트웨이 + 합성 음성(say -v Yuna)
uv run python scripts/scenario_coverage.py      # 시나리오별 테스트 존재 확인
bash scripts/privacy_check.sh                   # 커밋 전 개인정보 검사
git config core.hooksPath .githooks             # 커밋할 때 위 검사를 자동 실행(클론마다 한 번)
```

설계 문서: [specs/001-local-transcribe-refine/](specs/001-local-transcribe-refine/) (spec, plan, research, tasks, quickstart).

## 라이선스

MIT. [LICENSE](LICENSE)를 본다.
