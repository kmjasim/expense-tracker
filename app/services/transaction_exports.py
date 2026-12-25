from datetime import datetime
from decimal import Decimal
from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.services.transaction_queries import (
    _bdt_recipient_groups,
    _bdt_recipient_identity,
    _is_bdt_sent_to_other_recipient,
    _is_credit_card_settlement_row,
    _txn_type_value,
)
from app.utils.csv_export import csv_cell

from ..models import (
    TxnType,
)


def _bdt_export_detail(row):
    return [
        row.date.isoformat(),
        _txn_type_value(row),
        row.account.name if row.account else "",
        _bdt_recipient_identity(row)[1],
        row.note or "",
        str(row.amount or 0),
        "Pending" if row.is_pending else "Completed",
    ]


def _write_bdt_report_csv(writer, rows):
    groups = _bdt_recipient_groups(rows)
    header = ["Date", "Type", "Account", "Recipient", "Note", "Amount (BDT)", "Status"]

    def detail(row):
        values = _bdt_export_detail(row)
        writer.writerow([csv_cell(v) if i != 5 else v for i, v in enumerate(values)])

    writer.writerow(["BDT Transactions"])
    writer.writerow(header)
    for row in rows:
        detail(row)
    writer.writerow([])
    writer.writerow(["Recipient totals - all filtered transactions"])
    writer.writerow(["Recipient", "Transactions", "Total sent (BDT)", "Total received (BDT)"])
    for group in groups:
        writer.writerow(
            [
                csv_cell(group["name"]),
                len(group["rows"]),
                str(group["sent"]),
                str(group["received"]),
            ]
        )
    writer.writerow([])
    writer.writerow(["Recipient transaction breakdown"])
    for group in groups:
        writer.writerow([csv_cell(group["name"])])
        writer.writerow(header)
        for row in group["rows"]:
            detail(row)
        writer.writerow([])


def _append_bdt_recipient_pdf(story, rows, normal, width):
    """PDF equivalent of the recipient accordion, with every detail expanded."""
    groups = _bdt_recipient_groups(rows)
    heading = ParagraphStyle(
        "RecipientHeading", parent=normal, keepWithNext=True, spaceBefore=8, spaceAfter=6
    )

    def para(value):
        return Paragraph(escape(str(value)), normal)

    def table(data, ratios):
        tbl = Table(
            [[para(v) for v in row] for row in data],
            colWidths=[width * r for r in ratios],
            repeatRows=1,
        )
        tbl.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e2e8f0")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#cbd5e1")),
                    ("TOPPADDING", (0, 0), (-1, -1), 6),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ]
            )
        )
        story.append(tbl)

    story.append(Spacer(0, 16))
    story.append(Paragraph("Recipient totals - all filtered transactions", heading))
    data = [["Recipient", "Transactions", "Sent (BDT)", "Received (BDT)"]]
    for group in groups:
        data.append(
            [
                group["name"],
                len(group["rows"]),
                f"{group['sent']:,.2f}",
                f"{group['received']:,.2f}",
            ]
        )
    table(data, [0.37, 0.15, 0.24, 0.24])
    for group in groups:
        story.append(Spacer(0, 12))
        story.append(Paragraph(escape(group["name"]) + " - transaction breakdown", heading))
        data = [["Date / Type", "Account / Status", "Note", "Amount (BDT)"]]
        for row in group["rows"]:
            data.append(
                [
                    row.date.isoformat() + " / " + _txn_type_value(row),
                    (row.account.name if row.account else "-")
                    + " / "
                    + ("Pending" if row.is_pending else "Completed"),
                    row.note or "-",
                    f"{Decimal(str(row.amount or 0)):,.2f}",
                ]
            )
        table(data, [0.24, 0.24, 0.32, 0.20])


def _fmt_amt(cur: str, amount_float: float) -> str:
    sym = "KRW" if cur == "KRW" else "BDT"
    return f"{sym}{amount_float:,.2f}"


