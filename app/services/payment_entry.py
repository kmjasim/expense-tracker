from datetime import (
    date,
    datetime,
)
from decimal import Decimal, InvalidOperation

from ..extensions import db
from ..models import (
    Account,
    AccountType,
    Category,
    Currency,
    TransactionBDT,
    TransactionKRW,
    TxnType,
)
from ..services.finance.ledger import adjust


def _parse_form_date(s: str) -> date:
    """Parse various date formats from the form robustly."""
    s = (s or "").strip()
    if not s:
        raise ValueError("Empty date")

    # Most browsers send YYYY-MM-DD for <input type="date">
    try:
        return date.fromisoformat(s)
    except ValueError:
        pass

    # Fallbacks
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%d-%m-%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue

    raise ValueError(f"Unrecognized date: {s!r}")


def record_payment(user_id, account_id, ttype_str, date_str, note, cat_id, amt_str):
    """Validate and stage a payment under the caller's owner lock."""
    # amount (must be positive)
    try:
        amount = Decimal(amt_str)
    except InvalidOperation:
        raise ValueError("Invalid amount")
    if (
        not amount.is_finite()
        or amount <= 0
        or amount >= 10**12
        or amount != amount.quantize(Decimal(".01"))
    ):
        raise ValueError("Amount must be > 0")

    # tx type (enum)
    try:
        ttype = TxnType(ttype_str)
    except ValueError:
        raise ValueError("Invalid type")

    if cat_id and not Category.query.filter_by(id=cat_id, user_id=user_id).first():
        raise ValueError("Invalid category")
    if ttype not in (TxnType.expense, TxnType.fee, TxnType.income):
        raise ValueError("Use Transfers for transfers")
    # date
    try:
        tx_date = _parse_form_date(date_str)
    except (TypeError, ValueError):
        raise ValueError("Invalid date")

    # account
    account = db.session.get(Account, account_id)
    if not account or account.user_id != user_id:
        raise ValueError("Invalid account")
    if not account.is_active:
        raise ValueError("This account is inactive. Edit and activate it first.")

    is_pending = False

    if account.type == AccountType.credit:
        if ttype == TxnType.income:
            raise ValueError("Choose a deposit account for income")
        # Credit card: reduce available limit and mark txn pending
        if account.credit_limit is None:
            raise ValueError("Credit limit not set")
        if amount > account.credit_limit:
            raise ValueError("Insufficient credit limit")
        adjust(account, -amount)
        is_pending = True
    else:
        # Non-credit accounts: use initial_balance as CURRENT balance
        curr = Decimal(account.initial_balance or 0)
        if ttype in {TxnType.expense, TxnType.fee}:
            # overdraft block
            if amount > curr:
                raise ValueError("Insufficient funds")
            adjust(account, -amount)
        elif ttype == TxnType.income:
            adjust(account, amount)

    # choose table by currency
    txn_cls = TransactionKRW if account.currency == Currency.KRW else TransactionBDT

    # record history row (sign convention preserved)
    txn = txn_cls(
        user_id=user_id,
        account_id=account.id,
        date=tx_date,
        type=ttype,
        amount=(-amount if ttype in {TxnType.expense, TxnType.fee} else amount),
        category_id=cat_id,
        note=note,
        is_pending=is_pending,
    )

    db.session.add(txn)
