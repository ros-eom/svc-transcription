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
    refine_tpl: Optional[list[str]] = typer.Option(None, "--refine", help="전사 후 이어서 정제(여러 번 가능)"),
    resume: bool = typer.Option(False, "--resume", help="끝나지 않은 작업을 이어서"),
    force: bool = typer.Option(False, "--force", help="이미 전사돼 있어도 다시 전사"),
    json_out: bool = typer.Option(False, "--json", help="결과를 stdout JSON으로"),
) -> None:
    """녹음을 전사 문서로 만든다."""
    from . import refine as rf
    from . import transcribe as tr

    def run(s: config.Settings) -> int:
        templates = list(dict.fromkeys(refine_tpl or []))
        for t in templates:  # 전사를 시작하기 전에 템플릿 이름부터 확인
            rf.load_template(None, t)
        res = tr.transcribe(s, audio, parent=dest, title=title, force=force, resume=resume, progress=info)
        rel = tr.rel_doc(s, res.doc_path)
        info(f"이미 전사돼 있다: {rel}" if res.duplicate else f"전사 문서: {rel}")
        refined = []
        for t in templates:
            r = rf.refine(s, res.doc_path, t, progress=info)
            refined.append({"template": t, "doc": tr.rel_doc(s, r.doc_path), "warnings": len(r.warnings)})
            info(f"정제 문서: {refined[-1]['doc']}" + (f" (형식 경고 {len(r.warnings)}건)" if r.warnings else ""))
        if json_out:
            emit_json({"doc": rel, "audio_id": res.audio_id, "job_id": res.job_id,
                       "duplicate": res.duplicate, "metrics": res.metrics, "refined": refined})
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


@app.command()
def refine(
    transcript: Path = typer.Argument(..., help="전사 문서(.md)"),
    template: str = typer.Option(..., "--template", help="minutes / summary / actions"),
    allow_cloud: bool = typer.Option(False, "--allow-cloud", help="이번 실행에 한해 클라우드 별칭(smart) 허용"),
    force: bool = typer.Option(False, "--force", help="같은 이름의 정제 문서를 덮어씀"),
    resume: bool = typer.Option(False, "--resume", help="완료된 구간을 재사용해 이어서"),
    json_out: bool = typer.Option(False, "--json", help="결과를 stdout JSON으로"),
) -> None:
    """전사 문서를 템플릿으로 정제한다(기본 로컬 모델)."""
    from . import refine as rf
    from .transcribe import rel_doc

    def run(s: config.Settings) -> int:
        if allow_cloud:
            info("주의: --allow-cloud — 이번 정제는 클라우드 모델(smart)로 보낸다")
        r = rf.refine(s, transcript, template, allow_cloud=allow_cloud, force=force, resume=resume, progress=info)
        rel = rel_doc(s, r.doc_path)
        info(f"정제 문서: {rel}" + (f" (형식 경고 {len(r.warnings)}건)" if r.warnings else ""))
        if json_out:
            emit_json({"doc": rel, "job_id": r.job_id, "windows": r.windows, "warnings": r.warnings,
                       "metrics": r.metrics})
        return 0

    run_command(run)


@app.command()
def copy(doc: Path = typer.Argument(..., help="문서(.md). 보통 회의록")) -> None:
    """문서의 머리말을 뺀 본문을 클립보드에 복사한다(Confluence 붙여넣기용)."""
    import os
    import shlex
    import subprocess

    from .documents import nfc, read_doc
    from .errors import EnvError, InputError

    def run(s: config.Settings) -> int:
        path = Path(nfc(str(doc))).resolve()
        try:
            path.relative_to(s.docs_root.resolve())
        except ValueError:
            raise InputError("문서는 문서 폴더(DOCS_ROOT) 안에 있어야 한다") from None
        if not path.is_file() or path.suffix != ".md":
            raise InputError("마크다운 문서가 없다")
        _, body = read_doc(path)
        cmd = shlex.split(os.environ.get("ST_CLIPBOARD_CMD") or "pbcopy")
        try:
            r = subprocess.run(cmd, input=body.encode("utf-8"), stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, check=False)
        except FileNotFoundError:
            raise EnvError("클립보드 명령(pbcopy)을 찾을 수 없다") from None
        if r.returncode != 0:
            raise EnvError("클립보드에 복사하지 못했다")
        info(f"본문 {len(body)}자를 클립보드에 복사했다(머리말 제외). Confluence 편집기에 붙여 넣는다.")
        return 0

    run_command(run)


