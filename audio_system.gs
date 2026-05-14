// audio_system.gs - 音声準備システム GAS
// ============================================================
// 設定
// ============================================================
const CONFIG = {
  SCHEDULE_SHEET:          '月次設定',
  SHEET_PATTERN:           /^【(\d+)月】(.+)$/,
  SPECIAL_SHEET_PREFIX:    '【特設】',
  DEFAULT_SECTION_MARKER:  'デフォルトイベント一覧',
  SPECIAL_SECTION_MARKER:  '特設イベント表',

  // 今月レーン列番号
  THIS: { NAME: 2, START: 3, END: 4, USE: 5, GEN: 6 },
  // 来月レーン列番号
  NEXT: { NAME: 7, START: 8, END: 9, USE: 10, GEN: 11 },

  HEADER_ROW:    6,
  DATA_START:    7,

  // 特設イベント表の列番号
  SP: { NAME: 2, START: 3, END: 4, TEMPLATE: 5, USE: 6, NOTE: 7 },

  // イベント種別ごとの色
  EVENT_COLORS: {
    'SERVICE_A':  '#CCE8FF',
    '5789':    '#D7F5D7',
    'SETTLEMENT_ALL':  '#D7F5D7',
    'CAMPAIGN_C_PREFIX': '#FFE8CC',
    'PREPAID':  '#FFD7D7',
    '金土':    '#FFFACC',
    'SERVICE_DAY':  '#E8D7FF',
    'プラチナ':'#FFD7F0',
    '新生活':  '#D7FFFA',
    '期間限定':'#E8E8E8',
  },
  OFF_COLOR:    '#F0F0F0',
  OFF_TEXT:     '#AAAAAA',

  // コピー元対応表（月次設定のイベント名 → テンプレートシートのキーワード）
  SOURCE_MAP: {
    'CAMPAIGN_A':               'CAMPAIGN_A_AUDIO',
    'CAMPAIGN_A_2':       'SERVICE_A及び銀振限定決済CP番組音声',
    'CAMPAIGN_B':                      'CAMPAIGN_B',
    'CAMPAIGN_B_2':              'CAMPAIGN_B',
    'CAMPAIGN_C':         'CAMPAIGN_C',
    'CAMPAIGN_C_2': 'CAMPAIGN_C',
    'CAMPAIGN_D':          'CAMPAIGN_D',
    'CAMPAIGN_E':                      'CAMPAIGN_E',
    'SERVICE_DAY':                        'SERVICE_DAY',
    'プラチナSM 戻し':               'プラチナSM',
    '新生活イベント 開始':            '新生活イベント',
    '新生活イベント 戻し':            '新生活イベント',
    'カテゴリマルチPF終了':           'カテゴリマルチPF',
    '期間限定イベント 開始':          '期間限定イベント',
    '期間限定イベント 戻し':          '期間限定イベント',
  },

  // 5789系の注記が必要なシート
  NEEDS_NOTE: ['CAMPAIGN_A', 'CAMPAIGN_A_2'],

  // デフォルト番組リスト（常時流れる音声）
  // これ以外の番組は特設表に分類される
  DEFAULT_PROGRAMS: ['浜松MAX', 'TKZ', '清楚', 'プラチナE-CLUB', 'プラチナＥ-CLUB'],
  // 全番組共通音声の音声番号プレフィックス
  ALL_PROGRAM_VOICE: ['2207', '2875'],
  // 全番組表記に置き換える番組名
  ALL_PROGRAM_NAMES: ['浜松MAX'],
  // 表示名マッピング（検知キーワード → 表示名）
  PROGRAM_DISPLAY_MAP: {
    'TKZ':    'ZERO６番組',
    '清楚':   'ZERO６番組',
    '浜松MAX': '全番組',
  },
};

// 日付セル対応表（シートベース名 → [[セル, C/D列], ...]）
const DATE_CELLS = {
  'CAMPAIGN_A_AUDIO':                    [['B3','C']],
  'CAMPAIGN_A2_AUDIO': [['D6','C']],
  'CAMPAIGN_D':                      [['B5','C']],
  'CAMPAIGN_C':                     [['D6','C']],
  'CAMPAIGN_C_2':           [['D6','C']],
  '新生活イベント\u3000開始':                  [['B6','C']],
  'プラチナSM\u3000戻し':                      [['C6','C']],
  'SERVICE_DAY':                                    [['S6','C'],['E7','C'],['S8','D']],
  'CAMPAIGN_E':                                  [['V8','C'],['V10','D']],
};

// ============================================================
// メニュー
// ============================================================
function onOpen() {
  SpreadsheetApp.getUi()
    .createMenu('🎵 音声チェック管理')
    .addItem('来月のチェックシートを作成', 'generateNextSheets')
    .addItem('🔴 特設シートを作成', 'generateSpecialSheets')
    .addItem('常設＋特設まとめて作成', 'generateAllSheets')
    .addSeparator()
    .addItem('☑ F列チェックのシートを生成', 'generateCheckedSheets')
    .addSeparator()
    .addItem('スケジュールを整形（ソート＋色分け）', 'formatSchedule')
    .addSeparator()
    .addItem('月を切り替える（今月→来月にシフト）', 'shiftMonths')
    .addItem('今月の日付を更新', 'updateDates')
    .addSeparator()
    .addItem('月次設定を初期化', 'initSheet')
    .addItem('📋 通常音声一覧を更新', 'updateVoiceList')
    .addItem('📊 カレンダーを更新', 'updateCalendar')
    .addItem('🐛 特設デバッグ', 'debugSpecial')
    .addItem('🐛 F列デバッグ', 'debugFCol')
    .addToUi();
}

// ============================================================
// ユーティリティ
// ============================================================

/** 日付値を "M月D日" 形式に変換 */
function fmtDate(val) {
  if (!val) return '';
  if (val instanceof Date) return `${val.getMonth()+1}月${val.getDate()}日`;
  const s = String(val).trim();
  if (!s || s === 'なし' || s === 'TRUE' || s === 'FALSE') return '';
  const m = s.match(/(\d+)[\/月](\d+)/);
  return m ? `${parseInt(m[1])}月${parseInt(m[2])}日` : s;
}

/** 月次設定シートのスケジュール行を読み込む */
function readLane(sheet, lane) {
  const data   = sheet.getDataRange().getValues();
  const result = [];
  for (let i = CONFIG.DATA_START - 1; i < data.length; i++) {
    const row    = data[i];
    const rowStr = row.slice(0, 11).join(' ');
    // デフォルト一覧・特設セクションに到達したら終了
    if (rowStr.includes(CONFIG.DEFAULT_SECTION_MARKER)) break;
    if (rowStr.includes(CONFIG.SPECIAL_SECTION_MARKER)) break;

    const name = String(row[lane.NAME - 1] || '').trim();
    if (!name) continue;

    const use = row[lane.USE - 1];
    const isOn = (use === true || String(use).toUpperCase() === 'ON' || String(use).toUpperCase() === 'TRUE');
    if (!isOn) continue;

    result.push({
      name,
      start:    fmtDate(row[lane.START - 1]),
      end:      fmtDate(row[lane.END   - 1]),
    });
  }
  return result;
}

/** 特設イベント表を読み込む */
function readSpecial(sheet) {
  const data   = sheet.getDataRange().getValues();
  const result = [];
  let   inSp   = false;

  for (let i = 0; i < data.length; i++) {
    const row    = data[i];
    const rowStr = row.slice(0, 11).join(' ');
    if (rowStr.includes(CONFIG.SPECIAL_SECTION_MARKER) && !inSp) { inSp = true; continue; }
    if (inSp && rowStr.includes(CONFIG.DEFAULT_SECTION_MARKER)) break;
    if (!inSp) continue;

    const name = String(row[CONFIG.SP.NAME - 1] || '').trim();
    if (!name) continue;

    const use = row[CONFIG.SP.USE - 1];
    const isOn = (use === true || String(use).toUpperCase() === 'TRUE' || String(use).toUpperCase() === 'ON');
    if (!isOn) continue;

    result.push({
      name,
      start:    fmtDate(row[CONFIG.SP.START    - 1]),
      end:      fmtDate(row[CONFIG.SP.END      - 1]),
      template: String(row[CONFIG.SP.TEMPLATE  - 1] || '').trim(),
      note:     String(row[CONFIG.SP.NOTE      - 1] || '').trim(),
    });
  }
  return result;
}

/** イベント名から色を取得 */
function getColor(name) {
  for (const [key, color] of Object.entries(CONFIG.EVENT_COLORS)) {
    if (name.includes(key)) return color;
  }
  return '#FFFFFF';
}

/** コピー元シートを検索（最古の月を優先） */
function findSource(ss, eventName, targetMonth) {
  const keyword = CONFIG.SOURCE_MAP[eventName] || eventName;
  let best = null, bestMonth = Infinity;

  for (const s of ss.getSheets()) {
    const m = s.getName().match(CONFIG.SHEET_PATTERN);
    if (!m) continue;
    const month = parseInt(m[1]);
    const base  = m[2].trim();
    if (month >= targetMonth) continue;
    if (base === keyword || base.includes(keyword) || keyword.includes(base)) {
      if (month < bestMonth) { bestMonth = month; best = s; }
    }
  }
  return best;
}

