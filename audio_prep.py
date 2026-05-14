# audio_prep.py - 音声準備自動化システム
"""
音声準備自動化システム
======================
Googleスプレッドシートの月次スケジュールを読み込み、
音声フォルダの自動生成・VOXファイルのリネーム・チェックシート生成を行う。

構成:
    Config            : config.json から設定を読み込む
    ExecutionLogger   : 実行ログを logs/ フォルダに永続化
    DiffReporter      : 前回実行との差分レポートを生成
    fetch_schedule()  : スプレッドシートからスケジュールを取得
    validate_schedule(): スケジュールの入力バリデーション
    find_templates()  : テンプレートフォルダを特定
    prepare()         : 音声フォルダを生成（ドライラン対応）
    prepare_all()     : 音声フォルダ生成 + GASチェックシート生成
"""
import csv, io, re, shutil, json, time, argparse
import urllib.request, urllib.error
from pathlib import Path
from datetime import datetime, date
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Union

# ============================================================
# 設定（config.json から読み込む）
# ============================================================

_CONFIG_PATH = Path(__file__).parent / "config.json"

def _load_config() -> dict:
    """config.json を読み込む。存在しない場合はエラーメッセージを出して終了。"""
    if not _CONFIG_PATH.exists():
        raise FileNotFoundError(
            f"設定ファイルが見つかりません: {_CONFIG_PATH}\n"
            f"  → config.example.json をコピーして config.json を作成し、各値を設定してください。"
        )
    with open(_CONFIG_PATH, encoding="utf-8") as f:
        return json.load(f)

_cfg = _load_config()

SPREADSHEET_ID         = _cfg["spreadsheet_id"]
SHEET_GID              = _cfg["sheet_gid"]
GAS_WEBAPP_URL         = _cfg["gas_webapp_url"]
TEMPLATE_DIR           = Path(_cfg["paths"]["template_dir"])
OUTPUT_DIR             = Path(_cfg["paths"]["output_dir"])
FETCH_RETRY_COUNT: int = _cfg["options"].get("fetch_retry_count", 3)
FETCH_RETRY_WAIT: float= _cfg["options"].get("fetch_retry_wait", 2.0)
GAS_TIMEOUT: int       = _cfg["options"].get("gas_timeout", 60)

REPORT_PATH            = Path(__file__).parent / "report.txt"
LOG_DIR                = Path(__file__).parent / "logs"
WEEKDAY_SUFFIX         = ["mon","tue","wed","thu","fri","sat","sun"]
DEFAULT_SECTION_MARKER = "デフォルトイベント一覧"
SPECIAL_SECTION_MARKER = "特設イベント"


# ============================================================
# ロガー（実行履歴を logs/ に永続化）
# ============================================================

