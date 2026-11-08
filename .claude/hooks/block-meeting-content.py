#!/usr/bin/env python3
"""PreToolUse 훅: 에이전트가 실제 회의 전사·회의록 본문을 읽지 못하게 막는다.

읽은 내용은 Anthropic으로 전송되므로(CLAUDE.md Conventions), DOCS_ROOT·AUDIO_ROOT
(.env 값, 없으면 ~/st-data/docs, ~/st-data/audio) 아래를 Read·Grep·Glob·Bash로 읽는 것을 막는다.

허용:
- AUDIO_ROOT/jobs/ (작업 지표), AUDIO_ROOT/inbox/.rejected/ (거부 사유)
- Bash의 목록·지표 명령: ls, du, stat, df, find(-exec 없이), `uv run st ...`, 파일 이동·삭제
- 두 루트 밖(pytest 임시 폴더, scratchpad)의 합성 테스트 문서

차단하면 exit 2와 stderr 사유를 남긴다. 파일 내용은 출력하지 않는다.
시스템 Python(3.9)으로도 돈다.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
from pathlib import Path

HOME = str(Path.home())
ALLOWED_SUBDIRS = ("jobs", os.path.join("inbox", ".rejected"))
LISTING_CMDS = {"ls", "du", "stat", "df", "mkdir", "rmdir", "rm", "mv", "cp", "touch", "test", "[", "true"}
HINT = ("실제 회의 내용은 읽지 않는다(CLAUDE.md). 지표는 `uv run st status --json` 또는 "
        "AUDIO_ROOT/jobs/*.json으로 확인하고, 내용 품질은 사용자에게 물어본다.")


def _project_dir() -> Path:
    return Path(os.environ.get("CLAUDE_PROJECT_DIR") or Path(__file__).resolve().parents[2])


def _env_value(name: str) -> str | None:
    if os.environ.get(name):
        return os.environ[name]
    env = _project_dir() / ".env"
    try:
        for line in env.read_text(encoding="utf-8").splitlines():
            m = re.match(rf"\s*{name}\s*=\s*(.+?)\s*$", line)
            if m:
                return m.group(1).strip("'\"")
    except OSError:
        pass
    return None


def _expand(p: str) -> str:
    p = p.replace("$HOME", HOME).replace("${HOME}", HOME)
    return os.path.realpath(os.path.expanduser(p))


def roots() -> tuple[list[str], str]:
    docs = _expand(_env_value("DOCS_ROOT") or "~/st-data/docs")
    audio = _expand(_env_value("AUDIO_ROOT") or "~/st-data/audio")
    return [docs, audio], audio


def _under(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def path_blocked(raw: str, cwd: str) -> bool:
    if not raw:
        return False
    p = raw.replace("$HOME", HOME).replace("${HOME}", HOME)
    p = os.path.expanduser(p)
    if not os.path.isabs(p):
        p = os.path.join(cwd, p)
    # glob 문자 앞까지만 실제 경로로 푼다
    head = re.split(r"[*?\[{]", p, maxsplit=1)[0]
    real = os.path.realpath(head) if head else head
    protected, audio = roots()
    if not any(_under(real, r) for r in protected):
        # 상위 폴더(~/st-data 등)를 통째로 뒤지는 것도 막는다
        return any(_under(r, real) and real != os.sep and real != HOME for r in protected)
    return not any(_under(real, os.path.join(audio, s)) for s in ALLOWED_SUBDIRS)


def _segments(cmd: str) -> list[str]:
    return [s for s in re.split(r"\|\||&&|[;|&\n]|\$\(|`", cmd) if s.strip()]


def _mentions(token: str, protected: list[str]) -> bool:
    t = _expand_token(token)
    return "st-data" in token or any(r in t for r in protected)


def _expand_token(token: str) -> str:
    return os.path.expanduser(token.replace("$HOME", HOME).replace("${HOME}", HOME))


def bash_blocked(cmd: str, cwd: str) -> bool:
    protected, _ = roots()
    inside = path_blocked(cwd, cwd)  # 작업 폴더가 회의 데이터 안이면 상대 경로도 위험
    # `find ~/st-data/docs | xargs cat`처럼 목록을 다른 명령에 넘기는 것도 막는다
    if any(_mentions(t, protected) for t in cmd.split()) and re.search(r"\bxargs\b|\bwhile\s+read\b", cmd):
        return True
    for seg in _segments(cmd):
        try:
            toks = shlex.split(seg, posix=True)
        except ValueError:
            toks = seg.split()
        toks = [t for t in toks if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", t)] or toks
        hits = [t for t in toks if _mentions(t, protected)]
        exe = os.path.basename(toks[0]) if toks else ""
        if not hits:
            if inside and exe not in LISTING_CMDS and exe not in ("cd", "pwd", "st", "uv"):
                return True
            continue
        if exe in LISTING_CMDS:
            continue
        if exe == "find" and not any(t in ("-exec", "-execdir", "-ok", "-okdir") for t in toks):
            continue
        if toks[:3] == ["uv", "run", "st"] or exe == "st":
            continue
        # 그 밖의 명령은 루트 아래 경로가 모두 허용 폴더일 때만 통과
        for t in hits:
            for part in re.findall(r"[~$/][^\s'\"=]*st-data[^\s'\"]*|[~$/][^\s'\"]+", t) or [t]:
                if path_blocked(part, cwd):
                    return True
            if not re.search(r"[~$/]", t):
                return True
    return False


def decide(data: dict) -> bool:
    tool = data.get("tool_name", "")
    ti = data.get("tool_input") or {}
    cwd = data.get("cwd") or os.getcwd()
    if tool == "Bash":
        return bash_blocked(ti.get("command", ""), cwd)
    candidates = [ti.get("file_path"), ti.get("path"), ti.get("notebook_path")]
    if tool == "Glob":
        candidates.append(ti.get("pattern"))
    return any(path_blocked(c, cwd) for c in candidates if isinstance(c, str))


def main() -> int:
    raw = sys.stdin.read()
    try:
        blocked = decide(json.loads(raw))
    except Exception:  # 판정 실패 시 st-data가 보이면 막는다(fail-closed)
        blocked = "st-data" in raw
    if blocked:
        print(f"block-meeting-content: 회의 데이터 경로 접근을 막았다. {HINT}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