/** シートに日付値を直接書き込む */
function writeDates(sheet, baseName, start, end) {
  const cells = DATE_CELLS[baseName];
  if (!cells) return;
  for (const [addr, col] of cells) {
    const val = (col === 'C') ? start : end;
    if (val) sheet.getRange(addr).setValue(val);
  }
}

/** シートの名前クリア */
function clearNames(sheet) {
  const NAME_RE = [
    /STAFF_NAME_1|STAFF_NAME_2|STAFF_NAME_3/,
    /^[^\n]{1,10}[\/／][^\n]{1,10}$/,
  ];
  const KEEP_RE = [/最終的に|記載例|確認し名前|役職者/];
  const range  = sheet.getDataRange();
  const values = range.getValues();
  let   changed = false;

  for (let r = 0; r < values.length; r++) {
    for (let c = 0; c < values[r].length; c++) {
      const val = String(values[r][c] || '');
      if (!val) continue;
      const isName = NAME_RE.some(p => p.test(val));
      const isKeep = KEEP_RE.some(p => p.test(val));
      if (isName && !isKeep) { values[r][c] = ''; changed = true; }
    }
  }
  if (changed) range.setValues(values);
}

/** 1枚のシートを生成する */
function createOneSheet(ss, eventName, row, targetMonth) {
  const sheetName = `【${targetMonth}月】${eventName}`;
  const existing  = ss.getSheetByName(sheetName);
  if (existing) return 'skipped';

  const src = findSource(ss, eventName, targetMonth);
  if (!src) throw new Error(`コピー元が見つかりません: ${eventName}`);

  const newSheet = src.copyTo(ss);
  newSheet.setName(sheetName);

  // 月次設定シートの直後に移動
  const schedIdx = ss.getSheetByName(CONFIG.SCHEDULE_SHEET).getIndex();
  ss.setActiveSheet(newSheet);
  ss.moveActiveSheet(schedIdx + 1);

  // 日付書き込み
  const baseName = src.getName().replace(/^【\d+月】/, '').trim();
  writeDates(newSheet, baseName, row.start, row.end);

  // 名前クリア
  clearNames(newSheet);

  // 5789系の注記
  if (CONFIG.NEEDS_NOTE.includes(eventName)) {
    newSheet.insertRowBefore(1);
    const cell = newSheet.getRange('A1');
    cell.setValue(`⚠️ このシートは「${src.getName()}」をコピー元としています。5789イベント用に内容が異なる箇所を確認・修正後この行を削除してください。`);
    cell.setBackground('#FFD700').setFontWeight('bold').setFontSize(10);
    try { newSheet.getRange('A1:Z1').merge(); } catch(e) {}
    newSheet.setRowHeight(1, 28);
  }

  return 'created';
}

// ============================================================
// チェックシート生成
// ============================================================

/** 来月レーンのONイベントを全件生成 */
function generateNextSheets() {
  const ss   = SpreadsheetApp.getActiveSpreadsheet();
  const ui   = SpreadsheetApp.getUi();
  const sch  = ss.getSheetByName(CONFIG.SCHEDULE_SHEET);
  if (!sch) { ui.alert('エラー', '月次設定シートが見つかりません', ui.ButtonSet.OK); return; }

  const rows = readLane(sch, CONFIG.NEXT);
  if (rows.length === 0) { ui.alert('情報', '来月レーンにONのイベントがありません', ui.ButtonSet.OK); return; }

  const targetMonth = parseInt(String(rows[0].start).match(/(\d+)月/)?.[1] || new Date().getMonth() + 2);

  const preview = rows.map(r => `・【${targetMonth}月】${r.name}（${r.start}〜${r.end || 'なし'}）`).join('\n');
  if (ui.alert('確認', `以下を生成します\n\n${preview}\n\nよろしいですか？`, ui.ButtonSet.YES_NO) !== ui.Button.YES) return;

  let created = 0, skipped = 0;
  const errors = [];
  for (const row of rows) {
    try {
      const res = createOneSheet(ss, row.name, row, targetMonth);
      if (res === 'created') created++; else skipped++;
    } catch(e) { errors.push(`${row.name}: ${e.message}`); }
  }

  let msg = `作成: ${created}件　スキップ: ${skipped}件`;
  if (errors.length) msg += `\n\nエラー:\n${errors.join('\n')}`;
  ui.alert('完了', msg, ui.ButtonSet.OK);
}

/** 特設イベントのシートを生成 */
function generateSpecialSheets() {
  const ss  = SpreadsheetApp.getActiveSpreadsheet();
  const ui  = SpreadsheetApp.getUi();
  const sch = ss.getSheetByName(CONFIG.SCHEDULE_SHEET);
  if (!sch) { ui.alert('エラー', '月次設定シートが見つかりません', ui.ButtonSet.OK); return; }

  const rows = readSpecial(sch);
  if (rows.length === 0) { ui.alert('情報', '特設イベント表にONのイベントがありません', ui.ButtonSet.OK); return; }

  const preview = rows.map(r => `・【特設】${r.name}（${r.start}〜${r.end || 'なし'}）テンプレ:${r.template || 'なし'}`).join('\n');
  if (ui.alert('確認', `以下を生成します\n\n${preview}\n\nよろしいですか？`, ui.ButtonSet.YES_NO) !== ui.Button.YES) return;

  let created = 0, skipped = 0;
  const errors = [];
  for (const row of rows) {
    try {
      const sheetName = `【特設】${row.name}`;
      if (ss.getSheetByName(sheetName)) { skipped++; continue; }

      // テンプレートからコピー
      const tmplName = row.template || '';
      const now      = new Date();
      const month    = parseInt(String(row.start).match(/(\d+)月/)?.[1] || now.getMonth() + 1);
      const src      = findSource(ss, tmplName, month + 1) || findSource(ss, tmplName, month + 2);
      if (!src) throw new Error(`テンプレートが見つかりません: ${tmplName}`);

      const newSheet = src.copyTo(ss);
      newSheet.setName(sheetName);
      const schedIdx = ss.getSheetByName(CONFIG.SCHEDULE_SHEET).getIndex();
      ss.setActiveSheet(newSheet);
      ss.moveActiveSheet(schedIdx + 1);

      // 日付書き込み
      const baseName = src.getName().replace(/^【\d+月】/, '').trim();
      writeDates(newSheet, baseName, row.start, row.end);
      clearNames(newSheet);

      // 特設バッジ
      newSheet.insertRowBefore(1);
      const badge = newSheet.getRange('A1');
      const note  = row.note ? `備考: ${row.note}　` : '';
      badge.setValue(`🔴【特設イベント】${row.name}　期間: ${row.start}〜${row.end || '未定'}　${note}※確認後この行を削除してください`);
      badge.setBackground('#FF6B35').setFontColor('#FFFFFF').setFontWeight('bold').setFontSize(10);
      try { newSheet.getRange('A1:Z1').merge(); } catch(e) {}
      newSheet.setRowHeight(1, 28);

      created++;
    } catch(e) { errors.push(`${row.name}: ${e.message}`); }
  }

  let msg = `作成: ${created}件　スキップ: ${skipped}件`;
  if (errors.length) msg += `\n\nエラー:\n${errors.join('\n')}`;
  ui.alert('完了', msg, ui.ButtonSet.OK);
}

/** 常設＋特設まとめて生成 */
function generateAllSheets() {
  generateNextSheets();
  generateSpecialSheets();
}

// ============================================================
// F列チェックによる個別生成
// ============================================================