def _cat_or_recipient(cur: str, row) -> str:
    """Show 'Recipient' for transfer types (with BDT Self fallback), Settlement label, else Category."""
    ttype = row.type.value if hasattr(row.type, "value") else str(row.type)
    note = row.note or ""
    if "credit card settlement" in note.lower():
        return "Settlement"
    if ttype in ("transfer_domestic", "transfer_international"):
        return (row.recipient_name or ("Self" if cur == "BDT" else "")) or "—"
    return getattr(row, "category_name", None) or "Uncategorized"


def _page_decor(canvas, doc, FONT_NAME: str):
    """Footer with page number + generated timestamp; subtle header/footer lines."""
    canvas.saveState()

    # Header rule
    y_top = doc.height + doc.topMargin + 2 * mm
    canvas.setStrokeColor(colors.HexColor("#e6e6e6"))
    canvas.setLineWidth(0.6)
    canvas.line(15 * mm, y_top, doc.width + doc.leftMargin, y_top)

    # Footer rule
    canvas.line(15 * mm, 15 * mm, doc.width + doc.leftMargin, 15 * mm)

    # Page number (left)
    canvas.setFont(FONT_NAME, 8)
    canvas.setFillColor(colors.HexColor("#666666"))
    canvas.drawString(15 * mm, 11 * mm, f"Page {canvas.getPageNumber()}")

    # Timestamp (right)
    ts = datetime.now().strftime("%Y-%m-%d %H:%M")
    w = canvas.stringWidth(ts, FONT_NAME, 8)
    canvas.drawString(doc.width + doc.leftMargin - w, 11 * mm, ts)

    canvas.restoreState()


