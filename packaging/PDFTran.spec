# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec: builds the desktop app PDFTran (one-folder build).
# Usage (from the project root):
#   uv run pyinstaller packaging/PDFTran.spec --noconfirm --clean --distpath packaging/dist --workpath packaging/build
#
# One executable: run it directly = desktop window; `PDFTran.exe serve` = browser mode; `--selftest` = check the build.
import os
import os
import sys
import tomllib

from PyInstaller.utils.hooks import collect_submodules, copy_metadata

with open(os.path.join(SPECPATH, "..", "pyproject.toml"), "rb") as _f:  # single source of the version (shown in the macOS "About" panel)
    VERSION = tomllib.load(_f)["project"]["version"]

datas = [("../src/pdftran/static", "pdftran/static")]  # front-end files (server.STATIC = package dir / static)
datas += copy_metadata("pdftran")  # so importlib.metadata finds the version in the frozen app
datas += copy_metadata("keyring")  # keyring discovers its backends through entry points (metadata)
hiddenimports = collect_submodules("uvicorn") + collect_submodules("keyring.backends")
if sys.platform == "win32":
    hiddenimports += ["win32ctypes.pywin32.pywintypes", "win32ctypes.pywin32.win32cred"]  # Windows Credential Manager

a = Analysis(
    ["launch.py"],
    pathex=["../src"],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["pytest", "_pytest", "tkinter", "matplotlib", "IPython", "pip"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="PDFTran",
    console=False,  # a window app: no console pops up; command-line use attaches to the parent terminal (cli.py)
    icon=None if sys.platform == "darwin" else "../src/pdftran/static/logo/pdftran.ico",  # Explorer / taskbar icon
)
if sys.platform == "darwin":
    # PyInstaller rewrites the executable's SDK to Python's (uv's Python is old), so macOS 26 draws the old small
    # traffic lights. If the bootloader's own SDK is >= 26, restore it and re-sign. This uses PyInstaller's internal
    # osx module: re-check when upgrading PyInstaller (safe here because tkinter is excluded; approach: TubeTran).
    from PyInstaller.utils import osx as osxutils
    _bootloader_sdk = osxutils.get_macos_sdk_version(exe._bootloader_file("run", ""))
    if _bootloader_sdk >= (26, 0, 0):
        osxutils.set_macos_sdk_version(exe.name, *_bootloader_sdk)
        osxutils.sign_binary(exe.name, exe.codesign_identity, exe.entitlements_file)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="PDFTran")

# macOS: wrap the folder build as PDFTran.app (a .dmg can be made from it later)
if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="PDFTran.app",
        icon="../src/pdftran/static/logo/pdftran.icns",
        bundle_identifier="PDFTran.App",
        info_plist={
            "CFBundleName": "PDFTran",
            "CFBundleDisplayName": "PDFTran",
            "CFBundleShortVersionString": VERSION,  # otherwise PyInstaller writes 0.0.0 into the About panel
            "CFBundleVersion": VERSION,
            "CFBundleDevelopmentRegion": "en",
            "CFBundleLocalizations": ["en", "zh-Hant"],  # system-supplied strings (standard dialogs, Services items); the app menu itself is built by pywebview, see desktop.py
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "12.0",
            "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},  # the backend listens on 127.0.0.1 only
        },
    )