class ExecutionLogger:
    """実行ログを logs/YYYYMMDD_HHMMSS_{mode}.log に保存する。

    report.txt（最新のみ参照用）と logs/（全履歴）の2系統で管理。
    """

    def __init__(self, mode: str) -> None:
        """
        Args:
            mode: "dryrun" / "execute" / "execute_special" など
        """
        self.mode       = mode
        self.started_at = datetime.now()
        self.lines: list[str] = []
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        ts             = self.started_at.strftime("%Y%m%d_%H%M%S")
        self.log_path  = LOG_DIR / f"{ts}_{mode}.log"
        self._write_header()

    def _write_header(self) -> None:
        mode_label = "【ドライラン】" if "dryrun" in self.mode else "【実行】"
        for line in [
            "=" * 60,
            f"  音声準備システム 実行ログ {mode_label}",
            f"  開始時刻: {self.started_at:%Y-%m-%d %H:%M:%S}",
            f"  設定ファイル: {_CONFIG_PATH}",
            "=" * 60,
        ]:
            self._append_raw(line)

    def info(self, msg: str)  -> None:
        """通常ログを記録する。"""
        self._append(f"[INFO]  {msg}")

    def ok(self, msg: str)    -> None:
        """成功ログを記録する。"""
        self._append(f"[OK]    {msg}")

    def skip(self, msg: str)  -> None:
        """スキップログを記録する。"""
        self._append(f"[SKIP]  {msg}")

    def warn(self, msg: str)  -> None:
        """警告ログを記録する。"""
        self._append(f"[WARN]  {msg}")

    def error(self, msg: str) -> None:
        """エラーログを記録する。"""
        self._append(f"[ERROR] {msg}")

    def _append(self, msg: str) -> None:
        ts   = datetime.now().strftime("%H:%M:%S")
        line = f"{ts}  {msg}"
        self._append_raw(line)

    def _append_raw(self, line: str) -> None:
        self.lines.append(line)
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(line + "\n")

    def finalize(self, ok_count: int, skip_count: int, ng_count: int) -> None:
        """実行完了サマリーをログファイルに書き込む。"""
        elapsed = (datetime.now() - self.started_at).seconds
        with open(self.log_path, "a", encoding="utf-8") as f:
            for line in [
                "",
                "=" * 60,
                "  完了サマリー",
                f"  準備済み : {ok_count} 件",
                f"  スキップ : {skip_count} 件",
                f"  要確認  : {ng_count} 件",
                f"  所要時間 : {elapsed} 秒",
                f"  終了時刻 : {datetime.now():%Y-%m-%d %H:%M:%S}",
                "=" * 60,
            ]:
                f.write(line + "\n")

    @staticmethod
    def list_logs() -> list[Path]:
        """過去のログファイル一覧を返す（新しい順）。"""
        if not LOG_DIR.exists():
            return []
        return sorted(LOG_DIR.glob("*.log"), reverse=True)

    @staticmethod
    def get_stats() -> dict:
        """過去ログから成功率・平均処理時間を集計する。

        Returns:
            total / ok / error / skip / avg_seconds をキーに持つ辞書。
        """
        logs   = ExecutionLogger.list_logs()
        total  = ok = errors = skip = 0
        times: list[int] = []
        for log in logs:
            text = log.read_text(encoding="utf-8", errors="ignore")
            ok    += len(re.findall(r'^\d{2}:\d{2}:\d{2}  \[OK\]', text, re.MULTILINE))
            errors+= len(re.findall(r'^\d{2}:\d{2}:\d{2}  \[ERROR\]', text, re.MULTILINE))
            skip  += len(re.findall(r'^\d{2}:\d{2}:\d{2}  \[SKIP\]', text, re.MULTILINE))
            m = re.search(r'所要時間 : (\d+) 秒', text)
            if m: times.append(int(m.group(1)))
        total = len(logs)
        return {
            "total":       total,
            "ok":          ok,
            "error":       errors,
            "skip":        skip,
            "avg_seconds": round(sum(times) / len(times), 1) if times else 0,
        }


# ============================================================
# 差分レポーター
# ============================================================

class DiffReporter:
    """前回実行との差分を記録・レポートする。

    実行前のフォルダ一覧を記録し、実行後と比較して追加・削除を報告する。
    """

    def __init__(self, output_dir: Path) -> None:
        self.output_dir = output_dir
        self.before: set[str] = set()
        self.after:  set[str] = set()

    def snapshot_before(self) -> None:
        """実行前のフォルダ一覧を記録する。"""
        if self.output_dir.exists():
            self.before = {f.name for f in self.output_dir.iterdir() if f.is_dir()}

    def snapshot_after(self) -> None:
        """実行後のフォルダ一覧を記録する。"""
        if self.output_dir.exists():
            self.after = {f.name for f in self.output_dir.iterdir() if f.is_dir()}

    def report(self) -> list[str]:
        """差分レポートを返す。

        Returns:
            差分を説明する文字列のリスト。
        """
        added   = self.after  - self.before
        removed = self.before - self.after
        lines   = []
        if added:
            lines.append(f"[差分] 追加: {len(added)} 件")
            for n in sorted(added):
                lines.append(f"  ＋ {n}")
        if removed:
            lines.append(f"[差分] 削除: {len(removed)} 件")
            for n in sorted(removed):
                lines.append(f"  － {n}")
        if not added and not removed:
            lines.append("[差分] 変更なし（前回と同一）")
        return lines


# ============================================================
# 入力バリデーション
# ============================================================

@dataclass
class ValidationResult:
    """バリデーション結果を保持するデータクラス。"""
    is_valid: bool = True
    errors:   list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def add_error(self, msg: str) -> None:
        self.is_valid = False
        self.errors.append(f"[バリデーションエラー] {msg}")

    def add_warning(self, msg: str) -> None:
        self.warnings.append(f"[警告] {msg}")


