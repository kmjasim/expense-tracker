from datetime import date, timedelta

from flask import jsonify, request
from flask_login import login_required

from app.services.expense_analysis import (
    _account_options,
    _apply_expense_rules,
    _apply_income_rules,
    _base_query,
    _build_account_breakdown,
    _build_category_breakdown,
    _build_insights,
    _build_recipient_breakdown,
    _build_trend,
    _category_options,
    _child_category_ids,
    _count,
    _parse_bool,
    _parse_date,
    _sum_abs,
    _sum_positive,
    _to_float,
)

from ..models import Account, TransactionBDT, TransactionKRW
from . import main


@main.route("/api/expense-analysis")
@login_required
def api_expense_analysis():
    today = date.today()
    default_start = today.replace(day=1)
    default_end = today

    currency = request.args.get("currency", "KRW").upper()

    if currency not in ("KRW", "BDT"):
        currency = "KRW"

    start_date = _parse_date(request.args.get("start_date"), default_start)
    end_date = _parse_date(request.args.get("end_date"), default_end)

    if end_date < start_date:
        start_date, end_date = end_date, start_date

    account_id = request.args.get("account_id", type=int)
    category_id = request.args.get("category_id", type=int)
    group_by = request.args.get("group_by", "day")

    if group_by not in ("day", "week", "month"):
        group_by = "day"

    include_pending = _parse_bool(request.args.get("include_pending"), False)
    include_fees = _parse_bool(request.args.get("include_fees"), True)
    include_transfers = _parse_bool(request.args.get("include_transfers"), True)
    include_settlements = _parse_bool(request.args.get("include_settlements"), False)

    txn_model = TransactionKRW if currency == "KRW" else TransactionBDT

    base_query = _base_query(
        txn_model=txn_model,
        start_date=start_date,
        end_date=end_date,
        account_id=account_id,
        category_id=category_id,
        include_pending=include_pending,
    )

    expense_query = _apply_expense_rules(
        query=base_query,
        txn_model=txn_model,
        include_fees=include_fees,
        include_transfers=include_transfers,
        include_settlements=include_settlements,
    )

    period_days = max((end_date - start_date).days + 1, 1)

    prev_end = start_date - timedelta(days=1)
    prev_start = prev_end - timedelta(days=period_days - 1)

    previous_base_query = _base_query(
        txn_model=txn_model,
        start_date=prev_start,
        end_date=prev_end,
        account_id=account_id,
        category_id=category_id,
        include_pending=include_pending,
    )

    previous_expense_query = _apply_expense_rules(
        query=previous_base_query,
        txn_model=txn_model,
        include_fees=include_fees,
        include_transfers=include_transfers,
        include_settlements=include_settlements,
    )

    total_expense = _sum_abs(expense_query, txn_model)
    previous_total = _sum_abs(previous_expense_query, txn_model)

    income_query = _apply_income_rules(base_query, txn_model)
    total_income = _sum_positive(income_query, txn_model)
    net_cashflow = round(total_income - total_expense, 2)

    if previous_total > 0:
        compare_previous_percent = round(
            ((total_expense - previous_total) / previous_total) * 100,
            2,
        )
    else:
        compare_previous_percent = 0

    if compare_previous_percent > 0:
        compare_previous_label = f"+{compare_previous_percent}%"
    elif compare_previous_percent < 0:
        compare_previous_label = f"{compare_previous_percent}%"
    else:
        compare_previous_label = "0%"

    category_breakdown = _build_category_breakdown(expense_query, txn_model, total_expense)
    account_breakdown = _build_account_breakdown(expense_query, txn_model, total_expense)
    recipient_breakdown = _build_recipient_breakdown(expense_query, txn_model, total_expense)
    trend = _build_trend(expense_query, txn_model, start_date, end_date, group_by)

    top_category = category_breakdown[0]["category_name"] if category_breakdown else "-"
    top_category_amount = category_breakdown[0]["amount"] if category_breakdown else 0

    highest_trend = (
        max(trend, key=lambda item: item["amount"]) if trend else {"label": "-", "amount": 0}
    )

    if highest_trend["amount"] <= 0:
        highest_spending_label = "-"
        highest_spending_amount = 0
    else:
        highest_spending_label = highest_trend["label"]
        highest_spending_amount = highest_trend["amount"]

    summary = {
        "currency": currency,
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "period_days": period_days,
        "total_expense": total_expense,
        "total_income": total_income,
        "net_cashflow": net_cashflow,
        "avg_daily_expense": round(total_expense / period_days, 2),
        "transaction_count": _count(expense_query, txn_model),
        "top_category": top_category,
        "top_category_amount": top_category_amount,
        "highest_spending_label": highest_spending_label,
        "highest_spending_amount": highest_spending_amount,
        "compare_previous": compare_previous_label,
        "compare_previous_percent": compare_previous_percent,
        "previous_total_expense": previous_total,
    }

    insights = _build_insights(
        summary=summary,
        category_breakdown=category_breakdown,
        trend=trend,
        previous_total=previous_total,
        currency=currency,
    )

    return jsonify(
        {
            "filters": {
                "accounts": _account_options(currency),
                "categories": _category_options(),
            },
            "summary": summary,
            "category_breakdown": category_breakdown,
            "account_breakdown": account_breakdown,
            "recipient_breakdown": recipient_breakdown,
            "trend": trend,
            "insights": insights,
        }
    )


