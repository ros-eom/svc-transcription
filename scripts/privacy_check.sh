#!/usr/bin/env bash
# 커밋 대상 파일에 비공개 정보가 없는지 검사한다(constitution III).
# - 이 Mac의 홈 경로(실제 사용자 이름이 들어간 절대 경로)
# - 이메일 주소(noreply·example 도메인 제외)
# - 키처럼 보이는 문자열
# - 저장소에 들어오면 안 되는 음성 파일
# - 로컬 전용 금지어 목록(.privacy-denylist, gitignore)의 단어
# macOS 기본 bash 3.2에서도 돌도록 mapfile 등은 쓰지 않는다.
# 파일 내용은 출력하지 않고 경로와 사유만 출력한다.
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"

files=()
while IFS= read -r line; do
  files+=("${line}")
done < <( { git ls-files; git diff --cached --name-only --diff-filter=ACMR; git ls-files --others --exclude-standard; } | sort -u )
fail=0

report() {
  echo "privacy_check: ${1} — ${2}" >&2
  fail=1
}

home_re="$(printf '%s' "${HOME}" | sed 's/[.[\*^$]/\\&/g')"
user_re="/Users/${USER}/"

for f in "${files[@]}"; do
  if [ ! -f "${f}" ]; then
    continue
  fi
  case "${f}" in
    *.m4a|*.mp3|*.wav|*.aiff|*.aif|*.flac|*.ogg)
      if [[ "${f}" != tests/fixtures/* ]]; then
        report "${f}" "음성 파일"
      fi
      continue
      ;;
  esac
  if grep -Iq . "${f}" 2>/dev/null; then
    if grep -Eq -- "${home_re}|${user_re}" "${f}"; then
      report "${f}" "로컬 홈 경로"
    fi
    if grep -Eo -- '[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}' "${f}" \
        | grep -Evq '@(anthropic\.com|example\.(com|org)|users\.noreply\.github\.com)$'; then
      report "${f}" "이메일 주소"
    fi
    if grep -Eq -- '(sk-[A-Za-z0-9_-]{16,}|Bearer [A-Za-z0-9._-]{20,})' "${f}"; then
      report "${f}" "키로 보이는 문자열"
    fi
    if [ -f .privacy-denylist ]; then
      while IFS= read -r word; do
        if [ -z "${word}" ] || [[ "${word}" == \#* ]]; then
          continue
        fi
        if grep -Fqi -- "${word}" "${f}"; then
          report "${f}" "금지어 목록 일치"
        fi
      done < .privacy-denylist
    fi
  fi
done

if [ "${fail}" -ne 0 ]; then
  exit 1
fi
echo "privacy_check: 통과 (${#files[@]}개 파일)"