def validate_schedule(schedule: list[dict]) -> ValidationResult:
    """スケジュールの入力バリデーションを行う。

    チェック項目:
        - イベント名が空でないこと
        - 開始日が正しい日付形式であること
        - 終了日が開始日より後であること
        - 重複するイベント名がないこと
        - テンプレートフォルダが存在すること

    Args:
        schedule: fetch_schedule() の返り値。

    Returns:
        ValidationResult オブジェクト。
    """
    result = ValidationResult()
    seen_names: set[tuple] = set()

    for i, row in enumerate(schedule, 1):
        name  = row.get("sheet_name", "").strip()
        start = row.get("start_date", "")
        end   = row.get("end_date",   "")

        # 必須チェック
        if not name:
            result.add_error(f"行{i}: イベント名が空です")
            continue

        # 重複チェック（イベント名+開始日+終了日が完全一致する場合のみエラー）
        dup_key = (name, start, end)
        if dup_key in seen_names:
            result.add_error(f"行{i}: 同じイベント・日付の組み合わせが重複しています → '{name}'（{start}〜{end}）")
        seen_names.add(dup_key)

        # 日付形式チェック
        start_dt = _parse_date_strict(start)
        end_dt   = _parse_date_strict(end)

        if start and start_dt is None:
            result.add_error(f"'{name}': 開始日の形式が不正です → '{start}'（例: 5/7、5月7日）")
        if end and end_dt is None:
            result.add_error(f"'{name}': 終了日の形式が不正です → '{end}'（例: 5/9、5月9日）")

        # 開始日 ≦ 終了日チェック
        if start_dt and end_dt and start_dt > end_dt:
            result.add_error(f"'{name}': 終了日が開始日より前です → {start} > {end}")

        # 開始日がない場合は警告
        if not start:
            result.add_warning(f"'{name}': 開始日が未設定です")

    return result


def _parse_date_strict(val: str) -> Optional[date]:
    """厳密な日付パース。不正な場合は None を返す。

    対応形式:
        - "5/7"、"5月7日"、"2026/5/7"、"2026-5-7"
        - Googleスプレッドシートのシリアル値（整数）
    """
    if not val or str(val).strip() in ("", "なし", "TRUE", "FALSE", "true", "false"):
        return None
    s = str(val).strip()

    # シリアル値（Googleスプレッドシートの日付整数: 44927 = 2023/1/1基準）
    if re.match(r'^\d{5}$', s):
        try:
            serial = int(s)
            # Googleスプレッドシートのシリアル値を変換
            from datetime import timedelta
            base = date(1899, 12, 30)
            return base + timedelta(days=serial)
        except Exception:
            pass

    # YYYY/M/D または YYYY-M-D
    m = re.match(r'^(\d{4})[/\-](\d{1,2})[/\-](\d{1,2})$', s)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None

    # M/D
    m = re.match(r'^(\d{1,2})/(\d{1,2})$', s)
    if m:
        try:
            month, day = int(m.group(1)), int(m.group(2))
            year = _infer_year(month)
            return date(year, month, day)
        except ValueError:
            return None

    # M月D日
    m = re.match(r'^(\d{1,2})月(\d{1,2})日?$', s)
    if m:
        try:
            month, day = int(m.group(1)), int(m.group(2))
            year = _infer_year(month)
            return date(year, month, day)
        except ValueError:
            return None

    return None


def _infer_year(month: int) -> int:
    """月から年を推定する。年跨ぎ（12月→1月）を考慮する。"""
    now = datetime.now()
    # 現在月より3ヶ月以上前の月は翌年と判断
    if month < now.month - 2:
        return now.year + 1
    return now.year


# ============================================================
# ユーティリティ
# ============================================================

def get_output_dir() -> Path:
    """音声ファイル出力先ディレクトリのパスを返す。"""
    return OUTPUT_DIR


def create_output_dir() -> Path:
    """音声ファイル出力先ディレクトリを作成して返す。"""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    return OUTPUT_DIR


def to_date(val: Union[str, date, datetime, None]) -> Optional[date]:
    """日付値を datetime.date に変換する。文字列・datetimeオブジェクト両対応。

    Args:
        val: 日付文字列またはdatetime/dateオブジェクト。

    Returns:
        変換結果の date オブジェクト。変換不能な場合は None。
    """
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    return _parse_date_strict(str(val))


def to_mmdd(val: Union[str, date, datetime, None]) -> str:
    """日付値を "MMDD" 形式の文字列に変換する（例: "0507"）。"""
    d = to_date(val)
    return f"{d.month:02d}{d.day:02d}" if d else ""


def format_date_jp(val: Union[str, date, datetime, None]) -> str:
    """日付値を "M月D日" 形式の文字列に変換する（例: "5月7日"）。"""
    d = to_date(val)
    return f"{d.month}月{d.day}日" if d else ""


# ============================================================
# スプレッドシート読み込み
# ============================================================

