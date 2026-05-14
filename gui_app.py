# gui_app.py - 音声準備システム 完全版
"""
音声準備システム GUI
====================
Tkinter製のGUIアプリケーション。
audio_prep.py を呼び出して音声フォルダの生成・チェックシート作成を行う。

追加機能:
    - 進捗バー（%表示）
    - 処理時間の計測・表示
    - Windows トースト通知（完了時）
    - 実行前バリデーション表示
    - 統計タブ（過去の実行履歴サマリー）
    - ログの差分ハイライト（追加/削除フォルダ）
"""
import tkinter as tk
from tkinter import messagebox, scrolledtext, ttk
import threading, os, sys, time
from pathlib import Path
from datetime import datetime

sys.path.insert(0, str(Path(__file__).parent))

# ============================================================
# カラーパレット
# ============================================================
BG      = "#0f1117"
PANEL   = "#1a1d27"
CARD    = "#22263a"
BORDER  = "#2e3250"
ACCENT  = "#4f8ef7"
ACCENT2 = "#7c5cfc"
SUCCESS = "#3dd68c"
WARNING = "#f5a623"
DANGER  = "#f75f5f"
MUTED   = "#8b8fa8"
HINT    = "#4a4f6a"
TEXT    = "#e8eaf6"
SPECIAL = "#ff6b35"   # 特設イベント色


# ============================================================
# Windows トースト通知
# ============================================================
def _toast(title: str, message: str, icon: str = "info") -> None:
    """Windows トースト通知を表示する。失敗しても無視する。

    Args:
        title:   通知タイトル。
        message: 通知本文。
        icon:    "info" / "warning" / "error"
    """
    try:
        from win10toast import ToastNotifier
        ToastNotifier().show_toast(title, message, duration=5, threaded=True)
    except ImportError:
        pass  # win10toast 未インストールの場合はスキップ
    except Exception:
        pass


