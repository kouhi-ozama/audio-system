# 音声ファイル一括文字起こしツール

## 概要

指定フォルダ内の音声ファイルを一括で文字起こしし、
同フォルダに `.txt` ファイルとして保存します。

**操作手順は 2 ステップのみ:**
1. フォルダを選択
2. 実行ボタンを押す

---

## 対応音声形式

| 形式 | 備考 |
|------|------|
| `.vox` | Dialogic OKI ADPCM（CTI 電話録音） ★メイン |
| `.mp3` | 一般的な音声ファイル |
| `.wav` | WAV 形式 |
| `.m4a` | iPhone・Mac の録音 |
| `.flac` | 可逆圧縮音声 |
| `.ogg` | Vorbis 音声 |

---

## システム構成

```
transcriber/
├── transcriber.py      # メインスクリプト（GUI + 処理）
├── requirements.txt    # 依存ライブラリ
└── README.md           # このファイル
```

**処理フロー:**
```
.vox ファイル
    ↓ ffmpeg で一時 WAV 変換（8kHz / mu-law）
    ↓ faster-whisper (medium モデル) で文字起こし
    ↓ 一時 WAV を削除
    ↓ 元ファイルと同フォルダに .txt 保存
```

---

## 必要環境・ライブラリ

### Python
- Python 3.10 以上推奨

### ffmpeg（必須）
`.vox` 変換に使用。事前にインストールが必要です。

**Windows:**
1. https://ffmpeg.org/download.html からダウンロード
2. 展開したフォルダの `bin` ディレクトリを環境変数 `PATH` に追加
3. コマンドプロンプトで `ffmpeg -version` と打って確認

**Mac:**
```bash
brew install ffmpeg
```

### Python ライブラリ
```
faster-whisper   # 文字起こしエンジン本体
tkinter          # GUI（Python 標準）
```

---

## インストール手順

```bash
# 1. このフォルダに移動
cd transcriber

# 2. 依存ライブラリをインストール
pip install -r requirements.txt

# 3. 起動
python transcriber.py
```

> **初回起動時**: faster-whisper の medium モデル（約1.5GB）が
> 自動ダウンロードされます。ネット環境が必要です。
> 2回目以降はキャッシュから読み込まれます。

---

## 実行方法

```bash
python transcriber.py
```

起動後:
1. **「参照」ボタン** → 音声ファイルが入ったフォルダを選択
2. **「実行」ボタン** → 一括文字起こし開始
3. ログエリアで進捗と結果を確認

**出力例:**
```
sample01.vox → sample01.txt
sample02.vox → sample02.txt
```

---

## exe 化方法（PyInstaller）

### インストール
```bash
pip install pyinstaller
```

### ビルド
```bash
pyinstaller --onefile --windowed --name "文字起こしツール" transcriber.py
```

| オプション | 意味 |
|------------|------|
| `--onefile` | 1つの .exe にまとめる |
| `--windowed` | コンソール画面を非表示 |
| `--name` | exe ファイル名 |

### 生成先
```
dist/文字起こしツール.exe
```

> ⚠️ **注意:** 初回ビルドには数分かかります。
> ビルドした PC と同じアーキテクチャ（64bit 等）で動作します。
> ffmpeg は別途インストールが必要です。

---

## エラー対策

| エラー | 原因 | 対策 |
|--------|------|------|
| `ffmpeg が見つかりません` | ffmpeg 未インストール | ffmpeg をインストールし PATH を通す |
| `モデルロードエラー` | HuggingFace に接続できない | インターネット接続を確認 |
| `faster-whisper がインストールされていません` | pip 未実行 | `pip install faster-whisper` を実行 |
| ファイルがスキップされる | 変換・認識失敗 | ログのエラー内容を確認 |
| 文字化けしている | エンコーディング問題 | テキストエディタで UTF-8 を指定して開く |

---

## 高速化の方法

### 1. モデルサイズを下げる（最も効果的）
`transcriber.py` の以下の定数を変更:

```python
WHISPER_MODEL = "small"    # medium → small で約2倍高速
WHISPER_MODEL = "tiny"     # さらに高速（精度は下がる）
```

### 2. GPU を使う（NVIDIA GPU がある場合）
```python
WHISPER_DEVICE  = "cuda"   # cpu → cuda
WHISPER_COMPUTE = "float16" # int8 → float16
```

```bash
# CUDA 対応 PyTorch を追加インストール
pip install torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu118
```

### 3. VAD フィルターの活用
無音区間をスキップするため、すでに有効になっています。
長い無音が多いファイルほど効果が高いです。

---

## 保守しやすい構成への改善案

### 設定ファイル化
`config.json` を用意して定数を外出し化:

```json
{
  "model": "medium",
  "language": "ja",
  "device": "cpu",
  "vad_enabled": true
}
```

### モデル選択を GUI に追加
`transcriber.py` の `_build_ui()` に `ttk.Combobox` を追加:

```python
self._model_var = tk.StringVar(value="medium")
ttk.Combobox(
    step1,
    textvariable=self._model_var,
    values=["tiny", "base", "small", "medium", "large-v3"],
    state="readonly"
).pack()
```

### ログのファイル保存
```python
import logging
logging.basicConfig(
    filename="transcribe.log",
    encoding="utf-8",
    level=logging.INFO
)
```

### 複数フォルダの同時処理
`collect_audio_files()` を再帰検索（`os.walk`）に変更することで
サブフォルダ内のファイルも対象にできます。
