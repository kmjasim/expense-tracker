from datetime import date, timedelta
from decimal import Decimal
from urllib.parse import urlencode

from flask import url_for
from flask_login import current_user
from sqlalchemy import and_, case, func, literal
from sqlalchemy.orm import selectinload

from app.services.finance.rules import delivery, spending, transfer_to_others

from ..extensions import db
from ..models import TransactionBDT, TxnType


def _bdt_recipient_identity(row):
    """Group historical recipient snapshots consistently with the filter."""
    return _bdt_recipient_name_identity(row.recipient_name)


def _bdt_recipient_name_identity(recipient_name):
    name = (recipient_name or "").strip()
    if not name:
        return "missing:", "No recipient"
    if _recipient_is_self(name):
        return "self:", "Self"
    return "name:" + name.lower(), name


def _bdt_recipient_key_expr():
    name = func.lower(func.trim(func.coalesce(TransactionBDT.recipient_name, "")))
    return case(
        (name == "", literal("missing:")),
        (name.in_(["self", "myself"]), literal("self:")),
        else_=literal("name:") + name,
    )


def _filter_bdt_recipient(query, recipient_key):
    if recipient_key:
        return query.filter(_bdt_recipient_key_expr() == recipient_key)
    return query


def _bdt_recipient_groups(rows):
    """Use Decimal throughout; preserve the app's existing BDT sent-money rule."""
    groups = {}
    for row in rows:
        key, name = _bdt_recipient_identity(row)
        group = groups.setdefault(
            key,
            {
                "key": key,
                "name": name,
                "rows": [],
                "sent": Decimal("0"),
                "received": Decimal("0"),
            },
        )
        group["rows"].append(row)
        amount = Decimal(str(row.amount or 0))
        if _is_bdt_sent_to_other_recipient(row):
            group["sent"] += abs(amount)
        elif amount > 0:
            group["received"] += amount
    return sorted(groups.values(), key=lambda g: (-g["sent"], g["name"].lower()))


def _date_range(from_str: str | None, to_str: str | None):
    """Return [start, end) dates. Default = current month (1st → today inclusive)."""
    today = date.today()
    if not from_str and not to_str:
        start = today.replace(day=1)
        end = today + timedelta(days=1)
        return start, end

    start = date(2000, 1, 1)
    end = today + timedelta(days=1)
    if from_str:
        start = date.fromisoformat(from_str)
    if to_str:
        end = date.fromisoformat(to_str) + timedelta(days=1)  # inclusive 'to'
    return start, end


def _base_for_table(model, start, end, q, category_id, account_id):
    qset = (
        db.session.query(model)
        .filter(
            model.user_id == current_user.id,
            model.is_deleted.is_(False),
            model.date >= start,
            model.date < end,
            model.type != TxnType.refund,  # (your UI rule)
        )
        .options(
            selectinload(model.account),
            selectinload(model.recipient),  # 👈 add this
        )
        .order_by(model.date.desc(), model.id.desc())
    )
    if q:
        like = f"%{q.strip()}%"
        qset = qset.filter(
            func.lower(func.coalesce(model.note, "")).like(func.lower(like))
            | func.lower(func.coalesce(model.recipient_name, "")).like(func.lower(like))
        )
    if category_id:
        qset = qset.filter(model.category_id == category_id)
    if account_id:
        qset = qset.filter(model.account_id == account_id)
    return qset


def _txn_type_value(row) -> str:
    return row.type.value if hasattr(row.type, "value") else str(row.type)


def _is_credit_card_settlement_row(row) -> bool:
    note = (row.note or "").lower()

    return "credit card settlement" in note or ("settlement" in note and "card" in note)


def _recipient_is_self(name) -> bool:
    value = (name or "").strip().lower()
    return value in ("self", "myself")


def _is_bdt_sent_to_other_recipient(row):
    return row._delivery


