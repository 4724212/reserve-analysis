/* 画面処理。集計・予測の計算は core.js(YoyakuCore)にあります。 */
(function () {
"use strict";
const {readTable, resolveColumns, createForecast, parseDatetime, reservationCounts, decodeBytes, number, fmtDT} = window.YoyakuCore;

const $ = id => document.getElementById(id);
const esc = s => String(s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
let data = null;
let lastForecast = null;

// A4横(297x210mm)から余白8mmずつを引いた印刷可能領域は 281x194mm ≒ 1062x733px。安全側に少し小さく取る。
const SHEET_MAX_H = 715;
const SHEET_CHUNK = 12;       // 印刷シートで1つの表に載せる最大行数
const SHEET_COLS = [3, 4, 5, 6]; // 表を並べる列数の候補(最も大きく印刷できるものを採用)

function showError(msg) { const e = $("error"); e.textContent = msg; e.classList.toggle("hidden", !msg); }

async function loadFile(f) {
  showError(""); $("result").classList.add("hidden"); $("print").classList.add("hidden"); data = null; lastForecast = null;
  try {
    const text = decodeBytes(await f.arrayBuffer());
    data = readTable(text);
    $("fname").textContent = f.name;
    data.cols = resolveColumns(data.headers);
    if (!Object.keys(data.cols).length) throw new Error("ヘッダーが想定と異なるようです。CSVの見出し行を確認してください。\n検出した列: " + data.headers.join(", "));
    // 予測日時の初期値: 公演日時のうち最も遅いもの
    if (data.cols.performance_at && !$("target").value) {
      const ts = data.rows.map(r => parseDatetime(r[data.cols.performance_at])).filter(t => t != null);
      if (ts.length) $("target").value = fmtDT(Math.max(...ts)).replace(" ", "T");
    }
    $("run").disabled = false;
    if ($("target").value) run();
  } catch (e) { showError(e.message || String(e)); $("run").disabled = true; }
}

function run() {
  if (!data) return;
  showError("");
  try {
    const tv = $("target").value;
    if (!tv) throw new Error("予測したい日時を入力してください");
    const fc = createForecast(data.rows, data.headers, parseDatetime(tv.replace("T", " ")));
    lastForecast = fc;
    render(fc);
  } catch (e) { showError(e.message || String(e)); $("result").classList.add("hidden"); $("print").classList.add("hidden"); }
}

function kpisHTML(fc) {
  const {rows, cols} = data;
  const latest = fc.points[fc.points.length - 1][1];
  const qtys = rows.map(r => number(r[cols.quantity])).filter(n => n != null);
  const kpis = [
    ["最新累計(枚)", latest.toLocaleString(), ""],
    ["予測日時", fmtDT(fc.target), ""],
    ["予測販売枚数", fc.estimate.toLocaleString() + " 枚", "fc"],
    ["決定係数 R²", fc.r2 == null ? "-" : fc.r2.toFixed(4), ""],
    ["CSV行の枚数合計", qtys.length ? qtys.reduce((a, b) => a + b, 0).toLocaleString() + " 枚" : "-", ""]
  ];
  return kpis.map(k => `<div class="kpi ${k[2]}"><small>${k[0]}</small><b>${esc(k[1])}</b></div>`).join("");
}

function metaText(fc) {
  const {rows, cols} = data;
  const amounts = rows.map(r => number(r[cols.total_amount])).filter(n => n != null);
  const meta = [`履歴行 ${fc.historyRows.toLocaleString()}行`, `有効更新 ${fc.validUpdates.toLocaleString()}件`];
  if (amounts.length) meta.push(`CSV行の合計金額 ¥${Math.round(amounts.reduce((a, b) => a + b, 0)).toLocaleString()}`);
  if (fc.skipped) meta.push(`日時・枚数を読み取れず除外 ${fc.skipped.toLocaleString()}行`);
  if (fc.r2 != null && fc.r2 < 0.8) meta.push("R²が低く、二次近似の当てはまりは良くありません(予測の信頼性は低め)");
  if (fc.raw < 0) meta.push("近似値が負になったため0枚と表示(予測日時が遠すぎる可能性)");
  meta.push("作業日時 " + new Date().toLocaleString("ja-JP", {timeZone: "Asia/Tokyo"}) + "(日本時間)");
  return meta.join("　|　");
}

function chartSVG(fc, id, H) {
  const W = 1000, L = 56, R = 20, T = 14, B = 46, pw = W - L - R, ph = H - T - B;
  const DAY = 86400000;
  const xs = fc.points.map(p => (p[0] - fc.origin) / DAY);
  const tx = (fc.target - fc.origin) / DAY;
  const xmax = Math.max(...xs, tx, 1);
  const ys = fc.points.map(p => p[1]);
  const ymin = Math.min(0, ...ys, fc.estimate), ymax = Math.max(1, ...ys, fc.estimate);
  const sx = x => L + pw * x / xmax, sy = y => T + ph - ph * (y - ymin) / (ymax - ymin || 1);
  const [a, b, c] = fc.coef;
  let g = "";
  for (let i = 0; i <= 4; i++) {
    const yv = ymin + (ymax - ymin) * i / 4, yp = sy(yv);
    g += `<line x1="${L}" y1="${yp}" x2="${W - R}" y2="${yp}" stroke="#DCE3EB"/><text x="${L - 6}" y="${yp + 4}" text-anchor="end" font-size="12" fill="#526273">${Math.round(yv)}</text>`;
  }
  for (let i = 0; i <= 4; i++) {
    const d = xmax * i / 4, s = fmtDT(fc.origin + d * DAY), xp = sx(d);
    g += `<text x="${xp}" y="${H - B + 16}" text-anchor="middle" font-size="12" fill="#526273">${s.slice(5, 10)}</text><text x="${xp}" y="${H - B + 31}" text-anchor="middle" font-size="11" fill="#526273">${s.slice(11)}</text>`;
  }
  const curve = Array.from({length: 121}, (_, i) => { const d = xmax * i / 120; return `${sx(d).toFixed(1)},${sy(a * d * d + b * d + c).toFixed(1)}`; }).join(" ");
  const line = xs.map((x, i) => `${sx(x).toFixed(1)},${sy(ys[i]).toFixed(1)}`).join(" ");
  const dots = xs.length <= 600 ? xs.map((x, i) => `<circle cx="${sx(x).toFixed(1)}" cy="${sy(ys[i]).toFixed(1)}" r="2.5" fill="#2878C8"/>`).join("") : "";
  return `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="累計販売枚数と二次近似のグラフ"><defs><clipPath id="${id}"><rect x="${L}" y="${T}" width="${pw}" height="${ph}"/></clipPath></defs>${g}
    <polyline points="${line}" fill="none" stroke="#2878C8" stroke-width="1.5"/>${dots}
    <polyline points="${curve}" fill="none" stroke="#E37A28" stroke-width="2.2" clip-path="url(#${id})"/>
    <circle cx="${sx(tx)}" cy="${sy(fc.estimate)}" r="6" fill="#C43E4D"/>
    <text x="${Math.min(sx(tx) - 12, W - R)}" y="${sy(fc.estimate) < T + 24 ? sy(fc.estimate) + 22 : sy(fc.estimate) - 10}" text-anchor="end" font-size="13" fill="#C43E4D">予測 ${fc.estimate.toLocaleString()}枚${fc.r2 == null ? "" : `(R² ${fc.r2.toFixed(3)})`}</text></svg>`;
}

function tablesHTML(chunk) {
  const {rows, cols} = data;
  const sections = [
    ["販売窓口別", "sales_channel", true], ["公演日時別", "performance_at", true],
    ["予約状況別", "status"], ["入金状況別", "payment_status"], ["支払方法別", "payment_method"],
    ["料金種別別", "price_type"], ["チケット別", "ticket"], ["販売方法別", "sales_method"],
    ["性別", "gender"], ["都道府県別", "prefecture"]
  ];
  return sections.map(([title, key, full]) => {
    if (!cols[key] || !cols.quantity) return `<table><caption>${title} 枚数</caption><tr><td class="note">該当する列がありません</td></tr></table>`;
    const entries = reservationCounts(data.rows, cols, key);
    if (key === "performance_at") entries.sort((x, y) => {
      const a = parseDatetime(x[0]), b = parseDatetime(y[0]);
      return (a == null) - (b == null) || (a - b) || 0;
    });
    let shown = entries;
    if (!full && entries.length > 4) {
      const rest = entries.slice(4).reduce((s, e) => s + e[1], 0);
      shown = entries.slice(0, 4).concat([["その他", rest, true]]);
    }
    const tr = e => `<tr class="${e[2] ? "other" : ""}"><td>${esc(e[0])}</td><td class="n">${Math.round(e[1]).toLocaleString()}</td></tr>`;
    if (!shown.length) return `<table><caption>${title} 枚数</caption><tr><td class="note">データなし</td></tr></table>`;
    // 印刷シートでは長い表を chunk 行ごとに分割し、列に振り分けて縮小を最小限にする
    const size = chunk || shown.length;
    const parts = [];
    for (let i = 0; i < shown.length; i += size) parts.push(shown.slice(i, i + size));
    return parts.map((part, i) => `<table><caption>${title} 枚数${i ? "(続き)" : ""}</caption>${part.map(tr).join("")}</table>`).join("");
  }).join("");
}

function render(fc) {
  $("kpis").innerHTML = kpisHTML(fc);
  $("meta").textContent = metaText(fc);
  $("chart").innerHTML = chartSVG(fc, "clip-screen", 420);
  $("tables").innerHTML = tablesHTML();
  $("result").classList.remove("hidden");
  $("print").classList.remove("hidden");
  $("printhint").textContent = "「PDF保存 / 印刷」で出力先に「PDFに保存」を選ぶとA4横1枚のPDFになります。";
  buildSheet(fc);
}

/* 印刷シートを組み立て、高さがA4横1枚に収まるよう縮小率を決める */
function buildSheet(fc) {
  $("sheet-inner").innerHTML = `
    <div class="head"><h1>予約集計・販売予測レポート</h1><span class="note">${esc(metaText(fc))}</span></div>
    <div class="kpis">${kpisHTML(fc)}</div>
    <div class="legend"><span><i style="background:#2878C8"></i>実績</span><span><i style="background:#E37A28"></i>二次近似</span><span><i style="background:#C43E4D"></i>予測</span></div>
    ${chartSVG(fc, "clip-sheet", 260)}
    <div class="tables">${tablesHTML(SHEET_CHUNK)}</div>
    <p class="note" style="margin:6px 0 0;font-size:10px">分類別の数値はCSV行の枚数合計。販売窓口・公演日時は全項目、その他の分類は上位4項目とその他。履歴は日時順に差分を累計へ反映。</p>`;
  fitSheet();
}

function fitSheet() {
  const sheet = $("sheet"), inner = $("sheet-inner"), frame = $("sheet-frame");
  inner.style.transform = "none"; frame.style.height = "auto";
  sheet.classList.add("measuring");
  let h = Infinity, cols = 3;
  for (const n of SHEET_COLS) {
    inner.style.setProperty("--cols", n);
    if (inner.offsetHeight < h) { h = inner.offsetHeight; cols = n; }
  }
  inner.style.setProperty("--cols", cols);
  h = inner.offsetHeight;
  sheet.classList.remove("measuring");
  const s = h > SHEET_MAX_H ? SHEET_MAX_H / h : 1;
  inner.style.transform = `scale(${s})`;
  frame.style.height = Math.floor(h * s) + "px";
  sheet.dataset.scale = s.toFixed(3);
}

const drop = $("drop"), file = $("file");
drop.addEventListener("click", () => file.click());
drop.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); file.click(); } });
file.addEventListener("change", () => file.files[0] && loadFile(file.files[0]));
["dragenter", "dragover"].forEach(ev => drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach(ev => drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.remove("over"); }));
drop.addEventListener("drop", e => e.dataTransfer.files[0] && loadFile(e.dataTransfer.files[0]));
$("run").addEventListener("click", run);
$("target").addEventListener("change", run);
$("print").addEventListener("click", () => { if (lastForecast) fitSheet(); window.print(); });
window.addEventListener("beforeprint", () => { if (lastForecast) fitSheet(); });
})();
