#!/usr/bin/env python3
"""Aggregate a Japanese event reservation CSV into privacy-conscious reports.

Usage:
    python yoyaku_corichv2.py
    python yoyaku_corichv2.py reservations.csv --out-dir reports

The input CSV is never modified. Reports contain aggregates, not names,
addresses, email addresses, or phone numbers.
"""

from __future__ import annotations

import argparse
import csv
import html
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterable
from zoneinfo import ZoneInfo



# Canonical field names are based on the labels in the request. Common export
# variants are included so the script can work with slightly different headers.
ALIASES = {
    "reservation_no": ["予約No.", "予約No", "予約番号", "予約ID"],
    "received_at": ["受付日時", "予約日時", "申込日時"],
    "updated_at": ["最終更新日時", "更新日時"],
    "status": ["予約状況", "ステータス"],
    "gender": ["性別"],
    "prefecture": ["都道府県"],
    "sales_method": ["販売方法", "登録方法"],
    "page": ["予約ページ", "公演名", "イベント名"],
    "stage": ["ステージ", "公演ステージ", "ステージ名", "公演回", "回"],
    "sales_channel": ["取扱窓口", "窓口", "フォーム名", "登録方法"],
    "total_amount": ["合計金額", "合計", "金額", "請求額"],
    "payment_method": ["支払方法", "決済方法"],
    "payment_status": ["入金状況", "支払状況"],
    "performance_at": ["公演日時", "開催日時"],
    "ticket": ["チケット", "チケット名", "チケット名称"],
    "price_type": ["料金種別", "券種"],
    "unit_price": ["単価", "チケット単価"],
    "quantity": ["枚数", "数量"],
    "seat_no": ["席番号", "座席番号"],
    "ticket_no": ["チケットNo.", "チケットNo", "チケット番号"],
    "cancel_method": ["キャンセル方法"],
}

# 公演日時が「年・月・日・時・分」の列に分かれているCSV用
DATE_PART_HEADERS = {"year": "年", "month": "月", "day": "日", "hour": "時", "minute": "分"}


def clean_header(value: str) -> str:
    return re.sub(r"[\s　]+", "", value or "").replace("＃", "#")


def _known_headers() -> set[str]:
    names = {clean_header(c) for cands in ALIASES.values() for c in cands}
    names |= {clean_header(v) for v in DATE_PART_HEADERS.values()}
    return names


def find_header_row(table: list[list[str]]) -> int:
    """見出し行の位置を返す。1行目がタイトル行（例: リスト_20260718）でも対応する。"""
    known = _known_headers()
    best_index, best_score = 0, 0
    for index, cells in enumerate(table[:15]):
        score = sum(1 for cell in cells if clean_header(cell) in known)
        if score > best_score:
            best_index, best_score = index, score
    return best_index


def add_derived_columns(rows: list[dict[str, str]], headers: list[str]) -> list[str]:
    """CSVに無い項目を、あるデータから組み立てて rows / headers に追加する。

    * 公演日時: 「年」「月」「日」「時」「分」列から作成
    * 予約状況: 「キャンセル方法」列から作成（記入あり=キャンセル）
    """
    by_clean = {clean_header(h): h for h in headers}
    cols = resolve_columns(headers)
    added: list[str] = []

    part = {k: by_clean.get(clean_header(v)) for k, v in DATE_PART_HEADERS.items()}
    if "performance_at" not in cols and part["year"] and part["month"] and part["day"]:
        def build(row: dict[str, str]) -> str:
            nums = {k: (number(row.get(h, "")) if h else None) for k, h in part.items()}
            if nums["year"] is None or nums["month"] is None or nums["day"] is None:
                return ""
            hour = int(nums["hour"] or 0)
            minute = int(nums["minute"] or 0)
            return f"{int(nums['year']):04d}-{int(nums['month']):02d}-{int(nums['day']):02d} {hour:02d}:{minute:02d}"
        for row in rows:
            row["公演日時"] = build(row)
        added.append("公演日時")

    if "status" not in cols and "cancel_method" in cols:
        for row in rows:
            row["予約状況"] = "キャンセル" if row.get(cols["cancel_method"], "").strip() else "有効"
        added.append("予約状況")
    return headers + added


