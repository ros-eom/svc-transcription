"""감시 폴더 AUDIO_ROOT/inbox 자동 전사 (FR-020).

- 복사가 끝난 파일만 처리한다: 크기와 수정 시각이 stable_s 동안 바뀌지 않아야 한다.
- 한 번에 하나씩 처리한다(작업 스레드 하나). 전사는 이동 모드(inbox → AUDIO_ROOT/<audio_id>/original.<ext>).
- 오디오가 아닌 파일은 inbox에 그대로 두고 inbox/.rejected/<이름>.reason에 이유를 남긴다.
- watchdog 이벤트는 깨우는 신호로만 쓰고, 목록은 매번 폴더를 다시 훑어 만든다(이벤트 누락에 강하다).
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Callable

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from .config import Settings
from .documents import atomic_write
from .errors import InputError, LocalModelUnavailable, StError
from .gateway import GatewayClient
from .logging import get_logger, log_exception
from .refine import refine
from .transcribe import rel_doc, transcribe

IGNORED_SUFFIXES = {".download", ".part", ".crdownload", ".partial", ".tmp"}
REJECTED_DIR = ".rejected"


def is_candidate(path: Path) -> bool:
    if not path.is_file() or path.name.startswith("."):
        return False
    return path.suffix.lower() not in IGNORED_SUFFIXES


class _Wake(FileSystemEventHandler):
    def __init__(self, event: threading.Event):
        self.event = event

    def on_any_event(self, event):  # noqa: D401 - watchdog 콜백
        self.event.set()


class InboxWatcher:
    def __init__(self, settings: Settings, *, stable_s: float = 2.0, poll_s: float = 1.0,
                 refine_templates: list[str] | tuple[str, ...] = (), client: GatewayClient | None = None,
                 progress: Callable[[str], None] = lambda m: None):
        self.settings = settings
        self.inbox = settings.inbox
        self.stable_s = stable_s
        self.poll_s = poll_s
        self.refine_templates = list(refine_templates)
        self.client = client
        self.progress = progress
        self._seen: dict[Path, tuple[int, float, float]] = {}  # path → (size, mtime, 처음 이 상태를 본 시각)
        self._skip: dict[Path, tuple[int, float]] = {}  # 거부·실패한 파일(바뀌지 않으면 다시 하지 않음)
        self._wake = threading.Event()

    # -------------------------------------------------------------- 상태

    def _stable(self) -> list[Path]:
        now = time.monotonic()
        ready: list[Path] = []
        current = {p for p in self.inbox.iterdir() if is_candidate(p)} if self.inbox.exists() else set()
        for p in list(self._seen):
            if p not in current:
                del self._seen[p]
        for p in sorted(current):
            try:
                st = p.stat()
            except FileNotFoundError:
                continue
            sig = (st.st_size, st.st_mtime)
            if self._skip.get(p) == sig:
                continue
            prev = self._seen.get(p)
            if prev is None or prev[:2] != sig:
                self._seen[p] = (*sig, now)
            elif st.st_size > 0 and now - prev[2] >= self.stable_s:
                ready.append(p)
        return ready

    def _reject(self, path: Path, reason: str) -> None:
        rdir = self.inbox / REJECTED_DIR
        atomic_write(rdir / f"{path.name}.reason", reason + "\n")
        st = path.stat()
        self._skip[path] = (st.st_size, st.st_mtime)
        self.progress(f"거부: {path.name} — {reason}")

    # -------------------------------------------------------------- 처리

    def process(self, path: Path) -> None:
        log = get_logger()
        s = self.settings
        self.progress(f"처리 시작: {path.name}")
        try:
            res = transcribe(s, path, move=True, client=self.client, progress=self.progress)
        except InputError as e:
            if path.exists():
                self._reject(path, str(e))
            return
        except StError as e:
            log_exception(log, e)
            if path.exists():
                st = path.stat()
                self._skip[path] = (st.st_size, st.st_mtime)
            self.progress(f"실패: {path.name} — {e} (st status로 확인, st transcribe --resume로 이어서)")
            return
        self._seen.pop(path, None)
        rel = rel_doc(s, res.doc_path)
        self.progress(f"이미 전사돼 있다: {rel}" if res.duplicate else f"전사 문서: {rel}")
        if res.duplicate:
            return
        for t in self.refine_templates:
            try:
                r = refine(s, res.doc_path, t, client=self.client, progress=self.progress)
                self.progress(f"정제 문서: {rel_doc(s, r.doc_path)}")
            except LocalModelUnavailable as e:
                log_exception(log, e)
                self.progress(f"정제 건너뜀({t}): {e}")
            except StError as e:
                log_exception(log, e)
                self.progress(f"정제 실패({t}): {e}")

    def run(self, stop: threading.Event) -> None:
        """stop이 설정될 때까지 감시한다. 처리 중인 파일은 끝까지 처리한 뒤 멈춘다."""
        self.inbox.mkdir(parents=True, exist_ok=True)
        observer = Observer()
        observer.schedule(_Wake(self._wake), str(self.inbox), recursive=False)
        observer.start()
        try:
            while not stop.is_set():
                for p in self._stable():
                    if stop.is_set():
                        break
                    self.process(p)
                self._wake.wait(self.poll_s)
                self._wake.clear()
        finally:
            observer.stop()
            observer.join(timeout=5)
