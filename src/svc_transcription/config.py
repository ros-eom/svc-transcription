"""설정 로드와 경로 안전 검사 (research R6, constitution I·III)."""

from __future__ import annotations

import ipaddress
import os
import stat
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from .errors import EnvError

# 이 패키지가 속한 저장소 루트(src/svc_transcription/config.py 기준 두 단계 위)
REPO_ROOT = Path(__file__).resolve().parents[2]


@dataclass
class Settings:
    gateway_base_url: str
    key_file: Path
    docs_root: Path
    audio_root: Path
    repo_root: Path = REPO_ROOT
    chunk_seconds: int = 300
    chunk_window: int = 20
    refine_window_seconds: int = 1200
    retry_sleep_scale: float = 1.0
    min_free_gb: float = 5.0
    _key: str | None = field(default=None, repr=False)

    @property
    def key(self) -> str:
        if self._key is None:
            try:
                self._key = self.key_file.read_text().strip()
            except OSError as e:
                raise EnvError(f"게이트웨이 키 파일을 읽을 수 없다: {type(e).__name__}") from None
            if not self._key:
                raise EnvError("게이트웨이 키 파일이 비어 있다")
        return self._key

    def __repr__(self) -> str:  # 키는 절대 표시하지 않는다
        return (f"Settings(gateway_base_url={self.gateway_base_url!r}, key_file=<hidden>, "
                f"docs_root={self.docs_root!s}, audio_root={self.audio_root!s})")

    __str__ = __repr__

    @property
    def inbox(self) -> Path:
        return self.audio_root / "inbox"


def _path(value: str) -> Path:
    return Path(os.path.expanduser(value))


def load_settings() -> Settings:
    """환경 변수(+ 저장소 루트의 .env)에서 설정을 읽는다."""
    if not os.environ.get("ST_NO_DOTENV"):
        from dotenv import load_dotenv

        load_dotenv(REPO_ROOT / ".env", override=False)
    missing = [k for k in ("GATEWAY_KEY_FILE", "DOCS_ROOT", "AUDIO_ROOT") if not os.environ.get(k)]
    if missing:
        raise EnvError(f"설정이 없다: {', '.join(missing)} (.env.example 참고)")
    return Settings(
        gateway_base_url=os.environ.get("GATEWAY_BASE_URL", "http://127.0.0.1:4000").rstrip("/"),
        key_file=_path(os.environ["GATEWAY_KEY_FILE"]),
        docs_root=_path(os.environ["DOCS_ROOT"]),
        audio_root=_path(os.environ["AUDIO_ROOT"]),
        chunk_seconds=int(os.environ.get("ST_CHUNK_SECONDS", "300")),
        chunk_window=int(os.environ.get("ST_CHUNK_WINDOW", "20")),
        refine_window_seconds=int(os.environ.get("ST_REFINE_WINDOW_SECONDS", "1200")),
        retry_sleep_scale=float(os.environ.get("ST_RETRY_SLEEP_SCALE", "1")),
        min_free_gb=float(os.environ.get("ST_MIN_FREE_GB", "5")),
    )


def check_base_url(url: str) -> None:
    """게이트웨이 주소는 loopback이어야 한다(constitution I)."""
    host = urlparse(url).hostname or ""
    if host == "localhost":
        return
    try:
        if ipaddress.ip_address(host).is_loopback:
            return
    except ValueError:
        pass
    raise EnvError("GATEWAY_BASE_URL은 loopback 주소(127.0.0.1, localhost, ::1)여야 한다")


def _within(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def path_issues(s: Settings, home: Path | None = None) -> list[str]:
    """경로 규칙 위반 목록. 비어 있으면 통과."""
    home = (home or Path.home()).resolve()
    docs = s.docs_root.resolve()
    audio = s.audio_root.resolve()
    repo = s.repo_root.resolve()
    issues: list[str] = []
    for name, p in (("DOCS_ROOT", docs), ("AUDIO_ROOT", audio)):
        if _within(p, repo):
            issues.append(f"{name}가 저장소 안에 있다. 저장소 밖 경로로 바꾼다")
    if _within(docs, audio) or _within(audio, docs):
        issues.append("DOCS_ROOT와 AUDIO_ROOT가 겹친다. 서로 다른 폴더로 둔다")
    sync_roots = [home / "Library" / "Mobile Documents", home / "Library" / "CloudStorage"]
    if (home / "Library" / "Mobile Documents" / "com~apple~CloudDocs" / "Documents").exists():
        sync_roots += [home / "Desktop", home / "Documents"]
    if any(_within(audio, r) for r in sync_roots):
        issues.append("AUDIO_ROOT가 클라우드 동기화 경로 안에 있다. 동기화되지 않는 경로로 옮긴다")
    return issues


def key_file_issue(path: Path) -> str | None:
    if not path.exists():
        return "키 파일이 없다. GATEWAY_KEY_FILE을 확인한다"
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o077:
        return f"키 파일 권한이 {oct(mode)}로 넓다. chmod 600으로 바꾼다"
    return None


def ensure_ready(s: Settings) -> None:
    """doctor를 뺀 모든 명령이 시작 전에 부른다(FR-023)."""
    check_base_url(s.gateway_base_url)
    issues = path_issues(s)
    if issues:
        raise EnvError("경로 설정 오류: " + "; ".join(issues))
    s.docs_root.mkdir(parents=True, exist_ok=True)
    s.inbox.mkdir(parents=True, exist_ok=True)
    (s.audio_root / "jobs").mkdir(parents=True, exist_ok=True)
