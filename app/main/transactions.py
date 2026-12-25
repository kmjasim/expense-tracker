import csv
from datetime import datetime, timedelta
from io import StringIO
from math import ceil

from flask import Response, abort, jsonify, render_template, request
from flask_login import current_user, login_required
from sqlalchemy import extract, func, literal
from sqlalchemy.orm import selectinload

from app.services.finance.rules import delivery
from app.services.transaction_exports import (
    _cat_or_recipient,
    _write_bdt_report_csv,
    build_transaction_report_pdf,
)
from app.services.transaction_queries import (
    _base_for_table,
    _bdt_recipient_groups,
    _bdt_recipient_name_identity,
    _date_range,
    _export_url,
    _filter_bdt_recipient,
    _kpis,
    _kpis_bdt,
    annotate,
)
from app.utils.csv_export import csv_cell

from ..extensions import db
from ..main import main
from ..models import (
    Account,
    Category,
    Currency,
    TransactionBDT,
    TransactionKRW,
    TxnType,
)


@main.route("/transactions", methods=["GET"], endpoint="transactions_page")
@login_required
def transactions_page():
    # ---------------- KRW filters ----------------
    krw_q = request.args.get("krw_q") or ""
    krw_category_id = request.args.get("krw_category_id", type=int)
    krw_account_id = request.args.get("krw_account_id", type=int)
    krw_from = request.args.get("krw_from")  # YYYY-MM-DD
    krw_to = request.args.get("krw_to")  # YYYY-MM-DD
    krw_start, krw_end = _date_range(krw_from, krw_to)
    krw_from_str = krw_from or krw_start.isoformat()
    krw_to_str = krw_to or (krw_end - timedelta(days=1)).isoformat()

    # ---------------- BDT filters ----------------
    bdt_q = request.args.get("bdt_q") or ""
    bdt_category_id = None  # BDT uses the recipient filter instead.
    bdt_recipient = request.args.get("bdt_recipient", "").strip()
    bdt_account_id = request.args.get("bdt_account_id", type=int)
    bdt_from = request.args.get("bdt_from")
    bdt_to = request.args.get("bdt_to")
    bdt_start, bdt_end = _date_range(bdt_from, bdt_to)
    bdt_from_str = bdt_from or bdt_start.isoformat()
    bdt_to_str = bdt_to or (bdt_end - timedelta(days=1)).isoformat()

    # ---------------- dropdown data ----------------
    categories = (
        db.session.query(Category)
        .filter(Category.user_id == current_user.id, Category.parent_id.is_(None))
        .options(selectinload(Category.children))
        .order_by(Category.name.asc())
        .all()
    )

    accounts_krw = (
        db.session.query(Account)
        .filter(
            Account.user_id == current_user.id,
            Account.currency == Currency.KRW,
            Account.is_active.is_(True),
        )
        .order_by(Account.display_order.asc())
        .all()
    )

    accounts_bdt = (
        db.session.query(Account)
        .filter(
            Account.user_id == current_user.id,
            Account.currency == Currency.BDT,
            Account.is_active.is_(True),
        )
        .order_by(Account.display_order.asc())
        .all()
    )

    # ---------------- Base queries (shared filters applied once) ----------------
    krw_query = _base_for_table(
        TransactionKRW, krw_start, krw_end, krw_q, krw_category_id, krw_account_id
    )

    bdt_query = _base_for_table(
        TransactionBDT, bdt_start, bdt_end, bdt_q, bdt_category_id, bdt_account_id
    )

    bdt_query = _filter_bdt_recipient(bdt_query, bdt_recipient)
    # Group ALL filtered rows before pagination; exports use the same helper/query.
    bdt_all_rows = bdt_query.all()
    annotate(bdt_all_rows, TransactionBDT)
    bdt_recipient_groups = _bdt_recipient_groups(bdt_all_rows)
    # Use recipient names actually stored in this user's transaction history,
    # including historical names and Self, without assuming Recipient model fields.
    recipient_names = (
        db.session.query(TransactionBDT.recipient_name)
        .filter(
            TransactionBDT.user_id == current_user.id,
            TransactionBDT.is_deleted.is_(False),
            TransactionBDT.type != TxnType.refund,
        )
        .distinct()
        .all()
    )
    options = {}
    for (name,) in recipient_names:
        key, label = _bdt_recipient_name_identity(name)
        options.setdefault(key, label)
    bdt_recipients = sorted(options.items(), key=lambda item: item[1].lower())

    # ---------------- Pagination (KRW) ----------------
    krw_page = max(request.args.get("krw_page", 1, type=int), 1)
    krw_per_page = 10
    krw_total = krw_query.count()
    krw_pages = max(1, ceil(krw_total / krw_per_page)) if krw_per_page else 1

    krw_rows = krw_query.offset((krw_page - 1) * krw_per_page).limit(krw_per_page).all()

    # ---------------- Pagination (BDT) ----------------
    bdt_page = max(request.args.get("bdt_page", 1, type=int), 1)
    bdt_per_page = 10
    bdt_total = len(bdt_all_rows)
    bdt_pages = max(1, ceil(bdt_total / bdt_per_page)) if bdt_per_page else 1

    bdt_page = min(bdt_page, bdt_pages)
    bdt_rows = bdt_all_rows[(bdt_page - 1) * bdt_per_page : bdt_page * bdt_per_page]

    # ---------------- KPIs ----------------
    # (exclude refunds from IN; exclude “credit card settlement” from OUT)
    kpi_krw = _kpis(TransactionKRW, krw_start, krw_end, krw_q, krw_category_id, krw_account_id)
    kpi_bdt = _kpis_bdt(bdt_start, bdt_end, bdt_q, bdt_category_id, bdt_account_id, bdt_recipient)

    # ---------------- export URLs ----------------
    krw_csv_url = _export_url(
        "KRW", "csv", krw_q, krw_category_id, krw_account_id, krw_from_str, krw_to_str
    )
    krw_pdf_url = _export_url(
        "KRW", "pdf", krw_q, krw_category_id, krw_account_id, krw_from_str, krw_to_str
    )
    bdt_csv_url = _export_url(
        "BDT",
        "csv",
        bdt_q,
        bdt_category_id,
        bdt_account_id,
        bdt_from_str,
        bdt_to_str,
        bdt_recipient,
    )
    bdt_pdf_url = _export_url(
        "BDT",
        "pdf",
        bdt_q,
        bdt_category_id,
        bdt_account_id,
        bdt_from_str,
        bdt_to_str,
        bdt_recipient,
    )

    return render_template(
        "transactions.html",
        page_title="Transactions",
        page_slug="transactions",
        # KRW state
        krw_q=krw_q,
        krw_category_id=krw_category_id,
        krw_account_id=krw_account_id,
        krw_from_str=krw_from_str,
        krw_to_str=krw_to_str,
        accounts_krw=accounts_krw,
        krw_rows=krw_rows,
        kpi_krw=kpi_krw,
        krw_page=krw_page,
        krw_per_page=krw_per_page,
        krw_total=krw_total,
        krw_pages=krw_pages,
        bdt_recipient=bdt_recipient,
        bdt_recipients=bdt_recipients,
        bdt_recipient_groups=bdt_recipient_groups,
        # BDT state
        bdt_q=bdt_q,
        bdt_category_id=bdt_category_id,
        bdt_account_id=bdt_account_id,
        bdt_from_str=bdt_from_str,
        bdt_to_str=bdt_to_str,
        accounts_bdt=accounts_bdt,
        bdt_rows=bdt_rows,
        kpi_bdt=kpi_bdt,
        bdt_page=bdt_page,
        bdt_per_page=bdt_per_page,
        bdt_total=bdt_total,
        bdt_pages=bdt_pages,
        # shared
        categories=categories,
        # export URLs
        krw_csv_url=krw_csv_url,
        krw_pdf_url=krw_pdf_url,
        bdt_csv_url=bdt_csv_url,
        bdt_pdf_url=bdt_pdf_url,
    )