def fetch_schedule() -> list[dict]:
    """スプレッドシートから今月のスケジュールを取得する。

    失敗時は FETCH_RETRY_COUNT 回リトライする。

    Returns:
        スケジュール辞書のリスト。各辞書は sheet_name, start_date, end_date を持つ。

    Raises:
        ConnectionError: リトライ上限を超えても取得できない場合。
    """
    url = (f"https://docs.google.com/spreadsheets/d/{SPREADSHEET_ID}"
           f"/export?format=csv&gid={SHEET_GID}")
    last_error: Optional[Exception] = None
    for attempt in range(1, FETCH_RETRY_COUNT + 1):
        try:
            with urllib.request.urlopen(url, timeout=15) as r:
                raw = r.read().decode("utf-8-sig")
            break
        except Exception as e:
            last_error = e
            if attempt < FETCH_RETRY_COUNT:
                time.sleep(FETCH_RETRY_WAIT)
    else:
        raise ConnectionError(
            f"スプレッドシート取得失敗（{FETCH_RETRY_COUNT}回試行）: {last_error}"
        )

    rows = list(csv.reader(io.StringIO(raw)))

    # ヘッダー行を探す
    header_idx = None
    for i, row in enumerate(rows):
        if "シート名" in row and "開始日" in row and "使用" in row:
            header_idx = i
            break
    if header_idx is None:
        raise ValueError("月次設定シートのヘッダー行が見つかりません。スプレッドシートの構成を確認してください。")

    header    = rows[header_idx]
    name_idxs = [j for j, h in enumerate(header) if h.strip() == "シート名"]
    col_name  = name_idxs[0]
    col_start = col_name + 1
    col_end   = col_name + 2
    col_use   = col_name + 3

    def safe_get(row: list, idx: int) -> str:
        return row[idx].strip() if 0 <= idx < len(row) else ""

    result: list[dict] = []
    seen:   set[tuple] = set()

    for row in rows[header_idx + 1:]:
        if not row or not any(row): continue
        if any(DEFAULT_SECTION_MARKER in str(c) for c in row): break
        if any(SPECIAL_SECTION_MARKER in str(c) for c in row): break

        name  = safe_get(row, col_name)
        start = safe_get(row, col_start)
        end   = safe_get(row, col_end)
        use   = safe_get(row, col_use)
        if not name: continue
        if use.upper() not in ("TRUE", "ON"): continue

        key = (name, start, end)
        if key in seen: continue
        seen.add(key)
        result.append({"sheet_name": name, "start_date": start, "end_date": end})

    return result


# ============================================================
# GAS呼び出し
# ============================================================

def call_gas(action: str = "generate", progress_cb: Optional[Callable] = None) -> dict:
    """GAS WebApp を呼び出す。

    Args:
        action:      "generate" / "generateSpecial" / "shift" / "getSpecial" / "ping"
        progress_cb: 進捗コールバック関数。

    Returns:
        GASからのJSONレスポンス辞書。status / message / errors を含む。
    """
    if not GAS_WEBAPP_URL:
        return {"status": "skip", "message": "GAS_WEBAPP_URL未設定のためスキップ"}
    if progress_cb:
        progress_cb("チェックシート生成中...")
    data = json.dumps({"action": action}).encode("utf-8")
    req  = urllib.request.Request(
        GAS_WEBAPP_URL, data=data,
        headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=GAS_TIMEOUT) as r:
            body = r.read().decode("utf-8")
            try:
                return json.loads(body)
            except json.JSONDecodeError:
                return {"status": "error", "message": f"GASレスポンスのJSON解析失敗: {body[:200]}"}
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")[:200]
        return {"status": "error", "message": f"HTTP {e.code} {e.reason}: {detail}"}
    except urllib.error.URLError as e:
        return {"status": "error", "message": f"GAS接続失敗（URL/ネットワークエラー）: {e.reason}"}
    except TimeoutError:
        return {"status": "error", "message": f"GASタイムアウト（{GAS_TIMEOUT}秒）。スプレッドシートを直接確認してください。"}
    except Exception as e:
        return {"status": "error", "message": f"GAS呼び出し予期せぬエラー: {type(e).__name__}: {e}"}


def check_gas_connection() -> bool:
    """GAS WebApp との疎通を確認する。

    Returns:
        接続できれば True、失敗すれば False。
    """
    if not GAS_WEBAPP_URL: return False
    try:
        return call_gas("ping").get("status") == "ok"
    except Exception:
        return False


# ============================================================
# テンプレートフォルダ特定
# ============================================================

# イベント名 → テンプレートフォルダの検索キーワードのマッピング
# 月次設定のイベント名とフォルダ名が異なる場合にここで対応させる
TEMPLATE_KEYWORD_MAP: dict[str, str] = {
    "CAMPAIGN_A":               "TEMPLATE_CAMPAIGN_C",
    "CAMPAIGN_A_2":       "TEMPLATE_CAMPAIGN_C",
    "CAMPAIGN_B":                      "TEMPLATE_CAMPAIGN_B",
    "CAMPAIGN_B_2":              "TEMPLATE_CAMPAIGN_B",
    "CAMPAIGN_C":         "TEMPLATE_CAMPAIGN_C",
    "CAMPAIGN_C_2": "TEMPLATE_CAMPAIGN_C",
    "CAMPAIGN_D":          "TEMPLATE_CAMPAIGN_D",
    "SERVICE_DAY":                        "SERVICE_DAY",
    "CAMPAIGN_E":                       "CAMPAIGN_E_TEMPLATE",
}