/** F列にチェックが入っている今月イベントのシートを生成 */
function generateCheckedSheets() {
  const ss  = SpreadsheetApp.getActiveSpreadsheet();
  const ui  = SpreadsheetApp.getUi();
  const sch = ss.getSheetByName(CONFIG.SCHEDULE_SHEET);
  if (!sch) { ui.alert('エラー', '月次設定シートが見つかりません', ui.ButtonSet.OK); return; }

  const data    = sch.getDataRange().getValues();
  const targets = [];

  for (let i = CONFIG.DATA_START - 1; i < data.length; i++) {
    const row    = data[i];
    // A〜K列のみ判定（右側の列にマニュアル等が入っている場合を除外）
    const rowStr = row.slice(0, 11).join(' ');
    if (rowStr.includes(CONFIG.DEFAULT_SECTION_MARKER)) break;
    if (rowStr.includes(CONFIG.SPECIAL_SECTION_MARKER)) break;

    const genVal = row[CONFIG.THIS.GEN - 1];
    if (genVal !== true) continue;

    const name = String(row[CONFIG.THIS.NAME - 1] || '').trim();
    if (!name) continue;

    targets.push({
      name,
      start: fmtDate(row[CONFIG.THIS.START - 1]),
      end:   fmtDate(row[CONFIG.THIS.END   - 1]),
      rowIdx: i + 1,
    });
  }

  if (targets.length === 0) {
    ui.alert('情報', 'F列にチェックが入っているイベントがありません\n\n今月レーンのF列のチェックボックスをONにしてから実行してください', ui.ButtonSet.OK);
    return;
  }

  const now   = new Date();
  const month = parseInt(String(targets[0].start).match(/(\d+)月/)?.[1] || now.getMonth() + 1);

  const preview = targets.map(t => `・【${month}月】${t.name}（${t.start}〜${t.end || 'なし'}）`).join('\n');
  if (ui.alert('確認', `以下を生成します（既存シートは上書き）\n\n${preview}\n\nよろしいですか？`, ui.ButtonSet.YES_NO) !== ui.Button.YES) return;

  let created = 0;
  const errors = [];

  for (const target of targets) {
    try {
      const sheetName = `【${month}月】${target.name}`;
      // 既存シートは削除して上書き
      const existing = ss.getSheetByName(sheetName);
      if (existing) ss.deleteSheet(existing);

      const res = createOneSheet(ss, target.name, target, month);
      if (res === 'created') {
        created++;
        // チェックをOFFに戻す（データは消さない）
        sch.getRange(target.rowIdx, CONFIG.THIS.GEN).setValue(false);
      }
    } catch(e) {
      errors.push(`${target.name}: ${e.message}`);
    }
  }

  let msg = `生成完了: ${created}件`;
  if (errors.length) msg += `\n\nエラー:\n${errors.join('\n')}`;
  ui.alert('完了', msg, ui.ButtonSet.OK);
}

// ============================================================
// スケジュール整形（ソート＋色分け）
// データは絶対に消さない
// ============================================================
function formatSchedule() {
  const ss  = SpreadsheetApp.getActiveSpreadsheet();
  const ui  = SpreadsheetApp.getUi();
  const sch = ss.getSheetByName(CONFIG.SCHEDULE_SHEET);
  if (!sch) { ui.alert('エラー', '月次設定シートが見つかりません', ui.ButtonSet.OK); return; }

  _formatLane(sch, CONFIG.THIS);
  _formatLane(sch, CONFIG.NEXT);
  ui.alert('完了', 'スケジュールを整形しました', ui.ButtonSet.OK);
}

function _formatLane(sheet, lane) {
  // スケジュール範囲の終了行を特定（データを消さないため慎重に）
  const allData = sheet.getDataRange().getValues();
  const totalRows = allData.length;
  let endRow = totalRows;

  for (let i = CONFIG.DATA_START - 1; i < totalRows; i++) {
    const rowStr = allData[i].join(' ');
    if (rowStr.includes(CONFIG.DEFAULT_SECTION_MARKER) ||
        rowStr.includes(CONFIG.SPECIAL_SECTION_MARKER)) {
      endRow = i;
      break;
    }
  }

  const numRows = endRow - (CONFIG.DATA_START - 1);
  if (numRows <= 0) return;

  // 4列分（NAME, START, END, USE）のデータを取得
  const range  = sheet.getRange(CONFIG.DATA_START, lane.NAME, numRows, 4);
  const values = range.getValues();

  // データ行と空行を分離（空行は絶対に消さない）
  const dataRows  = [];
  const emptyRows = [];
  values.forEach((row, i) => {
    if (String(row[0] || '').trim()) {
      dataRows.push({ row, origIdx: i });
    } else {
      emptyRows.push({ row, origIdx: i });
    }
  });

  // 開始日でソート
  dataRows.sort((a, b) => {
    const da = _parseDate(String(a.row[1] || ''));
    const db = _parseDate(String(b.row[1] || ''));
    if (!da && !db) return 0;
    if (!da) return 1;
    if (!db) return -1;
    return da - db;
  });

  // ソート結果を書き戻し（データ行→空行の順）
  const sorted = [...dataRows, ...emptyRows].map(r => r.row);
  range.setValues(sorted);

  // 色分け（データを変更しない・背景色のみ変更）
  sorted.forEach((row, i) => {
    const name   = String(row[0] || '').trim();
    const useVal = row[3];
    const isOn   = (useVal === true || String(useVal).toUpperCase() === 'ON' ||
                    String(useVal).toUpperCase() === 'TRUE');
    const rowRange = sheet.getRange(CONFIG.DATA_START + i, lane.NAME, 1, 4);

    if (!name) {
      rowRange.setBackground('#FFFFFF').setFontColor('#000000');
    } else if (!isOn) {
      rowRange.setBackground(CONFIG.OFF_COLOR).setFontColor(CONFIG.OFF_TEXT);
    } else {
      rowRange.setBackground(getColor(name)).setFontColor('#000000');
    }
    sheet.setRowHeight(CONFIG.DATA_START + i, 20);
  });
}

function _parseDate(str) {
  if (!str || str === 'なし') return null;
  const m = str.match(/(\d+)[月\/](\d+)/);
  if (!m) return null;
  return new Date(2000, parseInt(m[1]) - 1, parseInt(m[2]));
}

// ============================================================
// 月シフト（来月→今月）
// ============================================================
function shiftMonths() {
  const ss  = SpreadsheetApp.getActiveSpreadsheet();
  const ui  = SpreadsheetApp.getUi();
  const sch = ss.getSheetByName(CONFIG.SCHEDULE_SHEET);
  if (!sch) { ui.alert('エラー', '月次設定シートが見つかりません', ui.ButtonSet.OK); return; }

  if (ui.alert('確認', '来月レーンの内容を今月レーンに移動します\nよろしいですか？', ui.ButtonSet.YES_NO) !== ui.Button.YES) return;

  const data = sch.getDataRange().getValues();
  let shifted = 0;

  for (let i = CONFIG.DATA_START - 1; i < data.length; i++) {
    const row    = data[i];
    const rowStr = row.slice(0, 11).join(' ');
    if (rowStr.includes(CONFIG.DEFAULT_SECTION_MARKER)) break;
    if (rowStr.includes(CONFIG.SPECIAL_SECTION_MARKER)) break;

    const nextName = String(row[CONFIG.NEXT.NAME - 1] || '').trim();
    if (!nextName) continue;

    const r = i + 1;
    sch.getRange(r, CONFIG.THIS.NAME).setValue(nextName);
    sch.getRange(r, CONFIG.THIS.START).setValue(row[CONFIG.NEXT.START - 1]);
    sch.getRange(r, CONFIG.THIS.END).setValue(row[CONFIG.NEXT.END   - 1]);
    sch.getRange(r, CONFIG.THIS.USE).setValue(row[CONFIG.NEXT.USE   - 1]);
    // 来月レーンをクリア
    sch.getRange(r, CONFIG.NEXT.NAME).setValue('');
    sch.getRange(r, CONFIG.NEXT.START).setValue('');
    sch.getRange(r, CONFIG.NEXT.END).setValue('');
    sch.getRange(r, CONFIG.NEXT.USE).setValue(false);
    shifted++;
  }

  // タイトル行を更新
  const now  = new Date();
  const thisM = now.getMonth() + 1;
  const nextM = thisM === 12 ? 1 : thisM + 1;
  try {
    sch.getRange(CONFIG.HEADER_ROW - 1, CONFIG.THIS.NAME, 1, 4).merge()
       .setValue(`▶ 今月（${thisM}月）— 参照用`);
    sch.getRange(CONFIG.HEADER_ROW - 1, CONFIG.NEXT.NAME, 1, 4).merge()
       .setValue(`▶ 来月（${nextM}月）← ここを編集`);
  } catch(e) {}

  // ダッシュボード自動更新
  try { updateVoiceList(); } catch(e) { Logger.log('音声一覧更新エラー: ' + e.message); }
  try { updateCalendar(); } catch(e) { Logger.log('カレンダー更新エラー: ' + e.message); }
  ui.alert('完了', `${shifted}件を今月レーンに移動しました\n来月レーンに次月の日付を入力してください`, ui.ButtonSet.OK);
}

// ============================================================
// 今月の日付を更新
// ============================================================
function updateDates() {
  const ss  = SpreadsheetApp.getActiveSpreadsheet();
  const ui  = SpreadsheetApp.getUi();
  const sch = ss.getSheetByName(CONFIG.SCHEDULE_SHEET);
  if (!sch) { ui.alert('エラー', '月次設定シートが見つかりません', ui.ButtonSet.OK); return; }

  const rows = readLane(sch, CONFIG.THIS);
  if (rows.length === 0) { ui.alert('情報', '今月レーンにONのイベントがありません', ui.ButtonSet.OK); return; }

  const now   = new Date();
  const month = parseInt(String(rows[0].start).match(/(\d+)月/)?.[1] || now.getMonth() + 1);

  const preview = rows.map(r => `・【${month}月】${r.name}（${r.start}〜${r.end || 'なし'}）`).join('\n');
  if (ui.alert('確認', `以下のシートの日付セルを更新します\n（記入内容はそのまま保持されます）\n\n${preview}\n\nよろしいですか？`, ui.ButtonSet.YES_NO) !== ui.Button.YES) return;

  let updated = 0, notFound = [];

  for (const row of rows) {
    const sheetName = `【${month}月】${row.name}`;
    const target    = ss.getSheetByName(sheetName);
    if (!target) { notFound.push(sheetName); continue; }
    const baseName = target.getName().replace(/^【\d+月】/, '').trim();
    writeDates(target, baseName, row.start, row.end);
    updated++;
  }

  let msg = `更新完了: ${updated}件`;
  if (notFound.length) msg += `\n\n存在しないシート（スキップ）:\n${notFound.join('\n')}`;
  // ダッシュボード自動更新
  try { updateVoiceList(); } catch(e) { Logger.log('音声一覧更新エラー: ' + e.message); }
  try { updateCalendar(); } catch(e) { Logger.log('カレンダー更新エラー: ' + e.message); }
  ui.alert('完了', msg, ui.ButtonSet.OK);
}