@main.route("/transactions/export/<cur>.<fmt>", methods=["GET"], endpoint="transactions_export")
@login_required
def transactions_export(cur, fmt):
    cur = cur.upper()
    if cur not in ("KRW", "BDT"):
        abort(404)
    if fmt not in ("csv", "pdf"):
        abort(404)

    # Parse filters (mirror your page)
    q = request.args.get("q") or ""
    category_id = request.args.get("category_id", type=int) if cur == "KRW" else None
    account_id = request.args.get("account_id", type=int)
    from_str = request.args.get("from")  # YYYY-MM-DD
    to_str = request.args.get("to")  # YYYY-MM-DD
    start, end = _date_range(from_str, to_str)

    # Model & query (same logic as UI table: refunds hidden, settlements shown)
    Model = TransactionKRW if cur == "KRW" else TransactionBDT
    qset = (
        _base_for_table(Model, start, end, q, category_id, account_id)
        .options(selectinload(Model.account), selectinload(Model.recipient))
        .order_by(Model.date.desc(), Model.id.desc())
    )
    if cur == "BDT":
        qset = _filter_bdt_recipient(qset, request.args.get("recipient", "").strip())
    rows = qset.all()
    annotate(rows, TransactionKRW if cur == "KRW" else TransactionBDT)

    # CSV
    if fmt == "csv":
        si = StringIO()
        writer = csv.writer(si)
        if cur == "BDT":
            _write_bdt_report_csv(writer, rows)
        else:
            writer.writerow(
                [
                    "Date",
                    "Type",
                    "Account",
                    "Recipient/Category",
                    "Note",
                    "Amount",
                    "Pending",
                    "Deleted",
                ]
            )
            for t in rows:
                label = _cat_or_recipient(cur, t)
                writer.writerow(
                    [
                        t.date.isoformat(),
                        (t.type.value if hasattr(t.type, "value") else str(t.type)),
                        csv_cell(t.account.name if t.account else ""),
                        csv_cell(label),
                        csv_cell(t.note or ""),
                        f"{t.amount}",
                        "yes" if t.is_pending else "no",
                        "yes" if t.is_deleted else "no",
                    ]
                )
        output = si.getvalue().encode("utf-8")
        filename = f"{cur}_transactions_{from_str or 'start'}_{to_str or 'today'}.csv"
        return Response(
            output,
            mimetype="text/csv",
            headers={"Content-Disposition": f"attachment; filename={filename}"},
        )

    # PDF

    pdf_bytes, filename = build_transaction_report_pdf(cur, rows, from_str, to_str)
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@main.route("/api/send_overview", methods=["GET"])
@login_required
def send_overview():
    now = datetime.utcnow()
    year = request.args.get("year", type=int, default=now.year)
    month = request.args.get("month", type=int)  # optional

    # ---------- Base filters ----------
    base_filters = [
        TransactionBDT.user_id == current_user.id,
        TransactionBDT.is_deleted.is_(False),
        extract("year", TransactionBDT.date) == year,
    ]
    if month:
        base_filters.append(extract("month", TransactionBDT.date) == month)

    base_filters.append(delivery())
    source = request.args.get("source", "all")
    if source == "korea":
        base_filters.append(TransactionBDT.type == TxnType.transfer_international)
    elif source == "local":
        base_filters.append(TransactionBDT.type == TxnType.transfer_domestic)
    elif source != "all":
        abort(400)
    name_expr = func.coalesce(
        func.nullif(func.trim(TransactionBDT.recipient_name), ""), literal("External recipient")
    ).label("name")
    month_expr = extract("month", TransactionBDT.date).label("m")
    sent_amount = func.abs(TransactionBDT.amount).label("sent_amount")

    subq = (
        db.session.query(
            name_expr,  # label for grouping
            month_expr,  # month number 1..12
            sent_amount,  # numeric
        )
        .select_from(TransactionBDT)
        .filter(*base_filters)
    ).subquery()

    # ---------- KPI total for the selected period ----------
    kpi_q = db.session.query(func.coalesce(func.sum(subq.c.sent_amount), 0))
    total_sent = float(kpi_q.scalar() or 0)

    # ---------- Monthly totals for the whole selected year ----------
    # (subq already filtered to the selected month if provided, so monthly will reflect that)
    monthly_rows = (
        db.session.query(
            subq.c.m,
            func.coalesce(func.sum(subq.c.sent_amount), 0),
        )
        .group_by(subq.c.m)
        .all()
    )
    monthly = {int(m): float(t) for m, t in monthly_rows if m is not None}

    # ---------- Per recipient/category for the selected period ----------
    per_rows = (
        db.session.query(
            subq.c.name,
            func.coalesce(func.sum(subq.c.sent_amount), 0),
        )
        .group_by(subq.c.name)
        .order_by(func.sum(subq.c.sent_amount).desc())
        .all()
    )
    recipients = [{"name": n, "total": float(t)} for n, t in per_rows]

    return jsonify(
        {
            "year": year,
            "month": month,
            "total_sent": total_sent,
            "monthly": monthly,
            "recipients": recipients,
        }
    )