def read_csv(path: Path) -> tuple[list[dict[str, str]], list[str]]:
    last_error = None
    for encoding in ("utf-8-sig", "cp932", "utf-8"):
        try:
            with path.open("r", encoding=encoding, newline="") as f:
                table = list(csv.reader(f))
        except UnicodeDecodeError as exc:
            last_error = exc
            continue
        table = [r for r in table if any(c.strip() for c in r)]
        if not table:
            raise ValueError("CSVにヘッダー行がありません")
        header_index = find_header_row(table)
        headers = [h.strip() for h in table[header_index]]
        rows = []
        for cells in table[header_index + 1:]:
            row = {h: (cells[i].strip() if i < len(cells) else "")
                   for i, h in enumerate(headers) if h}
            rows.append(row)
        headers = [h for h in headers if h]
        headers = add_derived_columns(rows, headers)
        return rows, headers
    raise ValueError(f"文字コードを判定できませんでした: {last_error}")


def resolve_columns(headers: Iterable[str]) -> dict[str, str]:
    by_clean = {clean_header(h): h for h in headers}
    found: dict[str, str] = {}
    for key, candidates in ALIASES.items():
        for candidate in candidates:
            actual = by_clean.get(clean_header(candidate))
            if actual:
                found[key] = actual
                break
    # 同じ列が販売窓口と販売方法の両方に当たった場合は販売窓口を優先する
    if found.get("sales_method") and found.get("sales_method") == found.get("sales_channel"):
        del found["sales_method"]
    return found


def value(row: dict[str, str], columns: dict[str, str], key: str) -> str:
    return row.get(columns.get(key, ""), "").strip()


def number(raw: str) -> float | None:
    if not raw:
        return None
    cleaned = re.sub(r"[^0-9.+-]", "", raw.replace("，", ",").replace(",", ""))
    try:
        return float(cleaned) if cleaned else None
    except ValueError:
        return None


def yen(amount: float) -> str:
    return f"¥{amount:,.0f}"


