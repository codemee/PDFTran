"""Where PDFTran keeps its data (per-user, so it also works when packaged as a desktop app).

Windows  %LOCALAPPDATA%\\PDFTran
macOS    ~/Library/Application Support/PDFTran
Linux    $XDG_DATA_HOME/PDFTran or ~/.local/share/PDFTran
Override with the PDFTRAN_DATA_DIR environment variable.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

APP_NAME = "PDFTran"
FROZEN = bool(getattr(sys, "frozen", False))  # running from the PyInstaller build


def data_dir() -> Path:
    override = os.environ.get("PDFTRAN_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / APP_NAME


def migrate_legacy_data(target: Path | None = None) -> Path | None:
    """Early builds kept data in %APPDATA% (Roaming). Copy it once to the new place; never delete the old one.

    Returns the folder copied from, or None if nothing was done.
    """
    if sys.platform != "win32" or os.environ.get("PDFTRAN_DATA_DIR", "").strip():
        return None
    old = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / APP_NAME
    new = target or data_dir()
    if old.is_dir() and old != new and not (new / "projects").exists():
        shutil.copytree(old, new, dirs_exist_ok=True)
        return old
    return None