// ============================================================
// 月次設定初期化
// ============================================================
function initSheet() {
  const ss  = SpreadsheetApp.getActiveSpreadsheet();
  const ui  = SpreadsheetApp.getUi();
  const sch = ss.getSheetByName(CONFIG.SCHEDULE_SHEET);
  if (!sch) { ui.alert('エラー', '月次設定シートが見つかりません', ui.ButtonSet.OK); return; }

  const now   = new Date();
  const thisM = now.getMonth() + 1;
  const nextM = thisM === 12 ? 1 : thisM + 1;

  // タイトル行
  const titleThis = sch.getRange(CONFIG.HEADER_ROW - 1, CONFIG.THIS.NAME, 1, 5);
  try { titleThis.merge(); } catch(e) {}
  titleThis.setValue(`▶ 今月（${thisM}月）— 参照用`)
           .setBackground('#2E75B6').setFontColor('#FFFFFF').setFontWeight('bold').setFontSize(11);

  const titleNext = sch.getRange(CONFIG.HEADER_ROW - 1, CONFIG.NEXT.NAME, 1, 5);
  try { titleNext.merge(); } catch(e) {}
  titleNext.setValue(`▶ 来月（${nextM}月）← ここを編集`)
           .setBackground('#375623').setFontColor('#FFFFFF').setFontWeight('bold').setFontSize(11);

  // ヘッダー行
  const thisHdrs = ['シート名','開始日','終了日','使用','個別'];
  const nextHdrs = ['シート名','開始日','終了日','使用','個別'];
  thisHdrs.forEach((h, i) => {
    sch.getRange(CONFIG.HEADER_ROW, CONFIG.THIS.NAME + i)
       .setValue(h).setBackground('#2E75B6').setFontColor('#FFFFFF')
       .setFontWeight('bold').setHorizontalAlignment('center');
  });
  nextHdrs.forEach((h, i) => {
    sch.getRange(CONFIG.HEADER_ROW, CONFIG.NEXT.NAME + i)
       .setValue(h).setBackground('#375623').setFontColor('#FFFFFF')
       .setFontWeight('bold').setHorizontalAlignment('center');
  });

  // チェックボックス設定（USE列・GEN列）
  const lastRow = sch.getLastRow();
  if (lastRow >= CONFIG.DATA_START) {
    const n = lastRow - CONFIG.DATA_START + 1;
    const cb = SpreadsheetApp.newDataValidation().requireCheckbox().build();
    // 今月レーン
    sch.getRange(CONFIG.DATA_START, CONFIG.THIS.USE, n, 1).setDataValidation(cb);
    sch.getRange(CONFIG.DATA_START, CONFIG.THIS.GEN, n, 1).setDataValidation(cb);
    // 来月レーン
    sch.getRange(CONFIG.DATA_START, CONFIG.NEXT.USE, n, 1).setDataValidation(cb);
    sch.getRange(CONFIG.DATA_START, CONFIG.NEXT.GEN, n, 1).setDataValidation(cb);

    // ON/OFF テキスト → TRUE/FALSE に変換
    const thisUse = sch.getRange(CONFIG.DATA_START, CONFIG.THIS.USE, n, 1).getValues();
    const nextUse = sch.getRange(CONFIG.DATA_START, CONFIG.NEXT.USE, n, 1).getValues();
    thisUse.forEach((r,i) => { const v=String(r[0]).toUpperCase(); if(v==='ON')thisUse[i][0]=true; else if(v==='OFF'||v==='')thisUse[i][0]=false; });
    nextUse.forEach((r,i) => { const v=String(r[0]).toUpperCase(); if(v==='ON')nextUse[i][0]=true; else if(v==='OFF'||v==='')nextUse[i][0]=false; });
    sch.getRange(CONFIG.DATA_START, CONFIG.THIS.USE, n, 1).setValues(thisUse);
    sch.getRange(CONFIG.DATA_START, CONFIG.NEXT.USE, n, 1).setValues(nextUse);
  }

  // 列幅
  sch.setColumnWidth(CONFIG.THIS.NAME,  200);
  sch.setColumnWidth(CONFIG.THIS.START,  90);
  sch.setColumnWidth(CONFIG.THIS.END,    90);
  sch.setColumnWidth(CONFIG.THIS.USE,    50);
  sch.setColumnWidth(CONFIG.THIS.GEN,    50);
  sch.setColumnWidth(6, 20); // 区切り
  sch.setColumnWidth(CONFIG.NEXT.NAME,  200);
  sch.setColumnWidth(CONFIG.NEXT.START,  90);
  sch.setColumnWidth(CONFIG.NEXT.END,    90);
  sch.setColumnWidth(CONFIG.NEXT.USE,    50);
  sch.setColumnWidth(CONFIG.NEXT.GEN,    50);

  ui.alert('完了', `初期化しました（${thisM}月/${nextM}月）`, ui.ButtonSet.OK);
}

// ============================================================
// doPost / doGet（外部呼び出し）
// ============================================================
function doPost(e) {
  try {
    const p      = e && e.postData ? JSON.parse(e.postData.contents) : {};
    const action = p.action || 'ping';
    let   result = {};

    if (action === 'ping') {
      result = { status: 'ok', message: 'GAS稼働中' };
    } else if (action === 'generate') {
      result = _runGenerate();
    } else if (action === 'shift') {
      result = _runShift();
    }
    return ContentService.createTextOutput(JSON.stringify(result))
                         .setMimeType(ContentService.MimeType.JSON);
  } catch(err) {
    return ContentService.createTextOutput(JSON.stringify({ status: 'error', message: err.message }))
                         .setMimeType(ContentService.MimeType.JSON);
  }
}

function doGet(e) {
  return ContentService.createTextOutput(JSON.stringify({ status: 'ok', message: 'GAS稼働中' }))
                       .setMimeType(ContentService.MimeType.JSON);
}

function _runGenerate() {
  const ss  = SpreadsheetApp.getActiveSpreadsheet();
  const sch = ss.getSheetByName(CONFIG.SCHEDULE_SHEET);
  if (!sch) return { status: 'error', message: '月次設定シートが見つかりません' };

  const rows = readLane(sch, CONFIG.NEXT);
  if (rows.length === 0) return { status: 'skip', message: '来月レーンにONのイベントがありません' };

  const month   = parseInt(String(rows[0].start).match(/(\d+)月/)?.[1] || new Date().getMonth() + 2);
  let created   = 0, skipped = 0;
  const errors  = [];

  for (const row of rows) {
    try {
      const res = createOneSheet(ss, row.name, row, month);
      if (res === 'created') created++; else skipped++;
    } catch(e) { errors.push(`${row.name}: ${e.message}`); }
  }
  return { status: errors.length ? 'partial' : 'ok', message: `作成:${created}件 スキップ:${skipped}件`, created, skipped, errors };
}

function _runShift() {
  const ss  = SpreadsheetApp.getActiveSpreadsheet();
  const sch = ss.getSheetByName(CONFIG.SCHEDULE_SHEET);
  if (!sch) return { status: 'error', message: '月次設定シートが見つかりません' };

  const data = sch.getDataRange().getValues();
  let shifted = 0;

  for (let i = CONFIG.DATA_START - 1; i < data.length; i++) {
    const row    = data[i];
    const rowStr = row.slice(0, 11).join(' ');
    if (rowStr.includes(CONFIG.DEFAULT_SECTION_MARKER)) break;
    if (rowStr.includes(CONFIG.SPECIAL_SECTION_MARKER)) break;
    const nextName = String(row[CONFIG.NEXT.NAME - 1] || '').trim();
    if (!nextName) continue;
    const r = i + 1;
    sch.getRange(r, CONFIG.THIS.NAME).setValue(nextName);
    sch.getRange(r, CONFIG.THIS.START).setValue(row[CONFIG.NEXT.START - 1]);
    sch.getRange(r, CONFIG.THIS.END).setValue(row[CONFIG.NEXT.END   - 1]);
    sch.getRange(r, CONFIG.THIS.USE).setValue(row[CONFIG.NEXT.USE   - 1]);
    sch.getRange(r, CONFIG.NEXT.NAME).setValue('');
    sch.getRange(r, CONFIG.NEXT.START).setValue('');
    sch.getRange(r, CONFIG.NEXT.END).setValue('');
    sch.getRange(r, CONFIG.NEXT.USE).setValue(false);
    shifted++;
  }
  return { status: 'ok', message: `${shifted}件シフトしました`, shifted };
}