def annotate(rows, model):
    for start in range(0, len(rows), 500):
        batch = {t.id: t for t in rows[start : start + 500]}
        for key, spent, sent, external in db.session.query(
            model.id,
            spending(model),
            delivery() if model is TransactionBDT else literal(False),
            transfer_to_others(model),
        ).filter(model.user_id == current_user.id, model.id.in_(batch)):
            item = batch[key]
            item._spent, item._delivery, item._external = spent, sent, external


def _kpis(model, start, end, q, category_id, account_id):
    # Build same filtered set as table BUT do NOT exclude any types here.
    qset = db.session.query(model).filter(
        model.user_id == current_user.id,
        model.is_deleted.is_(False),
        model.date >= start,
        model.date < end,
    )
    if q:
        like = f"%{q.strip()}%"
        qset = qset.filter(
            func.lower(func.coalesce(model.note, "")).like(func.lower(like))
            | func.lower(func.coalesce(model.recipient_name, "")).like(func.lower(like))
        )
    if category_id:
        qset = qset.filter(model.category_id == category_id)
    if account_id:
        qset = qset.filter(model.account_id == account_id)

    i, o = qset.with_entities(
        func.coalesce(func.sum(case((model.type == TxnType.income, model.amount), else_=0)), 0),
        func.coalesce(func.sum(case((spending(model), -model.amount), else_=0)), 0),
    ).one()
    n = i - o

    sym = "원" if model.__tablename__ == "transactions_krw" else "৳"
    fmt = lambda v: f"{v:,.0f} {sym}"
    return {
        "inflow": i,
        "outflow": o,
        "net": n,
        "inflow_fmt": fmt(i),
        "outflow_fmt": fmt(o),
        "net_fmt": fmt(n),
    }


def _kpis_bdt(start, end, q, category_id, account_id, recipient_key=""):
    qset = db.session.query(TransactionBDT).filter(
        TransactionBDT.user_id == current_user.id,
        TransactionBDT.is_deleted.is_(False),
        TransactionBDT.date >= start,
        TransactionBDT.date < end,
    )

    if q:
        like = f"%{q.strip()}%"
        qset = qset.filter(
            func.lower(func.coalesce(TransactionBDT.note, "")).like(func.lower(like))
            | func.lower(func.coalesce(TransactionBDT.recipient_name, "")).like(func.lower(like))
        )

    if category_id:
        qset = qset.filter(TransactionBDT.category_id == category_id)

    if account_id:
        qset = qset.filter(TransactionBDT.account_id == account_id)

    qset = _filter_bdt_recipient(qset, recipient_key)

    m = TransactionBDT
    sent_to_others, received_self = qset.with_entities(
        func.coalesce(func.sum(case((delivery(), func.abs(m.amount)), else_=0)), 0),
        func.coalesce(
            func.sum(
                case(
                    (
                        and_(
                            m.type == TxnType.transfer_international,
                            m.amount > 0,
                            ~transfer_to_others(m),
                        ),
                        m.amount,
                    ),
                    else_=0,
                )
            ),
            0,
        ),
    ).one()

    sent_to_others = sent_to_others or 0
    received_self = received_self or 0
    net = received_self - sent_to_others

    fmt = lambda v: f"{v:,.0f} ৳"

    return {
        # New clear BDT values
        "sent_to_others": sent_to_others,
        "sent_to_others_fmt": fmt(sent_to_others),
        "received_self": received_self,
        "received_self_fmt": fmt(received_self),
        # Backward compatibility for your existing template
        "inflow": received_self,
        "outflow": sent_to_others,
        "net": net,
        "inflow_fmt": fmt(received_self),
        "outflow_fmt": fmt(sent_to_others),
        "net_fmt": fmt(net),
    }


def _export_url(cur, fmt, q, category_id, account_id, from_str, to_str, recipient_key=""):
    base = url_for("main.transactions_export", cur=cur, fmt=fmt)
    qs = urlencode(
        {
            "q": q or "",
            "recipient": recipient_key or "",
            "category_id": category_id or "",
            "account_id": account_id or "",
            "from": from_str or "",
            "to": to_str or "",
        }
    )
    return f"{base}?{qs}"
