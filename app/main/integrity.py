"""Read-only monthly review. Never infer a missing exchange rate."""
from datetime import date, timedelta
from decimal import Decimal

from flask import abort, jsonify, render_template, request
from flask_login import current_user, login_required

from . import main
from ..extensions import db
from ..models import TransactionKRW, TransactionBDT, TxnType
from ..services.finance.ledger import TRANSFERS
from ..services.finance.rules import spending, transfer_flags, recipient_totals
from ..services.kpi import month_bounds
from ..services.recurring import seoul_today


def review(model, uid, start, end):
    totals = dict.fromkeys(('income', 'expenses', 'people', 'own', 'own_abroad', 'unconfirmed'), Decimal('0.00'))
    issues = []
    rows = db.session.query(model, spending(model), *transfer_flags(model)).filter(
        model.user_id == uid, model.is_deleted.is_(False),
        model.date >= start, model.date < end).order_by(model.date.desc(), model.id.desc())
    for row, spent, other, linked in rows:
        reason = None
        if row.type == TxnType.income and row.amount > 0:
            totals['income'] += row.amount
        if spent and row.type not in TRANSFERS:
            totals['expenses'] -= row.amount
        if row.type in TRANSFERS and row.amount < 0:
            if other:
                totals['people'] -= row.amount
            elif linked and spent:
                totals['own_abroad'] -= row.amount
            elif linked:
                totals['own'] -= row.amount
            elif spent:
                totals['unconfirmed'] -= row.amount
                reason = 'KRW outflow included · verify destination'
            else:
                reason = 'Unconfirmed destination · excluded'
        elif spent and not row.category_id:
            reason = 'No category'
        if reason:
            issues.append(dict(id=row.id, date=row.date.isoformat(), reason=reason, amount=str(row.amount)))
    totals['spending'] = sum(totals[k] for k in ('expenses','people','own_abroad','unconfirmed'))
    if model is TransactionBDT:
        totals['recipients'] = recipient_totals(uid, start, end)
    return dict(**totals, issues=issues)


def summary():
    today = seoul_today()
    try:
        start = date.fromisoformat(request.args.get('period', today.strftime('%Y-%m')) + '-01')
        start, end = month_bounds(start.year, start.month)
    except (ValueError, OverflowError):
        abort(400)
    return {code: review(model, current_user.id, start, end)
            for code, model in [('KRW', TransactionKRW), ('BDT', TransactionBDT)]}, start


@main.get('/integrity')
@login_required
def integrity():
    data, start = summary()
    return render_template('integrity.html', data=data, start=start, last=month_bounds(start.year, start.month)[1] - timedelta(days=1), page_title='Money review')


@main.get('/api/v1/summary')
@login_required
def money_summary():
    data, start = summary()
    return jsonify(period=start.strftime('%Y-%m'), currencies=data)
