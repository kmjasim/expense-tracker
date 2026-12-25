"""Shared 6/45 results and private ticket records."""
import csv
import io
import os
import re
import secrets
from datetime import date, datetime, timedelta, timezone

from flask import abort, current_app, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from . import main
from ..extensions import db
from ..models import (User, LottoGame, LottoDraw, LottoDrawNumber, LottoDrawStats,
                      TransactionKRW, TxnType)
from ..services.finance.ledger import lock_owner
from ..services.lotto_service import compute_draw_stats

GAME = "Korea Lotto 6/45"
HEADER = "round,date,n1,n2,n3,n4,n5,n6,bonus".split(",")
START = date(2002, 12, 7)


class Ticket(db.Model):
    __tablename__ = "lotto_private_ticket"
    id = db.Column(db.Integer, primary_key=True)
    owner = db.Column(db.Integer, index=True, nullable=False)
    round_no = db.Column(db.Integer, nullable=False)
    numbers = db.Column(db.String(24), nullable=False)
    purchased = db.Column(db.Date)
    cost = db.Column(db.BigInteger, nullable=False)
    prize = db.Column(db.BigInteger, nullable=False)
    expense = db.Column(db.Integer)


class Limit(db.Model):
    __tablename__ = "lotto_month_limit"
    owner = db.Column(db.Integer, primary_key=True)
    amount = db.Column(db.BigInteger, nullable=False)


def setup():
    if current_app.extensions.get("lotto_ready"):
        return
    with db.engine.begin() as conn:
        if conn.dialect.name == "postgresql":
            conn.execute(text("SELECT pg_advisory_xact_lock(174130, 3022)"))
        for model in (Ticket, Limit):
            model.__table__.create(conn, checkfirst=True)
    current_app.extensions["lotto_ready"] = True


def integer(value, low=0, high=10**16):
    if not re.fullmatch(r"[0-9]{1,17}", str(value)) or not low <= int(value) <= high:
        raise ValueError("Check numeric fields and allowed ranges.")
    return int(value)


def parse(raw):
    nums = sorted(integer(v, 1, 45) for v in re.split(r"[,\s]+", raw.strip()) if v)
    if len(nums) != 6 or len(set(nums)) != 6:
        raise ValueError("Enter six distinct numbers from 1 to 45.")
    return nums


def history(game):
    out = {}
    query = (db.session.query(LottoDraw.round_no, LottoDraw.draw_date, LottoDraw.bonus,
                              LottoDrawNumber.num, LottoDrawNumber.is_bonus)
             .outerjoin(LottoDrawNumber, LottoDraw.id == LottoDrawNumber.draw_id)
             .filter(LottoDraw.game_id == game.id).order_by(LottoDraw.round_no, LottoDrawNumber.num))
    for r, day, bonus, n, extra in query:
        row = out.setdefault(r, dict(r=r, date=day.isoformat(), nums=[], bonus=bonus))
        if extra:
            row['bonus'] = n
        elif n is not None:
            row['nums'].append(n)
    return out


def import_draws(game, draws, today, bulk):
    if bulk:
        upload = request.files['csv'].stream.read(512001)
        if len(upload) > 512000:
            raise ValueError("CSV must be under 500 KB.")
        reader = csv.reader(io.StringIO(upload.decode("utf-8-sig")), strict=True)
        if next(reader, []) != HEADER:
            raise ValueError("Use the exact header shown in Settings.")
        rows = [row for row in reader if row]
    else:
        f = request.form
        rows = [[f['round_no'], f['draw_date'], *parse(f['numbers']), f['bonus']]]
    if not 1 <= len(rows) <= 2500:
        raise ValueError("Supply 1 to 2,500 rows.")
    new = {}
    for line, row in enumerate(rows, 2):
        try:
            if len(row) != 9:
                raise ValueError()
            r = integer(row[0], 1, 10000)
            d = date.fromisoformat(row[1])
            nums = parse(' '.join(str(integer(n, 1, 45)) for n in row[2:8]))
            bonus = integer(row[8], 1, 45)
            if bonus in nums or d > today or d != START + timedelta(weeks=r-1):
                raise ValueError()
            if r in new or r in draws:
                existing = new.get(r) or draws[r]
                if (existing['nums'], existing['bonus'], existing['date']) != (nums, bonus, d.isoformat()):
                    raise ValueError()
                continue
            new[r] = dict(nums=nums, bonus=bonus, date=d.isoformat())
        except ValueError:
            raise ValueError(f"Invalid or conflicting draw at CSV record {line}." if bulk else
                             "Check round, Saturday date, unique bonus and existing results.") from None
    draws.update(new)
    for r, row in sorted(new.items()):
        draw = LottoDraw(game_id=game.id, round_no=r, draw_date=date.fromisoformat(row['date']),
                         bonus=row['bonus'], source='csv' if bulk else 'manual')
        db.session.add(draw)
        db.session.flush()
        for i, n in enumerate(row['nums'] + [row['bonus']], 1):
            db.session.add(LottoDrawNumber(draw_id=draw.id, num=n, position=i if i<7 else None, is_bonus=i==7))
    affected = {r+j for r in new for j in range(3)}
    if affected:
        for r, key in db.session.query(LottoDraw.round_no, LottoDraw.id).filter(
                LottoDraw.game_id == game.id, LottoDraw.round_no.in_(affected)):
            stats = compute_draw_stats(draws[r]['nums'], game, draws.get(r-1, {}).get('nums'),
                                       draws.get(r-2, {}).get('nums'))
            db.session.merge(LottoDrawStats(draw_id=key, **stats))
    return f"Added {len(new)} draws. Skipped {len(rows)-len(new)} identical records."


