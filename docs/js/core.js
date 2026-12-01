/* 集計・予測ロジック(DOMに依存しない)。ブラウザでは window.YoyakuCore、Node では module.exports で使えます。
 * 元の Python 版 (python/yoyaku_corichv2.py) と同じ計算結果になるよう移植しています。 */
(function (root) {
"use strict";

/* ===================== 集計・予測ロジック(元のPython版の移植) ===================== */
const ALIASES = {
  reservation_no: ["予約No.", "予約No", "予約番号", "予約ID"],
  received_at: ["受付日時", "予約日時", "申込日時"],
  updated_at: ["最終更新日時", "更新日時"],
  status: ["予約状況", "ステータス"],
  gender: ["性別"],
  prefecture: ["都道府県"],
  sales_method: ["販売方法", "登録方法"],
  page: ["予約ページ", "公演名", "イベント名"],
  stage: ["ステージ", "公演ステージ", "ステージ名", "公演回", "回"],
  sales_channel: ["取扱窓口", "窓口", "フォーム名", "登録方法"],
  total_amount: ["合計金額", "合計", "金額", "請求額"],
  payment_method: ["支払方法", "決済方法"],
  payment_status: ["入金状況", "支払状況"],
  performance_at: ["公演日時", "開催日時"],
  ticket: ["チケット", "チケット名", "チケット名称"],
  price_type: ["料金種別", "券種"],
  unit_price: ["単価", "チケット単価"],
  quantity: ["枚数", "数量"],
  seat_no: ["席番号", "座席番号"],
  ticket_no: ["チケットNo.", "チケットNo", "チケット番号"],
  cancel_method: ["キャンセル方法"]
};
const DATE_PARTS = {year:"年", month:"月", day:"日", hour:"時", minute:"分"};

const clean = s => String(s == null ? "" : s).replace(/[\s　]+/g, "").replace(/＃/g, "#");

function decodeBytes(buf) {
  try { return new TextDecoder("utf-8", {fatal: true}).decode(buf).replace(/^\uFEFF/, ""); }
  catch (e) { return new TextDecoder("shift_jis").decode(buf); }
}

function parseCSV(text) {
  const rows = []; let row = [], cur = "", q = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (q) {
      if (c === '"') { if (text[i+1] === '"') { cur += '"'; i++; } else q = false; }
      else cur += c;
    } else if (c === '"') q = true;
    else if (c === ",") { row.push(cur); cur = ""; }
    else if (c === "\n" || c === "\r") {
      if (c === "\r" && text[i+1] === "\n") i++;
      row.push(cur); rows.push(row); row = []; cur = "";
    } else cur += c;
  }
  if (cur !== "" || row.length) { row.push(cur); rows.push(row); }
  return rows;
}

function number(raw) {
  if (!raw) return null;
  const cleaned = String(raw).replace(/，/g, ",").replace(/,/g, "").replace(/[^0-9.+-]/g, "");
  if (!cleaned) return null;
  const n = parseFloat(cleaned);
  return Number.isFinite(n) ? n : null;
}

function resolveColumns(headers) {
  const byClean = new Map(headers.map(h => [clean(h), h]));
  const found = {};
  for (const [key, cands] of Object.entries(ALIASES)) {
    for (const c of cands) {
      const actual = byClean.get(clean(c));
      if (actual) { found[key] = actual; break; }
    }
  }
  if (found.sales_method && found.sales_method === found.sales_channel) delete found.sales_method;
  return found;
}

function findHeaderRow(table) {
  const known = new Set();
  Object.values(ALIASES).forEach(l => l.forEach(c => known.add(clean(c))));
  Object.values(DATE_PARTS).forEach(c => known.add(clean(c)));
  let best = 0, bestScore = 0;
  table.slice(0, 15).forEach((cells, i) => {
    const score = cells.filter(c => known.has(clean(c))).length;
    if (score > bestScore) { best = i; bestScore = score; }
  });
  return best;
}

const pad = (n, w = 2) => String(n).padStart(w, "0");

function addDerivedColumns(rows, headers) {
  const byClean = new Map(headers.map(h => [clean(h), h]));
  const cols = resolveColumns(headers);
  const added = [];
  const part = {};
  for (const [k, v] of Object.entries(DATE_PARTS)) part[k] = byClean.get(clean(v));
  if (!cols.performance_at && part.year && part.month && part.day) {
    for (const r of rows) {
      const y = number(r[part.year]), m = number(r[part.month]), d = number(r[part.day]);
      if (y == null || m == null || d == null) { r["公演日時"] = ""; continue; }
      const hh = part.hour ? (number(r[part.hour]) || 0) : 0;
      const mm = part.minute ? (number(r[part.minute]) || 0) : 0;
      r["公演日時"] = `${pad(y, 4)}-${pad(m)}-${pad(d)} ${pad(hh)}:${pad(mm)}`;
    }
    added.push("公演日時");
  }
  if (!cols.status && cols.cancel_method) {
    for (const r of rows) r["予約状況"] = (r[cols.cancel_method] || "").trim() ? "キャンセル" : "有効";
    added.push("予約状況");
  }
  return headers.concat(added);
}

function readTable(text) {
  let table = parseCSV(text).filter(r => r.some(c => c.trim() !== ""));
  if (!table.length) throw new Error("CSVにヘッダー行がありません");
  const hi = findHeaderRow(table);
  let headers = table[hi].map(h => h.trim());
  const rows = table.slice(hi + 1).map(cells => {
    const o = {};
    headers.forEach((h, i) => { if (h) o[h] = (cells[i] || "").trim(); });
    return o;
  });
  headers = headers.filter(h => h);
  headers = addDerivedColumns(rows, headers);
  return {rows, headers};
}

/* 日時はタイムゾーンの影響を避けるため UTC 扱いのミリ秒で保持 */
function parseDatetime(text) {
  let v = String(text || "").trim();
  v = v.replace(/[（(]\s*[月火水木金土日](?:曜日)?\s*[）)]/g, "");
  v = v.replace(/年/g, "-").replace(/月/g, "-").replace(/日/g, " ").replace(/時/g, ":").replace(/分/g, ":").replace(/秒/g, "");
  v = v.replace(/\s*(?:JST|日本時間)$/i, "").trim().replace(/\s+/g, " ").replace(/:+$/, "");
  const m = v.match(/^(\d{4})[-\/](\d{1,2})[-\/](\d{1,2})(?:[ T](\d{1,2})(?::(\d{1,2}))?(?::(\d{1,2}))?)?/);
  if (!m) return null;
  const t = Date.UTC(+m[1], +m[2] - 1, +m[3], +(m[4] || 0), +(m[5] || 0), +(m[6] || 0));
  return Number.isFinite(t) ? t : null;
}
function fmtDT(ms) {
  const d = new Date(ms);
  return `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())} ${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}`;
}
const DAY = 86400000;

function solve3(matrix, rhs) {
  const a = matrix.map((r, i) => r.concat(rhs[i]));
  for (let col = 0; col < 3; col++) {
    let pivot = col;
    for (let r = col + 1; r < 3; r++) if (Math.abs(a[r][col]) > Math.abs(a[pivot][col])) pivot = r;
    if (Math.abs(a[pivot][col]) < 1e-12) throw new Error("近似計算に必要なデータ点が不足しています(異なる日時が3点以上必要)");
    [a[col], a[pivot]] = [a[pivot], a[col]];
    const div = a[col][col];
    a[col] = a[col].map(v => v / div);
    for (let r = 0; r < 3; r++) if (r !== col) {
      const f = a[r][col];
      a[r] = a[r].map((v, j) => v - f * a[col][j]);
    }
  }
  return [a[0][3], a[1][3], a[2][3]];
}
function quadraticFit(xs, ys) {
  const sums = [0, 1, 2, 3, 4].map(p => xs.reduce((s, x) => s + Math.pow(x, p), 0));
  const rhs = [0, 1, 2].map(p => xs.reduce((s, x, i) => s + Math.pow(x, p) * ys[i], 0));
  const matrix = [0, 1, 2].map(r => [0, 1, 2].map(c => sums[r + c]));
  const [c, b, a] = solve3(matrix, rhs);
  return [a, b, c];
}

/* 決定係数 R² = 1 - 残差平方和 / 全平方和。全点が同じ値(全平方和が0)のときは null */
function rSquared(xs, ys, coef) {
  const [a, b, c] = coef;
  const mean = ys.reduce((s, y) => s + y, 0) / ys.length;
  const ssTot = ys.reduce((s, y) => s + (y - mean) ** 2, 0);
  if (ssTot === 0) return null;
  const ssRes = ys.reduce((s, y, i) => s + (y - (a * xs[i] * xs[i] + b * xs[i] + c)) ** 2, 0);
  return 1 - ssRes / ssTot;
}

function createForecast(rows, headers, targetMs) {
  const find = names => { const m = new Map(headers.map(h => [clean(h), h])); for (const n of names) if (m.has(clean(n))) return m.get(clean(n)); return null; };
  const updatedCol = find(["最終更新日時", "更新日時", "受付日時", "予約日時", "申込日時"]);
  const qtyCol = find(["枚数", "数量"]);
  const resCol = find(["予約No.", "予約No", "予約番号", "予約ID"]);
  const statusCol = find(["予約状況", "ステータス"]);
  const cancelCol = find(["キャンセル方法"]);
  if (!updatedCol || !qtyCol) throw new Error("CSVに「最終更新日時」または「受付日時」と、「枚数」(または「数量」)の列が必要です");

  const snapshots = new Map();
  let skipped = 0, skippedDT = 0, skippedQty = 0;
  rows.forEach((row, index) => {
    const t = parseDatetime(row[updatedCol]);
    if (t == null) { skipped++; skippedDT++; return; }
    const q = number(row[qtyCol]);
    if (q == null) { skipped++; skippedQty++; return; }
    const key = (resCol && (row[resCol] || "").trim()) || `__row_${index}`;
    if (!snapshots.has(key)) snapshots.set(key, new Map());
    const h = snapshots.get(key);
    if (!h.has(t)) h.set(t, {q: 0, cancelled: false});
    const s = h.get(t); s.q += q;
    const st = statusCol ? (row[statusCol] || "").toLowerCase() : "";
    if (["取消", "キャンセル", "cancel", "無効"].some(w => st.includes(w))) s.cancelled = true;
    if (cancelCol && (row[cancelCol] || "").trim()) s.cancelled = true;
  });
  if (!snapshots.size) throw new Error(`日時と枚数を読み取れる行がありません。認識列: 日時=${updatedCol}, 枚数=${qtyCol}; 日時を読めなかった行=${skippedDT}, 枚数を読めなかった行=${skippedQty}`);

  const inc = new Map(); let validUpdates = 0;
  for (const h of snapshots.values()) {
    let prev = 0;
    for (const t of [...h.keys()].sort((a, b) => a - b)) {
      validUpdates++;
      const s = h.get(t), cur = s.cancelled ? 0 : s.q;
      inc.set(t, (inc.get(t) || 0) + cur - prev); prev = cur;
    }
  }
  const events = [...inc.entries()].sort((a, b) => a[0] - b[0]);
  const origin = events[0][0];
  let run = 0; const points = events.map(([t, q]) => { run += q; return [t, Math.round(run)]; });
  if (points.length < 3) throw new Error(`二次近似には予約更新時刻が異なるデータが3点以上必要です(現在${points.length}点)`);
  const xs = points.map(p => (p[0] - origin) / DAY), ys = points.map(p => p[1]);
  const coef = quadraticFit(xs, ys);
  const r2 = rSquared(xs, ys, coef);
  const tx = (targetMs - origin) / DAY;
  const est = coef[0] * tx * tx + coef[1] * tx + coef[2];
  return {target: targetMs, estimate: Math.max(0, Math.round(est)), raw: est, r2, points, origin, coef, skipped, historyRows: rows.length, validUpdates};
}

function reservationCounts(rows, cols, key) {
  const g = new Map();
  for (const r of rows) {
    const label = (r[cols[key]] || "").trim() || "未入力";
    const q = number(r[cols.quantity]);
    if (q != null) g.set(label, (g.get(label) || 0) + q);
  }
  return [...g.entries()].sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1));
}



const api = {ALIASES, parseCSV, readTable, resolveColumns, createForecast, rSquared, parseDatetime, reservationCounts, decodeBytes, number, fmtDT};
if (typeof module !== "undefined" && module.exports) module.exports = api;
else root.YoyakuCore = api;
})(typeof self !== "undefined" ? self : globalThis);