def find_templates(sheet_name: str, row: dict) -> tuple[list, str]:
    """テンプレートフォルダを特定する。

    TEMPLATE_KEYWORD_MAP でイベント名→検索キーワードを解決し、
    テンプレートフォルダ名にキーワードが含まれるものをマッチ。
    マッピングにないイベント名はイベント名そのものをキーワードとして使用。

    Args:
        sheet_name: 月次設定のイベント名。
        row:        スケジュール辞書。

    Returns:
        ([(フォルダPath, "開始"/"終了"), ...], メッセージ文字列) のタプル。
    """
    if not TEMPLATE_DIR.exists():
        return [], (
            f"テンプレートフォルダが見つかりません: {TEMPLATE_DIR}\n"
            f"  → ネットワークドライブ（Z:\\）が接続されているか確認してください。"
        )

    # マッピングからキーワードを取得（なければイベント名をそのまま使う）
    keyword = TEMPLATE_KEYWORD_MAP.get(sheet_name, sheet_name)

    found: list[tuple[Path, str]] = []
    for folder in TEMPLATE_DIR.iterdir():
        if not folder.is_dir(): continue
        fname = folder.name
        if keyword not in fname: continue
        tail  = fname.rstrip()
        if tail.endswith("開始"):
            found.append((folder, "開始"))
        elif tail.endswith("終了"):
            found.append((folder, "終了"))
        else:
            found.append((folder, "開始"))

    if not found:
        available = [f.name for f in TEMPLATE_DIR.iterdir() if f.is_dir()][:5]
        hint = "、".join(available) + ("..." if len(available) >= 5 else "")
        return [], (
            f"テンプレートなし: イベント名='{sheet_name}' キーワード='{keyword}'\n"
            f"  → TEMPLATE_KEYWORD_MAP の設定またはテンプレートフォルダ名を確認してください。\n"
            f"  → テンプレートフォルダ内の例: {hint}"
        )
    return found, str([f.name for f, _ in found])


# ============================================================
# VOXファイル 曜日リネーム
# ============================================================

def extract_code_and_suffix(filename: str) -> tuple[str, Optional[str]]:
    """VOXファイル名からコード部分と曜日サフィックスを分離する。

    Args:
        filename: VOXファイル名（例: "ABC123-mon.vox"）。

    Returns:
        (コード, 曜日サフィックス) のタプル。サフィックスなしの場合は (コード, None)。
    """
    stem = Path(filename).stem
    m    = re.match(r'^(.+?)-(mon|tue|wed|thu|fri|sat|sun)$', stem, re.IGNORECASE)
    if m: return m.group(1), m.group(2).lower()
    return stem, None


def rename_vox_files(dest_folder: Path, start_date_val: Union[str, date, datetime, None], log: list) -> None:
    """VOXファイルの曜日サフィックスを開始日の曜日に合わせてリネームする。

    Args:
        dest_folder:    コピー済みの音声フォルダ。
        start_date_val: イベント開始日（文字列またはdateオブジェクト）。
        log:            ログ文字列を追記するリスト。
    """
    start_dt = to_date(start_date_val)
    if start_dt is None:
        log.append("       [曜日リネームスキップ] 日付不明")
        return
    bat_folders = [f for f in dest_folder.iterdir() if f.is_dir()]
    if not bat_folders: return
    for bat_folder in bat_folders:
        vox_files     = sorted(bat_folder.glob("*.vox"))
        weekday_files = [f for f in vox_files if extract_code_and_suffix(f.name)[1] is not None]
        if not weekday_files: continue
        groups: dict[str, list[Path]] = {}
        for f in weekday_files:
            code, _ = extract_code_and_suffix(f.name)
            groups.setdefault(code, []).append(f)
        start_weekday = start_dt.weekday()
        for code, files in groups.items():
            existing = {extract_code_and_suffix(f.name)[1] for f in files}
            if existing == set(WEEKDAY_SUFFIX):
                log.append(f"       [曜日リネームスキップ] {code}: 全曜日揃い")
                continue
            files_sorted = sorted(files, key=lambda f: (
                WEEKDAY_SUFFIX.index(extract_code_and_suffix(f.name)[1])
                if extract_code_and_suffix(f.name)[1] in WEEKDAY_SUFFIX else -1
            ))
            tmp_paths = []
            for src_file in files_sorted:
                tmp_path = bat_folder / (src_file.stem + "_tmp.vox")
                src_file.rename(tmp_path)
                tmp_paths.append(tmp_path)
            for i, tmp_file in enumerate(tmp_paths):
                new_day  = WEEKDAY_SUFFIX[(start_weekday + i) % 7]
                new_name = f"{code}-{new_day}.vox"
                new_path = bat_folder / new_name
                if new_path.exists(): new_path.unlink()
                tmp_file.rename(new_path)
                log.append(f"       [リネーム] {tmp_file.stem.replace('_tmp','')}.vox → {new_name}")