def build_transaction_report_pdf(cur: str, rows, from_str: str, to_str: str):
    """
    Multi-page PDF:
    - Header bar "Transaction Report"
    - Period + total count
    - Cards:
        * KRW: Income / Expense / Net
        * BDT: ONE card: Total Transferred to Others
    - Table: Date | Category/Recipient | Note | Amount
    """
    # --- font ---
    try:
        pdfmetrics.registerFont(TTFont("NotoSans", "static/fonts/NotoSans-Regular.ttf"))
        FONT_NAME = "NotoSans"
    except Exception:
        FONT_NAME = "Helvetica"

    buf = BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=landscape(A4) if cur == "BDT" else A4,
        leftMargin=15 * mm,
        rightMargin=15 * mm,
        topMargin=22 * mm,
        bottomMargin=20 * mm,
    )

    styles = getSampleStyleSheet()
    # add new styles only
    styles.add(
        ParagraphStyle(
            name="HeaderBar", fontName=FONT_NAME, fontSize=16, textColor=colors.white, alignment=1
        )
    )
    styles.add(
        ParagraphStyle(
            name="Muted", fontName=FONT_NAME, fontSize=8, textColor=colors.HexColor("#666666")
        )
    )
    styles.add(
        ParagraphStyle(
            name="TH", fontName=FONT_NAME, fontSize=9, textColor=colors.white, alignment=1
        )
    )
    normal = styles["Normal"]
    normal.fontName = FONT_NAME
    normal.fontSize = 9

    story = []

    # Header bar
    header_tbl = Table(
        [[Paragraph("Transaction Report", styles["HeaderBar"])]], colWidths=[doc.width]
    )
    header_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#1f2937")),
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 8),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
            ]
        )
    )
    story.append(header_tbl)
    story.append(Spacer(0, 6))

    # Period & count
    story.append(Paragraph(f"Period: {from_str or 'Start'} → {to_str or 'Today'}", normal))
    story.append(Paragraph(f"Total Transactions: {len(rows)}", normal))
    story.append(Spacer(0, 8))

    # ----- Cards section -----
    if cur == "BDT":
        total_sent_to_others = sum(
            abs(Decimal(str(t.amount or 0))) for t in rows if _is_bdt_sent_to_other_recipient(t)
        )

        total_received_self = sum(
            Decimal(str(t.amount or 0))
            for t in rows
            if _txn_type_value(t) == "transfer_international"
            and not t._external
            and Decimal(str(t.amount or 0)) > 0
        )

        card1 = Table(
            [
                [
                    Paragraph("Total Sent to Other Recipients", normal),
                    Paragraph(
                        f"<font color='#dc3545'><b>{_fmt_amt(cur, total_sent_to_others)}</b></font>",
                        normal,
                    ),
                ]
            ],
            colWidths=[doc.width * 0.65, doc.width * 0.35],
        )

        card1.setStyle(
            TableStyle(
                [
                    ("BOX", (0, 0), (-1, -1), 0.8, colors.HexColor("#d1d5db")),
                    ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
                    ("ALIGN", (1, 0), (1, 0), "RIGHT"),
                    ("TOPPADDING", (0, 0), (-1, -1), 9),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 9),
                    ("LEFTPADDING", (0, 0), (-1, -1), 9),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 9),
                ]
            )
        )

        card2 = Table(
            [
                [
                    Paragraph("Received to Self", normal),
                    Paragraph(
                        f"<font color='#198754'><b>{_fmt_amt(cur, total_received_self)}</b></font>",
                        normal,
                    ),
                ]
            ],
            colWidths=[doc.width * 0.65, doc.width * 0.35],
        )

        card2.setStyle(
            TableStyle(
                [
                    ("BOX", (0, 0), (-1, -1), 0.8, colors.HexColor("#d1d5db")),
                    ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
                    ("ALIGN", (1, 0), (1, 0), "RIGHT"),
                    ("TOPPADDING", (0, 0), (-1, -1), 9),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 9),
                    ("LEFTPADDING", (0, 0), (-1, -1), 9),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 9),
                ]
            )
        )

        cards_row = Table(
            [[card1], [card2]],
            colWidths=[doc.width],
        )

        cards_row.setStyle(
            TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                ]
            )
        )

        story.append(cards_row)
        story.append(Spacer(0, 12))

    else:
        # KRW: Income / Expense / Net
        # Important:
        # - Credit card settlement rows are shown in the table
        # - But settlement amount is excluded from Expense and Net calculation

        income = sum(
            float(t.amount or 0)
            for t in rows
            if float(t.amount or 0) > 0 and t.type == TxnType.income
        )

        expense = sum(
            abs(float(t.amount or 0)) for t in rows if float(t.amount or 0) < 0 and t._spent
        )

        settlement_total = sum(
            abs(float(t.amount or 0))
            for t in rows
            if float(t.amount or 0) < 0 and _is_credit_card_settlement_row(t)
        )

        net = income - expense

        def _mini_card(title, value_html):
            return Table(
                [[Paragraph(title, normal), Paragraph(value_html, normal)]],
                style=TableStyle(
                    [
                        ("BOX", (0, 0), (-1, -1), 0.8, colors.HexColor("#d1d5db")),
                        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
                        ("ALIGN", (1, 0), (1, 0), "RIGHT"),
                        ("TOPPADDING", (0, 0), (-1, -1), 8),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                        ("LEFTPADDING", (0, 0), (-1, -1), 8),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                    ]
                ),
            )

        income_card = _mini_card(
            "Income", f"<font color='#198754'><b>{_fmt_amt(cur, income)}</b></font>"
        )

        expense_card = _mini_card(
            "Expense", f"<font color='#dc3545'><b>{_fmt_amt(cur, expense)}</b></font>"
        )

        net_color = "#198754" if net >= 0 else "#dc3545"
        net_card = _mini_card(
            "Net", f"<font color='{net_color}'><b>{_fmt_amt(cur, net)}</b></font>"
        )

        settlement_card = _mini_card(
            "Card Settlement",
            f"<font color='#0d6efd'><b>{_fmt_amt(cur, settlement_total)}</b></font>",
        )

        cards = [income_card, expense_card, net_card, settlement_card]

        # 2 cards per row
        card_width = doc.width / 2

        card_rows = []
        for i in range(0, len(cards), 2):
            row = cards[i : i + 2]

            # If odd number of cards, add empty cell
            if len(row) == 1:
                row.append("")

            card_rows.append(row)

        cards_row = Table(
            card_rows,
            colWidths=[card_width, card_width],
        )

        cards_row.setStyle(
            TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 4),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                    ("TOPPADDING", (0, 0), (-1, -1), 4),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ]
            )
        )

        story.append(cards_row)

    story.append(Spacer(0, 12))

    # ----- Table: Date | Category/Recipient | Note | Amount -----
    head = [
        Paragraph("Date", styles["TH"]),
        Paragraph("Category / Recipient", styles["TH"]),
        Paragraph("Note", styles["TH"]),
        Paragraph("Amount", styles["TH"]),
    ]
    data = [head]

    # Category/Recipient selection consistent with your rules
    def _cat_or_recipient(cur_: str, row) -> str:
        ttype = row.type.value if hasattr(row.type, "value") else str(row.type)
        note = row.note or ""
        if "credit card settlement" in note.lower():
            return "Settlement"
        if ttype in ("transfer_domestic", "transfer_international"):
            # BDT uses Self fallback, others keep just name if present
            return row.recipient_name or "Self"
        return getattr(row, "category_name", None) or "Uncategorized"

    for t in rows:
        date_str = t.date.isoformat()
        label = _cat_or_recipient(cur, t)
        note_para = Paragraph(escape(t.note or "—"), styles["Muted"])

        amt = float(t.amount or 0)

        if cur == "KRW" and _is_credit_card_settlement_row(t):
            color = "#0d6efd"  # settlement shown, but excluded from expense calculation
        elif amt > 0:
            color = "#198754"
        elif amt < 0:
            color = "#dc3545"
        else:
            color = "#6c757d"

        amt_html = f"<font color='{color}'><b>{_fmt_amt(cur, amt)}</b></font>"
        amt_para = Paragraph(amt_html, normal)

        data.append(
            [Paragraph(date_str, normal), Paragraph(escape(label), normal), note_para, amt_para]
        )

    widths = (0.14, 0.30, 0.39, 0.17)
    if cur == "BDT":
        data = [
            [
                Paragraph(escape(v), styles["TH"])
                for v in ["Date", "Type", "Account", "Recipient", "Note", "Amount (BDT)", "Status"]
            ]
        ]
        for row in rows:
            values = _bdt_export_detail(row)
            values[5] = f"{Decimal(str(row.amount or 0)):,.2f}"
            data.append([Paragraph(escape(str(v)), normal) for v in values])
        widths = (0.09, 0.12, 0.12, 0.14, 0.28, 0.15, 0.10)
    tbl = Table(data, colWidths=[doc.width * r for r in widths], repeatRows=1, splitByRow=True)
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#111111")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), FONT_NAME),
                ("VALIGN", (0, 0), (-1, 0), "MIDDLE"),
                ("BOTTOMPADDING", (0, 0), (-1, 0), 6),
                ("FONTNAME", (0, 1), (-1, -1), FONT_NAME),
                ("FONTSIZE", (0, 1), (-1, -1), 9),
                ("VALIGN", (0, 1), (-1, -1), "TOP"),
                (
                    "ROWBACKGROUNDS",
                    (0, 1),
                    (-1, -1),
                    [colors.whitesmoke, colors.HexColor("#f5f5f5")],
                ),
                ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#d9d9d9")),
                ("ALIGN", (-1, 1), (-1, -1), "RIGHT"),
            ]
        )
    )
    story.append(tbl)
    if cur == "BDT":
        _append_bdt_recipient_pdf(story, rows, normal, doc.width)

    # Footer (page number + timestamp)
    def _page_decor(canvas, doc, FONT_NAME_):
        canvas.saveState()
        # footer line
        canvas.setStrokeColor(colors.HexColor("#e6e6e6"))
        canvas.setLineWidth(0.6)
        canvas.line(15 * mm, 15 * mm, doc.width + doc.leftMargin, 15 * mm)
        # page number
        canvas.setFont(FONT_NAME_, 8)
        canvas.setFillColor(colors.HexColor("#666666"))
        canvas.drawString(15 * mm, 11 * mm, f"Page {canvas.getPageNumber()}")
        # timestamp
        ts = datetime.now().strftime("%Y-%m-%d %H:%M")
        w = canvas.stringWidth(ts, FONT_NAME_, 8)
        canvas.drawString(doc.width + doc.leftMargin - w, 11 * mm, ts)
        canvas.restoreState()

    def _on_page(c, d):
        _page_decor(c, d, FONT_NAME)

    doc.build(story, onFirstPage=_on_page, onLaterPages=_on_page)

    pdf = buf.getvalue()
    buf.close()
    filename = f"{cur}_transactions_{from_str or 'start'}_{to_str or 'today'}.pdf"
    return pdf, filename