function debugSpecial() {
  const ss   = SpreadsheetApp.getActiveSpreadsheet();
  const ui   = SpreadsheetApp.getUi();
  const sch  = ss.getSheetByName(CONFIG.SCHEDULE_SHEET);
  const data = sch.getDataRange().getValues();

  let log = `SPECIAL_MARKER="${CONFIG.SPECIAL_SECTION_MARKER}"\n\n`;
  let inSp = false;

  for (let i = 0; i < Math.min(data.length, 30); i++) {
    const row    = data[i];
    const rowStr = row.slice(0, 11).join(' ');
    const hitSp  = rowStr.includes(CONFIG.SPECIAL_SECTION_MARKER);
    const hitDef = rowStr.includes(CONFIG.DEFAULT_SECTION_MARKER);
    const name   = String(row[CONFIG.SP.NAME - 1] || '').trim();
    const useVal = row[CONFIG.SP.USE - 1];

    if (hitSp && !inSp) { inSp = true; log += `行${i+1}: [特設セクション開始]\n`; continue; }
    if (inSp && hitDef) { log += `行${i+1}: [DEFAULT→終了]\n`; break; }
    if (!inSp) continue;

    log += `行${i+1}: name="${name}" use=${JSON.stringify(useVal)}\n`;
  }

  if (!inSp) log += "特設セクションが見つかりませんでした\n";
  Logger.log(log);
  ui.alert('特設デバッグ', log, ui.ButtonSet.OK);
}

function debugFCol() {
  const ss   = SpreadsheetApp.getActiveSpreadsheet();
  const ui   = SpreadsheetApp.getUi();
  const sch  = ss.getSheetByName(CONFIG.SCHEDULE_SHEET);
  const data = sch.getDataRange().getValues();
  
  // 7行目の全セルを表示
  const row7 = data[CONFIG.DATA_START - 1];
  let log = `=== 7行目の全セル内容 ===\n`;
  row7.forEach((v, i) => {
    if (v !== '' && v !== null && v !== false) {
      log += `列${i+1}(${String.fromCharCode(64+i+1)}): ${JSON.stringify(v)}\n`;
    }
  });
  log += `\njoin結果に"特設イベント"含まれる: ${row7.join(' ').includes(CONFIG.SPECIAL_SECTION_MARKER)}\n`;
  log += `SPECIAL_SECTION_MARKER="${CONFIG.SPECIAL_SECTION_MARKER}"\n`;
  
  Logger.log(log);
  ui.alert('7行目デバッグ', log, ui.ButtonSet.OK);
}

// ============================================================
// ダッシュボード
// ============================================================

const DB_SHEET = '📊 ダッシュボード';

const DB_COLOR = {
  TITLE:   '#1F4E79', TITLE_FG: '#FFFFFF',
  TODAY:   '#FFD700',
  SUN:     '#FFE8E8', SAT: '#E8E8FF',
  WEEKDAY: '#F8F8F8',
  LINK:    '#1155CC',
  SPECIAL: '#FF6B35',
  OFF_ROW: '#F0F0F0',
  HDR:     '#1F4E79', HDR_FG: '#FFFFFF',
  EVEN:    '#F8F8F8',
  BAR_COLORS: ['#CCE8FF','#D7F5D7','#FFE8CC','#FFD7D7','#FFFACC','#E8D7FF','#FFD7F0','#D7FFFA','#FFDEAD','#B0E0E6'],
};

/**
 * ダッシュボードを更新する
 * 表示範囲: 全イベントの最早開始日-3日 〜 最遅終了日+3日 の連続カレンダー
 */
function updateDashboard() {
  const ss  = SpreadsheetApp.getActiveSpreadsheet();
  const ui  = SpreadsheetApp.getUi();
  const sch = ss.getSheetByName(CONFIG.SCHEDULE_SHEET);
  if (!sch) { ui.alert('エラー', '月次設定シートが見つかりません', ui.ButtonSet.OK); return; }

  const allRows = _getAllRows(sch);
  if (allRows.length === 0) { ui.alert('情報', 'スケジュールにイベントがありません', ui.ButtonSet.OK); return; }

  // 全イベントの最早開始日・最遅終了日を取得
  let minDate = null, maxDate = null;
  allRows.forEach(r => {
    if (r.startDate) { if (!minDate || r.startDate < minDate) minDate = r.startDate; }
    if (r.endDate)   { if (!maxDate || r.endDate   > maxDate) maxDate = r.endDate;   }
    // 開始日のみの場合
    if (r.startDate && !maxDate) maxDate = r.startDate;
    if (!minDate && r.endDate)   minDate = r.endDate;
  });

  if (!minDate || !maxDate) {
    ui.alert('情報', 'イベントに日付が設定されていません', ui.ButtonSet.OK); return;
  }

  // 表示範囲: 最早-3日 〜 最遅+3日
  const PADDING   = 3;
  const startDisp = new Date(minDate); startDisp.setDate(startDisp.getDate() - PADDING);
  const endDisp   = new Date(maxDate); endDisp.setDate(endDisp.getDate()   + PADDING);

  // ダッシュボードシートを初期化
  let db = ss.getSheetByName(DB_SHEET);
  if (!db) {
    db = ss.insertSheet(DB_SHEET);
    ss.setActiveSheet(db);
    ss.moveActiveSheet(1);
  } else {
    db.clearContents();
    db.clearFormats();
  }

  let currentRow = 1;

  // 表示日数を上限90日に制限
  const totalDays = Math.min(Math.round((endDisp - startDisp) / 86400000) + 1, 90);

  // タイトル
  db.getRange(currentRow, 1, 1, totalDays + 1).merge();
  db.getRange(currentRow, 1)
    .setValue(`🎵 音声準備ダッシュボード　更新: ${_fmtNow()}`)
    .setBackground(DB_COLOR.TITLE).setFontColor(DB_COLOR.TITLE_FG)
    .setFontWeight('bold').setFontSize(13).setHorizontalAlignment('center');
  db.setRowHeight(currentRow, 32);
  currentRow += 2;

  // 連続カレンダーを生成
  currentRow = _buildContinuousCalendar(db, currentRow, startDisp, endDisp, allRows, ss, totalDays);

  // 詳細一覧
  currentRow += 2;
  const now = new Date();
  currentRow = _buildDetailTable(db, currentRow, allRows, ss, now.getMonth() + 1);

  // 列幅
  db.setColumnWidth(1, 170);
  for (let c = 2; c <= totalDays + 1; c++) db.setColumnWidth(c, 26);

  ui.alert('完了', 'ダッシュボードを更新しました', ui.ButtonSet.OK);
}

/**
 * 連続カレンダーを生成する（月の区切りなし・startDisp〜endDispの範囲）
 */
