# Windows 打包與「下載 ZIP」測試

**繁體中文** | [English](../en/windows-packaging.md) | [回到 README](../../README.md)

這份文件說明 PDFTran 如何打包成 Windows 桌面程式、ZIP 裡為什麼要放 `PDFTran.exe.config`，以及如何確認**從網路下載的 ZIP 真的能開出視窗**。做法參考姊妹專案 TubeTran。

相關檔案：[`packaging/PDFTran.spec`](../../packaging/PDFTran.spec) · [`packaging/launch.py`](../../packaging/launch.py) · [`packaging/PDFTran.exe.config`](../../packaging/PDFTran.exe.config) · [`packaging/smoke_window.ps1`](../../packaging/smoke_window.ps1)

## 建置

```powershell
uv sync --extra desktop
uv run pyinstaller packaging/PDFTran.spec --noconfirm --clean --distpath packaging/dist --workpath packaging/build
Copy-Item packaging/PDFTran.exe.config packaging/dist/PDFTran/      # 必須放在 PDFTran.exe 旁邊
```

| 項目 | 說明 |
|---|---|
| 產出 | `packaging/dist/PDFTran/PDFTran.exe`（資料夾版，約 140 MB；壓成 ZIP 約 85 MB） |
| 同一個執行檔 | 雙擊＝桌面視窗 · `PDFTran.exe serve`＝瀏覽器模式 · `PDFTran.exe --version` · `--selftest` |
| 圖示 | `static/logo/pdftran.ico` 內嵌為 .exe 圖示，也用於視窗／工作列（`webview.start(icon=…)`） |
| 資料 | 不放在安裝資料夾：`%LOCALAPPDATA%\PDFTran`（見[設計說明](design.md)） |
| macOS | ``.spec`` 也會產生 ``PDFTran.app``（圖示 ``pdftran.icns``）；尚未實測 |

## 問題

| 項目 | 說明 |
|---|---|
| 症狀 | 用瀏覽器下載 ZIP、解壓縮後雙擊，跳出錯誤對話框：`Failed to resolve Python.Runtime.Loader.Initialize from …\pythonnet\runtime\Python.Runtime.dll`，視窗開不起來 |
| 原因 | 這種 ZIP 解出來的每個檔案都帶「來自網際網路」標記（Mark of the Web，NTFS `Zone.Identifier`）。視窗靠 pywebview + pythonnet 載入 .NET 的 `Python.Runtime.dll`，而 .NET Framework 預設拒絕載入帶標記的元件 |
| 為什麼容易漏掉 | 自己建置、複製，或用 `gh` 下載的檔案**不帶標記**，不自己加就看不到問題 |

## 修正

在 `PDFTran.exe` **旁邊**放 `PDFTran.exe.config`：

```xml
<configuration>
  <runtime>
    <loadFromRemoteSources enabled="true"/>
  </runtime>
</configuration>
```

- 告訴 .NET 允許載入這些元件；它們在程式自己的資料夾裡，不是從網路載入。
- 檔名必須是「執行檔名稱＋`.config`」，與 `PDFTran.exe` 同一層（不是 `_internal` 裡）。**不要只複製 .exe，也不要刪掉這個檔案。**
- 最後手段：若視窗仍然開不起來，程式會跳出對話框說明如何解除封鎖（對 ZIP 按右鍵 →「內容」→「解除封鎖」，或 `Unblock-File`）。

## 如何驗證

```mermaid
flowchart TD
    A["PyInstaller 打包"] --> B["複製 PDFTran.exe.config"]
    B --> C["--selftest：各依賴、憑證庫後端、pythonnet 都能載入"]
    C --> D["後端煙霧測試：首頁與前端檔可取得"]
    D --> E["壓成 ZIP"]
    E --> F["對照組：smoke_window.ps1 -RemoveConfig（必須失敗）"]
    F --> G["正式：smoke_window.ps1（視窗必須開啟）"]
```

```powershell
Compress-Archive -Path packaging/dist/PDFTran -DestinationPath PDFTran-test.zip -CompressionLevel Optimal
pwsh packaging/smoke_window.ps1 -Zip PDFTran-test.zip -RemoveConfig   # 對照組：預期失敗（結束代碼 1）
pwsh packaging/smoke_window.ps1 -Zip PDFTran-test.zip                 # 預期成功（結束代碼 0）
```

`smoke_window.ps1` 會解壓縮 ZIP、**替每個檔案加上標記**（`Zone.Identifier`，ZoneId=3）、用暫存資料夾啟動 `PDFTran.exe`，再以**視窗的 Win32 類別**判斷：`WindowsForms10…` ＝ pywebview 的視窗（成功），`#32770` ＝ 系統錯誤對話框（失敗）。成功後會再等 5 秒，確認沒有錯誤對話框接著取代視窗。

對照組很重要：拿掉 config 時測試**必須失敗**；若反而成功，代表這個測試抓不到問題，會造成虛假的安心。

**本專案的實測結果（Python 3.14.6、PyInstaller 6.22.3）**

| 檢查 | 結果 |
|---|---|
| 打包版 ``--selftest`` | 結束代碼 0（WinVaultKeyring、pythonnet、版本、前端檔都在） |
| 後端煙霧測試 | 10 個網址全部 200 |
| 對照組（帶標記、拿掉 config） | **如預期失敗**，重現 ``Failed to resolve Python.Runtime.Loader.Initialize`` |
| 正式（帶標記、有 config） | **成功**，視窗類別 ``WindowsForms10…`` |

## 已知限制

- 測試需要有桌面的 Windows 工作階段；且同時只能有一個 PDFTran 在執行（單一實例鎖），請先關掉其他視窗。
- 只涵蓋「帶網路標記的 ZIP」。未簽章執行檔的 SmartScreen 警告（「Windows 已保護您的電腦」）是另一回事：使用者需按「其他資訊 →仍要執行」。
## 自動發布

推送標籤 `vX.Y.Z`（版本必須和 `pyproject.toml` 一致，且要有 `release-notes/vX.Y.Z.md`）會執行 [`.github/workflows/release.yml`](../../.github/workflows/release.yml)：測試 → Windows ZIP（含上述自我檢查、煙霧測試與「下載的 ZIP」開視窗測試）與 macOS（Apple 晶片）DMG → 建立 GitHub Release，附上兩個檔案與 `.sha256`。**Actions → Release → Run workflow** 是試跑，只建置不發布。macOS 版沒有簽章與公證，第一次請在 App 上按右鍵選「打開」。

- 沒有發布到 PyPI；流程參考 TubeTran 的 `release.yml`。
