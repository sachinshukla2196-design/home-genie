"""Phase 5 (instruction sections 9, 10, 12): PDF and Excel statements with date filters.

One builder for every statement (HomeGenie earnings and withdrawals, vendor settlement statement, admin financial dashboard), so
the layout, the formula safety and the audit are the same everywhere. Amounts arrive as integer paise and are printed as rupees
with two decimals; nothing is rounded twice.

Safety: every text cell goes through exports.csv_cell (a value starting with = + - @ cannot become a spreadsheet formula), and the
Excel writer stores text as text. PDF uses the built-in Helvetica font, which covers English and the rupee amounts; text in other
scripts (for example a Hindi name) is printed with unsupported characters replaced, and that limitation is stated in the footer.
"""
import io
from datetime import datetime, timezone

from fastapi.responses import Response

XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def rupees(paise) -> str:
    p = int(paise or 0)
    sign = "-" if p < 0 else ""
    p = abs(p)
    return f"{sign}{p // 100:,}.{p % 100:02d}"


def _cell(v):
    from exports import csv_cell
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return v
    return str(csv_cell("" if v is None else v))


def build_xlsx(title: str, meta: list, headers: list, rows: list, totals: list = None) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    ws = wb.active
    ws.title = "Statement"
    ws.append([_cell(title)])
    ws["A1"].font = Font(bold=True, size=13)
    for k, v in meta:
        ws.append([_cell(k), _cell(v)])
    ws.append([])
    ws.append([_cell(h) for h in headers])
    for c in ws[ws.max_row]:
        c.font = Font(bold=True)
    for r in rows:
        ws.append([_cell(v) for v in r])
    if totals:
        ws.append([_cell(v) for v in totals])
        for c in ws[ws.max_row]:
            c.font = Font(bold=True)
    for row in ws.iter_rows():
        for c in row:
            if isinstance(c.value, str):
                c.data_type = "s"                       # text stays text (no formula, no number guessing)
    for col in ws.columns:
        width = max((len(str(c.value)) for c in col if c.value is not None), default=8)
        ws.column_dimensions[col[0].column_letter].width = min(max(width + 2, 10), 48)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _latin(v) -> str:
    return str(v if v is not None else "").encode("latin-1", "replace").decode("latin-1")


def build_pdf(title: str, meta: list, headers: list, rows: list, totals: list = None) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=28, rightMargin=28, topMargin=28, bottomMargin=28,
                            title=_latin(title), author="Home Genies")
    st = getSampleStyleSheet()
    small = st["BodyText"].clone("small", fontSize=7.5, leading=9)
    story = [Paragraph(_latin(title), st["Title"])]
    for k, v in meta:
        story.append(Paragraph(f"<b>{_latin(k)}</b>: {_latin(v)}", st["BodyText"]))
    story.append(Spacer(1, 8))
    data = [[Paragraph(f"<b>{_latin(h)}</b>", small) for h in headers]]
    data += [[Paragraph(_latin(_cell(v)), small) for v in r] for r in rows]
    if totals:
        data.append([Paragraph(f"<b>{_latin(v)}</b>", small) for v in totals])
    if len(data) == 1:
        data.append([Paragraph("No entries in this period.", small)] + [""] * (len(headers) - 1))
    t = Table(data, repeatRows=1)
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#c9b99a")),
                           ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f3ead8")), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story += [t, Spacer(1, 8), Paragraph(
        _latin(f"Generated {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}. Amounts in INR. Characters outside the "
               "PDF font are shown as '?'; the Excel statement keeps them."), small)]
    doc.build(story)
    return buf.getvalue()


def file_response(fmt: str, title: str, meta: list, headers: list, rows: list, filename: str, export_id: str, totals: list = None) -> Response:
    if fmt == "xlsx":
        body, mt, ext = build_xlsx(title, meta, headers, rows, totals), XLSX_TYPE, "xlsx"
    else:
        body, mt, ext = build_pdf(title, meta, headers, rows, totals), "application/pdf", "pdf"
    return Response(content=body, media_type=mt, headers={"Content-Disposition": f'attachment; filename="{filename}.{ext}"',
                                                         "X-Export-Id": export_id, "Cache-Control": "no-store"})