function _buildContinuousCalendar(db, startRow, startDisp, endDisp, allRows, ss, totalDays) {
  const today     = new Date();
  // 日付ヘッダー行（月/日）
  db.getRange(startRow, 1).setValue('イベント名')
    .setBackground(DB_COLOR.HDR).setFontColor(DB_COLOR.HDR_FG)
    .setFontWeight('bold').setFontSize(9);

  let prevMonth = -1;
  for (let d = 0; d < totalDays; d++) {
    const dt  = new Date(startDisp); dt.setDate(startDisp.getDate() + d);
    const mon = dt.getMonth() + 1;
    const day = dt.getDate();
    const dow = ['日','月','火','水','木','金','土'][dt.getDay()];

    // 月が変わる日は月名を表示
    const label = (mon !== prevMonth) ? `${mon}/${day}
${dow}` : `${day}
${dow}`;
    prevMonth = mon;

    const cell = db.getRange(startRow, d + 2);
    cell.setValue(label).setHorizontalAlignment('center').setFontSize(8).setWrap(true);

    const isToday = _sameDay(dt, today);
    if (isToday)              cell.setBackground(DB_COLOR.TODAY).setFontWeight('bold');
    else if (dt.getDay() === 0) cell.setBackground(DB_COLOR.SUN);
    else if (dt.getDay() === 6) cell.setBackground(DB_COLOR.SAT);
    else                        cell.setBackground(DB_COLOR.WEEKDAY);

    // 月の境界線（月が変わる日）
    if (mon !== (d === 0 ? -1 : (() => { const p = new Date(startDisp); p.setDate(startDisp.getDate() + d - 1); return p.getMonth() + 1; })())) {
      cell.setBorder(null, true, null, null, null, null, '#2E75B6', SpreadsheetApp.BorderStyle.SOLID_MEDIUM);
    }
  }
  db.setRowHeight(startRow, 32);
  startRow++;

  // イベント行
  allRows.forEach((row, idx) => {
    const color    = row.isSpecial
      ? DB_COLOR.SPECIAL
      : (row.isOn ? DB_COLOR.BAR_COLORS[idx % DB_COLOR.BAR_COLORS.length] : DB_COLOR.OFF_ROW);
    const nameCell = db.getRange(startRow, 1);

    // チェックシートリンク（今月）
    const now       = new Date();
    const thisMonth = now.getMonth() + 1;
    const sheetName = `【${thisMonth}月】${row.name}`;
    const target    = ss.getSheetByName(sheetName);
    if (target) {
      const url = `https://docs.google.com/spreadsheets/d/${ss.getId()}/edit#gid=${target.getSheetId()}`;
      nameCell.setFormula(`=HYPERLINK("${url}","${row.name.replace(/"/g, '""')}")`);
      nameCell.setFontColor(DB_COLOR.LINK);
    } else {
      nameCell.setValue(row.name).setFontColor(row.isOn ? '#000000' : '#AAAAAA');
    }
    nameCell.setBackground(color).setFontSize(9);

    // 期間バー
    if (row.startDate || row.endDate) {
      const sDate = _dateOnly(row.startDate || row.endDate);
      const eDate = _dateOnly(row.endDate   || row.startDate);

      for (let d = 0; d < totalDays; d++) {
        const dt = new Date(startDisp); dt.setDate(startDisp.getDate() + d);
        const dtOnly = _dateOnly(dt);
        if (dtOnly >= sDate && dtOnly <= eDate) {
          const barCell = db.getRange(startRow, d + 2);
          barCell.setBackground(row.isOn ? color : DB_COLOR.OFF_ROW);
          if (_sameDay(dt, sDate) && _sameDay(dt, eDate)) {
            barCell.setValue('◆').setFontSize(8).setHorizontalAlignment('center');
          } else if (_sameDay(dt, sDate)) {
            barCell.setValue('▶').setFontSize(8).setHorizontalAlignment('center');
          } else if (_sameDay(dt, eDate)) {
            barCell.setValue('◀').setFontSize(8).setHorizontalAlignment('center');
          }
        }
      }
    }
    db.setRowHeight(startRow, 20);
    startRow++;
  });

  return startRow;
}

/** 月次設定シートの全イベント行を取得（常設ON/OFF問わず＋特設ON） */
function _getAllRows(sheet) {
  const data   = sheet.getDataRange().getValues();
  const result = [];

  // 常設イベント（ON/OFF問わず全件）
  for (let i = CONFIG.DATA_START - 1; i < data.length; i++) {
    const row    = data[i];
    const rowStr = row.slice(0, 11).join(' ');
    if (rowStr.includes(CONFIG.DEFAULT_SECTION_MARKER)) break;
    if (rowStr.includes(CONFIG.SPECIAL_SECTION_MARKER)) break;

    const name = String(row[CONFIG.THIS.NAME - 1] || '').trim();
    if (!name) continue;

    const useVal = row[CONFIG.THIS.USE - 1];
    const isOn   = (useVal === true || String(useVal).toUpperCase() === 'ON' ||
                    String(useVal).toUpperCase() === 'TRUE');

    const startDate = _toDate(row[CONFIG.THIS.START - 1]);
    const endDate   = _toDate(row[CONFIG.THIS.END   - 1]);

    result.push({ name, startDate, endDate, isOn, isSpecial: false });
  }

  // 特設イベント（ONのみ）- 直接行データから日付を取得
  let inSp = false;
  for (let i = 0; i < data.length; i++) {
    const row    = data[i];
    const rowStr = row.slice(0, 11).join(' ');
    if (rowStr.includes(CONFIG.SPECIAL_SECTION_MARKER) && !inSp) { inSp = true; continue; }
    if (inSp && rowStr.includes(CONFIG.DEFAULT_SECTION_MARKER)) break;
    if (!inSp) continue;

    const name = String(row[CONFIG.SP.NAME - 1] || '').trim();
    if (!name) continue;

    const useVal = row[CONFIG.SP.USE - 1];
    const isOn   = (useVal === true || String(useVal).toUpperCase() === 'TRUE' ||
                    String(useVal).toUpperCase() === 'ON');
    if (!isOn) continue;

    // 日付は生の値から直接変換（fmtDate経由なし）
    const spStart = _toDate(row[CONFIG.SP.START - 1]);
    const spEnd   = _toDate(row[CONFIG.SP.END   - 1]);
    result.push({
      name:      `🔴 ${name}`,
      startDate: spStart,
      endDate:   spEnd || spStart,
      isOn:      true,
      isSpecial: true,
    });
  }

  return result;
}

/** 詳細一覧テーブルを生成 */
function _buildDetailTable(db, startRow, allRows, ss, thisMonth) {
  // セクションヘッダー
  db.getRange(startRow, 1, 1, 6).merge();
  db.getRange(startRow, 1)
    .setValue('▶ イベント詳細一覧')
    .setBackground(DB_COLOR.TITLE).setFontColor(DB_COLOR.TITLE_FG)
    .setFontWeight('bold').setFontSize(11);
  db.setRowHeight(startRow, 24);
  startRow++;

  // テーブルヘッダー
  const hdrs = ['イベント名','開始日','終了日','チェックシート','状態'];
  hdrs.forEach((h, i) => {
    db.getRange(startRow, i + 1)
      .setValue(h).setBackground(DB_COLOR.HDR).setFontColor(DB_COLOR.HDR_FG)
      .setFontWeight('bold').setHorizontalAlignment('center').setFontSize(9);
  });
  db.setRowHeight(startRow, 20);
  startRow++;

  // データ行
  allRows.forEach((row, idx) => {
    const bg = row.isSpecial ? '#FFF0EB' : (idx % 2 === 0 ? '#FFFFFF' : DB_COLOR.EVEN);
    const sheetName = `【${thisMonth}月】${row.name}`;
    const target   = ss.getSheetByName(sheetName);
    const status   = target ? '✅ 作成済' : '⬜ 未作成';

    db.getRange(startRow, 1).setValue(row.name).setBackground(bg).setFontSize(9)
      .setFontColor(row.isOn ? '#000000' : '#AAAAAA');
    db.getRange(startRow, 2).setValue(row.startDate ? `${row.startDate.getMonth()+1}/${row.startDate.getDate()}` : '—').setBackground(bg).setFontSize(9);
    db.getRange(startRow, 3).setValue(row.endDate   ? `${row.endDate.getMonth()+1}/${row.endDate.getDate()}`   : '—').setBackground(bg).setFontSize(9);

    if (target) {
      const url = `https://docs.google.com/spreadsheets/d/${ss.getId()}/edit#gid=${target.getSheetId()}`;
      db.getRange(startRow, 4).setFormula(`=HYPERLINK("${url}","${sheetName.replace(/"/g, '""')}")`);
      db.getRange(startRow, 4).setFontColor(DB_COLOR.LINK).setBackground(bg).setFontSize(9);
    } else {
      db.getRange(startRow, 4).setValue('（未作成）').setFontColor('#AAAAAA').setBackground(bg).setFontSize(9);
    }
    db.getRange(startRow, 5).setValue(status).setBackground(bg).setFontSize(9);
    db.setRowHeight(startRow, 20);
    startRow++;
  });

  // 列幅
  db.setColumnWidth(1, 180); db.setColumnWidth(2, 70); db.setColumnWidth(3, 70);
  db.setColumnWidth(4, 220); db.setColumnWidth(5, 80);

  return startRow;
}

/** 日付文字列をDateに変換 */
function _toDate(val) {
  if (!val) return null;
  if (val instanceof Date) {
    // スプレッドシートのDateは正常に返す
    return isNaN(val.getTime()) ? null : val;
  }
  const s = String(val).trim();
  if (!s || s === 'なし' || s === 'TRUE' || s === 'FALSE') return null;
  // ISO形式 (2026-05-07T...)
  if (s.includes('T')) {
    const d = new Date(s);
    return isNaN(d.getTime()) ? null : d;
  }
  // YYYY/M/D または YYYY-M-D
  const m0 = s.match(/^(\d{4})[\/-](\d{1,2})[\/-](\d{1,2})/);
  if (m0) return new Date(parseInt(m0[1]), parseInt(m0[2])-1, parseInt(m0[3]));
  // M月D日
  const m1 = s.match(/(\d+)月(\d+)/);
  if (m1) return new Date(new Date().getFullYear(), parseInt(m1[1])-1, parseInt(m1[2]));
  // M/D
  const m2 = s.match(/^(\d{1,2})\/(\d{1,2})$/);
  if (m2) return new Date(new Date().getFullYear(), parseInt(m2[1])-1, parseInt(m2[2]));
  return null;
}

/** 時刻を除いた日付のみのDateを返す */
function _dateOnly(d) {
  if (!d) return null;
  return new Date(d.getFullYear(), d.getMonth(), d.getDate());
}

/** 同じ日かどうか判定 */
function _sameDay(a, b) {
  if (!a || !b) return false;
  return a.getFullYear() === b.getFullYear() &&
         a.getMonth()    === b.getMonth()    &&
         a.getDate()     === b.getDate();
}

