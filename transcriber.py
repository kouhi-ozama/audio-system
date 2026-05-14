"""
=============================================================
音声ファイル一括文字起こしツール
=============================================================
対応形式 : .vox / .mp3 / .wav / .m4a / .flac / .ogg
エンジン  : faster-whisper (large-v3 / CPU)
操作手順  : ① フォルダ選択 → ② 実行ボタン

【修正履歴】
v6: VOXデコードをPython純正実装に変更（ffmpeg・日本語パス問題を完全排除）
    audioop で mu-law → PCM 変換 → 16kHz アップサンプリング → WAV 書き出し
    無音検出・幻覚抑制・initial_prompt混入防止をすべて統合
v7: initial_prompt を完全削除して幻覚を根絶
v8: audioop.ratecv の奇数バイト問題を修正（Whisper誤認識の根本原因）
v9: 先頭クリッピングノイズのトリミング追加（幻覚の根本原因を排除）
v10: デコード方式をmu-lawからDialogic ADPCMに変更（正解形式が判明）
v11: 無音判定をRMS閾値からWhisperのno_speech_probに変更
v12: 幻覚抑制オプション追加（condition_on_previous_text=False, suppress_blank=True）
v13: initial_prompt に音声の典型文言を設定して認識精度向上
v14: 高速化（num_workers・cpu_threads最適化・chunk_length短縮）
v15: モデルをlarge-v3からmediumに変更（高速化）
=============================================================
"""

import os
import math
import struct
import wave
import time
import shutil
import tempfile
import threading
import tkinter as tk
from tkinter import filedialog, scrolledtext
import tkinter.ttk as ttk

# -------------------------------------------------------
# 定数
# -------------------------------------------------------
APP_TITLE        = "音声ファイル一括文字起こしツール"
APP_WIDTH        = 700
APP_HEIGHT       = 520

WHISPER_MODEL       = "medium"     # モデルサイズ（速度・精度バランス）
WHISPER_LANGUAGE    = "ja"          # 日本語固定
WHISPER_DEVICE      = "cpu"         # CPU のみ
WHISPER_COMPUTE     = "int8"        # CPU 最適化
WHISPER_BEAM_SIZE   = 5             # ビーム幅（精度向上）
WHISPER_TEMPERATURE = 0             # ランダム性ゼロ（安定した認識）
WHISPER_INITIAL_PROMPT = "WEB決済、銀行振込、クレジットカード、電子マネー、ポイントアップキャンペーン、最大1.5倍、ご利用いただけません"

# VOX デコード設定
VOX_SAMPLE_RATE    = 8000           # VOX の元サンプルレート
VOX_OUTPUT_RATE    = 16000          # Whisper の想定サンプルレート

# 無音判定閾値（Whisper の no_speech_prob がこの値以上なら無音と判定）
# 0.0〜1.0 の値。0.6 = 60%以上の確率で無音と判定された場合はスキップ
NO_SPEECH_THRESHOLD = 0.6

# 対応拡張子
SUPPORTED_EXT = {".vox", ".mp3", ".wav", ".m4a", ".flac", ".ogg"}

# まとめファイル名
SUMMARY_FILENAME = "_まとめ.txt"

# テキスト保存エンコーディング
OUTPUT_ENCODING = "utf-8"


# -------------------------------------------------------
# VOX デコード（純 Python 実装・ffmpeg 不使用）
# -------------------------------------------------------



# Dialogic ADPCM デコード用ステップテーブル
_DIALOGIC_STEP_TABLE = [
    16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45, 50, 55, 60, 66,
    73, 80, 88, 97, 107, 118, 130, 143, 157, 173, 190, 209, 230, 253,
    279, 307, 337, 371, 408, 449, 494, 544, 598, 658, 724, 796, 876,
    963, 1060, 1166, 1282, 1411, 1552
]