# ============================================================
# メインアプリ
# ============================================================
class App:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        root.title("音声準備システム  v2.0")
        root.geometry("1080x750")
        root.minsize(860, 600)
        root.configure(bg=BG)

        self.do_checksheet = tk.BooleanVar(value=True)
        self._total_steps  = 0   # 進捗バー用: 全ステップ数
        self._done_steps   = 0   # 進捗バー用: 完了ステップ数
        self._start_time   = 0.0 # 処理時間計測用

        self._build()
        self._tick()
        self._check_gas_connection()
        self._load_stats()

    # ----------------------------------------------------------
    # レイアウト構築
    # ----------------------------------------------------------
    def _build(self) -> None:
        self._build_header()
        self._build_statusbar()
        tk.Frame(self.root, bg=BORDER, height=1).pack(fill="x")
        self._build_body()

    def _build_header(self) -> None:
        hdr  = tk.Frame(self.root, bg=PANEL, pady=14, padx=24)
        hdr.pack(fill="x")
        lhdr = tk.Frame(hdr, bg=PANEL)
        lhdr.pack(side="left")
        tk.Label(lhdr, text="音声準備システム",
                 bg=PANEL, fg=TEXT, font=("Yu Gothic UI", 16, "bold")).pack(anchor="w")
        tk.Label(lhdr, text="スプレッドシートから今月の音声フォルダを自動作成",
                 bg=PANEL, fg=MUTED, font=("Yu Gothic UI", 9)).pack(anchor="w")
        self.clock = tk.Label(hdr, text="", bg=PANEL, fg=HINT, font=("Yu Gothic UI", 9))
        self.clock.pack(side="right")

    def _build_statusbar(self) -> None:
        sb = tk.Frame(self.root, bg=CARD, pady=5, padx=24)
        sb.pack(fill="x")

        left = tk.Frame(sb, bg=CARD)
        left.pack(side="left", fill="x", expand=True)

        self.sdot = tk.Label(left, text="●", bg=CARD, fg=HINT, font=("Yu Gothic UI", 9))
        self.sdot.pack(side="left")
        self.stxt = tk.Label(left, text="待機中  —  ドライランで確認後、実行してください",
                              bg=CARD, fg=MUTED, font=("Yu Gothic UI", 9))
        self.stxt.pack(side="left", padx=6)

        right = tk.Frame(sb, bg=CARD)
        right.pack(side="right")
        self.elapsed_lbl = tk.Label(right, text="", bg=CARD, fg=HINT, font=("Yu Gothic UI", 8))
        self.elapsed_lbl.pack(side="right", padx=8)
        self.prog_lbl = tk.Label(right, text="", bg=CARD, fg=ACCENT, font=("Yu Gothic UI", 8))
        self.prog_lbl.pack(side="right", padx=4)

        # 進捗バー
        pb_frame = tk.Frame(self.root, bg=BG, padx=0, pady=2)
        pb_frame.pack(fill="x")
        style = ttk.Style()
        style.theme_use("default")
        style.configure("Custom.Horizontal.TProgressbar",
                        troughcolor=CARD, background=ACCENT,
                        bordercolor=BORDER, lightcolor=ACCENT, darkcolor=ACCENT2)
        self.progress = ttk.Progressbar(pb_frame, style="Custom.Horizontal.TProgressbar",
                                         orient="horizontal", mode="determinate", length=400)
        self.progress.pack(fill="x", padx=0)
        self.progress["value"] = 0

    def _build_body(self) -> None:
        body = tk.Frame(self.root, bg=BG)
        body.pack(fill="both", expand=True, padx=16, pady=14)

        side = tk.Frame(body, bg=BG, width=230)
        side.pack(side="left", fill="y", padx=(0, 14))
        side.pack_propagate(False)
        self._build_sidebar(side)

        main = tk.Frame(body, bg=BG)
        main.pack(side="left", fill="both", expand=True)
        self._build_tabs(main)

    def _build_sidebar(self, p: tk.Frame) -> None:
        # 実行
        self._clbl(p, "実行")
        c = self._card(p)
        self.dry_btn = self._btn(c, "▶  ドライラン（確認のみ）", PANEL, TEXT, self.run_dry)
        self.dry_btn.pack(fill="x", pady=(6, 3))
        self.run_btn = self._btn(c, "▶▶  音声準備を実行", ACCENT, "white", self.run_prepare, bold=True)
        self.run_btn.pack(fill="x", pady=3)
        tk.Frame(c, bg=BORDER, height=1).pack(fill="x", pady=6)
        tk.Checkbutton(c, text="チェックシートも同時に生成",
                       variable=self.do_checksheet,
                       bg=CARD, fg=MUTED, selectcolor=PANEL,
                       activebackground=CARD, activeforeground=TEXT,
                       font=("Yu Gothic UI", 9), cursor="hand2").pack(anchor="w")
        self.gas_status = tk.Label(c, text="GAS: 確認中...", bg=CARD, fg=HINT, font=("Yu Gothic UI", 7))
        self.gas_status.pack(anchor="w", pady=(2, 0))

        # 最終結果
        self._clbl(p, "最終結果")
        c2 = self._card(p)
        row = tk.Frame(c2, bg=CARD)
        row.pack(fill="x", pady=4)
        self.s_ok   = self._stat(row, "準備済",   "—", SUCCESS)
        self.s_skip = self._stat(row, "スキップ", "—", MUTED)
        self.s_warn = self._stat(row, "要確認",   "—", WARNING)

        # ツール
        self._clbl(p, "ツール")
        c3 = self._card(p)
        self._btn(c3, "レポートを開く",     PANEL, TEXT,  self.open_report).pack(fill="x", pady=(6, 3))
        self._btn(c3, "出力フォルダを開く", PANEL, TEXT,  self.open_folder).pack(fill="x", pady=3)
        self._btn(c3, "ログをクリア",       PANEL, MUTED, self.clear_log  ).pack(fill="x", pady=3)

        # 凡例
        self._clbl(p, "ログの見方")
        c4 = self._card(p)
        for color, label in [
            (SUCCESS, "準備済みフォルダ"),
            (ACCENT2, "リネーム処理"),
            (SPECIAL, "特設イベント"),
            (MUTED,   "スキップ"),
            (WARNING, "要確認・警告"),
            (DANGER,  "エラー"),
        ]:
            r = tk.Frame(c4, bg=CARD); r.pack(fill="x", pady=1)
            tk.Label(r, text="●", bg=CARD, fg=color, font=("Yu Gothic UI", 8)).pack(side="left")
            tk.Label(r, text=label, bg=CARD, fg=MUTED, font=("Yu Gothic UI", 8)).pack(side="left", padx=4)

    def _build_tabs(self, p: tk.Frame) -> None:
        """ログ・統計のタブを構築する。"""
        style = ttk.Style()
        style.configure("Dark.TNotebook",       background=BG,   borderwidth=0)
        style.configure("Dark.TNotebook.Tab",   background=CARD, foreground=MUTED,
                         font=("Yu Gothic UI", 9), padding=[10, 4])
        style.map("Dark.TNotebook.Tab",
                  background=[("selected", PANEL)],
                  foreground=[("selected", TEXT)])

        nb = ttk.Notebook(p, style="Dark.TNotebook")
        nb.pack(fill="both", expand=True)

        # ログタブ
        log_frame = tk.Frame(nb, bg=BG)
        nb.add(log_frame, text="  実行ログ  ")
        self._build_log(log_frame)

        # 統計タブ
        stats_frame = tk.Frame(nb, bg=BG)
        nb.add(stats_frame, text="  実行統計  ")
        self._build_stats_tab(stats_frame)

    def _build_log(self, p: tk.Frame) -> None:
        hdr = tk.Frame(p, bg=BG); hdr.pack(fill="x", pady=(0, 6))
        tk.Label(hdr, text="実行ログ", bg=BG, fg=MUTED, font=("Yu Gothic UI", 9)).pack(side="left")
        self.log_lines = tk.Label(hdr, text="", bg=BG, fg=HINT, font=("Yu Gothic UI", 8))
        self.log_lines.pack(side="right")

        frame = tk.Frame(p, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        frame.pack(fill="both", expand=True)
        self.log = scrolledtext.ScrolledText(
            frame, bg="#0a0c14", fg=TEXT, font=("Consolas", 9),
            relief="flat", bd=0, padx=14, pady=12,
            insertbackground=ACCENT, selectbackground=ACCENT2, state="disabled"
        )
        self.log.pack(fill="both", expand=True)
        for tag, color, bold in [
            ("ok",      SUCCESS, False), ("warn",    WARNING, False),
            ("err",     DANGER,  False), ("skip",    MUTED,   False),
            ("info",    ACCENT,  False), ("ov",      ACCENT2, False),
            ("special", SPECIAL, False), ("diff_add","#a8ff78",False),
            ("dim",     HINT,    False), ("head",    TEXT,    True),
            ("sep",     BORDER,  False),
        ]:
            self.log.tag_config(tag, foreground=color,
                                 font=("Consolas", 9, "bold") if bold else ("Consolas", 9))

    def _build_stats_tab(self, p: tk.Frame) -> None:
        """統計タブのレイアウトを構築する。"""
        self.stats_frame = p
        tk.Label(p, text="過去の実行統計", bg=BG, fg=MUTED,
                 font=("Yu Gothic UI", 10, "bold")).pack(anchor="w", padx=16, pady=(12, 4))

        cards = tk.Frame(p, bg=BG)
        cards.pack(fill="x", padx=16, pady=8)

        self.stat_labels: dict[str, tk.Label] = {}
        stats_defs = [
            ("total",       "総実行数",     TEXT,    "回"),
            ("ok",          "成功件数",     SUCCESS, "件"),
            ("error",       "エラー件数",   DANGER,  "件"),
            ("skip",        "スキップ件数", MUTED,   "件"),
            ("avg_seconds", "平均処理時間", ACCENT,  "秒"),
        ]
        for key, label, color, unit in stats_defs:
            box = tk.Frame(cards, bg=CARD, padx=14, pady=12,
                           highlightbackground=BORDER, highlightthickness=1)
            box.pack(side="left", expand=True, fill="x", padx=4)
            v = tk.Label(box, text="—", bg=CARD, fg=color, font=("Yu Gothic UI", 18, "bold"))
            v.pack()
            tk.Label(box, text=f"{label}（{unit}）", bg=CARD, fg=HINT, font=("Yu Gothic UI", 7)).pack()
            self.stat_labels[key] = v

        # 更新ボタン
        refresh_frame = tk.Frame(p, bg=BG)
        refresh_frame.pack(anchor="w", padx=16, pady=4)
        self._btn(refresh_frame, "統計を更新", PANEL, MUTED, self._load_stats).pack()

        # 最近のログ一覧
        tk.Label(p, text="最近の実行ログ", bg=BG, fg=MUTED,
                 font=("Yu Gothic UI", 9, "bold")).pack(anchor="w", padx=16, pady=(16, 4))
        log_list_frame = tk.Frame(p, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        log_list_frame.pack(fill="both", expand=True, padx=16, pady=(0, 12))
        self.log_listbox = tk.Listbox(log_list_frame, bg="#0a0c14", fg=MUTED,
                                       font=("Consolas", 8), relief="flat",
                                       selectbackground=ACCENT2, bd=0)
        self.log_listbox.pack(fill="both", expand=True, padx=4, pady=4)
        self.log_listbox.bind("<Double-Button-1>", self._open_log_file)

    # ----------------------------------------------------------
    # ウィジェットヘルパー
    # ----------------------------------------------------------
    def _clbl(self, p: tk.Frame, t: str) -> None:
        tk.Label(p, text=t.upper(), bg=BG, fg=HINT,
                 font=("Yu Gothic UI", 7, "bold")).pack(anchor="w", pady=(10, 2))

    def _card(self, p: tk.Frame) -> tk.Frame:
        f = tk.Frame(p, bg=CARD, padx=12, pady=10,
                     highlightbackground=BORDER, highlightthickness=1)
        f.pack(fill="x"); return f

    def _btn(self, p: tk.Widget, text: str, bg: str, fg: str,
             cmd, bold: bool = False) -> tk.Button:
        orig = bg
        b = tk.Button(p, text=text, bg=bg, fg=fg,
                      font=("Yu Gothic UI", 10, "bold") if bold else ("Yu Gothic UI", 10),
                      relief="flat", bd=0, padx=10, pady=7,
                      cursor="hand2", activebackground=ACCENT,
                      activeforeground="white", command=cmd)
        b.bind("<Enter>", lambda e: b.config(bg=ACCENT))
        b.bind("<Leave>", lambda e: b.config(bg=orig))
        return b

    def _stat(self, p: tk.Frame, label: str, val: str, color: str) -> tk.Label:
        box = tk.Frame(p, bg=PANEL, padx=8, pady=6,
                       highlightbackground=color, highlightthickness=1)
        box.pack(side="left", expand=True, fill="x", padx=2)
        v = tk.Label(box, text=val, bg=PANEL, fg=color, font=("Yu Gothic UI", 15, "bold"))
        v.pack()
        tk.Label(box, text=label, bg=PANEL, fg=HINT, font=("Yu Gothic UI", 7)).pack()
        return v

    # ----------------------------------------------------------
    # ログ操作
    # ----------------------------------------------------------
    def _log(self, text: str, tag: str = "") -> None:
        self.log.config(state="normal")
        self.log.insert("end", text + "\n", tag)
        self.log.see("end")
        self.log.config(state="disabled")
        n = int(self.log.index("end-1c").split(".")[0])
        self.log_lines.config(text=f"{n}行")

    def _sep(self) -> None:
        self._log("─" * 64, "sep")

    def clear_log(self) -> None:
        self.log.config(state="normal")
        self.log.delete("1.0", "end")
        self.log.config(state="disabled")
        self.log_lines.config(text="")

    # ----------------------------------------------------------
    # ステータス・進捗
    # ----------------------------------------------------------
    def _status(self, text: str, color: str = MUTED) -> None:
        self.stxt.config(text=text, fg=color)
        self.sdot.config(fg=color)

    def _progress(self, text: str, step: int = 0, total: int = 0) -> None:
        """進捗テキストとプログレスバーを更新する。"""
        self.prog_lbl.config(text=text)
        if total > 0:
            pct = min(int(step / total * 100), 100)
            self.progress["value"] = pct
            self.prog_lbl.config(text=f"{text}  {pct}%")
        elif text == "":
            self.progress["value"] = 0
        self.root.update_idletasks()

    def _set_btns(self, state: str) -> None:
        self.dry_btn.config(state=state)
        self.run_btn.config(state=state)

    def _update_elapsed(self) -> None:
        """処理時間をリアルタイムで更新する（実行中のみ）。"""
        if self._start_time > 0:
            elapsed = time.time() - self._start_time
            self.elapsed_lbl.config(text=f"経過: {elapsed:.1f}s")
            self.root.after(200, self._update_elapsed)
        else:
            self.elapsed_lbl.config(text="")

    # ----------------------------------------------------------
    # 実行コア
    # ----------------------------------------------------------
    def _execute(self, dry_run: bool) -> None:
        self._set_btns("disabled")
        self._start_time = time.time()
        self._update_elapsed()
        self.progress["value"] = 0

        checksheet = self.do_checksheet.get() and not dry_run
        mode       = "ドライラン" if dry_run else "音声準備"
        if checksheet: mode += "＋チェックシート"

        self._status(f"{mode} 実行中...", ACCENT)
        self._sep()
        self._log(f"  {mode}  開始  {datetime.now():%Y-%m-%d %H:%M:%S}", "head")
        self._sep()

        # 進捗コールバック（ステップ数に応じてプログレスバーを更新）
        step_counter = [0]
        def progress_cb(msg: str) -> None:
            step_counter[0] += 1
            self._progress(msg, step_counter[0], max(step_counter[0] + 2, 10))
            # ログにも記録
            tag = "special" if "特設" in msg else "dim"
            self._log(f"  → {msg}", tag)

        try:
            # バリデーションを先に実行
            if not dry_run:
                self._log("  バリデーション実行中...", "dim")
                try:
                    from audio_prep import fetch_schedule, validate_schedule
                    sched      = fetch_schedule()
                    validation = validate_schedule(sched)
                    if not validation.is_valid:
                        for err in validation.errors:
                            self._log(f"  {err}", "err")
                        self._status("バリデーションエラー", DANGER)
                        messagebox.showerror(
                            "入力エラー",
                            "スケジュールにエラーがあります。\n月次設定を確認してください。\n\n" +
                            "\n".join(validation.errors)
                        )
                        return
                    for warn in validation.warnings:
                        self._log(f"  {warn}", "warn")
                    self._log(f"  バリデーション OK（{len(sched)}件）", "ok")
                except Exception as ve:
                    self._log(f"  バリデーションスキップ: {ve}", "dim")

            from audio_prep import prepare_all
            ok_log, ng_log, skip_log, gas_result = prepare_all(
                dry_run=dry_run,
                do_checksheet=checksheet,
                progress_cb=progress_cb
            )

            # ログ出力（色分け）
            ok_count = len([l for l in ok_log if l.startswith("[OK]")])
            for line in ok_log:
                if   line.startswith("[OK]") and "特設" in line: self._log(line, "special")
                elif line.startswith("[OK]"):                     self._log(line, "ok")
                elif "[差分]" in line and "＋" in line:          self._log(line, "diff_add")
                elif "[差分]" in line:                            self._log(line, "warn")
                elif "[リネーム]"   in line:                      self._log(line, "ov")
                elif "[音声構成"    in line:                      self._log(line, "info")
                elif "[チェックシート" in line:                   self._log(line, "info")
                elif "[エラー]"     in line:                      self._log(line, "err")
                else:                                             self._log(line, "dim")
            for line in skip_log: self._log(line, "skip")
            for line in ng_log:   self._log(line, "warn" if "[WARNING]" in line else "err")

            # 完了表示
            elapsed = time.time() - self._start_time
            self._sep()
            self._log(
                f"  完了  準備済み:{ok_count}件  スキップ:{len(skip_log)}件  "
                f"要確認:{len(ng_log)}件  所要時間:{elapsed:.1f}秒", "head"
            )
            self._sep()

            self.progress["value"] = 100
            self._progress("")
            self.s_ok.config(text=str(ok_count))
            self.s_skip.config(text=str(len(skip_log)))
            self.s_warn.config(text=str(len(ng_log)))

            color = SUCCESS if len(ng_log) == 0 else WARNING
            self._status(
                f"{mode}完了  準備済み:{ok_count}件  スキップ:{len(skip_log)}件  "
                f"要確認:{len(ng_log)}件  （{elapsed:.1f}秒）", color
            )

            # Windows 通知
            if not dry_run:
                if ng_log:
                    _toast("音声準備システム", f"完了（要確認 {len(ng_log)}件）\nreport.txtを確認してください。", "warning")
                    messagebox.showwarning(
                        "要確認あり",
                        f"{len(ng_log)}件の確認が必要です。\nreport.txt を確認してください。"
                    )
                else:
                    _toast("音声準備システム", f"完了 ✅\n{ok_count}件のフォルダを作成しました。（{elapsed:.1f}秒）")
                    messagebox.showinfo("完了", f"音声準備が完了しました。\n{ok_count}件のフォルダを作成しました。")
                    self.open_folder()

            # 統計を更新
            self.root.after(500, self._load_stats)

        except ConnectionError as e:
            self._log(f"[接続エラー] {e}", "err")
            self._status("接続エラー", DANGER)
            _toast("音声準備システム", f"接続エラー: {str(e)[:50]}", "error")
            messagebox.showerror("接続エラー", str(e))
        except ValueError as e:
            self._log(f"[バリデーションエラー] {e}", "err")
            self._status("入力エラー", DANGER)
            messagebox.showerror("入力エラー", str(e))
        except Exception as e:
            import traceback
            self._log(f"[エラー] {e}", "err")
            self._log(traceback.format_exc(), "dim")
            self._status("エラー発生", DANGER)
            _toast("音声準備システム", f"エラー: {type(e).__name__}", "error")
            messagebox.showerror("エラー", str(e))
        finally:
            self._set_btns("normal")
            self._start_time = 0.0
            self._progress("")

    # ----------------------------------------------------------
    # ボタンアクション
    # ----------------------------------------------------------
    def run_dry(self) -> None:
        threading.Thread(target=self._execute, args=(True,), daemon=True).start()

    def run_prepare(self) -> None:
        msg = "音声準備を実行します。\nテンプレートから今月のフォルダを作成します。"
        if not messagebox.askyesno("確認", msg + "\n\nよろしいですか？"): return
        threading.Thread(target=self._execute, args=(False,), daemon=True).start()

    def open_report(self) -> None:
        p = Path(__file__).parent / "report.txt"
        if p.exists():
            os.startfile(str(p))
        else:
            messagebox.showinfo("情報", "レポートがまだありません。\n先にドライランを実行してください。")

    def open_folder(self) -> None:
        try:
            from audio_prep import OUTPUT_DIR
            p = OUTPUT_DIR
        except Exception:
            p = Path(audio_prep.OUTPUT_DIR)
        if p.exists():
            os.startfile(str(p))
        else:
            messagebox.showinfo("情報", f"フォルダが見つかりません:\n{p}")

    def _open_log_file(self, event) -> None:
        """ログ一覧のダブルクリックでログファイルを開く。"""
        sel = self.log_listbox.curselection()
        if not sel: return
        filename = self.log_listbox.get(sel[0])
        try:
            from audio_prep import LOG_DIR
            p = LOG_DIR / filename
            if p.exists():
                os.startfile(str(p))
        except Exception:
            pass

    # ----------------------------------------------------------
    # GAS接続確認
    # ----------------------------------------------------------
    def _check_gas_connection(self) -> None:
        try:
            from audio_prep import check_gas_connection, GAS_WEBAPP_URL
            if not GAS_WEBAPP_URL:
                self.gas_status.config(text="GAS: URL未設定（チェックシート無効）", fg=WARNING)
                self.do_checksheet.set(False)
                return
            def check():
                ok = check_gas_connection()
                self.root.after(0, lambda: self.gas_status.config(
                    text=f"GAS: {'接続OK ✅' if ok else '接続NG ❌'}",
                    fg=SUCCESS if ok else DANGER
                ))
                self.root.after(60000, self._check_gas_connection)
            threading.Thread(target=check, daemon=True).start()
        except Exception:
            self.gas_status.config(text="GAS: 確認エラー", fg=DANGER)
            self.root.after(60000, self._check_gas_connection)

    # ----------------------------------------------------------
    # 統計読み込み
    # ----------------------------------------------------------
    def _load_stats(self) -> None:
        """過去の実行統計をバックグラウンドで読み込んで統計タブに表示する。"""
        def load():
            try:
                from audio_prep import ExecutionLogger
                stats = ExecutionLogger.get_stats()
                logs  = ExecutionLogger.list_logs()
                self.root.after(0, lambda: self._update_stats_ui(stats, logs))
            except Exception:
                pass
        threading.Thread(target=load, daemon=True).start()

    def _update_stats_ui(self, stats: dict, logs: list) -> None:
        """統計UIを更新する。"""
        for key, lbl in self.stat_labels.items():
            val = stats.get(key, 0)
            lbl.config(text=str(val))

        # ログ一覧を更新
        self.log_listbox.delete(0, tk.END)
        for log_path in logs[:20]:
            self.log_listbox.insert(tk.END, log_path.name)

    # ----------------------------------------------------------
    # 時計
    # ----------------------------------------------------------
    def _tick(self) -> None:
        self.clock.config(text=datetime.now().strftime("%Y年%m月%d日  %H:%M:%S"))
        self.root.after(1000, self._tick)


# ============================================================
# エントリーポイント
# ============================================================
if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()