def update_ticket(uid, today, expenses):
    f = request.form
    if f['action'] == 'limit':
        db.session.merge(Limit(owner=uid, amount=integer(f['amount'])))
        return "Monthly limit saved."
    key = integer(f.get('id') or '0', 0, 2147483647)
    ticket = Ticket.query.filter_by(id=key, owner=uid).first_or_404() if key else Ticket(owner=uid)
    if f['action'] == 'delete' and key:
        db.session.delete(ticket)
        return "Ticket removed. Bank records unchanged."
    if f['action'] != 'ticket':
        abort(400)
    ticket.round_no = integer(f['round'], 1, 10000)
    ticket.numbers = ','.join(map(str, parse(f['numbers'])))
    ticket.purchased = date.fromisoformat(f['purchased']) if f.get('purchased') else None
    ticket.cost = ticket.prize = 0
    ticket.expense = None
    if ticket.purchased:
        if ticket.purchased > today:
            raise ValueError("Purchase date cannot be in the future.")
        ticket.cost = integer(f['cost'], 1, 10**9)
        ticket.prize = integer(f.get('prize') or '0')
        if f.get('expense'):
            tx = expenses.get(integer(f['expense']))
            if not tx:
                raise ValueError("Select a valid KRW expense.")
            db.session.query(TransactionKRW.id).filter_by(id=tx.id, user_id=uid).with_for_update().one()
            used = sum(t.cost for t in Ticket.query.filter_by(owner=uid, expense=tx.id) if t.id != key)
            if used + ticket.cost > -tx.amount:
                raise ValueError("Ticket costs exceed the linked bank payment.")
            ticket.expense = tx.id
    db.session.add(ticket)
    return "Ticket saved." if ticket.purchased else "Saved as a practice pick."


def save_generated(uid):
    """Validate the entire batch before staging any new practice picks."""
    number = integer(request.form['round'], 1, 10000)
    rows = request.form.getlist('pick')
    if not 1 <= len(rows) <= 10:
        raise ValueError("Choose between one and ten sets.")
    picks = list(dict.fromkeys(','.join(map(str, parse(row))) for row in rows))
    lock_owner(uid)
    existing = {t.numbers for t in Ticket.query.filter_by(owner=uid, round_no=number)}
    missing = [pick for pick in picks if pick not in existing]
    for pick in missing:
        db.session.add(Ticket(owner=uid, round_no=number, numbers=pick, cost=0, prize=0))
    return f"Round #{number} · {len(missing)} new practice picks saved. {len(picks)-len(missing)} already saved."


@main.route('/lotto-analyzer', methods=['GET','POST'])
@login_required
def lotto_analyzer():
    uid = current_user.id
    token = session.setdefault('lotto_token', secrets.token_hex(24))
    if request.method == 'POST' and not secrets.compare_digest(token.encode(), request.form.get('token','').encode()):
        abort(403)
    setup()
    today = datetime.now(timezone(timedelta(hours=9))).date()
    admin = str(uid) == (os.getenv('LOTTO_ADMIN_ID') or str(db.session.query(db.func.min(User.id)).scalar()))
    game = LottoGame.query.filter_by(name=GAME).first()
    draws = history(game) if game else {}
    expenses = {t.id:t for t in db.session.query(TransactionKRW.id, TransactionKRW.date, TransactionKRW.amount, TransactionKRW.note).filter_by(user_id=uid, type=TxnType.expense,
                is_deleted=False, is_pending=False).filter(TransactionKRW.amount<0).order_by(TransactionKRW.date.desc())}
    if request.method == 'POST':
        action = request.form['action']
        shared = action in ('draw','csv')
        try:
            if action == 'save_generated':
                message = save_generated(uid)
            elif shared:
                if not admin:
                    abort(403)
                if not game:
                    game = LottoGame(name=GAME)
                    db.session.add(game)
                    db.session.flush()
                message = import_draws(game, draws, today, action=='csv')
            else:
                message = update_ticket(uid, today, expenses)
            db.session.commit()
        except (IntegrityError, ValueError, csv.Error) as exc:
            db.session.rollback()
            message = str(exc) if type(exc) is ValueError else "Could not save. Check duplicate records and UTF-8 CSV format."
        session['lotto_msg'] = message
        if action == 'save_generated':
            return redirect(url_for('main.lotto_analyzer', _anchor='generator'))
        return redirect(url_for('main.lotto_analyzer', _anchor='settings' if shared or action=='limit' else 'tickets'))
    limit = db.session.get(Limit, uid)
    tickets = Ticket.query.filter_by(owner=uid).order_by(Ticket.round_no.desc(), Ticket.id.desc()).all()
    return render_template('lotto/lotto_analyzer.html', page_title='Lotto Analyzer', token=token,
        today=today.isoformat(), admin=admin, message=session.pop('lotto_msg',None),
        draws=list(draws.values()), tickets=tickets, expenses=expenses, budget=limit.amount if limit else 0)
