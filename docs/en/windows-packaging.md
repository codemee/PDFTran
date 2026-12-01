# Windows packaging and the "downloaded ZIP" test

[繁體中文](../zh-TW/windows-packaging.md) | **English** | [Back to the README](../../README.en.md)

This page explains how PDFTran is packaged as a Windows desktop app, why the ZIP ships a `PDFTran.exe.config`, and how to check that **a ZIP downloaded from the Internet really opens its window**. The approach follows the sibling project TubeTran.

Files: [`packaging/PDFTran.spec`](../../packaging/PDFTran.spec) · [`packaging/launch.py`](../../packaging/launch.py) · [`packaging/PDFTran.exe.config`](../../packaging/PDFTran.exe.config) · [`packaging/smoke_window.ps1`](../../packaging/smoke_window.ps1)

## Build

```powershell
uv sync --extra desktop
uv run pyinstaller packaging/PDFTran.spec --noconfirm --clean --distpath packaging/dist --workpath packaging/build
Copy-Item packaging/PDFTran.exe.config packaging/dist/PDFTran/      # must sit next to PDFTran.exe
```

| Item | Details |
|---|---|
| Result | `packaging/dist/PDFTran/PDFTran.exe` (one-folder build, about 140 MB; about 85 MB zipped) |
| One executable | Double-click = desktop window · `PDFTran.exe serve` = browser mode · `PDFTran.exe --version` · `--selftest` |
| Icon | `static/logo/pdftran.ico` is embedded as the .exe icon and also used for the window / taskbar (`webview.start(icon=…)`) |
| Data | Not inside the install folder: `%LOCALAPPDATA%\PDFTran` (see the [design notes](design.md)) |
| macOS | The `.spec` also builds `PDFTran.app` (icon `pdftran.icns`); not tested yet |

## The problem

| Item | Details |
|---|---|
| Symptom | Extract a ZIP downloaded in a browser and double-click: an error dialog appears — `Failed to resolve Python.Runtime.Loader.Initialize from …\pythonnet\runtime\Python.Runtime.dll` — and the window never opens |
| Cause | Every file extracted from such a ZIP carries the "downloaded from the Internet" mark (Mark of the Web, NTFS `Zone.Identifier`). The window loads .NET's `Python.Runtime.dll` through pywebview + pythonnet, and .NET Framework refuses to load marked components by default |
| Why it goes unnoticed | Files you build yourself, copy, or download with `gh` carry **no mark**; you can't see the problem unless you add the mark |

## The fix

`PDFTran.exe.config` **next to** `PDFTran.exe`:

```xml
<configuration>
  <runtime>
    <loadFromRemoteSources enabled="true"/>
  </runtime>
</configuration>
```

- It allows loading those components; they live in the program's own folder, not on the network.
- The name must be "executable name + `.config`", in the same folder as `PDFTran.exe` (not inside `_internal`). **Don't copy only the .exe or delete this file.**
- Last resort: if the window still can't open, the program shows a dialog explaining how to unblock the files (right-click the ZIP → Properties → Unblock, or `Unblock-File`).

## How we verify

```mermaid
flowchart TD
    A["Build with PyInstaller"] --> B["Copy PDFTran.exe.config"]
    B --> C["--selftest: all dependencies, the credential-store backend and pythonnet load"]
    C --> D["Backend smoke test: home page and front-end files are served"]
    D --> E["Compress into the ZIP"]
    E --> F["Control: smoke_window.ps1 -RemoveConfig (must FAIL)"]
    F --> G["Real: smoke_window.ps1 (the window must OPEN)"]
```

```powershell
Compress-Archive -Path packaging/dist/PDFTran -DestinationPath PDFTran-test.zip -CompressionLevel Optimal
pwsh packaging/smoke_window.ps1 -Zip PDFTran-test.zip -RemoveConfig   # control: expect FAIL (exit code 1)
pwsh packaging/smoke_window.ps1 -Zip PDFTran-test.zip                 # expect OK (exit code 0)
```

`smoke_window.ps1` extracts the ZIP, **marks every file** (`Zone.Identifier`, ZoneId=3), starts `PDFTran.exe` with a temporary data folder, and decides by the **window's Win32 class**: `WindowsForms10…` = pywebview's window (success), `#32770` = the system error dialog (failure). It checks again after 5 seconds that no error dialog replaced the window.

The control matters: with the config removed the test **must fail**. If it succeeds the test can't catch the problem, so it would give false reassurance.

**Result on this project (Python 3.14.6, PyInstaller 6.22.3)**

| Check | Result |
|---|---|
| `--selftest` on the frozen exe | exit code 0 (WinVaultKeyring, pythonnet, version, front-end files all present) |
| Backend smoke test | 10 URLs, all 200 |
| Control (marked, config removed) | **FAIL, as expected** — reproduces `Failed to resolve Python.Runtime.Loader.Initialize` |
| Real (marked, config present) | **OK**, window class `WindowsForms10…` |

## Known limitations

- The test needs a Windows session with a desktop, and only one PDFTran can run at a time (single-instance lock), so close other copies first.
- It only covers the "ZIP with the Mark of the Web" case. The SmartScreen warning for unsigned executables ("Windows protected your PC") is separate: users must click "More info → Run anyway".
## Automated release

Pushing a tag `vX.Y.Z` (the version must match `pyproject.toml`, and `release-notes/vX.Y.Z.md` must exist) runs [`.github/workflows/release.yml`](../../.github/workflows/release.yml): tests → a Windows ZIP (with the self-test, the smoke test and the downloaded-ZIP window test above) and a macOS (Apple silicon) DMG → a GitHub Release with both files and their `.sha256`. **Actions → Release → Run workflow** is a dry run that builds without publishing. The macOS build is not signed or notarised: right-click the app → Open the first time.

- No PyPI release; the workflow is modelled on TubeTran's `release.yml`.
