"""BDT investment tracking. Existing ledger entries are read only."""
import secrets
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D
import re
from flask import Blueprint, abort, render_template, request, session, redirect, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, text
from sqlalchemy.exc import SQLAlchemyError
from flask import current_app
from sqlalchemy.exc import IntegrityError
from .extensions import db
from .models import Account, Category, TransactionBDT as Tx, TxnType

bp = Blueprint("investments", __name__)
FUNDS = ("EDGE AMC Growth Fund", "EDGE High Quality Income Fund", "IDLC Balanced Fund")
TARGETS = (8000, 6000, 6000)
TABS = ("Overview", "Mutual funds", "iHarvest", "History", "Profit")
Money = db.Numeric(18, 2)


class Plan(db.Model):
    __tablename__ = "investment_funds"
    user_id = db.Column(db.Integer, primary_key=True)
    fund = db.Column(db.Integer, primary_key=True)
    month = db.Column(db.Date, primary_key=True)
    target = db.Column(Money, nullable=False)


class Value(db.Model):
    __tablename__ = "investment_valuations"
    user_id = db.Column(db.Integer, primary_key=True)
    fund = db.Column(db.Integer, primary_key=True)
    day = db.Column(db.Date, primary_key=True)
    units = db.Column(db.Numeric(20, 6), nullable=False)
    nav = db.Column(db.Numeric(20, 6), nullable=False)
    cost = db.Column(Money, nullable=False)
    market = db.Column(Money, nullable=False)
    cash = db.Column(Money)
    gain = db.Column(Money, nullable=False)
    dividend = db.Column(Money)
    cip = db.Column(db.Numeric(20, 6))


class Project(db.Model):
    __tablename__ = "investment_projects"
    principal_id = db.Column(db.Integer, db.ForeignKey("transactions_bdt.id"), primary_key=True)
    receipt_id = db.Column(db.Integer, db.ForeignKey("transactions_bdt.id"), unique=True)
    user_id = db.Column(db.Integer, nullable=False, index=True)
    name = db.Column(db.String(100), nullable=False)
    due = db.Column(db.Date, nullable=False)
    profit = db.Column(Money, nullable=False)


def ensure_schema():
    """Initialize only this feature, once per app worker after a successful commit."""
    if current_app.extensions.get("investment_schema_ready"):
        return
    with db.engine.begin() as connection:
        if connection.dialect.name == "postgresql":
            # Serialize first visits across workers, including pooled Neon connections.
            connection.execute(text("SELECT pg_advisory_xact_lock(174130, 3021)"))
        for model in (Plan, Value, Project):
            model.__table__.create(connection, checkfirst=True)
    current_app.extensions["investment_schema_ready"] = True


@bp.cli.command("init")
def initialize():
    ensure_schema()
    print("Investment tables ready.")


def number(key, optional=False, signed=False, places=2):
    raw = request.form.get(key, "").strip()
    if optional and not raw:
        return None
    if not re.fullmatch(("-?" if signed else "") + r"[0-9]{1,12}(?:\.[0-9]{1,%d})?" % places, raw):
        raise ValueError("Check the number in " + key)
    return D(raw)


def normal(text):
    return " ".join((text or "").casefold().split())


def ledger(uid, today):
    base = Tx.query.join(Account, Account.id == Tx.account_id).filter(
        Tx.user_id == uid, Account.user_id == uid, Tx.is_deleted.is_(False),
        Tx.is_pending.is_(False), Tx.date <= today).order_by(Tx.date.desc(), Tx.id.desc())
    expenses = base.join(Category, Category.id == Tx.category_id).filter(
        Category.user_id == uid, func.lower(func.trim(Category.name)) == "investment",
        Tx.type == TxnType.expense, Tx.amount < 0)
    matches = {normal(n): i for i, n in enumerate(FUNDS)}
    rows, other = [[], [], []], {}
    for tx, account in expenses.add_columns(Account.name):
        i = matches.get(normal(tx.note))
        if i is None:
            other[tx.id] = tx
        elif normal(account) == "bbl":
            rows[i].append(tx)
    return rows, other, base.filter(Tx.amount > 0, Tx.type == TxnType.income)


def change(uid, today, other, incomes):
    f = request.form
    action = f["action"]
    if action in ("plan", "value", "remove"):
        i = int(f["fund"])
        day = date.fromisoformat(f["day"])
        if i not in range(3) or day.year < 1900:
            abort(400)
        if action == "plan":
            db.session.merge(Plan(user_id=uid, fund=i, month=day.replace(day=1), target=number("target")))
            return
        if day > today:
            raise ValueError("Choose a valuation date through today.")
        if action == "remove":
            Value.query.filter_by(user_id=uid, fund=i, day=day).delete()
            return
        units, nav = number("units", places=6), number("nav", places=6)
        market = number("market", True)
        if market is None:
            market = (units * nav).quantize(D(".01"), rounding="ROUND_HALF_UP")
        cost, gain = number("cost"), number("gain", True, True)
        cip = number("cip", True, places=6)
        if (cip or 0) > units:
            raise ValueError("Include CIP units in total units.")
        db.session.merge(Value(user_id=uid, fund=i, day=day, units=units, nav=nav,
            cost=cost, market=market, gain=market-cost if gain is None else gain,
            cash=number("cash", True), dividend=number("dividend", True), cip=cip))
        return
    key = int(f["principal"])
    project = Project.query.filter_by(user_id=uid, principal_id=key).first()
    if action == "unlink" and project:
        db.session.delete(project)
        return
    tx = other.get(key)
    if not tx:
        raise ValueError("Choose a current unmatched investment.")
    if action == "project":
        name, due = f["name"].strip(), date.fromisoformat(f["due"])
        if not 1 <= len(name) <= 100 or due <= tx.date:
            raise ValueError("Check project name and maturity date.")
        if project is None:
            project = Project(user_id=uid, principal_id=key)
            db.session.add(project)
        project.name, project.due, project.profit = name, due, number("profit")
    elif action == "receipt" and project:
        receipt = incomes.filter(Tx.id == int(f["receipt"]), Tx.date >= tx.date).first()
        if not receipt:
            raise ValueError("Choose a completed income on or after the investment date.")
        project.receipt_id = receipt.id
    elif action == "undo" and project:
        project.receipt_id = None
    else:
        abort(400)


