# Contract: 데이터 폴더 구조와 이름 규칙 (v1)

이 문서는 svc-transcription이 만드는 데이터의 공개 계약이다. 나중에 웹하드나 동기화 도구가 이 규칙에 기대어
같은 폴더를 읽는다. 바꿀 때는 버전을 올린다(constitution IV).

## 루트

| 설정 | 기본값 | 내용 | 동기화 |
|---|---|---|---|
| `DOCS_ROOT` | `~/st-data/docs` | md 문서(전사, 정제)와 사용자가 넣은 이미지 | 해도 됨 |
| `AUDIO_ROOT` | `~/st-data/audio` | 원본 음성, 구간 결과, 작업 상태, 수신 폴더 | 금지(백업만) |

두 루트는 저장소 밖에 있어야 하고, 서로 겹치면 안 되며, `AUDIO_ROOT`는 클라우드 동기화 경로 밖에 있어야 한다.

## DOCS_ROOT

```
<DOCS_ROOT>/
  <parent>/                                     # --dest, 기본 `회의`
    <prefix> <제목>/                            # 회의 디렉토리: 항상 도구가 만든다
      <prefix> <제목> 전사.md
      <prefix> <제목> 회의록.md
      <prefix> <제목> 회의록 (2).md
      <prefix> <제목> 요약.md
      <prefix> <제목> 액션아이템.md
```

- `<prefix>` = `YYYY-MM-DD HHmm`, 녹음 시각(KST). 필수이며 사용자가 빼거나 바꿀 수 없다.
- `<제목>` = `--title` 값 → 없으면 원본 파일 이름(확장자 제외). 모델이 만든 제목은 이름에 쓰지 않는다(머리말 `title`에만).
- `--dest`는 상위 폴더(`<parent>`)만 정한다. 회의 디렉토리 `<prefix> <제목>`은 항상 도구가 그 아래에 만든다.
- 허용 문자: 이름에서 `/ \ : * ? " < > |`와 제어 문자는 `_`로 바꾸고, 앞뒤 공백과 마침표를 없앤다. 전체 이름(확장자
  포함)은 200바이트 이내로 자른다.
- 모든 이름과 `[[링크]]`는 NFC로 정규화한다.
- 같은 이름이 있으면 ` (n)`(n=2부터)을 붙인다. `--force`일 때만 덮어쓴다.
- 이름 바꾸기(`st rename`)는 `<prefix>`를 유지하고 `<제목>` 부분만 바꾸며, 디렉토리, 그 안의 모든 문서, 정제
  문서의 `source` 링크, 머리말 `title`을 함께 바꾼다.

## AUDIO_ROOT

```
<AUDIO_ROOT>/
  inbox/                         # 감시 폴더(st watch)
  inbox/.rejected/<파일>.reason  # 거부 사유(파일은 inbox에 그대로)
  <audio_id>/
    original.<ext>
    recording.json
    work.wav                     # 처리 중에만 존재
    chunks/NNN.json              # 구간 결과(보관)
    chunks/NNN.wav               # 병합 후 삭제
    segments.json                # 병합된 전체 segment
    refine/<template>@v<n>/W.json  # 정제 구간(map) 결과
  jobs/<job_id>.json
```

- `audio_id` = 원본 내용 sha256 앞 12자.
- 도구는 `AUDIO_ROOT` 안의 파일을 자동으로 지우지 않는다(`chunks/*.wav`, `work.wav` 제외).

## 버전

- 이 문서: folder-layout v1. 머리말 스키마: `st/transcript@1`, `st/refined@1`.