@main.route("/api/expense-analysis/category-transactions")
@login_required
def api_expense_analysis_category_transactions():
    try:
        today = date.today()
        default_start = today.replace(day=1)
        default_end = today

        currency = request.args.get("currency", "KRW").upper()
        if currency not in ("KRW", "BDT"):
            currency = "KRW"

        start_date = _parse_date(request.args.get("start_date"), default_start)
        end_date = _parse_date(request.args.get("end_date"), default_end)

        if end_date < start_date:
            start_date, end_date = end_date, start_date

        account_id = request.args.get("account_id", type=int)
        category_id = request.args.get("category_id", type=int)
        uncategorized = _parse_bool(request.args.get("uncategorized"), False)

        include_pending = _parse_bool(request.args.get("include_pending"), False)
        include_fees = _parse_bool(request.args.get("include_fees"), True)
        include_transfers = _parse_bool(request.args.get("include_transfers"), True)
        include_settlements = _parse_bool(request.args.get("include_settlements"), False)

        txn_model = TransactionKRW if currency == "KRW" else TransactionBDT

        base_query = _base_query(
            txn_model=txn_model,
            start_date=start_date,
            end_date=end_date,
            account_id=account_id,
            category_id=None,
            include_pending=include_pending,
        )

        if uncategorized:
            base_query = base_query.filter(txn_model.category_id.is_(None))
        elif category_id:
            category_ids = _child_category_ids(category_id)
            base_query = base_query.filter(txn_model.category_id.in_(category_ids))
        else:
            return jsonify(
                {
                    "ok": True,
                    "transactions": [],
                    "summary": {
                        "total_amount": 0,
                        "transaction_count": 0,
                    },
                }
            )

        expense_query = _apply_expense_rules(
            query=base_query,
            txn_model=txn_model,
            include_fees=include_fees,
            include_transfers=include_transfers,
            include_settlements=include_settlements,
        )

        rows = (
            expense_query.outerjoin(Account, Account.id == txn_model.account_id)
            .with_entities(
                txn_model.id.label("id"),
                txn_model.date.label("date"),
                txn_model.amount.label("amount"),
                txn_model.category_name.label("category_name"),
                txn_model.note.label("note"),
                txn_model.recipient_name.label("recipient_name"),
                txn_model.method.label("method"),
                Account.name.label("account_name"),
            )
            .order_by(txn_model.date.desc(), txn_model.id.desc())
            .limit(500)
            .all()
        )

        transactions = []
        total_amount = 0

        for row in rows:
            item = row._mapping

            amount = abs(_to_float(item["amount"]))
            total_amount += amount

            method_value = item["method"]
            method_value = getattr(method_value, "value", method_value)

            row_date = item["date"]
            row_date = row_date.isoformat() if row_date else ""

            transactions.append(
                {
                    "id": item["id"],
                    "date": row_date,
                    "amount": amount,
                    "category_name": item["category_name"] or "Uncategorized",
                    "account_name": item["account_name"] or "-",
                    "recipient_name": item["recipient_name"] or "-",
                    "method": method_value or "-",
                    "note": item["note"] or "",
                }
            )

        return jsonify(
            {
                "ok": True,
                "transactions": transactions,
                "summary": {
                    "total_amount": round(total_amount, 2),
                    "transaction_count": len(transactions),
                },
            }
        )

    except Exception as e:
        return jsonify(
            {
                "ok": False,
                "error": str(e),
                "transactions": [],
                "summary": {
                    "total_amount": 0,
                    "transaction_count": 0,
                },
            }
        ), 500