/** 現在日時を整形 */
function _fmtNow() {
  const now = new Date();
  return `${now.getFullYear()}/${now.getMonth()+1}/${now.getDate()} ${now.getHours()}:${String(now.getMinutes()).padStart(2,'0')}`;
}






// ============================================================
// 定数
// ============================================================
const VOICE_LIST_SHEET = '📋 通常音声一覧';
const CALENDAR_SHEET   = '📊 カレンダー';

const DEFAULT_PROGRAMS = ['浜松MAX', 'TKZ', '清楚', 'プラチナE-CLUB', 'プラチナＥ-CLUB'];
const ALL_VOICE_PREFIX = ['2207', '2875'];

const CP_COLORS = [
  { bg: '#1F4E79', text: '#FFFFFF', light: '#DBEAFE', row: '#EFF6FF' },
  { bg: '#375623', text: '#FFFFFF', light: '#D7F5D7', row: '#F0FFF0' },
  { bg: '#7B2D00', text: '#FFFFFF', light: '#FFE8D9', row: '#FFF5EE' },
  { bg: '#4A235A', text: '#FFFFFF', light: '#F3E8FF', row: '#FAF5FF' },
  { bg: '#7D6608', text: '#FFFFFF', light: '#FEF9C3', row: '#FEFCE8' },
  { bg: '#1A5276', text: '#FFFFFF', light: '#D6EAF8', row: '#EBF5FB' },
];

const EXCLUDE_PATTERNS = [
  /※日付が入ってます/,
  /作業者/,
  /役職者/,
  /名前記載/,
  /最終的に.*確認/,
  /グループ決済/,
  /5789\.jp/,
  /5789,jp/,
  /ショートメール/,
  /スーパーマックスカード/,
];

// ============================================================
// ユーティリティ
// ============================================================

function _getVoiceType(cell) {
  const s = String(cell || '').trim();
  if (!s) return null;
  if (s.startsWith('207') || s.startsWith('2207')) return '207';
  if (s === '875' || s.startsWith('875-') || s.startsWith('875_') || s.startsWith('2875')) return '875';
  return null;
}

function _isDefaultProgram(progName, voiceNum) {
  if (ALL_VOICE_PREFIX.some(p => String(voiceNum).startsWith(p))) return true;
  return DEFAULT_PROGRAMS.some(dp => (progName || '').includes(dp));
}

function _isExcluded(content) {
  if (!content) return true;
  const s = String(content).trim();
  if (!s || s === '無音') return true;
  if (EXCLUDE_PATTERNS.some(p => p.test(s))) return true;
  // 10文字以下の漢字のみ（人名）
  if (s.length <= 6 && /^[\u4E00-\u9FFF]+$/.test(s)) return true;
  return false;
}

function _normalizeSheetName(name) {
  return String(name || '')
    .replace(/\s+/g, '').replace(/　/g, '')
    .replace(/【２回目】/g, '【2回目】')
    .trim();
}

function _getPeriodAndDateForEvent(schedSheet, eventName) {
  if (!schedSheet) return { period: '', startDate: null, endDate: null };
  const normEvent = _normalizeSheetName(eventName);
  const data = schedSheet.getDataRange().getValues();

  // 今月レーンを検索
  for (let i = CONFIG.DATA_START - 1; i < data.length; i++) {
    const row    = data[i];
    const rowStr = row.slice(0, 11).join(' ');
    if (rowStr.includes(CONFIG.DEFAULT_SECTION_MARKER)) break;
    const name = String(row[CONFIG.THIS.NAME - 1] || '').trim();
    if (!name) continue;
    if (_normalizeSheetName(name) === normEvent ||
        normEvent.includes(_normalizeSheetName(name)) ||
        _normalizeSheetName(name).includes(normEvent)) {
      const startRaw = row[CONFIG.THIS.START - 1];
      const endRaw   = row[CONFIG.THIS.END   - 1];
      const start    = fmtDate(startRaw);
      const end      = fmtDate(endRaw);
      return {
        period:    start && end ? `${start}〜${end}` : (start || ''),
        startDate: _toDate(startRaw),
        endDate:   _toDate(endRaw),
      };
    }
  }
  return { period: '', startDate: null, endDate: null };
}

function _getSpecialPeriodAndDate(schedSheet, eventName) {
  if (!schedSheet) return { period: '', startDate: null, endDate: null };
  const rows  = readSpecial(schedSheet);
  const found = rows.find(r =>
    _normalizeSheetName(r.name) === _normalizeSheetName(eventName) ||
    _normalizeSheetName(eventName).includes(_normalizeSheetName(r.name))
  );
  if (!found) return { period: '', startDate: null, endDate: null };
  const start = _toDate(found.start);
  const end   = _toDate(found.end);
  return {
    period:    found.start && found.end ? `${found.start}〜${found.end}` : (found.start || ''),
    startDate: start,
    endDate:   end,
  };
}

// ============================================================
// 音声データ収集
// ============================================================

function _collectSpecialVoice(sheet) {
  const values   = sheet.getDataRange().getValues();
  const numCols  = values[0] ? values[0].length : 0;
  const results  = [];
  let   section  = '';
  let   lastProg = '';
  let   lastDate = '';
  const colLastVal = new Array(numCols).fill('');

  for (let r = 0; r < values.length; r++) {
    const row    = values[r];
    const rowStr = row.join(' ');

    if (rowStr.includes('開始音声確認用')) {
      section = '開始'; lastProg = ''; lastDate = ''; colLastVal.fill(''); continue;
    }
    if (rowStr.includes('戻し音声確認用') || rowStr.includes('終了音声確認用')) {
      section = '戻し'; lastProg = ''; lastDate = ''; colLastVal.fill(''); continue;
    }
    if (!section) continue;
    if (rowStr.includes('確認日時') && rowStr.includes('確認番組')) continue;

    for (let c = 0; c < numCols; c++) {
      const v = String(row[c] || '').trim();
      if (v) colLastVal[c] = v;
    }

    // 日付検知
    for (let c = 0; c < numCols; c++) {
      const v = String(row[c] || '').trim();
      if (v.match(/^\d+月\d+日$/) || v.match(/^\d+\/\d+$/)) { lastDate = v; break; }
    }

    for (let c = 0; c < numCols; c++) {
      const cellStr = String(row[c] || '').trim();
      const vtype   = _getVoiceType(cellStr);
      if (!vtype) continue;

      let program = lastProg;
      for (let dc = c - 1; dc >= 0; dc--) {
        const cand = (colLastVal[dc] || '').trim();
        if (!cand) continue;
        if (cand.match(/^\d+$/)) continue;
        if (cand.match(/^\d+月\d+日$/) || cand.match(/^\d+\/\d+$/)) continue;
        if (cand.match(/確認|作業者|ログ|記載|短縮|音声番号/)) continue;
        if (_getVoiceType(cand)) continue;
        program = cand; lastProg = cand; break;
      }

      if (_isDefaultProgram(program, cellStr)) continue;

      let voiceContent = '';
      for (let dc = 1; dc <= 5; dc++) {
        if (c + dc >= numCols) break;
        const cand = String(row[c + dc] || '').trim();
        if (!cand) continue;
        if (cand.match(/^\d+$/)) continue;
        if (cand.match(/^[^\n]{1,8}[\/／][^\n]{1,8}$/)) continue;
        if (cand.match(/^(STAFF_NAME_1|STAFF_NAME_2|STAFF_NAME_3)/)) continue;
        voiceContent = cand; break;
      }

      if (_isExcluded(voiceContent)) continue;

      results.push({ voiceNum: cellStr, voiceType: vtype, content: voiceContent, program: program || '不明', date: lastDate, section });
    }
  }
  return results;
}

// ============================================================
// 今月レーンの全イベントを取得（ON/OFF・シート有無問わず）
// ============================================================
function _getAllEventsFromSchedule(schedSheet) {
  const data   = schedSheet.getDataRange().getValues();
  const events = [];

  for (let i = CONFIG.DATA_START - 1; i < data.length; i++) {
    const row    = data[i];
    const rowStr = row.slice(0, 11).join(' ');
    if (rowStr.includes(CONFIG.DEFAULT_SECTION_MARKER)) break;
    if (rowStr.includes(CONFIG.SPECIAL_SECTION_MARKER)) break;
    const name = String(row[CONFIG.THIS.NAME - 1] || '').trim();
    if (!name) continue;
    const startRaw = row[CONFIG.THIS.START - 1];
    const endRaw   = row[CONFIG.THIS.END   - 1];
    events.push({
      name,
      period:    fmtDate(startRaw) && fmtDate(endRaw) ? `${fmtDate(startRaw)}〜${fmtDate(endRaw)}` : (fmtDate(startRaw) || ''),
      startDate: _toDate(startRaw),
      endDate:   _toDate(endRaw),
      isSpecial: false,
    });
  }

  // 特設イベントも追加
  const special = readSpecial(schedSheet);
  for (const sp of special) {
    events.push({
      name:      sp.name,
      period:    sp.start && sp.end ? `${sp.start}〜${sp.end}` : (sp.start || ''),
      startDate: _toDate(sp.start),
      endDate:   _toDate(sp.end),
      isSpecial: true,
    });
  }

  return events;
}

