# VideoEngine

AI 語音影片合成系統：輸入文字 → 合成語音 → 生成說話人物影片。

## 技術架構

```
ClaudeCode/
├── api/              # FastAPI 後端
│   └── main.py       # 所有 API endpoints
├── frontend/         # React PWA 前端
│   ├── src/
│   │   ├── App.tsx   # 主要 UI 元件
│   │   └── index.css # 樣式
│   ├── vite.config.ts
│   └── package.json
├── start_tunnel.sh   # 一鍵啟動腳本（含 Cloudflare Tunnel）
└── CLAUDE.md         # 開發設定
```

## 依賴的外部 repo（需另行安裝）

| 套件 | 路徑 | 用途 |
|------|------|------|
| [OpenVoice v2](https://github.com/myshell-ai/OpenVoice) | `OpenVoice/` | TTS 語音合成 + 音色克隆 |
| [SadTalker](https://github.com/OpenTalker/SadTalker) | `SadTalker/` | Lipsync 影片合成 |

## API Endpoints

| Method | Path | 說明 |
|--------|------|------|
| GET | `/health` | 健康檢查 |
| GET | `/presets` | 取得預設人物圖片列表 |
| POST | `/tts` | 文字轉語音（支援音色克隆） |
| POST | `/lipsync` | 提交 lipsync job（非同步） |
| GET | `/lipsync/{job_id}` | 查詢 job 狀態 |
| POST | `/upload` | 上傳自訂人物圖片 |
| POST | `/upload_audio` | 上傳參考音色樣本 |

## 啟動方式

### 方式一：本地開發

```bash
# 終端機 1：API server
conda activate ai-studio
cd /mnt/g/ClaudeCode/api
python -m uvicorn main:app --host 0.0.0.0 --port 8001

# 終端機 2：前端開發 server
cd /mnt/g/ClaudeCode/frontend
npm run dev
# 開啟 http://localhost:5173
```

### 方式二：Cloudflare Tunnel（手機 / 遠端存取）

```bash
# 需先啟動 API server（見上方），再執行：
bash /mnt/g/ClaudeCode/start_tunnel.sh
```

腳本會自動：
1. 建立 API tunnel，取得公開 URL
2. 更新前端 `VITE_API_URL` 並重新 build
3. 啟動前端 preview server + tunnel
4. 印出前端網址（手機掃 QR code 或輸入網址即可）

## 前端功能

- 輸入文字（Ctrl+Enter 快速生成）
- 選擇預設人物圖片或上傳自訂圖片
- 上傳 3-10 秒參考音頻，複製任何人的聲音
- 即時顯示 TTS / Lipsync 進度
- 影片播完停止（不自動循環）
- 下載合成影片 / 音頻
- PWA：可安裝至手機主畫面

## 環境需求

- CUDA GPU（推薦 NVIDIA RTX 系列）
- Conda 環境 `ai-studio`（含 PyTorch、FastAPI、MeloTTS 等）
- Node.js 18+

## SadTalker 參數說明

目前使用：
- `--still`：減少頭部晃動
- `--expression_scale 0.8`：嘴型自然度（1.0=預設，0.8=較收斂）
- `--preprocess crop`：人臉裁切模式
