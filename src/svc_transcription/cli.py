"""`st` CLI (contracts/cli.md).

진행 출력은 stderr(한국어), --json 결과는 stdout에 쓴다. 출력에는 본문과 키를 넣지 않는다.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Callable, Optional

import typer

from . import config
from .errors import StError
from .logging import error_summary, get_logger

app = typer.Typer(add_completion=False, no_args_is_help=True, help="로컬 회의 녹음 전사·정제 도구")


def info(msg: str) -> None:
    typer.echo(msg, err=True)


def emit_json(data: dict) -> None:
    sys.stdout.write(json.dumps(data, ensure_ascii=False) + "\n")


def run_command(fn: Callable[[config.Settings], int | None], *, check_paths: bool = True) -> None:
    """설정을 읽고 경로를 검사한 뒤 fn을 실행한다. 오류는 종료 코드로 바꾼다."""
    try:
        settings = config.load_settings()
        if check_paths:
            config.ensure_ready(settings)
        code = fn(settings) or 0
    except StError as e:
        info(f"오류: {e}")
        raise typer.Exit(e.exit_code) from None
    except KeyboardInterrupt:
        info("중단했다")
        raise typer.Exit(130) from None
    except Exception as e:  # 예상하지 못한 오류도 본문 없이 타입만 알린다
        s = error_summary(e)
        get_logger().error("예상하지 못한 오류 %s", s["type"], extra={"error_type": s["type"]})
        raise typer.Exit(1) from None
    raise typer.Exit(code)


@app.callback()
def main() -> None:
    """로컬 회의 녹음 전사·정제 도구."""


@app.command()
def transcribe(
    audio: Path = typer.Argument(..., help="음성 파일 경로"),
    dest: str = typer.Option("회의", "--dest", help="DOCS_ROOT 기준 상위 폴더"),
    title: Optional[str] = typer.Option(None, "--title", help="이름의 <제목> 부분"),
    resume: bool = typer.Option(False, "--resume", help="끝나지 않은 작업을 이어서"),
    force: bool = typer.Option(False, "--force", help="이미 전사돼 있어도 다시 전사"),
    json_out: bool = typer.Option(False, "--json", help="결과를 stdout JSON으로"),
) -> None:
    """녹음을 전사 문서로 만든다."""
    from . import transcribe as tr

    def run(s: config.Settings) -> int:
        res = tr.transcribe(s, audio, parent=dest, title=title, force=force, resume=resume, progress=info)
        rel = tr.rel_doc(s, res.doc_path)
        info(f"이미 전사돼 있다: {rel}" if res.duplicate else f"전사 문서: {rel}")
        if json_out:
            emit_json({"doc": rel, "audio_id": res.audio_id, "job_id": res.job_id,
                       "duplicate": res.duplicate, "metrics": res.metrics})
        return 0

    run_command(run)


@app.command()
def rename(
    target: Path = typer.Argument(..., help="전사 문서 또는 회의 디렉토리"),
    title: str = typer.Option(..., "--title", help="새 제목"),
) -> None:
    """회의 디렉토리와 문서 이름의 제목 부분을 바꾼다(prefix 유지)."""
    from .documents import rename_meeting

    def run(s: config.Settings) -> int:
        new_dir = rename_meeting(s.docs_root, target, title, audio_root=s.audio_root)
        info(f"이름을 바꿨다: {new_dir.resolve().relative_to(s.docs_root.resolve()).as_posix()}")
        return 0

    run_command(run)
