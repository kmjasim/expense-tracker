import csv
from datetime import datetime
from io import BytesIO, StringIO
from pathlib import Path
from xml.sax.saxutils import escape

from flask import (
    current_app,
)

from app.utils.csv_export import csv_cell

from ..services.report_explorer import (
    ReportError,
)


def _csv(report, columns, labels):
    stream = StringIO()
    writer = csv.writer(stream)

    def write(values):
        writer.writerow([csv_cell(v) for v in values])

    write(["Reports & Data Explorer"])
    for label, text in labels:
        write([label, text])
    write(
        [
            "Currencies are separate. Recorded flows include transfer legs and external recipient records."
        ]
    )
    write(
        [
            "Spending excludes card settlements; remittance metadata is counted once per linked transfer."
        ]
    )
    write([])
    write(
        [
            "Currency",
            "Records",
            "Recorded inflow",
            "Recorded outflow",
            "Recorded net",
            "Spending",
            "Refunds",
            "Net spending",
        ]
    )
    for cur, totals in report["totals"].items():
        write(
            [cur]
            + [
                totals[k]
                for k in [
                    "count",
                    "inflow",
                    "outflow",
                    "net",
                    "spending",
                    "refunds",
                    "net_spending",
                ]
            ]
        )
    rem = report["remittances"]
    write([])
    write(
        [
            "Remittance groups",
            rem["count"],
            "Recorded KRW sent",
            rem["sent"],
            "Recorded BDT received",
            rem["received"],
        ]
    )
    write(
        [
            "Unlinked remittance records",
            rem["unlinked"],
            "Missing metadata fields",
            rem["missing"],
            "Conflicting metadata fields",
            rem["conflicts"],
        ]
    )
    for cur, amount in rem["fees"].items():
        write(["Recorded fee metadata (not added to spending)", cur, amount])
    write([])
    write(["Grouped results"])
    write(
        [
            "Currency",
            "Group",
            "Subgroup",
            "Records",
            "Recorded inflow",
            "Recorded outflow",
            "Net spending",
            "Remitted KRW",
            "Recipient BDT",
        ]
    )
    for group in report["groups"]:
        write(
            [
                group[k]
                for k in (
                    "currency",
                    "name",
                    "secondary",
                    "count",
                    "inflow",
                    "outflow",
                    "net_spending",
                )
            ]
            + [
                group["remittances"]["sent"] if group["currency"] == "KRW" else "",
                group["remittances"]["received"] if group["currency"] == "BDT" else "",
            ]
        )
    write([])
    write(["All matching transactions"])
    write([title for _, title in columns])
    for row in report["rows"]:
        write([row[key] for key, _ in columns])
    return ("\ufeff" + stream.getvalue()).encode("utf-8")


