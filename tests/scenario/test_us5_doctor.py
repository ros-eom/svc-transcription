"""US5: 환경 점검 (FR-022, FR-023)."""

from __future__ import annotations

import json
from collections import namedtuple

import pytest
from typer.testing import CliRunner

from svc_transcription import doctor
from svc_transcription.cli import app
from tests.conftest import make_m4a

runner = CliRunner()
Usage = namedtuple("Usage", "total used free")


def st(*args):
    return runner.invoke(app, [str(a) for a in args])


@pytest.fixture
def healthy(env, gw, monkeypatch):
    """백업이 설정돼 있고 AUDIO_ROOT가 제외되지 않은 상태."""
    def fake_tmutil(args):
        if args[0] == "destinationinfo":
            return 0, "Name : Backup\nKind : Local\nID : X\n"
        if args[0] == "isexcluded":
            return 0, "[Included]    /x\n"
        return 1, ""
    monkeypatch.setattr(doctor, "_tmutil", fake_tmutil)
    return env


def checks(r):
    return {c["name"]: c for c in json.loads(r.stdout.strip().splitlines()[-1])["checks"]}


@pytest.mark.scenario("US5-AS1")
def test_all_pass(healthy):
    r = st("doctor", "--json")
    assert r.exit_code == 0, r.output
    c = checks(r)
    assert set(c) == {"gateway", "key", "ffmpeg", "paths", "backup", "disk"}
    assert {v["level"] for v in c.values()} == {"PASS"}
    assert "ffmpeg version" in c["ffmpeg"]["detail"]


@pytest.mark.scenario("US5-AS2")
def test_audio_root_in_sync_path_fails_and_blocks_commands(healthy, monkeypatch):
    home = healthy["tmp"] / "home"
    synced = home / "Library" / "CloudStorage" / "Drive" / "audio"
    synced.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("AUDIO_ROOT", str(synced))
    r = st("doctor", "--json")
    assert r.exit_code == 3
    c = checks(r)
    assert c["paths"]["level"] == "FAIL" and c["paths"]["action"]
    src = make_m4a(healthy["tmp"] / "a.m4a", 2.0)
    assert st("transcribe", src).exit_code == 3
    assert st("status").exit_code == 3


@pytest.mark.scenario("US5-AS3")
def test_no_backup_destination_warns(healthy, monkeypatch):
    monkeypatch.setattr(doctor, "_tmutil", lambda args: (0, "tmutil: No destinations configured.\n"))
    r = st("doctor", "--json")
    assert r.exit_code == 0
    b = checks(r)["backup"]
    assert b["level"] == "WARN" and b["action"]


def test_audio_root_excluded_from_backup_warns(healthy, monkeypatch):
    monkeypatch.setattr(doctor, "_tmutil", lambda args: (0, "Name : B\n") if args[0] == "destinationinfo"
                        else (0, "[Excluded]    /x\n"))
    assert checks(st("doctor", "--json"))["backup"]["level"] == "WARN"


def test_gateway_unhealthy_fails(healthy, gw):
    gw.health_status = 500
    r = st("doctor", "--json")
    assert r.exit_code == 3
    assert checks(r)["gateway"]["level"] == "FAIL"


def test_ffmpeg_missing_fails(healthy, monkeypatch):
    monkeypatch.setattr(doctor, "which", lambda name: None)
    r = st("doctor", "--json")
    assert r.exit_code == 3
    assert checks(r)["ffmpeg"]["level"] == "FAIL"


def test_key_file_mode_644_fails(healthy):
    healthy["key"].chmod(0o644)
    r = st("doctor", "--json")
    assert r.exit_code == 3
    k = checks(r)["key"]
    assert k["level"] == "FAIL" and "600" in k["action"]


def test_low_disk_warns(healthy, monkeypatch):
    monkeypatch.setenv("ST_MIN_FREE_GB", "5")
    monkeypatch.setattr(doctor, "disk_usage", lambda p: Usage(10**12, 10**12 - 10**9, 10**9))
    r = st("doctor", "--json")
    assert r.exit_code == 0
    assert checks(r)["disk"]["level"] == "WARN"


def test_human_output_has_action_per_problem(healthy, monkeypatch):
    monkeypatch.setattr(doctor, "_tmutil", lambda args: (0, "No destinations configured"))
    r = st("doctor")
    line = next(ln for ln in r.output.splitlines() if "backup" in ln)
    assert "WARN" in line and "→" in line


def test_doctor_output_has_no_key_or_home(healthy):
    r = st("doctor", "--json")
    assert "test-key-not-real" not in r.output