def profit_summary(latest, rows, cards):
    """Match contributions to the valuation date and separate settled projects."""
    contributions = [
        sum(-tx.amount for tx in group if tx.date <= valuation.day) if valuation else None
        for valuation, group in zip(latest, rows)
    ]
    funds = [v.market - paid if paid else None for v, paid in zip(latest, contributions)]
    gains = sum(a for a in funds if a is not None)
    projects = []
    expected = realized = D(0)
    for project, tx, receipt, _, status, _ in cards:
        amount = None
        if status == "Received":
            amount = receipt.amount + tx.amount
            realized += amount
        elif status != "Check link":
            amount = project.profit
            expected += amount
        projects.append((project, tx, receipt, status, amount))
    amounts = funds + [row[-1] for row in projects]
    return dict(funds=funds, contributions=contributions, gains=gains, projects=projects,
                realized=realized, expected=expected, total=gains + expected,
                available=any(a is not None for a in funds) or
                          any(r[3] not in ("Received", "Check link") for r in projects),
                scale=max([abs(a) for a in amounts if a is not None] + [D("0.01")]),
                missing=funds.count(None),
                broken=sum(row[3] == "Check link" for row in projects))


@bp.route("/investments", methods=["GET", "POST"])
@login_required
def portfolio():
    uid = current_user.id
    today = datetime.now(timezone(timedelta(hours=9))).date()
    token = session.setdefault("invest_token", secrets.token_hex(32))
    tab = request.args.get("tab", 0, type=int)
    if tab not in range(len(TABS)):
        abort(404)
    year = request.args.get("year", today.year, type=int)
    if not 1900 <= year <= 9998:
        abort(400)
    if request.method == "POST" and not secrets.compare_digest(
            token.encode(), request.form.get("token", "").encode()):
        abort(403)
    try:
        ensure_schema()
    except SQLAlchemyError:
        current_app.logger.exception("Investment table setup failed")
        return ("Investment setup is unavailable. Check the database connection "
                "and table creation permissions in the server logs.", 503)
    rows, other, incomes = ledger(uid, today)
    if request.method == "POST":
        try:
            change(uid, today, other, incomes)
            db.session.commit()
            session["invest_msg"] = "Saved."
        except (ValueError, IntegrityError):
            db.session.rollback()
            session["invest_msg"] = "Could not save. Check numbers, dates and duplicate links."
        return redirect(url_for(".portfolio", tab=tab, year=year))

    plans = Plan.query.filter_by(user_id=uid).order_by(Plan.month.desc()).all()
    values = Value.query.filter_by(user_id=uid).order_by(Value.day.desc()).all()
    def target(i, d):
        return next((p.target for p in plans if p.fund == i and p.month <= d), TARGETS[i])
    latest = [next((v for v in values if v.fund == i), None) for i in range(3)]
    market = sum(v.market for v in latest if v)
    months = [date(year, m, 1) for m in range(1, 13)]
    paid = [[sum(-t.amount for t in group if t.date.replace(day=1) == d)
             for d in months] for group in rows]
    totals = list(map(sum, zip(*paid)))
    projects = Project.query.filter_by(user_id=uid).order_by(Project.due).all()
    linked = {p.principal_id for p in projects}
    credits = {t.id:t for t in incomes.all()} if projects else {}
    used = {p.receipt_id for p in projects}
    cards = []
    for p in projects:
        tx, receipt = other.get(p.principal_id), credits.get(p.receipt_id)
        days = (p.due-today).days
        invalid = not tx or p.due <= tx.date or (p.receipt_id and (not receipt or receipt.date < tx.date))
        status = ("Check link" if invalid else "Received" if receipt else "Overdue" if days < 0
                  else "Due today" if not days else "Due soon" if days <= 30 else "Active")
        progress = 0 if invalid else min(100, 100*(today-tx.date).days/(p.due-tx.date).days)
        cards.append((p, tx, receipt, days, status, progress))
    return render_template("investments.html", page_title="Investments", funds=FUNDS,
        profit=profit_summary(latest, rows, cards), tabs=TABS, tab=tab, token=token, msg=session.pop("invest_msg", None), year=year,
        today=today, rows=rows, latest=latest, values=values, market=market,
        months=months, paid=paid, totals=totals, peak=max(max(totals),1), target=target,
        sip=sum(target(i,today) for i in range(3)), cards=cards,
        other=[t for k,t in other.items() if k not in linked],
        credits=[t for k,t in credits.items() if k not in used])