def _pdf(report, columns, labels):
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer
    except ImportError:
        raise ReportError("PDF export requires reportlab, already listed in your app requirements.")
    font = "Helvetica"
    configured = current_app.config.get("REPORTS_PDF_FONT")
    paths = [Path(configured)] if configured else []
    paths += [Path(current_app.static_folder) / "fonts" / "NotoSans-Regular.ttf"]
    for path in paths:
        if path.is_file():
            font = "ExplorerFont"
            if font not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont(font, str(path)))
            break
    styles = getSampleStyleSheet()
    normal = ParagraphStyle(
        "ExplorerBody", parent=styles["Normal"], fontName=font, fontSize=8, leading=11
    )
    heading = ParagraphStyle(
        "ExplorerHeading", parent=normal, fontSize=12, leading=16, keepWithNext=True, spaceAfter=7
    )

    def p(text):
        return Paragraph(escape(str(text if text is not None else "")), normal)

    out = BytesIO()
    doc = SimpleDocTemplate(
        out, pagesize=landscape(A4), leftMargin=30, rightMargin=30, topMargin=35, bottomMargin=35
    )
    story = [Paragraph("Reports &amp; Data Explorer", heading)]
    for label, text in labels:
        story.append(p(label + ": " + text))
    story.append(
        p(
            "Currencies are separate. Recorded flows include transfer legs and external recipient records. Spending excludes card settlements."
        )
    )
    story.append(
        p(
            "Remittance metadata is counted once per linked transfer; recorded fees are not added again to spending."
        )
    )

    def table(data, widths):
        tbl = LongTable(
            [[p(x) for x in row] for row in data],
            colWidths=widths,
            repeatRows=1,
            splitByRow=1,
            splitInRow=1,
        )
        tbl.setStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e2e8f0")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#cbd5e1")),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
        story.append(tbl)

    story.append(Spacer(0, 12))
    data = [
        [
            "Currency",
            "Records",
            "Recorded inflow",
            "Recorded outflow",
            "Recorded net",
            "Spending",
            "Refunds",
            "Net spending",
        ]
    ]
    for cur, totals in report["totals"].items():
        data.append(
            [cur]
            + [
                f"{totals[k]:,.2f}" if k != "count" else totals[k]
                for k in [
                    "count",
                    "inflow",
                    "outflow",
                    "net",
                    "spending",
                    "refunds",
                    "net_spending",
                ]
            ]
        )
    table(data, [doc.width * r for r in (0.08, 0.06, 0.15, 0.15, 0.14, 0.14, 0.14, 0.14)])
    rem = report["remittances"]
    story.append(Spacer(0, 10))
    story.append(
        p(
            f"Remittance groups: {rem['count']} | Recorded KRW sent: {rem['sent']:,.2f} | Recorded BDT received: {rem['received']:,.2f}"
        )
    )
    story.append(
        p(
            f"Unlinked records: {rem['unlinked']} | Missing metadata fields: {rem['missing']} | Conflicting fields excluded: {rem['conflicts']}"
        )
    )
    for cur, amount in rem["fees"].items():
        story.append(p(f"Recorded fee metadata: {cur} {amount:,.2f}"))
    story.append(Spacer(0, 12))
    story.append(Paragraph("Grouped results", heading))
    data = [
        [
            "Currency",
            "Group / subgroup",
            "Records",
            "Recorded inflow",
            "Recorded outflow",
            "Net spending",
        ]
    ]
    for group in report["groups"]:
        data.append(
            [
                group["currency"],
                group["name"]
                + (" / " + group["secondary"] if group["secondary"] else "")
                + (
                    f" | Remitted KRW: {group['remittances']['sent']:,.2f}"
                    if group["currency"] == "KRW" and group["remittances"]["count"]
                    else f" | Recipient BDT: {group['remittances']['received']:,.2f}"
                    if group["currency"] == "BDT" and group["remittances"]["count"]
                    else ""
                ),
                group["count"],
                f"{group['inflow']:,.2f}",
                f"{group['outflow']:,.2f}",
                f"{group['net_spending']:,.2f}",
            ]
        )
    table(data, [doc.width * r for r in (0.08, 0.32, 0.08, 0.18, 0.18, 0.16)])
    story.append(Spacer(0, 12))
    story.append(Paragraph("All matching transactions", heading))
    # Selected extra fields appear within each transaction cell, keeping every
    # chosen value readable instead of shrinking 21 columns across a page.
    core = [(k, title) for k, title in columns if k in ("date", "currency", "amount")]
    extra = [(k, title) for k, title in columns if k not in ("date", "currency", "amount")]
    headings = [title for _, title in core] + (["Details"] if extra else [])
    data = [headings]
    for row in report["rows"]:
        cells = [str(row[k]) if row[k] is not None else "" for k, _ in core]
        if extra:
            cells.append(
                "\n".join(
                    title + ": " + str(row[k] if row[k] is not None else "") for k, title in extra
                )
            )
        data.append(cells)
    widths = (
        ([doc.width * 0.12] * len(core) + [doc.width * (1 - 0.12 * len(core))])
        if extra
        else [doc.width / len(core)] * len(core)
    )

    # Preserve line breaks while escaping note text (Paragraph recognizes <br/>).
    def p(text):
        return Paragraph(
            escape(str(text if text is not None else "")).replace("\n", "<br/>"), normal
        )

    table(data, widths)
    generated = datetime.now().strftime("%Y-%m-%d %H:%M")

    def footer(canvas, _doc):
        canvas.setFont(font, 8)
        canvas.drawString(30, 19, generated)
        canvas.drawRightString(landscape(A4)[0] - 30, 19, f"Page {canvas.getPageNumber()}")

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return out.getvalue()