def _decode_dialogic_adpcm(data: bytes) -> bytes:
    """
    Dialogic OKI ADPCM を 16bit PCM（8kHz）にデコードして返す。
    VOX ファイルの標準形式。

    Parameters
    ----------
    data : Dialogic ADPCM バイト列

    Returns
    -------
    bytes : 16bit PCM バイト列（8kHz）
    """
    signal     = 0
    step_index = 0
    samples    = []

    for byte in data:
        for shift in [4, 0]:
            nibble = (byte >> shift) & 0x0F
            step   = _DIALOGIC_STEP_TABLE[step_index]

            diff = step >> 3
            if nibble & 4: diff += step
            if nibble & 2: diff += step >> 1
            if nibble & 1: diff += step >> 2

            if nibble & 8:
                signal -= diff
            else:
                signal += diff

            signal = max(-2048, min(2047, signal))
            samples.append(signal * 16)  # 12bit → 16bit スケーリング

            step_index += [-1, -1, -1, -1, 2, 4, 6, 8][nibble & 7]
            step_index  = max(0, min(48, step_index))

    return struct.pack("<" + "h" * len(samples), *samples)

def decode_vox_to_wav(vox_path: str) -> str:
    """
    .vox ファイル（Dialogic OKI ADPCM）を純 Python でデコードし
    16kHz WAV 一時ファイルとして返す。

    ffmpeg を使わないため日本語・記号を含むパスでも動作する。
    Dialogic ADPCM → 8kHz PCM → 16kHz アップサンプリング → WAV。

    Parameters
    ----------
    vox_path : .vox ファイルのパス（日本語パス可）

    Returns
    -------
    str : 16kHz WAV 一時ファイルのパス（呼び出し元で削除すること）
    """
    # VOX ファイルをバイナリで読み込む
    with open(vox_path, "rb") as f:
        vox_data = f.read()

    # Dialogic ADPCM → 16bit PCM（8kHz）
    pcm_8k = _decode_dialogic_adpcm(vox_data)

    # 8kHz → 16kHz にアップサンプリング（Whisper の想定レートに合わせる）
    import audioop
    pcm_16k, _ = audioop.ratecv(pcm_8k, 2, 1, VOX_SAMPLE_RATE, VOX_OUTPUT_RATE, None)
    if len(pcm_16k) % 2 != 0:
        pcm_16k = pcm_16k[:-1]

    # 一時 WAV ファイルに書き出す
    tmp_fd, tmp_wav = tempfile.mkstemp(suffix=".wav")
    os.close(tmp_fd)

    with wave.open(tmp_wav, "w") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(VOX_OUTPUT_RATE)
        wf.writeframes(pcm_16k)

    return tmp_wav


# -------------------------------------------------------
# ユーティリティ関数
# -------------------------------------------------------