// ============================================================
// カレンダーシート更新（独立シート）
// ============================================================
function updateCalendar() {
  const ss  = SpreadsheetApp.getActiveSpreadsheet();
  const sch = ss.getSheetByName(CONFIG.SCHEDULE_SHEET);
  if (!sch) return;

  const allRows = _getAllRows(sch);
  if (allRows.length === 0) return;

  let minDate = null, maxDate = null;
  allRows.forEach(r => {
    if (r.startDate) { if (!minDate || r.startDate < minDate) minDate = r.startDate; }
    if (r.endDate)   { if (!maxDate || r.endDate   > maxDate) maxDate = r.endDate;   }
  });
  if (!minDate || !maxDate) return;

  const PADDING   = 3;
  const startDisp = new Date(minDate); startDisp.setDate(startDisp.getDate() - PADDING);
  const endDisp   = new Date(maxDate); endDisp.setDate(endDisp.getDate()   + PADDING);
  const totalDays = Math.min(Math.round((endDisp - startDisp) / 86400000) + 1, 90);

  let db = ss.getSheetByName(CALENDAR_SHEET);
  if (!db) {
    db = ss.insertSheet(CALENDAR_SHEET);
    ss.setActiveSheet(db);
    ss.moveActiveSheet(1);
  } else {
    db.clearContents();
    db.clearFormats();
  }

  // タイトル
  db.getRange(1, 1, 1, totalDays + 1).merge();
  db.getRange(1, 1)
    .setValue('📊 カレンダー　更新: ' + _fmtNow())
    .setBackground(DB_COLOR.TITLE).setFontColor(DB_COLOR.TITLE_FG)
    .setFontWeight('bold').setFontSize(13).setHorizontalAlignment('center');
  db.setRowHeight(1, 30);

  _buildContinuousCalendar(db, 2, startDisp, endDisp, allRows, ss, totalDays);

  // 列幅
  db.setColumnWidth(1, 200);
  for (let c = 2; c <= totalDays + 1; c++) db.setColumnWidth(c, 28);
}


// ============================================================
// 通常音声一覧更新（日付軸・番組・音声番号・内容・CP名）
// ============================================================
function updateVoiceList() {
  const ss  = SpreadsheetApp.getActiveSpreadsheet();
  const ui  = SpreadsheetApp.getUi();
  const sch = ss.getSheetByName(CONFIG.SCHEDULE_SHEET);

  // 全イベントを月次設定から取得
  const allEvents = _getAllEventsFromSchedule(sch);

  // dateData = { 'MMDD': { date, displayDate, entries: [{prog, voiceNum, content, cpName, dateSort}] } }
  const dateData = {};
  const seenNorm = {};
  const seenVoice = new Set();

  for (const event of allEvents) {
    const normName = _normalizeSheetName(event.name);
    if (seenNorm[normName]) continue;
    seenNorm[normName] = true;

    // 対応チェックシートを検索
    const matchSheets = [];
    for (const s of ss.getSheets()) {
      const sName = s.getName();
      if (!sName.match(/^【\d+月】/) && !sName.startsWith('【特設】')) continue;
      const eName = _normalizeSheetName(sName.replace(/^【\d+月】/, '').replace(/^【特設】/, '').trim());
      if (eName === normName || normName.includes(eName) || eName.includes(normName)) {
        matchSheets.push(s);
      }
    }
    if (matchSheets.length === 0) continue;

    // 音声データを収集
    for (const s of matchSheets) {
      const voices = _collectSpecialVoice(s);
      for (const v of voices) {
        const key = `${normName}|${v.program}|${v.voiceNum}|${v.content}`;
        if (seenVoice.has(key)) continue;
        seenVoice.add(key);

        // 日付キーを決定
        // チェックシートの日付 > イベントの開始日 の優先順
        const rawDate   = v.date || (event.startDate ? fmtDate(event.startDate) : '');
        const dateObj   = _toDate(rawDate) || event.startDate;
        const dateKey   = dateObj
          ? `${String(dateObj.getMonth()+1).padStart(2,'0')}${String(dateObj.getDate()).padStart(2,'0')}`
          : '9999';
        const displayDate = rawDate || (event.period ? event.period.split('〜')[0] : '日付不明');

        if (!dateData[dateKey]) {
          dateData[dateKey] = { displayDate, dateObj, entries: [] };
        }
        dateData[dateKey].entries.push({
          prog:    v.program,
          voiceNum: v.voiceNum,
          content:  v.content,
          cpName:   event.name,
          period:   event.period,
        });
      }
    }
  }

  // シート初期化（A〜D列のみ）
  let sheet = ss.getSheetByName(VOICE_LIST_SHEET);
  const isFirstRun = !sheet;
  if (!sheet) {
    sheet = ss.insertSheet(VOICE_LIST_SHEET);
    ss.setActiveSheet(sheet);
    ss.moveActiveSheet(2);
  }
  const lastRow = Math.max(sheet.getLastRow(), 3);
  sheet.getRange(1, 1, lastRow, 4).clearContent().clearFormat();

  // タイトル
  sheet.getRange(1, 1, 1, 4).merge();
  sheet.getRange(1, 1)
    .setValue('📋 通常音声一覧　更新: ' + _fmtNow())
    .setBackground('#1F4E79').setFontColor('#FFFFFF')
    .setFontWeight('bold').setFontSize(13).setHorizontalAlignment('center');
  sheet.setRowHeight(1, 30);

  // 特設表ヘッダー
  sheet.getRange(2, 1, 1, 4).merge();
  sheet.getRange(2, 1)
    .setValue('🔴 特設表（日付順）')
    .setBackground('#C0392B').setFontColor('#FFFFFF')
    .setFontWeight('bold').setFontSize(11);
  sheet.setRowHeight(2, 24);

  // 初回のみ右列ヘッダー
  if (isFirstRun) {
    sheet.getRange(1, 6, 1, 3).merge();
    sheet.getRange(1, 6)
      .setValue('🔵 デフォルト表（常時流れる音声）- 手動管理')
      .setBackground('#2E75B6').setFontColor('#FFFFFF')
      .setFontWeight('bold').setFontSize(11);
  }

  // 日付順にソートして書き出す
  const sortedDates = Object.keys(dateData).sort();
  let leftRow = 3;
  let colorIdx = 0;

  for (const dateKey of sortedDates) {
    const { displayDate, entries } = dateData[dateKey];
    const col = CP_COLORS[colorIdx % CP_COLORS.length];
    colorIdx++;

    // 日付ヘッダー
    sheet.getRange(leftRow, 1, 1, 4).merge();
    sheet.getRange(leftRow, 1)
      .setValue('📅 ' + displayDate)
      .setBackground(col.bg).setFontColor(col.text)
      .setFontWeight('bold').setFontSize(11);
    sheet.setRowHeight(leftRow, 24);
    leftRow++;

    // 番組でグルーピング（順序維持）
    const programs = [...new Set(entries.map(e => e.prog))];
    for (const prog of programs) {
      const progEntries = entries.filter(e => e.prog === prog);

      // 番組ヘッダー
      sheet.getRange(leftRow, 1, 1, 4).merge();
      sheet.getRange(leftRow, 1)
        .setValue('　▶ ' + prog)
        .setBackground(col.light).setFontColor(col.bg)
        .setFontWeight('bold').setFontSize(10);
      sheet.setRowHeight(leftRow, 20);
      leftRow++;

      // 音声行
      progEntries.forEach((e, idx) => {
        const bg = idx % 2 === 0 ? col.row : '#FFFFFF';
        sheet.getRange(leftRow, 1).setValue(e.voiceNum)
          .setBackground(bg).setFontSize(9).setFontWeight('bold');
        sheet.getRange(leftRow, 2).setValue(e.content)
          .setBackground(bg).setFontSize(9).setWrap(true);
        sheet.getRange(leftRow, 3).setValue(e.cpName)
          .setBackground(bg).setFontSize(8).setFontColor('#666666');
        const lines = (e.content.match(/\n/g) || []).length + 1;
        sheet.setRowHeight(leftRow, Math.min(lines * 15 + 4, 80));
        leftRow++;
      });
    }
    leftRow++; // 日付ブロック間の空行
  }

  // 列幅
  sheet.setColumnWidth(1, 120);
  sheet.setColumnWidth(2, 460);
  sheet.setColumnWidth(3, 150);
  sheet.setColumnWidth(4, 20);
  if (isFirstRun) {
    sheet.setColumnWidth(6, 120);
    sheet.setColumnWidth(7, 460);
    sheet.setColumnWidth(8, 120);
  }

  try { updateCalendar(); } catch(e) {}
  ui.alert('完了', `通常音声一覧を更新しました`, ui.ButtonSet.OK);
}