# ============================================================
# 音声構成.txt 生成
# ============================================================

def generate_audio_composition(dest_folder: Path, log: list) -> None:
    """フォルダ内のVOXファイル構成をまとめた音声構成.txtを生成する。

    Args:
        dest_folder: 対象の音声フォルダ。
        log:         ログ文字列を追記するリスト。
    """
    existing_txt     = dest_folder / "音声構成.txt"
    existing_content = existing_txt.read_text(encoding="utf-8") if existing_txt.exists() else ""
    bat_folders      = [f for f in dest_folder.iterdir() if f.is_dir()]
    vox_list: list[str] = []
    for bat in bat_folders:
        for vox in sorted(bat.glob("*.vox")):
            vox_list.append(f"  [{bat.name}] {vox.name}")
    lines = [
        f"■ 音声構成  （自動生成: {datetime.now():%Y-%m-%d %H:%M}）",
        f"フォルダ: {dest_folder.name}", "",
        "■■ VOXファイル一覧",
    ]
    lines.extend(vox_list if vox_list else ["  （ファイルなし）"])
    if existing_content:
        lines += ["", "■■ 音声内容（テンプレートより）", existing_content.strip()]
    existing_txt.write_text("\n".join(lines), encoding="utf-8")
    log.append(f"       [音声構成.txt] 生成（VOX {len(vox_list)}件）")


# ============================================================
# メイン処理（常設イベント）
# ============================================================

def prepare(dry_run: bool = False, progress_cb: Optional[Callable] = None) -> tuple[list, list, list]:
    """音声フォルダの準備処理を実行する（常設イベント）。

    スプレッドシートからスケジュールを読み込み、テンプレートフォルダを
    コピーして音声フォルダを生成する。実行ログは logs/ に保存される。

    Args:
        dry_run:     True の場合はフォルダ生成を行わず確認のみ。
        progress_cb: 進捗メッセージを受け取るコールバック関数。

    Returns:
        (ok_log, ng_log, skip_log) のタプル。
    """
    mode    = "dryrun" if dry_run else "execute"
    logger  = ExecutionLogger(mode)
    differ  = DiffReporter(OUTPUT_DIR)
    out_dir = create_output_dir() if not dry_run else get_output_dir()

    if not dry_run:
        differ.snapshot_before()

    if progress_cb: progress_cb("スプレッドシートを読み込み中...")
    logger.info(f"出力先: {out_dir}")
    logger.info(f"テンプレート: {TEMPLATE_DIR}")

    schedule = fetch_schedule()
    logger.info(f"スケジュール取得完了: {len(schedule)} 件")

    # バリデーション
    validation = validate_schedule(schedule)
    if not validation.is_valid:
        for err in validation.errors:
            logger.error(err)
        raise ValueError(
            "スケジュールにエラーがあります。月次設定を確認してください。\n" +
            "\n".join(validation.errors)
        )
    for warn in validation.warnings:
        logger.warn(warn)

    ok_log, ng_log, skip_log = [], [], []
    generated_folders: set[str] = set()  # 重複排除用

    for row in schedule:
        name = row["sheet_name"]
        found, msg = find_templates(name, row)
        if not found:
            skip_log.append(f"[SKIP] {name} → {msg}")
            logger.skip(f"{name} → {msg}")
            continue

        for tmpl_folder, kind in found:
            date_val = row["start_date"] if kind == "開始" else row["end_date"]
            # 日付が空の場合は開始日にフォールバック
            if not date_val:
                date_val = row["start_date"]
            mmdd     = to_mmdd(date_val)
            orig     = tmpl_folder.name

            # フォルダ名先頭のMMDD部分を今月の日付に置換
            if mmdd and re.match(r'^\d{4}', orig):
                new_name = re.sub(r'^\d{4}', mmdd, orig)
            else:
                new_name = orig

            # 重複フォルダのスキップ
            if new_name in generated_folders:
                skip_log.append(f"[SKIP] {new_name} → 同名フォルダ生成済みのためスキップ（イベント: {name}）")
                logger.skip(f"{new_name} → 重複スキップ")
                continue
            generated_folders.add(new_name)

            dest = out_dir / new_name

            if not dry_run:
                if dest.exists(): shutil.rmtree(dest)
                shutil.copytree(tmpl_folder, dest)

            ok_log.append(f"[OK]   {new_name}")
            ok_log.append(f"       元テンプレート: {orig}")
            ok_log.append(f"       期間: {row['start_date']} 〜 {row['end_date']}")
            logger.ok(f"{new_name}  ({row['start_date']} 〜 {row['end_date']})")

            if not dry_run:
                if progress_cb: progress_cb(f"処理中: {new_name}")
                rename_vox_files(dest, date_val, ok_log)
                generate_audio_composition(dest, ok_log)

    # 差分レポート
    if not dry_run:
        differ.snapshot_after()
        diff_lines = differ.report()
        for line in diff_lines:
            ok_log.append(line)
            logger.info(line)

    mode_label = "【ドライラン】" if dry_run else ""
    ok_count   = len([l for l in ok_log if l.startswith("[OK]")])

    # report.txt: 最新実行の参照用（上書き）
    with open(REPORT_PATH, "w", encoding="utf-8") as f:
        f.write(f"=== 音声準備レポート {mode_label}{datetime.now():%Y-%m-%d %H:%M} ===\n")
        f.write(f"出力先: {out_dir}\n")
        f.write(f"準備済み: {ok_count}件  スキップ: {len(skip_log)}件  要確認: {len(ng_log)}件\n\n")
        if ok_log:
            f.write("--- 準備済み ---\n")
            for l in ok_log: f.write(l + "\n")
        if skip_log:
            f.write("\n--- スキップ ---\n")
            for l in skip_log: f.write(l + "\n")
        if ng_log:
            f.write("\n--- 要確認 ---\n")
            for l in ng_log: f.write(l + "\n")

    if ng_log:
        for l in ng_log: logger.warn(l)
    logger.finalize(ok_count, len(skip_log), len(ng_log))

    return ok_log, ng_log, skip_log