def write_table(path: Path, headers: list[str], rows: list[list[object]]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        writer.writerows(rows)


def grouped_count(rows: list[dict[str, str]], columns: dict[str, str], key: str) -> list[list[object]]:
    counts = Counter(value(row, columns, key) or "未入力" for row in rows)
    return [[label, count] for label, count in counts.most_common()]


def reservation_counts(rows: list[dict[str, str]], columns: dict[str, str], dimension: str) -> list[list[object]]:
    """Sum ticket quantities by category; each CSV row contributes its quantity."""
    groups: dict[str, float] = defaultdict(float)
    for row in rows:
        label = value(row, columns, dimension) or "未入力"
        qty = number(value(row, columns, "quantity"))
        if qty is not None:
            groups[label] += qty
    return [[label, int(qty) if qty.is_integer() else qty]
            for label, qty in sorted(groups.items(), key=lambda item: (-item[1], item[0]))]


def create_pdf_report(path: Path, rows: list[dict[str, str]], columns: dict[str, str], forecast: dict[str, object]) -> None:
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.lib.units import mm
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.cidfonts import UnicodeCIDFont
        from reportlab.pdfgen import canvas
    except ImportError as exc:
        raise RuntimeError("PDF出力にはReportLabが必要です。README.mdの案内に従ってインストールしてください。") from exc

    pdfmetrics.registerFont(UnicodeCIDFont("HeiseiKakuGo-W5"))
    page_w, page_h = landscape(A4)
    c = canvas.Canvas(str(path), pagesize=(page_w, page_h), pageCompression=1)
    c.setTitle("予約集計・販売予測レポート")
    ink, muted = colors.HexColor("#18324B"), colors.HexColor("#526273")
    blue, orange, red = colors.HexColor("#2878C8"), colors.HexColor("#E37A28"), colors.HexColor("#C43E4D")
    grid = colors.HexColor("#DCE3EB")
    margin = 13*mm
    work_time = datetime.now(ZoneInfo("Asia/Tokyo")).strftime("%Y年%m月%d日 %H:%M:%S")
    c.setFillColor(ink); c.setFont("HeiseiKakuGo-W5", 15)
    c.drawString(margin, page_h-16*mm, "予約集計・販売予測レポート")
    c.setFillColor(muted); c.setFont("HeiseiKakuGo-W5", 7)
    c.drawRightString(page_w-margin, page_h-15*mm, f"作業日時: {work_time}（日本時間）")

    latest_sales = forecast["points"][-1][1]
    c.setFillColor(ink); c.setFont("HeiseiKakuGo-W5", 8)
    c.drawString(margin, page_h-24*mm,
        f"最新累計 {latest_sales:,}枚　｜　履歴行 {forecast['history_rows']:,}行　｜　有効更新 {forecast['valid_updates']:,}件")
    c.setFillColor(red); c.setFont("HeiseiKakuGo-W5", 9)
    c.drawRightString(page_w-margin, page_h-24*mm,
        f"予測日時 {forecast['target']:%Y-%m-%d %H:%M}　予測 {forecast['estimate']:,}枚")
    amounts = [number(value(row, columns, "total_amount")) for row in rows]
    amounts = [n for n in amounts if n is not None]
    quantities = [number(value(row, columns, "quantity")) for row in rows]
    quantities = [n for n in quantities if n is not None]
    metric = []
    if amounts: metric.append(f"CSV行の合計金額 {yen(sum(amounts))}")
    if quantities: metric.append(f"CSV行の枚数合計 {sum(quantities):,.0f}枚")
    if metric:
        c.setFillColor(muted); c.setFont("HeiseiKakuGo-W5", 7)
        c.drawString(margin, page_h-31*mm, "　／　".join(metric))
    c.setFillColor(muted); c.setFont("HeiseiKakuGo-W5", 6)
    c.drawRightString(page_w-margin, page_h-31*mm, f"日時・枚数を読み取れず除外 {forecast['skipped']:,}行")

    # Wide chart area. All actual history points, the quadratic fit, and the target estimate are drawn in the PDF.
    x0, y0 = margin+12*mm, page_h-84*mm
    plot_w, plot_h = page_w-2*margin-18*mm, 42*mm
    points, origin, target = forecast["points"], forecast["origin"], forecast["target"]
    estimate, coeff = forecast["estimate"], forecast["coefficients"]
    xs = [(dt-origin).total_seconds()/86400 for dt, _ in points]
    target_x = (target-origin).total_seconds()/86400
    xmax = max(max(xs), target_x, 1.0)
    ymin = min(0.0, min(y for _, y in points), float(estimate))
    ymax = max(1.0, max(y for _, y in points), float(estimate))
    sx = lambda x: x0 + plot_w*x/xmax
    sy = lambda y: y0 + plot_h*(y-ymin)/(ymax-ymin if ymax != ymin else 1)
    c.setFillColor(ink); c.setFont("HeiseiKakuGo-W5", 7.5)
    c.drawString(margin, page_h-38*mm, "予約更新時刻ごとの累計販売枚数と二次近似")
    c.setStrokeColor(grid); c.setLineWidth(0.35); c.setFont("HeiseiKakuGo-W5", 5.5)
    for i in range(4):
        yv = ymin+(ymax-ymin)*i/3
        yp = sy(yv); c.line(x0, yp, x0+plot_w, yp)
        c.setFillColor(muted); c.drawRightString(x0-2*mm, yp-2, f"{yv:.0f}")
    c.setStrokeColor(blue); c.setFillColor(blue); c.setLineWidth(1)
    for i, (x, (_, y)) in enumerate(zip(xs, points)):
        if i:
            c.line(sx(xs[i-1]), sy(points[i-1][1]), sx(x), sy(y))
        c.circle(sx(x), sy(y), 1.25, stroke=0, fill=1)
    a, b, d = coeff
    curve = [(sx(xmax*i/100), sy(a*(xmax*i/100)**2+b*(xmax*i/100)+d)) for i in range(101)]
    c.setStrokeColor(orange); c.setLineWidth(1.4)
    line = c.beginPath(); line.moveTo(*curve[0])
    for point in curve[1:]: line.lineTo(*point)
    c.drawPath(line, stroke=1, fill=0)
    c.setFillColor(red); c.circle(sx(target_x), sy(float(estimate)), 3, stroke=0, fill=1)
    c.setFillColor(muted); c.setFont("HeiseiKakuGo-W5", 5.5)
    for i in range(5):
        day = xmax*i/4
        tick_time = origin+timedelta(days=day)
        c.drawCentredString(sx(day), y0-2.0*mm, tick_time.strftime("%m/%d"))
        c.drawCentredString(sx(day), y0-4.5*mm, tick_time.strftime("%H:%M"))
    c.setFillColor(blue); c.circle(page_w-margin-51*mm, page_h-38*mm, 1.8, stroke=0, fill=1)
    c.setFillColor(muted); c.drawString(page_w-margin-48*mm, page_h-39*mm, "実績")
    c.setStrokeColor(orange); c.line(page_w-margin-37*mm, page_h-38*mm, page_w-margin-32*mm, page_h-38*mm)
    c.setFillColor(muted); c.drawString(page_w-margin-30*mm, page_h-39*mm, "二次近似")
    c.setFillColor(red); c.circle(page_w-margin-13*mm, page_h-38*mm, 2.2, stroke=0, fill=1)
    c.setFillColor(muted); c.drawString(page_w-margin-10*mm, page_h-39*mm, "予測")

    # Three compact columns keep the complete report on one A4 landscape page.
    sections = [
        ("販売窓口別", "sales_channel", "販売窓口"),
        ("公演日時別", "performance_at", "公演日時"),
        ("予約状況別", "status", "予約状況"),
        ("入金状況別", "payment_status", "入金状況"),
        ("支払方法別", "payment_method", "支払方法"),
        ("料金種別別", "price_type", "料金種別"),
        ("チケット別", "ticket", "チケット"),
        ("販売方法別", "sales_method", "販売方法"),
        ("性別", "gender", "性別"),
        ("都道府県別", "prefecture", "都道府県"),
    ]
    groups = [[sections[0]], [sections[1]], sections[2:]]
    top_y = page_h-91*mm
    table_bottom = 12*mm
    col_gap = 7*mm
    col_w = (page_w-2*margin-2*col_gap)/3
    for col_index, group in enumerate(groups):
        x = margin+col_index*(col_w+col_gap)
        y = top_y
        for title, key, label in group:
            c.setFillColor(ink); c.roundRect(x, y-10, col_w, 11, 2, stroke=0, fill=1)
            c.setFillColor(colors.white); c.setFont("HeiseiKakuGo-W5", 6.5)
            c.drawString(x+3, y-7.5, title+" 枚数")
            y -= 14
            if key not in columns:
                c.setFillColor(muted); c.setFont("HeiseiKakuGo-W5", 5.8)
                c.drawString(x+3, y-5, f"「{label}」列なし")
                y -= 12
                continue
            entries = reservation_counts(rows, columns, key)
            if key == "performance_at":
                def performance_order(item):
                    try:
                        return (0, parse_datetime(str(item[0])))
                    except ValueError:
                        return (1, datetime.max)
                entries.sort(key=performance_order)
            if col_index < 2:
                available = max(1, y-table_bottom-3)
                row_h = min(8, available/max(1, len(entries)))
                font_size = max(2, min(6, row_h*0.72))
                shown = entries
            else:
                shown, rest = entries[:2], entries[2:]
                if rest: shown.append(["その他", sum(count for _, count in rest)])
                row_h, font_size = 8, 5.5
                inline = "　/　".join(f"{name} {count}枚" for name, count in shown)
                while pdfmetrics.stringWidth(inline, "HeiseiKakuGo-W5", font_size) > col_w-6 and font_size > 3:
                    font_size -= 0.5
                c.setFont("HeiseiKakuGo-W5", font_size)
                c.setFillColor(ink)
                c.drawString(x+3, y-5, inline or "該当データなし")
                y -= row_h+3
                continue
            c.setFont("HeiseiKakuGo-W5", font_size)
            for name, count in shown:
                text = str(name)
                c.setFillColor(muted if name == "その他" else ink)
                text_y = y-max(1, min(row_h-0.5, (row_h+font_size)/2))
                label_size = font_size
                while pdfmetrics.stringWidth(text, "HeiseiKakuGo-W5", label_size) > col_w-30 and label_size > 2:
                    label_size -= 0.5
                c.setFont("HeiseiKakuGo-W5", label_size)
                c.drawString(x+3, text_y, text)
                c.setFont("HeiseiKakuGo-W5", font_size)
                c.drawRightString(x+col_w-3, text_y, f"{count:,}")
                y -= row_h
            if col_index == 2:
                y -= 4

    c.setFillColor(muted); c.setFont("HeiseiKakuGo-W5", 5.5)
    c.drawString(margin, 5*mm,
        "分類別数値はCSV行の枚数合計。販売窓口・公演日時は全項目を掲載。その他の分類は上位2項目とその他。履歴は日時順に差分を累計へ反映。")
    c.save()



DATE_FORMATS = (
    "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M",
    "%Y/%m/%d %H:%M", "%Y-%m-%d", "%Y/%m/%d",
)


def parse_datetime(text: str) -> datetime:
    value = text.strip()
    value = re.sub(r"[（(]\s*[月火水木金土日](?:曜日)?\s*[）)]", "", value)
    value = value.replace("年", "-").replace("月", "-").replace("日", " ")
    value = value.replace("時", ":").replace("分", ":").replace("秒", "")
    value = re.sub(r"\s*(?:JST|日本時間)$", "", value, flags=re.IGNORECASE).strip()
    value = re.sub(r"\s+", " ", value)
    value = re.sub(r":+$", "", value)
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        for fmt in DATE_FORMATS:
            try:
                return datetime.strptime(value, fmt)
            except ValueError:
                pass
    raise ValueError(f"日時を読み取れません: {text!r}（例: 2026-12-31 18:00）")


def parse_number(text: str) -> float | None:
    cleaned = re.sub(r"[^0-9.+-]", "", (text or "").replace(",", "").replace("，", ""))
    try:
        return float(cleaned) if cleaned else None
    except ValueError:
        return None


def find_column(headers: list[str], candidates: tuple[str, ...]) -> str | None:
    normalize = lambda s: re.sub(r"[\s　]+", "", s)
    by_normalized = {normalize(h): h for h in headers}
    return next((by_normalized[normalize(c)] for c in candidates if normalize(c) in by_normalized), None)


def solve3(matrix: list[list[float]], rhs: list[float]) -> list[float]:
    """Solve a 3x3 linear system with Gaussian elimination and pivoting."""
    a = [matrix[i][:] + [rhs[i]] for i in range(3)]
    for col in range(3):
        pivot = max(range(col, 3), key=lambda row: abs(a[row][col]))
        if abs(a[pivot][col]) < 1e-12:
            raise ValueError("近似計算に必要なデータ点が不足しています（異なる日時が3点以上必要）")
        a[col], a[pivot] = a[pivot], a[col]
        divisor = a[col][col]
        a[col] = [v / divisor for v in a[col]]
        for row in range(3):
            if row != col:
                factor = a[row][col]
                a[row] = [a[row][j] - factor * a[col][j] for j in range(4)]
    return [a[i][3] for i in range(3)]


def quadratic_fit(xs: list[float], ys: list[float]) -> tuple[float, float, float]:
    sums = [sum(x ** power for x in xs) for power in range(5)]
    rhs = [sum((x ** power) * y for x, y in zip(xs, ys)) for power in range(3)]
    matrix = [[sums[row + col] for col in range(3)] for row in range(3)]
    # Coefficients are returned as c + b*x + a*x^2.
    c, b, a = solve3(matrix, rhs)
    return a, b, c


def svg_chart(points: list[tuple[datetime, int]], target: datetime, estimate: float,
              coefficients: tuple[float, float, float], origin: datetime, out_path: Path) -> None:
    width, height = 1000, 600
    left, right, top, bottom = 85, 35, 40, 75
    plot_w, plot_h = width - left - right, height - top - bottom
    max_day = max((target - origin).total_seconds() / 86400, 1)
    max_y = max(max(y for _, y in points), estimate, 1)
    y_top = max_y * 1.12
    sx = lambda d: left + (d / max_day) * plot_w
    sy = lambda y: top + plot_h - (y / y_top) * plot_h
    a, b, c = coefficients
    curve = []
    for i in range(101):
        day = max_day * i / 100
        x = sx(day)
        y = sy(a * day * day + b * day + c)
        curve.append(f"{x:.1f},{y:.1f}")
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
             '<rect width="100%" height="100%" fill="white"/>',
             '<style>text{font-family:Arial,sans-serif;fill:#243247}.grid{stroke:#dce3eb;stroke-width:1}.actual{fill:#2878c8}.fit{fill:none;stroke:#e37a28;stroke-width:3}.target{fill:#c43e4d}</style>',
             '<text x="500" y="25" text-anchor="middle" font-size="18">累計販売枚数と二次近似</text>']
    for i in range(6):
        yval = y_top * i / 5
        ypix = sy(yval)
        parts += [f'<line class="grid" x1="{left}" y1="{ypix:.1f}" x2="{width-right}" y2="{ypix:.1f}"/>',
                  f'<text x="{left-12}" y="{ypix+5:.1f}" text-anchor="end" font-size="12">{yval:.0f}</text>']
    for i in range(6):
        day = max_day * i / 5
        xpix = sx(day)
        label = html.escape((origin + __import__("datetime").timedelta(days=day)).strftime("%Y-%m-%d"))
        parts += [f'<line class="grid" x1="{xpix:.1f}" y1="{top}" x2="{xpix:.1f}" y2="{height-bottom}"/>',
                  f'<text x="{xpix:.1f}" y="{height-bottom+22}" text-anchor="middle" font-size="11">{label}</text>']
    parts.append(f'<polyline class="fit" points="{" ".join(curve)}"/>')
    for dt, value in points:
        day = (dt - origin).total_seconds() / 86400
        parts.append(f'<circle class="actual" cx="{sx(day):.1f}" cy="{sy(value):.1f}" r="4"><title>{html.escape(dt.strftime("%Y-%m-%d %H:%M"))}: {value}枚</title></circle>')
    target_day = (target - origin).total_seconds() / 86400
    parts.append(f'<circle class="target" cx="{sx(target_day):.1f}" cy="{sy(estimate):.1f}" r="7"><title>予測: {estimate:.1f}枚</title></circle>')
    parts += [f'<text x="{left + plot_w/2:.1f}" y="{height-15}" text-anchor="middle" font-size="13">最終更新日時</text>',
              f'<text transform="translate(20 {top + plot_h/2}) rotate(-90)" text-anchor="middle" font-size="13">累計販売枚数</text>',
              f'<circle class="actual" cx="{left+15}" cy="{height-35}" r="4"/><text x="{left+25}" y="{height-31}" font-size="12">実績</text>',
              f'<line class="fit" x1="{left+90}" y1="{height-35}" x2="{left+115}" y2="{height-35}"/><text x="{left+120}" y="{height-31}" font-size="12">二次近似</text>',
              f'<circle class="target" cx="{left+220}" cy="{height-35}" r="6"/><text x="{left+232}" y="{height-31}" font-size="12">予測日時</text>',
              '</svg>']
    out_path.write_text("\n".join(parts), encoding="utf-8")


