"""`st` CLI (contracts/cli.md).

진행 출력은 stderr(한국어), --json 결과는 stdout에 쓴다. 출력에는 본문과 키를 넣지 않는다.
"""

from __future__ import annotations

import json
import sys
from typing import Callable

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