# ============================================================
# 特設イベント（空フォルダ生成）
# ============================================================

def fetch_special_schedule() -> list[dict]:
    """GASから特設イベントスケジュールを取得する。

    Returns:
        特設イベント辞書のリスト。

    Raises:
        ConnectionError: GAS呼び出しに失敗した場合。
    """
    result = call_gas("getSpecial")
    if result.get("status") == "error":
        raise ConnectionError(f"特設スケジュール取得失敗: {result.get('message')}")
    return result.get("data", [])


def create_special_folders(dry_run: bool = False, progress_cb: Optional[Callable] = None) -> tuple[list, list, list]:
    """特設イベント用の空フォルダを生成する。

    テンプレートはコピーせず、フォルダ名だけ作成する。
    フォルダ名 = MMDD【時間】{イベント名}_開始 / _終了

    Args:
        dry_run:     True の場合はフォルダ生成を行わず確認のみ。
        progress_cb: 進捗コールバック関数。

    Returns:
        (ok_log, ng_log, skip_log) のタプル。
    """
    logger  = ExecutionLogger("dryrun_special" if dry_run else "execute_special")
    out_dir = create_output_dir() if not dry_run else get_output_dir()

    if progress_cb: progress_cb("特設スケジュールを取得中...")

    try:
        special = fetch_special_schedule()
    except ConnectionError as e:
        logger.error(str(e))
        return [], [f"[ERROR] {e}"], []

    logger.info(f"特設イベント: {len(special)} 件")
    ok_log, ng_log, skip_log = [], [], []

    for row in special:
        name  = row.get("name", "").strip()
        start = row.get("startDate", "")
        end   = row.get("endDate",   "")
        note  = row.get("note",      "")
        if not name: continue

        # 時間を備考から抽出
        time_str = "時間未定"
        if note:
            m = re.search(r'(\d{1,2}時)', note)
            if m: time_str = m.group(1)

        mmdd_start = to_mmdd(start)
        mmdd_end   = to_mmdd(end)

        for kind, mmdd in [("開始", mmdd_start), ("終了", mmdd_end)]:
            if not mmdd:
                skip_log.append(f"[SKIP] 【特設】{name}_{kind} → 日付未設定")
                logger.skip(f"【特設】{name}_{kind} → 日付未設定")
                continue

            folder_name = f"{mmdd}【{time_str}】{name}_{kind}"
            dest        = out_dir / folder_name

            if not dry_run:
                dest.mkdir(parents=True, exist_ok=True)
                readme = dest / "README.txt"
                readme.write_text(
                    f"【特設イベント】{name}\n"
                    f"期間: {start} 〜 {end}\n"
                    f"備考: {note}\n"
                    f"※このフォルダは特設イベント用です。音声ファイルを手動で配置してください。\n"
                    f"生成日時: {datetime.now():%Y-%m-%d %H:%M:%S}\n",
                    encoding="utf-8"
                )

            ok_log.append(f"[OK]   {folder_name}  ※特設（空フォルダ）")
            ok_log.append(f"       イベント: {name}  期間: {start} 〜 {end}")
            if note: ok_log.append(f"       備考: {note}")
            logger.ok(f"{folder_name}（特設空フォルダ）")

            if progress_cb: progress_cb(f"特設フォルダ作成: {folder_name}")

    logger.finalize(
        len([l for l in ok_log if l.startswith("[OK]")]),
        len(skip_log), len(ng_log)
    )
    return ok_log, ng_log, skip_log