def create_forecast(csv_file: Path, target_text: str) -> dict[str, object]:
    if not csv_file.is_file():
        raise ValueError(f"CSVファイルが見つかりません: {csv_file}")
    target = parse_datetime(target_text)
    rows, headers = read_csv(csv_file)
    # 更新履歴の列が無いCSV（受付日時のみ）では受付日時を時刻軸に使う
    updated_col = find_column(headers, ("最終更新日時", "更新日時", "受付日時", "予約日時", "申込日時"))
    quantity_col = find_column(headers, ("枚数", "数量"))
    reservation_col = find_column(headers, ("予約No.", "予約No", "予約番号", "予約ID"))
    status_col = find_column(headers, ("予約状況", "ステータス"))
    cancel_col = find_column(headers, ("キャンセル方法",))
    if not updated_col or not quantity_col:
        raise ValueError("CSVに「最終更新日時」または「受付日時」と、「枚数」（または「数量」）の列が必要です")

    # Preserve every historical row. Rows sharing a reservation and update time
    # are one snapshot (often several ticket types); apply only the change from
    # that reservation's preceding snapshot to avoid counting edits as new sales.
    snapshots: dict[str, dict[datetime, dict[str, object]]] = defaultdict(dict)
    skipped = 0
    skipped_datetime = 0
    skipped_quantity = 0
    examples: list[tuple[str, str]] = []
    for index, row in enumerate(rows):
        try:
            updated = parse_datetime(row.get(updated_col, ""))
            quantity = parse_number(row.get(quantity_col, ""))
            if quantity is None:
                skipped += 1
                skipped_quantity += 1
                if len(examples) < 5:
                    examples.append((row.get(updated_col, ""), row.get(quantity_col, "")))
                continue
            reservation_id = row.get(reservation_col, "").strip() if reservation_col else ""
            booking_key = reservation_id or f"__row_{index}"
            snapshot = snapshots[booking_key].setdefault(updated, {"quantity": 0.0, "cancelled": False})
            snapshot["quantity"] = float(snapshot["quantity"]) + quantity
            status = row.get(status_col, "").strip().lower() if status_col else ""
            if any(word in status for word in ("取消", "キャンセル", "cancel", "無効")):
                snapshot["cancelled"] = True
            if cancel_col and row.get(cancel_col, "").strip():
                snapshot["cancelled"] = True
        except ValueError:
            skipped += 1
            skipped_datetime += 1
            if len(examples) < 5:
                examples.append((row.get(updated_col, ""), row.get(quantity_col, "")))
    if not snapshots:
        sample_text = " / ".join(f"日時={dt!r}, 枚数={qty!r}" for dt, qty in examples) or "データ行がありません"
        raise ValueError(
            f"日時と枚数を読み取れる行がありません。認識列: 日時={updated_col!r}, 枚数={quantity_col!r}; "
            f"日時を読めなかった行={skipped_datetime}, 枚数を読めなかった行={skipped_quantity}; "
            f"値の例: {sample_text}"
        )

    increments: dict[datetime, float] = defaultdict(float)
    valid_updates = 0
    for history in snapshots.values():
        previous_quantity = 0.0
        for dt, snapshot in sorted(history.items()):
            valid_updates += 1
            current_quantity = 0.0 if snapshot["cancelled"] else float(snapshot["quantity"])
            increments[dt] += current_quantity - previous_quantity
            previous_quantity = current_quantity

    event_points = sorted(increments.items())
    origin = event_points[0][0]
    points: list[tuple[datetime, int]] = []
    running = 0.0
    for dt, quantity in event_points:
        running += quantity
        points.append((dt, round(running)))
    if len(points) < 3:
        raise ValueError(f"二次近似には予約更新時刻が異なるデータが3点以上必要です（現在{len(points)}点）")

    xs = [(dt - origin).total_seconds() / 86400 for dt, _ in points]
    ys = [float(count) for _, count in points]
    coefficients = quadratic_fit(xs, ys)
    target_x = (target - origin).total_seconds() / 86400
    estimate = coefficients[0] * target_x**2 + coefficients[1] * target_x + coefficients[2]
    return {
        "target": target,
        "estimate": max(0, round(estimate)),
        "points": points,
        "origin": origin,
        "coefficients": coefficients,
        "skipped": skipped,
        "history_rows": len(rows),
        "valid_updates": valid_updates,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="予約CSVの集計レポートを作成します")
    parser.add_argument("csv_file", type=Path, nargs="?", help="分析するCSVファイル（省略時は実行後に入力）")
    parser.add_argument("--out-dir", type=Path, default=Path("reservation_report"), help="レポート出力先")
    args = parser.parse_args()

    if args.csv_file is None:
        try:
            entered_path = input("予約データのパスを入力してください: ").strip().strip('"').strip("'")
        except EOFError:
            parser.error("予約データのパスを読み取れませんでした")
        if not entered_path:
            parser.error("予約データのパスが入力されていません")
        args.csv_file = Path(entered_path).expanduser()
    if not args.csv_file.is_file():
        parser.error(f"入力ファイルが見つかりません: {args.csv_file}")
    try:
        rows, headers = read_csv(args.csv_file)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    cols = resolve_columns(headers)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    report_lines = [
        "予約データ集計レポート",
        f"入力ファイル: {args.csv_file.name}",
        f"データ行数: {len(rows):,}",
        f"予約件数: {len({value(r, cols, 'reservation_no') for r in rows if value(r, cols, 'reservation_no')}) or len(rows):,}（予約No.が複数行に分かれるCSVでは予約No.で重複を除外）",
        "",
        "金額集計",
    ]

    total_values = [number(value(r, cols, "total_amount")) for r in rows]
    totals = [n for n in total_values if n is not None]
    quantity_values = [number(value(r, cols, "quantity")) for r in rows]
    quantities = [n for n in quantity_values if n is not None]
    unit_values = [number(value(r, cols, "unit_price")) for r in rows]
    units = [n for n in unit_values if n is not None]
    ticket_sales = sum((u * q) for u, q in zip(unit_values, quantity_values) if u is not None and q is not None)
    if totals:
        report_lines.extend([f"合計金額の合計（入力済み行）: {yen(sum(totals))}", f"合計金額の平均（入力済み行）: {yen(sum(totals) / len(totals))}"])
    else:
        report_lines.append("合計金額: 集計できません（該当列なし、または数値がありません）")
    if quantities:
        report_lines.append(f"チケット枚数の合計: {sum(quantities):,.0f} 枚")
    if units and quantities:
        report_lines.append(f"単価×枚数による売上推計（行ごとの単価・枚数から算出）: {yen(ticket_sales)}")
    report_lines += ["", "項目別集計（CSVファイルも出力）"]

    dimensions = [
        ("status", "予約状況", "by_status.csv"),
        ("payment_status", "入金状況", "by_payment_status.csv"),
        ("payment_method", "支払方法", "by_payment_method.csv"),
        ("performance_at", "公演日時", "by_performance.csv"),
        ("page", "予約ページ・公演名", "by_page.csv"),
        ("price_type", "料金種別", "by_price_type.csv"),
        ("sales_channel", "取扱窓口", "by_sales_channel.csv"),
        ("sales_method", "販売方法", "by_sales_method.csv"),
        ("gender", "性別", "by_gender.csv"),
        ("prefecture", "都道府県", "by_prefecture.csv"),
    ]
    for key, label, filename in dimensions:
        if key not in cols:
            continue
        grouped = grouped_count(rows, cols, key)
        report_lines.append(f"{label}: " + ("、".join(f"{name} {count}件" for name, count in grouped[:8]) or "データなし"))

    target_datetime = input("予測したい日時を入力してください（例: 2026-12-31 18:00）: ").strip().strip('"').strip("'")
    if not target_datetime:
        parser.error("予測日時が入力されていません")
    try:
        forecast = create_forecast(args.csv_file, target_datetime)
    except (OSError, ValueError) as exc:
        parser.error(f"予測を作成できませんでした: {exc}")
    pdf_path = args.out_dir / "reservation_analysis.pdf"
    try:
        create_pdf_report(pdf_path, rows, cols, forecast)
    except RuntimeError as exc:
        parser.error(str(exc))
    print(f"分析完了: {args.out_dir.resolve()}")
    print(f"予測販売枚数: {forecast['estimate']:,} 枚")
    print(f"分析結果PDF: {pdf_path.resolve()}")
    print(f"\n入力列から認識した項目: {', '.join(cols) if cols else 'なし'}")
    if not cols:
        print("ヘッダーが想定と異なるようです。CSVの1行目を確認してください。")
        print("検出したヘッダー: " + ", ".join(headers))
    return 0


if __name__ == "__main__":
    sys.exit(main())

