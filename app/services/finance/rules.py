"""Gross spending follows the source account. Delivery and income are separate."""
from sqlalchemy import and_, or_, select, func
from sqlalchemy.orm import aliased

from ...models import Account, Recipient, RecipientType, TransactionBDT, TxnType


def transfer_flags(model):
    """Classify from the full group even when a report filters out the destination."""
    peer = aliased(model)
    paired = select(peer.id).where(
        peer.user_id == model.user_id,
        peer.transfer_group_id == model.transfer_group_id,
        peer.type == TxnType.transfer_domestic, peer.id != model.id,
        peer.account_id != model.account_id, peer.is_deleted.is_(False),
        or_(and_(peer.amount > 0, model.amount < 0),
            and_(peer.amount < 0, model.amount > 0))
    ).correlate(model).exists()
    recipient = aliased(Recipient)
    self_id = select(recipient.id).where(
        recipient.user_id == model.user_id, recipient.id == model.recipient_id,
        recipient.type == RecipientType.self_).correlate(model).exists()
    name = func.lower(func.trim(func.coalesce(model.recipient_name, '')))
    named_other = and_(~self_id, ~name.in_(['self','myself']),
                       or_(model.recipient_id.isnot(None), name != ''))
    leg = aliased(TransactionBDT)
    dest = aliased(Account)
    targets = select(leg.id).join(dest, dest.id == leg.account_id).where(
        leg.user_id == model.user_id, dest.user_id == model.user_id,
        leg.type == TxnType.transfer_international, leg.amount > 0,
        leg.is_deleted.is_(False),
        or_(leg.transfer_group_id == model.transfer_group_id,
            leg.id == model.id if model is TransactionBDT else False)
    ).correlate(model)
    external = and_(dest.name == 'External (BDT)', dest.is_active.is_(False))
    internal = targets.where(~external).exists()
    other = or_(
        and_(model.type == TxnType.transfer_domestic, ~paired, named_other),
        and_(model.type == TxnType.transfer_international, ~internal,
             or_(targets.where(external).exists(), named_other)))

    linked = or_(and_(model.type == TxnType.transfer_domestic, paired),
                 and_(model.type == TxnType.transfer_international, internal))
    return other, linked


def transfer_to_others(model):
    return transfer_flags(model)[0]


def spending(model):
    note = func.lower(func.coalesce(model.note, ''))
    settlement = and_(note.like('%credit%card%'), note.like('%settlement%'))
    return and_(model.amount < 0, ~settlement,
                or_(model.type.in_([TxnType.expense, TxnType.fee]), transfer_to_others(model)))


def report_spending(row):
    return (row['amount'] < 0 and not row['settlement'] and
            (row['type'] in ('expense', 'fee') or
             (row['type'].startswith('transfer_') and row['target'] == 'other')))
