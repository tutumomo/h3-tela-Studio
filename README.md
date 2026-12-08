# h3-tela-Studio (Cross-Platform Web UI)

以網頁介面封裝 [sfumato-ai/tela](https://github.com/sfumato-ai/tela)（MiniMax-H3 的 C++20/CUDA 裸機推理引擎），靈感與操作設計參考 [dsAI-Q/h3-tela-Studio](https://github.com/dsAI-Q/h3-tela-Studio)，支援 **Linux（x86_64 / ARM64・DGX Spark）** 與 **Windows（x86_64）**。

> [!NOTE]
> 本專案為純本地 Web 前端＋FastAPI 後端，不包含模型權重與 `tela` 二進位檔。Windows 跨平台支援已實作於啟動腳本與系統相依邏輯（記憶體讀取、行程樹終止、`tela.exe` 路徑偵測與 UTF-8 編碼），實際實機測試目前在 Linux (NVIDIA GB10 / `sm_121`) 完成。

---

## 功能一覽

| 分頁 | 能力 |
|---|---|
| **影片** | **Ref2VA**（可加多張參考圖／影片／音訊；不放參考即文生影片 T2VA）與 **FL2VA**（首尾幀，尾幀可空）；自動計算 `17k+5` 對齊幀數；支援 LoRA、RefMod、參考快取（`auto` / `dna`）與顯存上限 |
| **AI 生圖** | 純提示詞文生圖，或附帶參考圖進行圖像編輯 |
| **局部重繪** | 瀏覽器 Canvas 手繪／擦除／反選蒙版、調筆刷與羽化、重繪強度、差分擴散與 `--facefix` 人臉修復 |
| **分鏡** | 多鏡頭依序生成、勾選「接上一鏡」自動接續前一鏡尾幀，並由 `tela --shots` 輸出合併 MP4 |
| **RefMod** | 將 1–4 張同一角色圖片預編碼成可重用的 `.safetensors` latent 模組 |
| **環境** | 顯示系統架構、`tela` 路徑與版本、`ffmpeg` 狀態、`tela doctor --json` 詳細輸出 |

### 核心特性
- **常駐 `tela serve`**：保持權重與 Qwen3-VL KV 前綴快取，切換模型時自動重啟切換。
- **即時進度與防覆蓋輸出**：影片模式輪詢 `/v1/videos/{id}` 顯示真實百分比；輸出統一存至 `~/tela-output`（或 `TELA_OUTPUT_DIR`），檔名帶時間戳與序號，不覆蓋舊檔。
- **模型相容性標示**：內建 [ckpt_status.json](ckpt_status.json)，在下拉選單直接標註實測可跑（`✅`）或格式不相容（`⛔ … — 不支援` 並停用選項），亦附 [ckpt_probe.py](ckpt_probe.py) 供批次實測其他權重。
- **跨平台後端**：自動依作業系統選擇 `/proc/meminfo` 或 Windows `GlobalMemoryStatusEx` 計算 `H3_HOST_PIN_LIMIT_MB`、使用 `os.killpg` 或 `taskkill /F /T` 清理子行程樹、以 `os.pathsep` 分隔額外權重目錄，並全程強制 UTF-8 讀寫與子行程解碼。

---

## 前置需求

1. **NVIDIA GPU（RTX 30 / 40 / 50 系列、RTX PRO 6000 或 DGX Spark，支援 CUDA 12.8+）**
2. **Python 3.10+**
3. **`ffmpeg` 與 `ffprobe`**（需在 `PATH` 中）
4. **[sfumato-ai/tela](https://github.com/sfumato-ai/tela)**
   - **Linux x86_64**：
     ```bash
     curl -fsSL https://raw.githubusercontent.com/sfumato-ai/tela/main/install.sh | sh
     ```
   - **Linux ARM64 / DGX Spark（如 NVIDIA GB10）**：官方 Releases 無 ARM64 預編譯檔，請依 `tela` 說明從原始碼編譯：
     ```bash
     git clone https://github.com/sfumato-ai/tela.git && cd tela
     cmake -S native -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_CUDA_ARCHITECTURES=121
     cmake --build build --parallel && cmake --install build --prefix ~/.local
     ```
   - **Windows x86_64（PowerShell）**：
     ```powershell
     irm https://raw.githubusercontent.com/sfumato-ai/tela/main/install.ps1 | iex
     ```
   執行 `tela doctor` 確認 GPU、模型與 `ffmpeg` 皆正常。

---

## 快速開始

### Linux
```bash
git clone https://github.com/tutumomo/h3-tela-Studio.git
cd h3-tela-Studio
./run.sh
```

### Windows
```bat
git clone https://github.com/tutumomo/h3-tela-Studio.git
cd h3-tela-Studio
run.bat
```

啟動後於瀏覽器開啟 **http://127.0.0.1:7870**。
腳本會在首次執行時自動建立 `.venv` 並安裝 `requirements.txt`（`fastapi`、`uvicorn`、`python-multipart`）；若 Linux 上已存在 `~/ComfyUI/venv` 且已裝齊套件則會直接沿用。

---

## 模型目錄與環境變數

`tela` 與本介面預設會自動搜尋：
1. `~/.tela/models`（或 `TELA_MODELS`）
2. `~/ComfyUI/models`（或 `COMFYUI_MODELS`）

若有其他存放 H3 `.safetensors` 的目錄，可在專案根目錄建立 `.env`（已被 `.gitignore` 忽略）或直接設定環境變數：

| 變數 | 預設值 | 說明 |
|---|---|---|
| `TELA_BIN` | 自動偵測 | 指定 `tela` / `tela.exe` 執行檔完整路徑（Windows 預設會額外檢查 `%LOCALAPPDATA%\tela\bin\tela.exe`） |
| `TELA_MODELS` | `~/.tela/models` | 主模型目錄（`diffusion_models/`、`text_encoders/`、`vae/`、`loras/`、`refmods/`） |
| `COMFYUI_MODELS` | `~/ComfyUI/models` | 唯讀回退搜尋的 ComfyUI 模型目錄 |
| `STUDIO_EXTRA_CKPT_DIRS` | 空 | 額外搜尋 H3 checkpoint 的目錄清單；Linux 用 `:` 分隔、Windows 用 `;` 分隔 |
| `TELA_OUTPUT_DIR` | `~/tela-output` | 生成成品輸出資料夾 |
| `STUDIO_WORK` | `~/.tela-studio` | 上傳暫存、分鏡 JSON 與 `serve.log` 存放目錄 |
| `STUDIO_SERVE_PORT` | `8765` | 內部 `tela serve` 監聽埠 |
| `HOST` / `PORT` | `127.0.0.1` / `7870` | Web UI 監聽位址與埠號 |

> [!TIP]
> 若你已有 ComfyUI 的 H3 模型但檔名與 `tela` 預期不同（例如 `_ssd` 後綴或社群變體版文字編碼器），可在 `~/.tela/models` 建立符號連結對應，不必複製整份權重。

---

## 批次測試權重相容性（可選）

部分社群打包的 H3 checkpoint（例如未裁剪含 `model.diffusion_model.` 前綴的 34 GB 版本、FP8 版本或 ComfyUI 格式 W4A8）無法直接被 `tela` 載入。若想批次驗證本地模型目錄內的檔案，可在 Studio 啟動後執行：

```bash
python ckpt_probe.py --ref /path/to/sample.png model_a.safetensors model_b.safetensors
```

目前已驗證的結果記錄於 [ckpt_status.json](ckpt_status.json)。

---

## 已知限制

- GPU 任務一次僅執行一個，其餘依序排隊。
- 局部重繪、分鏡與 RefMod 走 `tela` CLI，執行前會暫時停止常駐 `tela serve`，跑完後下次生成會重新載入權重。
- `tela serve` 不支援中止單一進行中的推理請求，點擊「取消」會關閉 `tela serve`。

---

## 致謝與授權

- 推理引擎：[sfumato-ai/tela](https://github.com/sfumato-ai/tela)
- 介面設計靈感：[dsAI-Q/h3-tela-Studio](https://github.com/dsAI-Q/h3-tela-Studio)
- 本專案採 [MIT License](LICENSE)。