# ============================================================
# 統合実行
# ============================================================

def prepare_all(dry_run: bool = False, do_checksheet: bool = True, progress_cb: Optional[Callable] = None) -> tuple[list, list, list, dict]:
    """音声フォルダ生成・特設フォルダ生成・GASチェックシート生成をまとめて実行する。

    Args:
        dry_run:       True の場合はフォルダ生成を行わず確認のみ。
        do_checksheet: True の場合はGASでチェックシートを生成する。
        progress_cb:   進捗コールバック関数。

    Returns:
        (ok_log, ng_log, skip_log, gas_result) のタプル。
    """
    # 常設イベント
    ok_log, ng_log, skip_log = prepare(dry_run=dry_run, progress_cb=progress_cb)

    # 特設イベント
    if progress_cb: progress_cb("特設イベントを処理中...")
    sp_ok, sp_ng, sp_skip = create_special_folders(dry_run=dry_run, progress_cb=progress_cb)
    ok_log   += sp_ok
    ng_log   += sp_ng
    skip_log += sp_skip

    # GASチェックシート生成
    gas_result = {"status": "skip", "message": "ドライランのためスキップ"}
    if not dry_run and do_checksheet:
        # 常設
        gas_result = call_gas("generate", progress_cb=progress_cb)
        msg = gas_result.get("message", "")
        if gas_result.get("status") in ("ok", "partial"):
            ok_log.append(f"[チェックシート（常設）] {msg}")
        elif gas_result.get("status") == "skip":
            skip_log.append(f"[チェックシートスキップ] {msg}")
        else:
            ng_log.append(f"[チェックシートエラー] {msg}")
            for err in gas_result.get("errors", []): ng_log.append(f"  {err}")

        # 特設
        sp_gas = call_gas("generateSpecial", progress_cb=progress_cb)
        sp_msg = sp_gas.get("message", "")
        if sp_gas.get("status") in ("ok", "partial"):
            ok_log.append(f"[チェックシート（特設）] {sp_msg}")
        elif sp_gas.get("status") == "skip":
            skip_log.append(f"[特設チェックシートスキップ] {sp_msg}")
        else:
            ng_log.append(f"[特設チェックシートエラー] {sp_msg}")

    return ok_log, ng_log, skip_log, gas_result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="音声準備自動化システム")
    parser.add_argument("--dry-run",  action="store_true", help="ドライラン（フォルダ生成なし）")
    parser.add_argument("--stats",    action="store_true", help="過去の実行統計を表示")
    parser.add_argument("--validate", action="store_true", help="スケジュールのバリデーションのみ実行")
    args = parser.parse_args()

    if args.stats:
        stats = ExecutionLogger.get_stats()
        print(f"\n=== 実行統計 ===")
        print(f"  総実行数    : {stats['total']} 回")
        print(f"  成功件数    : {stats['ok']} 件")
        print(f"  エラー件数  : {stats['error']} 件")
        print(f"  スキップ件数: {stats['skip']} 件")
        print(f"  平均処理時間: {stats['avg_seconds']} 秒")
    elif args.validate:
        print("スケジュールを検証中...")
        sched = fetch_schedule()
        result = validate_schedule(sched)
        if result.is_valid:
            print(f"✅ バリデーション OK（{len(sched)} 件）")
        else:
            print("❌ エラーがあります:")
            for e in result.errors: print(f"  {e}")
        for w in result.warnings: print(f"  {w}")
    else:
        print(f"{'[ドライラン] ' if args.dry_run else ''}音声準備を開始します...\n")
        try:
            ok, ng, skip = prepare(dry_run=args.dry_run, progress_cb=print)
            ok_count = len([l for l in ok if l.startswith("[OK]")])
            print(f"\n完了: {ok_count}件  スキップ: {len(skip)}件  要確認: {len(ng)}件")
            for l in skip: print(l)
            for l in ng:   print(l)
        except Exception as e:
            import traceback; traceback.print_exc()
