import sys
from pathlib import Path

import pytest

from pdftran import paths
from pdftran.paths import APP_NAME, data_dir, migrate_legacy_data


def test_data_dir_override_and_default(monkeypatch, tmp_path):
    monkeypatch.setenv("PDFTRAN_DATA_DIR", str(tmp_path / "x"))
    assert data_dir() == tmp_path / "x"
    monkeypatch.delenv("PDFTRAN_DATA_DIR")
    assert data_dir().name == APP_NAME and data_dir().is_absolute()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only layout")
def test_windows_uses_local_appdata(monkeypatch, tmp_path):
    monkeypatch.delenv("PDFTRAN_DATA_DIR", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    assert data_dir() == tmp_path / "local" / APP_NAME


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only migration")
def test_legacy_roaming_data_is_copied_once_and_kept(monkeypatch, tmp_path):
    monkeypatch.delenv("PDFTRAN_DATA_DIR", raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    old = tmp_path / "roaming" / APP_NAME / "projects" / "doc"
    old.mkdir(parents=True)
    (old / "state.json").write_text("{}", encoding="utf-8")
    assert migrate_legacy_data() == tmp_path / "roaming" / APP_NAME
    assert (tmp_path / "local" / APP_NAME / "projects" / "doc" / "state.json").exists()
    assert (old / "state.json").exists()  # original is untouched
    assert migrate_legacy_data() is None  # second run does nothing


def test_no_migration_when_overridden(monkeypatch, tmp_path):
    monkeypatch.setenv("PDFTRAN_DATA_DIR", str(tmp_path / "x"))
    assert migrate_legacy_data() is None
