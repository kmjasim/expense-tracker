"""Atomic updates to balances and linked ledger entries."""
from decimal import Decimal
from sqlalchemy import text
from ...extensions import db
from ...models import Account, AccountType, TransactionBDT, TransactionKRW, TxnType

TRANSFERS = (TxnType.transfer_domestic, TxnType.transfer_international)


def lock_owner(uid):
    # Serialize each owner's ledger writes even across application workers.
    if db.session.get_bind().dialect.name == 'postgresql':
        db.session.execute(text('SELECT pg_advisory_xact_lock(84126, :uid)'), {'uid': uid})


def accounts_for_update(uid, ids):
    return {a.id: a for a in Account.query.filter(
        Account.user_id == uid, Account.id.in_(ids)).order_by(Account.id)
        .with_for_update().populate_existing()}


def adjust(account, delta):
    field = 'credit_limit' if account.type == AccountType.credit else 'initial_balance'
    setattr(account, field, Decimal(getattr(account, field) or 0) + delta)


def group_for(tx):
    if not tx.transfer_group_id:
        return [tx]
    entries = []
    for model in (TransactionKRW, TransactionBDT):
        entries.extend(model.query.filter_by(user_id=tx.user_id,
            transfer_group_id=tx.transfer_group_id).with_for_update().all())
    if any(t.type not in TRANSFERS or t.type != tx.type for t in entries):
        raise ValueError("Settlement or mixed group. Individual changes are blocked to preserve card history.")
    if len(entries) == 1 and tx.type == TxnType.transfer_domestic:
        if (tx.recipient_name or '').strip().lower() in ('self', 'myself'):
            raise ValueError("Missing the other side of this transfer.")
        return entries
    if len(entries) != 2 or len({t.account_id for t in entries}) != 2:
        raise ValueError("Incomplete transfer. Review the linked accounts before changing it.")
    debit, credit = sorted(entries, key=lambda t: t.amount)
    valid = debit.amount < 0 < credit.amount
    if tx.type == TxnType.transfer_international:
        valid &= isinstance(debit, TransactionKRW) and isinstance(credit, TransactionBDT)
    else:
        valid &= type(debit) is type(credit) and credit.amount == -debit.amount
    if not valid:
        raise ValueError("Transfer amounts or currencies need review.")
    return entries


def change_visibility(tx, deleted):
    entries = group_for(tx)
    accounts = accounts_for_update(tx.user_id, [t.account_id for t in entries])
    for row in entries:
        account = accounts.get(row.account_id)
        if not account:
            raise ValueError('Account missing. No changes saved.')
        if row.is_deleted == deleted:
            continue
        # External remittances have a display-only BDT entry.
        if not (row.type == TxnType.transfer_international and row.amount > 0
                and not account.is_active and account.name == 'External (BDT)'):
            adjust(account, -row.amount if deleted else row.amount)
        row.is_deleted = deleted
    return len(entries)
