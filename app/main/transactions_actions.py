# app/main/transactions_actions.py
from decimal import Decimal, InvalidOperation
from flask import request, redirect, url_for, flash, abort
from flask_login import login_required, current_user
from datetime import date
from ..main import main
from ..extensions import db
from ..models import Account, AccountType, TransactionKRW, TransactionBDT, TxnType
from ..models import Category
from ..services.finance.ledger import (accounts_for_update, adjust, change_visibility,
                                       group_for, lock_owner, TRANSFERS)

def _model_for(cur: str):
    cur = (cur or "").upper()
    if cur == "KRW": return TransactionKRW
    if cur == "BDT": return TransactionBDT
    abort(404)

def _get_tx_or_404(cur: str, txid: int):
    Model = _model_for(cur)
    lock_owner(current_user.id)
    tx = Model.query.filter_by(id=txid, user_id=current_user.id).with_for_update().first()
    if not tx or tx.user_id != current_user.id:
        abort(404)
    return tx

def _safe_decimal(s: str | None):
    if s is None or s == "":
        return None
    try:
        return Decimal(s)
    except (InvalidOperation, ValueError):
        return None

def _visibility(cur, txid, deleted):
    tx = _get_tx_or_404(cur, txid)
    try:
        count = change_visibility(tx, deleted)
        db.session.commit()
        flash(f"{count} record(s) {'deleted' if deleted else 'restored'}.", "success")
    except ValueError as error:
        db.session.rollback()
        flash(str(error), "warning")
    return redirect(request.referrer or url_for("main.transactions_page"))


@main.route("/transactions/<cur>/<int:txid>/delete", methods=["POST"])
@login_required
def tx_delete(cur, txid):
    return _visibility(cur, txid, True)


@main.route("/transactions/<cur>/<int:txid>/restore", methods=["POST"])
@login_required
def tx_restore(cur, txid):
    return _visibility(cur, txid, False)


@main.route("/transactions/<cur>/<int:txid>/edit", methods=["POST"], endpoint="tx_edit")
@login_required
def tx_edit(cur, txid):
    tx = _get_tx_or_404(cur, txid)

    f = request.form
    try:
        entries = group_for(tx)
        amount = _safe_decimal(f.get('amount', str(tx.amount)))
        if not amount or not amount.is_finite() or abs(amount) >= 10**12 or amount != amount.quantize(Decimal('.01')):
            raise ValueError('Enter a signed nonzero amount with up to two decimals.')
        account_id = f.get('account_id', type=int) or tx.account_id
        kind = TxnType(f.get('type') or tx.type.value)
        category = f.get('category_id', type=int)
        if category and not Category.query.filter_by(user_id=current_user.id, id=category).first():
            abort(404)
        accounts = accounts_for_update(current_user.id, [tx.account_id, account_id])
        new = accounts.get(account_id)
        if not new or tx.account_id not in accounts or new.currency.value != cur.upper():
            abort(404)
        if tx.type in TRANSFERS or kind in TRANSFERS:
            if (kind, amount, account_id) != (tx.type, tx.amount, tx.account_id):
                raise ValueError('To change transfer amounts or accounts, delete the transfer and record it again.')
        elif not tx.is_deleted:
            if (kind in (TxnType.expense, TxnType.fee) and amount > 0 or
                    kind in (TxnType.income, TxnType.refund) and amount < 0):
                raise ValueError('Use negative costs and positive income.')
            adjust(accounts[tx.account_id], -tx.amount)
            adjust(new, amount)
        for entry in entries:
            entry.date = date.fromisoformat(f.get('date') or tx.date.isoformat())
            if 'note' in f:
                entry.note = f['note'].strip() or None
        tx.account_id, tx.amount, tx.type = account_id, amount, kind
        tx.category_id = category
        tx.is_pending = bool(f.get('is_pending'))
        db.session.commit()
        flash("Transaction updated.", "success")
    except (ValueError, InvalidOperation) as error:
        db.session.rollback()
        flash(str(error), "warning")
    return redirect(request.referrer or url_for("main.transactions_page"))