def get_wav_rms(wav_path: str) -> float:
    """
    WAV ファイルの RMS（実効音量）を返す。
    無音検出に使用する。

    Parameters
    ----------
    wav_path : WAV ファイルパス

    Returns
    -------
    float : RMS 値（読み込み失敗時は 0.0）
    """
    try:
        with wave.open(wav_path, "r") as wf:
            frames = wf.readframes(wf.getnframes())
        if not frames:
            return 0.0
        samples = struct.unpack("<" + "h" * (len(frames) // 2), frames)
        mean_sq = sum(s * s for s in samples) / len(samples)
        return math.sqrt(mean_sq)
    except Exception:
        return 0.0


def collect_audio_files(folder: str) -> list:
    """
    指定フォルダ内の対応音声ファイルを全件取得して返す。

    Parameters
    ----------
    folder : 検索対象フォルダパス

    Returns
    -------
    list : 音声ファイルパスのリスト（ソート済み）
    """
    files = []
    for entry in os.scandir(folder):
        if entry.is_file():
            ext = os.path.splitext(entry.name)[1].lower()
            if ext in SUPPORTED_EXT:
                files.append(entry.path)
    return sorted(files)


def save_summary(results: list, folder: str) -> str:
    """
    全ファイルの文字起こし結果を1つのまとめファイルに保存する。

    Parameters
    ----------
    results : [(filename, text), ...] のリスト
    folder  : 保存先フォルダパス

    Returns
    -------
    str : まとめファイルのパス
    """
    summary_path = os.path.join(folder, SUMMARY_FILENAME)
    lines = []
    for filename, text in results:
        lines.append(f"【{filename}】")
        lines.append(text if text else "（無音）")
        lines.append("")  # ファイル間の空行

    with open(summary_path, "w", encoding=OUTPUT_ENCODING) as f:
        f.write("\n".join(lines))

    return summary_path


# -------------------------------------------------------
# 文字起こしエンジン
# -------------------------------------------------------

def load_whisper_model(log_callback):
    """
    faster-whisper モデルをロードして返す。
    初回はモデルのダウンロードが発生する。

    Parameters
    ----------
    log_callback : ログ出力用コールバック関数

    Returns
    -------
    WhisperModel : ロード済みモデル
    """
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        raise ImportError(
            "faster-whisper がインストールされていません。\n"
            "pip install faster-whisper を実行してください。"
        )

    import os
    # CPU コア数を取得してスレッド数を最適化
    cpu_count = os.cpu_count() or 4
    log_callback(f"モデルをロード中... ({WHISPER_MODEL} / {WHISPER_DEVICE} / {cpu_count}スレッド)")
    model = WhisperModel(
        WHISPER_MODEL,
        device=WHISPER_DEVICE,
        compute_type=WHISPER_COMPUTE,
        cpu_threads=cpu_count,      # CPUコア数フル活用
        num_workers=1,              # ファイル読み込みワーカー数
    )
    log_callback("モデルロード完了\n")
    return model


def transcribe_file(model, audio_path: str) -> str:
    """
    1ファイルを文字起こしして全文テキストを返す。
    .vox の場合は純 Python デコードで WAV に変換する（ffmpeg 不使用）。

    Parameters
    ----------
    model      : faster-whisper モデル
    audio_path : 音声ファイルパス（日本語パス可）

    Returns
    -------
    str : 文字起こし全文（無音の場合は空文字）
    """
    ext = os.path.splitext(audio_path)[1].lower()
    tmp_wav = None

    try:
        if ext == ".vox":
            # 純 Python デコード（ffmpeg 不使用・日本語パス対応）
            tmp_wav = decode_vox_to_wav(audio_path)
            target_path = tmp_wav
        else:
            target_path = audio_path

        # 文字起こし実行
        # initial_prompt が空の場合は渡さない（幻覚防止）
        transcribe_kwargs = dict(
            language=WHISPER_LANGUAGE,
            beam_size=WHISPER_BEAM_SIZE,
            temperature=WHISPER_TEMPERATURE,
            vad_filter=False,
            # 前のセグメントに引きずられて幻覚が連鎖するのを防ぐ
            condition_on_previous_text=False,
            # 空白のみのセグメントを抑制
            suppress_blank=True,
            word_timestamps=False,
            # 処理チャンク長を短くして短い音声の認識を高速化
            chunk_length=20,
        )
        if WHISPER_INITIAL_PROMPT:
            transcribe_kwargs["initial_prompt"] = WHISPER_INITIAL_PROMPT

        segments, info = model.transcribe(target_path, **transcribe_kwargs)

        # セグメントを結合して全文テキストを生成
        # no_speech_prob: Whisper が「無音・非音声」と判定した確率
        # 閾値以上なら幻覚テキストを破棄して空文字を返す
        segments_list = list(segments)
        if info.all_language_probs is not None or hasattr(info, 'no_speech_prob'):
            pass  # infoは使用可能

        full_text = "".join(seg.text for seg in segments_list).strip()

        # セグメントごとの no_speech_prob を確認して幻覚を除去
        if segments_list:
            avg_no_speech = sum(
                getattr(seg, 'no_speech_prob', 0) for seg in segments_list
            ) / len(segments_list)
            if avg_no_speech >= NO_SPEECH_THRESHOLD:
                return ""

        return full_text

    finally:
        # 一時 WAV ファイルを削除
        if tmp_wav and os.path.exists(tmp_wav):
            os.remove(tmp_wav)


# -------------------------------------------------------
# バッチ処理
# -------------------------------------------------------

def run_batch(folder: str, log_cb, progress_cb, done_cb):
    """
    指定フォルダ内の全音声ファイルを一括文字起こしする。
    別スレッドで呼び出すことを前提とする。

    Parameters
    ----------
    folder      : 対象フォルダパス
    log_cb      : ログ出力コールバック (str) -> None
    progress_cb : 進捗更新コールバック (current, total) -> None
    done_cb     : 完了コールバック (success, skip, elapsed) -> None
    """
    # 対象ファイル収集
    files = collect_audio_files(folder)
    if not files:
        log_cb("対象ファイルが見つかりませんでした。")
        done_cb(0, 0, 0)
        return

    log_cb(f"対象ファイル数: {len(files)} 件\n")
    progress_cb(0, len(files))

    # モデルロード
    try:
        model = load_whisper_model(log_cb)
    except Exception as e:
        log_cb(f"❌ モデルロードエラー: {e}")
        done_cb(0, 0, 0)
        return

    success_count   = 0
    skip_count      = 0
    batch_start     = time.time()
    summary_results = []

    for idx, audio_path in enumerate(files, start=1):
        filename = os.path.basename(audio_path)
        log_cb(f"[{idx}/{len(files)}] 処理中: {filename}")
        file_start = time.time()

        try:
            text    = transcribe_file(model, audio_path)
            elapsed = time.time() - file_start
            preview = text[:40].replace("\n", " ") if text else "（無音）"

            summary_results.append((filename, text))
            log_cb(f"  ✅ 完了 ({elapsed:.1f}秒)")
            log_cb(f"     内容: {preview}{'...' if len(text) > 40 else ''}")
            success_count += 1

        except Exception as e:
            elapsed = time.time() - file_start
            log_cb(f"  ❌ スキップ ({elapsed:.1f}秒): {e}")
            summary_results.append((filename, f"[エラー: {e}]"))
            skip_count += 1

        progress_cb(idx, len(files))

    # まとめファイルを保存
    if summary_results:
        try:
            summary_path = save_summary(summary_results, folder)
            log_cb(f"\n📄 まとめファイル保存: {os.path.basename(summary_path)}")
        except Exception as e:
            log_cb(f"❌ まとめファイル保存失敗: {e}")

    total_elapsed = time.time() - batch_start
    done_cb(success_count, skip_count, total_elapsed)


# -------------------------------------------------------
# GUI
# -------------------------------------------------------

class App(tk.Tk):
    """
    メインウィンドウクラス。
    tkinter ベースのシンプル 2 ステップ UI。
    """

    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry(f"{APP_WIDTH}x{APP_HEIGHT}")
        self.resizable(True, True)
        self.configure(bg="#f5f5f5")

        self._selected_folder = tk.StringVar(value="")
        self._is_running      = False

        self._build_ui()

    def _build_ui(self):
        """ウィジェットを配置する"""

        # ---- ヘッダー ----
        header = tk.Frame(self, bg="#2c3e50", height=56)
        header.pack(fill=tk.X)
        header.pack_propagate(False)

        tk.Label(
            header,
            text=f"🎙  {APP_TITLE}",
            bg="#2c3e50",
            fg="white",
            font=("Yu Gothic UI", 13, "bold")
        ).pack(side=tk.LEFT, padx=16, pady=12)

        # ---- メインフレーム ----
        main = tk.Frame(self, bg="#f5f5f5", padx=20, pady=16)
        main.pack(fill=tk.BOTH, expand=True)

        # ---- STEP 1: フォルダ選択 ----
        step1 = tk.LabelFrame(
            main,
            text="  STEP 1  フォルダを選択  ",
            bg="#f5f5f5",
            fg="#2c3e50",
            font=("Yu Gothic UI", 10, "bold"),
            padx=12,
            pady=10
        )
        step1.pack(fill=tk.X, pady=(0, 12))

        folder_row = tk.Frame(step1, bg="#f5f5f5")
        folder_row.pack(fill=tk.X)

        self._folder_entry = tk.Entry(
            folder_row,
            textvariable=self._selected_folder,
            font=("Yu Gothic UI", 10),
            state="readonly",
            relief=tk.SOLID,
            bd=1
        )
        self._folder_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=4)

        tk.Button(
            folder_row,
            text="  📁 参照  ",
            command=self._on_browse,
            font=("Yu Gothic UI", 10),
            bg="#3498db",
            fg="white",
            relief=tk.FLAT,
            cursor="hand2",
            padx=8,
            pady=4
        ).pack(side=tk.LEFT, padx=(8, 0))

        # ---- STEP 2: 実行ボタン ----
        step2 = tk.LabelFrame(
            main,
            text="  STEP 2  文字起こし実行  ",
            bg="#f5f5f5",
            fg="#2c3e50",
            font=("Yu Gothic UI", 10, "bold"),
            padx=12,
            pady=10
        )
        step2.pack(fill=tk.X, pady=(0, 12))

        self._run_btn = tk.Button(
            step2,
            text="▶  実行",
            command=self._on_run,
            font=("Yu Gothic UI", 12, "bold"),
            bg="#27ae60",
            fg="white",
            relief=tk.FLAT,
            cursor="hand2",
            pady=8
        )
        self._run_btn.pack(fill=tk.X)

        # ---- 進捗バー ----
        progress_frame = tk.Frame(main, bg="#f5f5f5")
        progress_frame.pack(fill=tk.X, pady=(0, 8))

        self._progress_var   = tk.DoubleVar(value=0)
        self._progress_label = tk.Label(
            progress_frame,
            text="待機中",
            bg="#f5f5f5",
            fg="#555",
            font=("Yu Gothic UI", 9)
        )
        self._progress_label.pack(anchor=tk.W)

        self._progress_bar = ttk.Progressbar(
            progress_frame,
            variable=self._progress_var,
            maximum=100,
            length=APP_WIDTH - 60
        )
        self._progress_bar.pack(fill=tk.X, pady=(2, 0))

        # ---- ログエリア ----
        log_frame = tk.LabelFrame(
            main,
            text="  ログ  ",
            bg="#f5f5f5",
            fg="#2c3e50",
            font=("Yu Gothic UI", 10, "bold"),
            padx=8,
            pady=6
        )
        log_frame.pack(fill=tk.BOTH, expand=True)

        self._log_area = scrolledtext.ScrolledText(
            log_frame,
            font=("Yu Gothic UI", 9),
            bg="#1e1e1e",
            fg="#d4d4d4",
            relief=tk.FLAT,
            state=tk.DISABLED,
            wrap=tk.WORD
        )
        self._log_area.pack(fill=tk.BOTH, expand=True)

    def _on_browse(self):
        """フォルダ選択ダイアログを開く"""
        folder = filedialog.askdirectory(title="音声ファイルが入ったフォルダを選択")
        if folder:
            self._selected_folder.set(folder)
            self._log(f"フォルダを選択: {folder}")

    def _on_run(self):
        """実行ボタン押下時の処理"""
        folder = self._selected_folder.get().strip()

        if not folder:
            self._log("❗ フォルダを選択してください。")
            return
        if not os.path.isdir(folder):
            self._log("❗ 有効なフォルダを選択してください。")
            return
        if self._is_running:
            return

        self._set_running(True)
        self._log_area.config(state=tk.NORMAL)
        self._log_area.delete("1.0", tk.END)
        self._log_area.config(state=tk.DISABLED)
        self._log("=" * 50)
        self._log(f"開始: {folder}")
        self._log("=" * 50)

        thread = threading.Thread(
            target=run_batch,
            args=(folder, self._log, self._update_progress, self._on_done),
            daemon=True
        )
        thread.start()

    def _log(self, message: str):
        """ログエリアにメッセージを追記する（スレッドセーフ）"""
        self.after(0, self._append_log, message)

    def _append_log(self, message: str):
        self._log_area.config(state=tk.NORMAL)
        self._log_area.insert(tk.END, message + "\n")
        self._log_area.see(tk.END)
        self._log_area.config(state=tk.DISABLED)

    def _update_progress(self, current: int, total: int):
        self.after(0, self._apply_progress, current, total)

    def _apply_progress(self, current: int, total: int):
        if total == 0:
            return
        pct = current / total * 100
        self._progress_var.set(pct)
        self._progress_label.config(
            text=f"進捗: {current} / {total} 件 ({pct:.0f}%)"
        )

    def _on_done(self, success: int, skip: int, elapsed: float):
        self.after(0, self._apply_done, success, skip, elapsed)

    def _apply_done(self, success: int, skip: int, elapsed: float):
        self._log("=" * 50)
        self._log(f"完了  ✅ 成功: {success} 件  ❌ スキップ: {skip} 件")
        self._log(f"総処理時間: {elapsed:.1f} 秒")
        self._log("=" * 50)
        self._progress_label.config(
            text=f"完了 — 成功: {success} 件 / スキップ: {skip} 件 / {elapsed:.1f}秒"
        )
        self._set_running(False)

    def _set_running(self, running: bool):
        self._is_running = running
        if running:
            self._run_btn.config(
                text="⏳  処理中...",
                state=tk.DISABLED,
                bg="#95a5a6"
            )
        else:
            self._run_btn.config(
                text="▶  実行",
                state=tk.NORMAL,
                bg="#27ae60"
            )


# -------------------------------------------------------
# エントリーポイント
# -------------------------------------------------------

if __name__ == "__main__":
    app = App()
    app.mainloop()