@app.command()
def templates() -> None:
    """사용 가능한 정제 템플릿을 보여 준다."""
    from . import refine as rf

    for t in rf.list_templates():
        typer.echo(f"{t.name:<10} v{t.version}  {t.description}")


@app.command()
def watch(
    refine_tpl: Optional[list[str]] = typer.Option(None, "--refine", help="전사 후 이어서 정제(여러 번 가능)"),
) -> None:
    """AUDIO_ROOT/inbox를 감시하며 새 녹음을 하나씩 전사한다. Ctrl-C로 끝낸다."""
    import threading

    from . import refine as rf
    from .watch import InboxWatcher

    def run(s: config.Settings) -> int:
        templates = list(dict.fromkeys(refine_tpl or []))
        for t in templates:
            rf.load_template(None, t)
        stop = threading.Event()
        w = InboxWatcher(s, refine_templates=templates, progress=info)
        worker = threading.Thread(target=w.run, args=(stop,), daemon=True)
        info("감시 시작: AUDIO_ROOT/inbox (Ctrl-C로 끝냄)")
        worker.start()
        try:
            while worker.is_alive():
                worker.join(timeout=0.5)
        except KeyboardInterrupt:
            info("멈추는 중: 처리 중인 파일을 끝낸 뒤 종료한다(한 번 더 누르면 바로 종료)")
            stop.set()
            worker.join()
        info("감시 종료")
        return 0

    run_command(run)


@app.command()
def status(json_out: bool = typer.Option(False, "--json", help="결과를 stdout JSON으로")) -> None:
    """작업 상태와 다시 만들어야 할 정제 문서를 보여 준다."""
    from .status import collect

    def run(s: config.Settings) -> int:
        data = collect(s)
        if json_out:
            emit_json(data)
            return 0
        typer.echo("작업:" if data["jobs"] else "작업: 없음")
        for j in data["jobs"]:
            err = f"  오류 {j['error']['type']} (구간 {j['error']['chunk']})" if j.get("error") else ""
            typer.echo(f"  {j['job_id']}  {j['kind']:<10} {j['status']:<7} "
                       f"{j['chunks_done']}/{j['chunks_total']}  {j['updated_at']}{err}")
        typer.echo("다시 만들 정제 문서:" if data["stale"] else "다시 만들 정제 문서: 없음")
        reasons = {"source_changed": "전사가 바뀜", "source_missing": "전사를 찾을 수 없음"}
        for d in data["stale"]:
            typer.echo(f"  {d['doc']}  ({reasons[d['reason']]})")
        return 0

    run_command(run)


@app.command()
def doctor(json_out: bool = typer.Option(False, "--json", help="결과를 stdout JSON으로")) -> None:
    """게이트웨이, 키, ffmpeg, 경로, 백업, 디스크를 점검한다."""
    from . import doctor as dr

    def run(s: config.Settings) -> int:
        checks = dr.run_checks(s)
        if json_out:
            emit_json({"checks": dr.as_dicts(checks)})
        else:
            for c in checks:
                line = f"{c.level:<4}  {c.name:<8} {c.detail}"
                typer.echo(line + (f"  → {c.action}" if c.action and c.level != "PASS" else ""))
        return 3 if any(c.level == "FAIL" for c in checks) else 0

    run_command(run, check_paths=False)
