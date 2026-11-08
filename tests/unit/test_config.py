"""설정과 경로 안전 검사 (R6, FR-019, FR-023, FR-024, FR-026)."""

from pathlib import Path

import pytest

from svc_transcription import config
from svc_transcription.errors import EnvError


def _settings(tmp_path, docs, audio, base="http://127.0.0.1:4000", repo=None):
    key = tmp_path / "k.key"
    key.write_text("secret-value\n")
    key.chmod(0o600)
    return config.Settings(
        gateway_base_url=base, key_file=key, docs_root=docs, audio_root=audio,
        repo_root=repo or (tmp_path / "repo"),
    )


@pytest.mark.scenario("EDGE-paths")
def test_rejects_roots_inside_repo(tmp_path):
    repo = tmp_path / "repo"
    (repo / "docs").mkdir(parents=True)
    s = _settings(tmp_path, repo / "docs", tmp_path / "audio", repo=repo)
    issues = config.path_issues(s, home=tmp_path / "home")
    assert any("저장소 안" in i for i in issues)


@pytest.mark.scenario("EDGE-paths")
@pytest.mark.parametrize("audio_rel", ["data", "data/audio"])
def test_rejects_equal_or_nested_roots(tmp_path, audio_rel):
    docs = tmp_path / "data"
    s = _settings(tmp_path, docs, tmp_path / audio_rel)
    issues = config.path_issues(s, home=tmp_path / "home")
    assert any("겹" in i for i in issues)


@pytest.mark.scenario("EDGE-paths")
@pytest.mark.scenario("US5-AS2")
@pytest.mark.parametrize("sub", ["Library/Mobile Documents/com~apple~CloudDocs/a", "Library/CloudStorage/Dropbox/a"])
def test_rejects_audio_in_sync_path(tmp_path, sub):
    home = tmp_path / "home"
    s = _settings(tmp_path, tmp_path / "docs", home / sub)
    issues = config.path_issues(s, home=home)
    assert any("동기화" in i for i in issues)


@pytest.mark.scenario("EDGE-paths")
def test_rejects_audio_in_documents_when_icloud_desktop_documents_on(tmp_path):
    home = tmp_path / "home"
    (home / "Library/Mobile Documents/com~apple~CloudDocs/Documents").mkdir(parents=True)
    s = _settings(tmp_path, tmp_path / "docs", home / "Documents" / "audio")
    assert any("동기화" in i for i in config.path_issues(s, home=home))


def test_documents_ok_when_icloud_documents_off(tmp_path):
    home = tmp_path / "home"
    s = _settings(tmp_path, tmp_path / "docs", home / "Documents" / "audio")
    assert config.path_issues(s, home=home) == []


@pytest.mark.parametrize("base", ["http://10.0.0.5:4000", "https://api.example.com", "http://gateway:4000"])
def test_rejects_non_loopback_gateway(tmp_path, base):
    s = _settings(tmp_path, tmp_path / "docs", tmp_path / "audio", base=base)
    with pytest.raises(EnvError):
        config.check_base_url(s.gateway_base_url)


@pytest.mark.parametrize("base", ["http://127.0.0.1:4000", "http://localhost:4000", "http://[::1]:4000"])
def test_accepts_loopback_gateway(base):
    config.check_base_url(base)


def test_key_read_from_file_and_hidden_in_repr(tmp_path):
    s = _settings(tmp_path, tmp_path / "docs", tmp_path / "audio")
    assert s.key == "secret-value"
    assert "secret-value" not in repr(s)
    assert "secret-value" not in str(s)


def test_key_file_mode_check(tmp_path):
    s = _settings(tmp_path, tmp_path / "docs", tmp_path / "audio")
    assert config.key_file_issue(s.key_file) is None
    s.key_file.chmod(0o644)
    assert "권한" in config.key_file_issue(s.key_file)
    assert "없" in config.key_file_issue(tmp_path / "missing.key")


def test_load_settings_from_env(env):
    s = config.load_settings()
    assert s.docs_root == env["docs"]
    assert s.chunk_seconds == 30
    assert s.repo_root.joinpath("pyproject.toml").exists()


def test_load_settings_expands_tilde(env, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("DOCS_ROOT", "~/d")
    assert config.load_settings().docs_root == Path(tmp_path) / "d"
