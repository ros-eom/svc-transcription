"""환경 점검 st doctor (FR-022, FR-023).

항목마다 PASS / WARN / FAIL과 조치 한 줄을 돌려준다. 출력에는 키와 절대 경로를 넣지 않는다.
"""

from __future__ import annotations

import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from shutil import disk_usage, which

import httpx

from . import config
from .config import Settings
from .errors import EnvError


@dataclass
class Check:
    name: str
    level: str  # PASS | WARN | FAIL
    detail: str = ""
    action: str = ""


def _tmutil(args: list[str]) -> tuple[int, str]:
    try:
        r = subprocess.run(["tmutil", *args], capture_output=True, text=True, timeout=20)
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return 127, ""


def check_gateway(s: Settings) -> Check:
    try:
        config.check_base_url(s.gateway_base_url)
    except EnvError as e:
        return Check("gateway", "FAIL", str(e), "GATEWAY_BASE_URL을 loopback 주소로 고친다")
    try:
        code = httpx.get(f"{s.gateway_base_url}/health/liveliness", timeout=5).status_code
    except httpx.HTTPError:
        code = None
    if code == 200:
        return Check("gateway", "PASS", "health 200")
    return Check("gateway", "FAIL", f"health {code or '연결 실패'}", "svc-ai-gateway를 켠다(make up 등)")


def check_key(s: Settings) -> Check:
    issue = config.key_file_issue(s.key_file)
    if issue:
        action = "chmod 600 <키 파일>" if "권한" in issue else "GATEWAY_KEY_FILE 경로를 확인한다"
        return Check("key", "FAIL", issue, action)
    return Check("key", "PASS", "권한 600")


def check_ffmpeg() -> Check:
    missing = [n for n in ("ffmpeg", "ffprobe") if which(n) is None]
    if missing:
        return Check("ffmpeg", "FAIL", f"없음: {', '.join(missing)}", "brew install ffmpeg")
    try:
        out = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True, timeout=10).stdout
        version = " ".join(out.splitlines()[0].split()[:3]) if out else "버전 확인 불가"
    except (OSError, subprocess.TimeoutExpired):
        version = "버전 확인 불가"
    return Check("ffmpeg", "PASS", version)


def check_paths(s: Settings) -> Check:
    issues = config.path_issues(s)
    if issues:
        return Check("paths", "FAIL", "; ".join(issues), "`.env`의 DOCS_ROOT·AUDIO_ROOT를 고친다")
    return Check("paths", "PASS", "저장소 밖, 서로 겹치지 않음, AUDIO_ROOT 동기화 경로 밖")


def check_backup(s: Settings) -> Check:
    code, out = _tmutil(["destinationinfo"])
    if code == 127:
        return Check("backup", "WARN", "tmutil을 쓸 수 없어 확인 불가", "백업 설정을 직접 확인한다")
    if "No destinations configured" in out or code != 0:
        return Check("backup", "WARN", "Time Machine 백업 대상이 없다",
                     "AUDIO_ROOT의 원본 음성은 유일한 사본이다. 백업 대상을 설정한다(암호화 권장)")
    code, out = _tmutil(["isexcluded", str(s.audio_root)])
    if "[Excluded]" in out:
        return Check("backup", "WARN", "AUDIO_ROOT가 백업에서 제외돼 있다", "tmutil removeexclusion <AUDIO_ROOT>")
    return Check("backup", "PASS", "Time Machine 대상 있음, AUDIO_ROOT 포함")


def check_disk(s: Settings) -> Check:
    p: Path = s.audio_root
    while not p.exists() and p != p.parent:
        p = p.parent
    free_gb = disk_usage(p).free / 1e9
    if free_gb < s.min_free_gb:
        return Check("disk", "WARN", f"남은 공간 {free_gb:.1f}GB", f"{s.min_free_gb:.0f}GB 이상 확보한다")
    return Check("disk", "PASS", f"남은 공간 {free_gb:.1f}GB")


def run_checks(s: Settings) -> list[Check]:
    return [check_gateway(s), check_key(s), check_ffmpeg(), check_paths(s), check_backup(s), check_disk(s)]


def as_dicts(checks: list[Check]) -> list[dict]:
    return [asdict(c) for c in checks]
