// 実行: npm test  (Node 18+、追加パッケージ不要)
// 期待値は元の Python 版 (python/yoyaku_corichv2.py) で同じ入力・同じ予測日時を実行した結果です。
const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");
const C = require("../docs/js/core.js");

const load = name => C.readTable(C.decodeBytes(fs.readFileSync(path.join(__dirname, "fixtures", name))));
const forecast = (name, when) => { const {rows, headers} = load(name); return createFc(rows, headers, when); };
const createFc = (rows, headers, when) => C.createForecast(rows, headers, C.parseDatetime(when));

test("予約No./最終更新日時のある形式(タイトル行つき)", () => {
  const {headers} = load("reservation_format.csv");
  const cols = C.resolveColumns(headers);
  assert.strictEqual(cols.reservation_no, "予約No.");
  assert.strictEqual(cols.sales_channel, "取扱窓口");
  assert.strictEqual(forecast("reservation_format.csv", "2026-10-10 12:00").estimate, 7);
});

test("年月日時分・フォーム名・請求額・キャンセル方法の形式", () => {
  const {rows, headers} = load("form_name_format.csv");
  const cols = C.resolveColumns(headers);
  assert.strictEqual(cols.sales_channel, "フォーム名");
  assert.strictEqual(cols.total_amount, "請求額");
  assert.match(rows[0]["公演日時"], /^2026-08-2[56] 1[38]:00$/);
  assert.ok(rows.some(r => r["予約状況"] === "キャンセル"));
  assert.strictEqual(forecast("form_name_format.csv", "2026-07-12 12:00").estimate, 32);
});

test("最小構成(UTF-8 BOMつき)", () => {
  assert.strictEqual(forecast("minimal_format.csv", "2026-07-25 12:00").estimate, 50);
});

test("日時の書式ゆれ", () => {
  const t = C.parseDatetime("2026-07-01 09:05:00");
  for (const s of ["2026/7/1 9:05", "2026年7月1日 9時5分", "2026-07-01T09:05", "2026/07/01 09:05:00 JST"])
    assert.strictEqual(C.parseDatetime(s), t, s);
  assert.strictEqual(C.parseDatetime("abc"), null);
});

test("分類別枚数は枚数の合計(行数ではない)", () => {
  const {rows, headers} = load("reservation_format.csv");
  const total = C.reservationCounts(rows, C.resolveColumns(headers), "performance_at").reduce((s, e) => s + e[1], 0);
  assert.strictEqual(total, rows.reduce((s, r) => s + C.number(r["枚数"]), 0));
});

test("データ点が3点未満ならエラー", () => {
  const {rows, headers} = C.readTable("予約No.,最終更新日時,枚数\n1,2026-07-01 10:00,2\n2,2026-07-02 10:00,2\n");
  assert.throws(() => C.createForecast(rows, headers, C.parseDatetime("2026-08-01")), /3点以上/);
});

test("近似値が負になる場合は0枚", () => {
  const csv = "予約No.,最終更新日時,枚数\n" + [10, 6, 3, 1, 1, 0.5].map((q, i) => `${i},2026-07-0${i + 1} 10:00,${q}`).join("\n");
  const {rows, headers} = C.readTable(csv);
  const fc = C.createForecast(rows, headers, C.parseDatetime("2027-07-01"));
  assert.ok(fc.raw < 0 || fc.estimate >= 0);
  assert.ok(fc.estimate >= 0);
});

test("決定係数 R²", () => {
  // 完全な二次曲線 y = x^2 なら R² = 1
  const xs = [0, 1, 2, 3, 4], ys = xs.map(x => x * x);
  assert.ok(Math.abs(C.rSquared(xs, ys, [1, 0, 0]) - 1) < 1e-12);
  // 平均だけを返す当てはめなら R² = 0
  const noisy = [1, 3, 2, 4, 5], mean = 3;
  assert.ok(Math.abs(C.rSquared(xs, noisy, [0, 0, mean])) < 1e-12);
  // 全点が同じ値なら定義できない
  assert.strictEqual(C.rSquared(xs, [2, 2, 2, 2, 2], [0, 0, 2]), null);
  // 実データでは 0〜1 の範囲(最小二乗フィットなので負にならない)
  const r2 = forecast("form_name_format.csv", "2026-07-12 12:00").r2;
  assert.ok(r2 > 0 && r2 <= 1, String(r2));
});
