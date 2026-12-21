from datetime import date, datetime, time, timedelta
from decimal import Decimal
from flask import render_template, request, redirect, url_for,jsonify
from flask_login import login_required, current_user
from sqlalchemy import func
from ..extensions import db
from ..models import SalarySettings, WorkLog, Holiday, SalaryAdjust, PaidLeaveBalance
from . import main
from app.utils.helpers import get_page_title
import calendar
import os
import tempfile
from flask import send_file, request
from app.utils.payslip_pdf import draw_payslip_page, draw_logs_page
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from ..services.payroll import (
    count_paid_leave_days_for_year,
    get_or_create_paid_leave_balance,
    sync_paid_leave_balance,
    is_paid_leave,
    iter_months,
    _uid,
    _d,
    fmt_krw,
    fmt_hours_from_minutes,
    get_or_create_settings,
    month_bounds,
    month_start,
    get_current_settings,
    get_settings_for_month,
    is_weekend,
    is_holiday,
    week_start_monday,
    compute_minutes_for_day,
    calc_month_summary
)

@main.route("/salary", methods=["GET"])
@login_required
def salary_page():
    today = date.today()
    year = int(request.args.get("year", today.year))
    month = int(request.args.get("month", today.month))

    summary = calc_month_summary(_uid(), year, month)

    start, end = month_bounds(year, month)


    s = summary["settings"]
    adjustments = (
    SalaryAdjust.query
    .filter_by(user_id=_uid(), year=year, month=month)
    .order_by(SalaryAdjust.kind.asc(), SalaryAdjust.id.desc())
    .all()
    )

    gross_additions = summary["overtime_pay"] + summary["allowance_total"] + summary["weekend_holiday_pay"]
    total_deductions = summary["deduction_total"] + summary["leave_deduction"]

    # 1) all days of month
    days = []
    d = start
    while d < end:
        days.append(d)
        d += timedelta(days=1)

    # 2) existing logs -> dict by date
    log_by_date = {l.work_date: l for l in summary["logs"]}

    # 3) holidays as ISO strings (so your template logic stays same)
    holiday_dates = set(
        hd.isoformat() for (hd,) in db.session.query(Holiday.holiday_date)
            .filter(Holiday.user_id == _uid(),
                    Holiday.holiday_date >= start,
                    Holiday.holiday_date < end)
            .all()
    )

    paid_leave_balance = sync_paid_leave_balance(_uid(), year)

    paid_leave_logs = (
        WorkLog.query
        .filter(
            WorkLog.user_id == _uid(),
            WorkLog.work_date >= date(year, 1, 1),
            WorkLog.work_date < date(year + 1, 1, 1),
            WorkLog.is_full_day_leave.is_(True),
            WorkLog.leave_type == "paid",
        )
        .order_by(WorkLog.work_date.asc())
        .all()
    )
    return render_template(
        "salary.html",
        page_title=get_page_title(),
        year=year,
        month=month,
        today=date.today(),
        holiday_dates=holiday_dates,
        gross_additions_str=fmt_krw(gross_additions),
        total_deductions_str=fmt_krw(total_deductions),
        adjustments=adjustments,

        # settings defaults for the form
        default_lunch_minutes=int(s.default_lunch_minutes or 0),

        # card values (formatted)
        base_salary_str=fmt_krw(summary["base_salary"]),
        overtime_pay_str=fmt_krw(summary["overtime_pay"]),
        overtime_hours_str=summary["overtime_hours_str"],

        weekend_holiday_pay_str=fmt_krw(summary["weekend_holiday_pay"]),
        weekend_holiday_days=summary["weekend_holiday_days"],
        weekend_holiday_hours_str=summary["weekend_holiday_hours_str"],

        allowance_str=fmt_krw(summary["allowance_total"]),
        deductions_str=fmt_krw(summary["deduction_total"]),

        leave_total_deduction_str=fmt_krw(summary["leave_deduction"]),
        leave_days=summary["leave_days"],
        penalty_days=summary["penalty_days"],
        short_minutes=summary["short_minutes"],
        short_hours_deduction=summary["short_hours_deduction"],
        net_salary_str=fmt_krw(summary["net"]),
        gross_salary_str=fmt_krw(summary["gross"]),
        days=days,
        log_by_date=log_by_date,
        # table
        logs=summary["logs"],
        paid_leave_days=summary["paid_leave_days"],
        paid_leave_used_year=summary["paid_leave_used_year"],
        paid_leave_remaining_year=summary["paid_leave_remaining_year"],
        paid_leave_yearly_limit=summary["paid_leave_yearly_limit"],
        paid_leave_carried=summary["paid_leave_carried"],
        paid_leave_total_available=summary["paid_leave_total_available"],
        paid_leave_balance=paid_leave_balance,
        paid_leave_logs=paid_leave_logs,
    )



@main.route("/holidays", methods=["GET"])
@login_required
def holidays_page():
    year = request.args.get("year", type=int) or date.today().year

    start = date(year, 1, 1)
    end = date(year + 1, 1, 1)

    holidays = (
        Holiday.query
        .filter_by(user_id=_uid(), year=year)
        .order_by(Holiday.holiday_date.asc())
        .all()
    )

    return render_template(
        "holidays.html",
        page_title=get_page_title(),
        year=year,
        holidays=holidays,
        today=date.today(),
    )

@main.route("/holidays/add", methods=["POST"])
@login_required
def holiday_add():
    dstr = request.form.get("holiday_date")
    name = (request.form.get("name") or "").strip()
    kind = (request.form.get("kind") or "public").strip()  # 'public'|'company'

    if not dstr or not name:
        return redirect(url_for("main.holidays_page"))

    hdate = datetime.strptime(dstr, "%Y-%m-%d").date()
    yr = hdate.year

    # duplicate check (your unique constraint will also protect, but this avoids errors)
    exists = Holiday.query.filter_by(user_id=_uid(), holiday_date=hdate).first()
    if exists:
        return redirect(url_for("main.holidays_page", year=yr))

    h = Holiday(
        user_id=_uid(),
        holiday_date=hdate,
        name=name,
        kind=kind if kind in ("public", "company") else "public",
        year=yr,
    )
    db.session.add(h)
    db.session.commit()

    return redirect(url_for("main.holidays_page", year=yr))



@main.route("/holidays/<int:hid>/delete", methods=["POST"])
@login_required
def holiday_delete(hid):
    h = db.session.get(Holiday, hid)
    if not h or h.user_id != _uid():
        return redirect(url_for("main.holidays_page"))

    yr = h.holiday_date.year
    db.session.delete(h)
    db.session.commit()
    return redirect(url_for("main.holidays_page", year=yr))



from decimal import Decimal

@main.route("/salary/settings", methods=["GET", "POST"])
@login_required
def salary_settings_page():
    if request.method == "POST":
        def to_int(x, default=0):
            try:
                return int(str(x).strip())
            except Exception:
                return default

        def to_decimal(x, default="0"):
            try:
                return Decimal(str(x).strip())
            except Exception:
                return Decimal(default)

        eff_str = request.form.get("effective_from") or ""
        eff = datetime.strptime(eff_str, "%Y-%m-%d").date() if eff_str else date.today()
        eff = date(eff.year, eff.month, 1)  # force month-start

        base_salary = to_int(request.form.get("base_salary"), 0)
        hourly_rate = to_decimal(request.form.get("hourly_rate"), 0)
        hours_per_day = to_decimal(request.form.get("hours_per_day"), "8")
        overtime_multiplier = to_decimal(request.form.get("overtime_multiplier"), "1.5")
        default_lunch_minutes = to_int(request.form.get("default_lunch_minutes"), 0)

        # clamps
        if base_salary < 0: base_salary = 0
        if hourly_rate < 0: hourly_rate = Decimal("0")
        if hours_per_day <= 0: hours_per_day = Decimal("8")
        if overtime_multiplier <= 0: overtime_multiplier = Decimal("1.5")
        if default_lunch_minutes < 0: default_lunch_minutes = 0

        # ✅ upsert by (user_id, effective_from)
        row = (
            SalarySettings.query
            .filter_by(user_id=_uid(), effective_from=eff)
            .order_by(SalarySettings.id.desc())
            .first()
        )
        if not row:
            row = SalarySettings(user_id=_uid(), effective_from=eff)
            db.session.add(row)

        row.base_salary = base_salary
        row.hourly_rate = hourly_rate
        row.hours_per_day = hours_per_day
        row.overtime_multiplier = overtime_multiplier
        row.default_lunch_minutes = default_lunch_minutes

        db.session.commit()
        return redirect(url_for("main.salary_settings_page"))

    # GET
    current = get_current_settings(_uid())
    history = (
        SalarySettings.query
        .filter_by(user_id=_uid())
        .order_by(SalarySettings.effective_from.desc(), SalarySettings.id.desc())
        .all()
    )

    return render_template(
        "settings.html",
        page_title=get_page_title(),
        settings=current,     # current effective settings
        history=history,      # all versions
        today=date.today(),
    )


# ---------- actions ----------
@main.route("/salary/log", methods=["POST"])
@login_required
def salary_log_save():
    # required date
    d = datetime.strptime(request.form["work_date"], "%Y-%m-%d").date()

    # optional in/out
    in_str = (request.form.get("in_time") or "").strip()
    out_str = (request.form.get("out_time") or "").strip()

    in_t = datetime.strptime(in_str, "%H:%M").time() if in_str else None
    out_t = datetime.strptime(out_str, "%H:%M").time() if out_str else None

    lunch_min = int(request.form.get("lunch_minutes") or 0)
    full_leave = (request.form.get("is_full_day_leave") == "on")
    leave_type = (request.form.get("leave_type") or "unpaid").strip()

    if leave_type not in ("paid", "unpaid"):
        leave_type = "unpaid"

    note = request.form.get("note") or ""

    s = get_or_create_settings(_uid())

    worked, regular, overtime = compute_minutes_for_day(_uid(), s, d, in_t, out_t, lunch_min, full_leave)

    log = WorkLog.query.filter_by(user_id=_uid(), work_date=d).first()
    if not log:
        log = WorkLog(user_id=_uid(), work_date=d)
        db.session.add(log)

    log.in_time = in_t
    log.out_time = out_t
    log.lunch_minutes = lunch_min
    log.is_full_day_leave = full_leave
    log.leave_type = leave_type if full_leave else "unpaid"
    log.note = note

    log.worked_minutes = worked
    log.regular_minutes = regular
    log.overtime_minutes = overtime

    db.session.commit()
    return redirect(url_for("main.salary_page", year=d.year, month=d.month))


@main.route("/salary/adjust/add", methods=["POST"])
@login_required
def salary_adjust_add():
    year = int(request.form["year"])
    month = int(request.form["month"])

    kind = (request.form.get("kind") or "").strip()  # allowance|deduction
    label = (request.form.get("label") or "").strip()
    amount_raw = (request.form.get("amount") or "0").strip()

    # basic validation (no flash)
    if kind not in ("allowance", "deduction"):
        return redirect(url_for("main.salary_page", year=year, month=month))

    if not label:
        return redirect(url_for("main.salary_page", year=year, month=month))

    try:
        amount = Decimal(amount_raw)
    except Exception:
        amount = Decimal("0")

    if amount < 0:
        amount = abs(amount)

    adj = SalaryAdjust(
        user_id=_uid(),
        year=year,
        month=month,
        kind=kind,
        label=label,
        amount=amount,
    )
    db.session.add(adj)
    db.session.commit()

    return redirect(url_for("main.salary_page", year=year, month=month))


@main.route("/salary/adjust/<int:adj_id>/delete", methods=["POST"])
@login_required
def salary_adjust_delete(adj_id):
    year = int(request.form["year"])
    month = int(request.form["month"])

    adj = db.session.get(SalaryAdjust, adj_id)
    if not adj or adj.user_id != _uid():
        return redirect(url_for("main.salary_page", year=year, month=month))

    db.session.delete(adj)
    db.session.commit()
    return redirect(url_for("main.salary_page", year=year, month=month))


@main.route("/salary/adjust/copy_prev", methods=["POST"])
@login_required
def salary_adjust_copy_prev():
    year = int(request.form["year"])
    month = int(request.form["month"])

    # previous month calculation
    if month == 1:
        p_year, p_month = year - 1, 12
    else:
        p_year, p_month = year, month - 1

    # get previous month lines
    prev = (
        SalaryAdjust.query
        .filter_by(user_id=_uid(), year=p_year, month=p_month)
        .all()
    )
    if not prev:
        return redirect(url_for("main.salary_page", year=year, month=month))

    # current month existing keys (avoid duplicates)
    existing = (
        SalaryAdjust.query
        .filter_by(user_id=_uid(), year=year, month=month)
        .with_entities(SalaryAdjust.kind, SalaryAdjust.label)
        .all()
    )
    existing_keys = {(k, (lbl or "").strip().lower()) for k, lbl in existing}

    # copy only missing
    created = 0
    for a in prev:
        key = (a.kind, (a.label or "").strip().lower())
        if key in existing_keys:
            continue

        db.session.add(SalaryAdjust(
            user_id=_uid(),
            year=year,
            month=month,
            kind=a.kind,
            label=a.label,
            amount=a.amount,
        ))
        created += 1

    if created:
        db.session.commit()

    return redirect(url_for("main.salary_page", year=year, month=month))
@main.route("/salary/adjust/<int:adj_id>/edit", methods=["POST"])
@login_required
def salary_adjust_edit(adj_id):
    adj = db.session.get(SalaryAdjust, adj_id)
    if not adj or adj.user_id != _uid():
        return {"ok": False}, 404

    kind = (request.form.get("kind") or "").strip()
    label = (request.form.get("label") or "").strip()
    amount_raw = (request.form.get("amount") or "0").strip()

    if kind not in ("allowance", "deduction"):
        return {"ok": False, "error": "invalid kind"}, 400
    if not label:
        return {"ok": False, "error": "empty label"}, 400

    try:
        amount = Decimal(amount_raw)
    except Exception:
        amount = Decimal("0")

    if amount < 0:
        amount = abs(amount)

    adj.kind = kind
    adj.label = label
    adj.amount = amount
    db.session.commit()

    # return formatted values for UI
    return {
        "ok": True,
        "kind": adj.kind,
        "label": adj.label,
        "amount": int(adj.amount),
    }


@main.route("/salary/leave/apply", methods=["POST"])
@login_required
def salary_long_leave_apply():
    start = datetime.strptime(request.form["start_date"], "%Y-%m-%d").date()
    end = datetime.strptime(request.form["end_date"], "%Y-%m-%d").date()
    note = (request.form.get("note") or "").strip()
    overwrite = (request.form.get("overwrite") == "on")
    leave_type = (request.form.get("leave_type") or "unpaid").strip()

    if leave_type not in ("paid", "unpaid"):
        leave_type = "unpaid"

    # safety: swap if user inputs reversed
    if end < start:
        start, end = end, start

    s = get_or_create_settings(_uid())

    # preload holiday dates in range (fast)
    holiday_rows = (
        db.session.query(Holiday.holiday_date)
        .filter(Holiday.user_id == _uid(),
                Holiday.holiday_date >= start,
                Holiday.holiday_date <= end)
        .all()
    )
    holiday_set = {d[0] for d in holiday_rows}

    created = 0
    updated = 0
    skipped = 0

    d = start
    while d <= end:
        # skip weekends
        if d.weekday() >= 5:
            d += timedelta(days=1)
            continue

        # skip holidays
        if d in holiday_set:
            d += timedelta(days=1)
            continue

        log = WorkLog.query.filter_by(user_id=_uid(), work_date=d).first()

        if log and not overwrite:
            # If there is already any record (work or leave), skip
            skipped += 1
            d += timedelta(days=1)
            continue

        if not log:
            log = WorkLog(user_id=_uid(), work_date=d)
            db.session.add(log)
            created += 1
        else:
            updated += 1

        # Mark as full day leave
        log.is_full_day_leave = True
        log.note = note
        log.leave_type = leave_type

        # clear times (this is leave)
        log.in_time = None
        log.out_time = None
        log.lunch_minutes = int(s.default_lunch_minutes or 0)

        # computed minutes are zero
        log.worked_minutes = 0
        log.regular_minutes = 0
        log.overtime_minutes = 0

        d += timedelta(days=1)

    db.session.commit()

    # go to month of start (or end) — we'll use start
    return redirect(url_for("main.salary_page", year=start.year, month=start.month,today=date.today()))

@main.route("/salary/leave/remove", methods=["POST"])
@login_required
def salary_long_leave_remove():
    start = datetime.strptime(request.form["start_date"], "%Y-%m-%d").date()
    end = datetime.strptime(request.form["end_date"], "%Y-%m-%d").date()

    if end < start:
        start, end = end, start

    # Only target logs that are marked as full-day leave
    qy = (
        WorkLog.query
        .filter(
            WorkLog.user_id == _uid(),
            WorkLog.work_date >= start,
            WorkLog.work_date <= end,
            WorkLog.is_full_day_leave.is_(True),
        )
    )

    # safest: delete only "pure leave rows" (no in/out and 0 minutes)
    logs = qy.all()
    for log in logs:
        pure_leave = (log.in_time is None and log.out_time is None and (log.worked_minutes or 0) == 0)
        if pure_leave:
            db.session.delete(log)
        else:
            # if somehow mixed data exists, just unmark leave
            log.is_full_day_leave = False

    db.session.commit()
    return redirect(url_for("main.salary_page", year=start.year, month=start.month))




@main.route("/salary/download/pdf", methods=["GET"])
@login_required
def salary_download_pdf():
    kind = request.args.get("kind", "payslip")
    from_ym = request.args.get("from")  # "YYYY-MM"
    to_ym = request.args.get("to")      # "YYYY-MM"

    if not from_ym or not to_ym:
        return redirect(url_for("main.salary_page"))

    fy, fm = map(int, from_ym.split("-"))
    ty, tm = map(int, to_ym.split("-"))

    # basic validation
    if (fy, fm) > (ty, tm):
        fy, fm, ty, tm = ty, tm, fy, fm

    fd, out_path = tempfile.mkstemp(suffix=".pdf")
    os.close(fd)

    c = canvas.Canvas(out_path, pagesize=A4)

    for year, month in iter_months(fy, fm, ty, tm):
        summary = calc_month_summary(_uid(), year, month)

        if kind == "payslip":
            # ✅ build detailed deductions for THIS month
            deduction_items = [
                (d.label, d.amount)
                for d in (SalaryAdjust.query
                        .filter_by(user_id=_uid(), year=year, month=month, kind="deduction")
                        .order_by(SalaryAdjust.label.asc())
                        .all())
            ]


            draw_payslip_page(
                c,
                current_user,
                year,
                month,
                summary,
                deduction_items=deduction_items
            )

        else:
            draw_logs_page(c, current_user, year, month, summary)

        c.showPage()

    c.save()

    filename = f"{kind}_{fy}-{fm:02d}_to_{ty}-{tm:02d}.pdf"
    return send_file(out_path, as_attachment=True, download_name=filename, mimetype="application/pdf")


@main.route("/salary/summary-data", methods=["GET"])
@login_required
def salary_summary_data():
    year = request.args.get("year", type=int) or date.today().year
    month = request.args.get("month", type=int)  # optional

    # Year series: gross & net for each month
    labels = []
    gross_series = []
    net_series = []

    for m in range(1, 13):
        s = calc_month_summary(_uid(), year, m)

        gross = (
            _d(s["base_salary"])
            + _d(s["overtime_pay"])
            + _d(s["weekend_holiday_pay"])
            + _d(s["allowance_total"])
        )
        net = _d(s["net"])

        labels.append(m)
        gross_series.append(float(gross))
        net_series.append(float(net))

    # Selected month summary OR whole year summary
    if month and 1 <= month <= 12:
        s = calc_month_summary(_uid(), year, month)
        gross = (
            _d(s["base_salary"])
            + _d(s["overtime_pay"])
            + _d(s["weekend_holiday_pay"])
            + _d(s["allowance_total"])
        )
        net = _d(s["net"])

        payload = {
            "mode": "month",
            "year": year,
            "month": month,
            "gross": float(gross),
            "net": float(net),
        }
    else:
        payload = {
            "mode": "year",
            "year": year,
            "gross": float(sum(gross_series)),
            "net": float(sum(net_series)),
        }

    return jsonify(
        ok=True,
        year=year,
        labels=labels,
        gross_series=gross_series,
        net_series=net_series,
        summary=payload,
    )

# ---------- Salary Analysis Page ----------
@main.route("/salary-analysis", methods=["GET"])
@login_required
def salary_analysis():
    today = date.today()

    return render_template(
        "salary_analysis.html",
        page_title=get_page_title(),
        current_year=today.year,
        current_month=today.month,
    )


def _salary_float(value):
    return round(float(_d(value)), 2)


def _salary_hours_from_minutes(minutes):
    return round(float(Decimal(minutes or 0) / Decimal(60)), 2)


def _salary_adjust_breakdown(user_id, year, month=None):
    query = SalaryAdjust.query.filter(
        SalaryAdjust.user_id == user_id,
        SalaryAdjust.year == year,
    )

    if month:
        query = query.filter(SalaryAdjust.month == month)

    rows = (
        query
        .with_entities(
            SalaryAdjust.kind,
            SalaryAdjust.label,
            func.coalesce(func.sum(SalaryAdjust.amount), 0).label("total_amount"),
            func.count(SalaryAdjust.id).label("count"),
        )
        .group_by(SalaryAdjust.kind, SalaryAdjust.label)
        .order_by(SalaryAdjust.kind.asc(), func.sum(SalaryAdjust.amount).desc())
        .all()
    )

    result = []

    for row in rows:
        result.append({
            "kind": row.kind,
            "label": row.label,
            "amount": _salary_float(row.total_amount),
            "count": int(row.count or 0),
        })

    return result


def _salary_logs_for_period(user_id, year, month=None):
    if month:
        start, end = month_bounds(year, month)
    else:
        start = date(year, 1, 1)
        end = date(year + 1, 1, 1)

    logs = (
        WorkLog.query
        .filter(
            WorkLog.user_id == user_id,
            WorkLog.work_date >= start,
            WorkLog.work_date < end,
        )
        .all()
    )

    worked_days = 0
    total_worked_minutes = 0
    total_regular_minutes = 0
    total_overtime_minutes = 0
    leave_days = 0

    for log in logs:
        worked_minutes = int(log.worked_minutes or 0)

        if worked_minutes > 0:
            worked_days += 1

        if log.is_full_day_leave:
            leave_days += 1

        total_worked_minutes += worked_minutes
        total_regular_minutes += int(log.regular_minutes or 0)
        total_overtime_minutes += int(log.overtime_minutes or 0)

    return {
        "worked_days": worked_days,
        "logged_days": len(logs),
        "leave_days_logged": leave_days,
        "worked_hours": _salary_hours_from_minutes(total_worked_minutes),
        "regular_hours": _salary_hours_from_minutes(total_regular_minutes),
        "overtime_hours_logged": _salary_hours_from_minutes(total_overtime_minutes),
    }


def _salary_analysis_insights(summary, adjustments):
    insights = []

    gross = summary["gross"]
    net = summary["net"]
    total_deductions = summary["total_deductions"]

    if gross > 0:
        deduction_rate = round((total_deductions / gross) * 100, 2)
    else:
        deduction_rate = 0

    if deduction_rate >= 20:
        insights.append({
            "type": "warning",
            "title": "High deduction ratio",
            "text": f"Your total deductions are {deduction_rate}% of gross salary. Check insurance, tax, leave, and short-hour deductions.",
        })
    else:
        insights.append({
            "type": "success",
            "title": "Deduction ratio looks controlled",
            "text": f"Your total deductions are {deduction_rate}% of gross salary.",
        })

    deduction_items = [item for item in adjustments if item["kind"] == "deduction"]

    if deduction_items:
        top = max(deduction_items, key=lambda item: item["amount"])
        insights.append({
            "type": "info",
            "title": "Biggest deduction",
            "text": f"{top['label']} is your biggest deduction: {int(top['amount']):,}₩.",
        })

    if summary["overtime_pay"] > 0:
        insights.append({
            "type": "primary",
            "title": "Overtime impact",
            "text": f"Overtime added {int(summary['overtime_pay']):,}₩ to your salary.",
        })

    if summary["leave_deduction"] > 0:
        insights.append({
            "type": "danger",
            "title": "Leave / short-hour deduction",
            "text": f"Leave and short-hour deduction reduced salary by {int(summary['leave_deduction']):,}₩.",
        })

    if net > 0 and gross > 0:
        insights.append({
            "type": "secondary",
            "title": "Net salary ratio",
            "text": f"Your net salary is {round((net / gross) * 100, 2)}% of gross salary.",
        })

    return insights


@main.route("/api/salary-analysis", methods=["GET"])
@login_required
def api_salary_analysis():
    today = date.today()

    year = request.args.get("year", type=int) or today.year
    month = request.args.get("month", type=int)

    if month is not None and not (1 <= month <= 12):
        month = None

    months_to_analyze = [month] if month else list(range(1, 13))

    total_base_salary = Decimal("0")
    total_overtime_pay = Decimal("0")
    total_weekend_holiday_pay = Decimal("0")
    total_allowance = Decimal("0")
    total_regular_deduction = Decimal("0")
    total_leave_deduction = Decimal("0")
    total_gross = Decimal("0")
    total_net = Decimal("0")

    total_overtime_minutes = 0
    total_weekend_holiday_minutes = 0
    total_weekend_holiday_days = 0
    total_leave_days = 0
    total_penalty_days = 0
    total_short_minutes = 0

    monthly_series = []

    for m in range(1, 13):
        month_summary = calc_month_summary(_uid(), year, m)

        gross = _d(month_summary["gross"])
        net = _d(month_summary["net"])
        regular_deduction = _d(month_summary["deduction_total"])
        leave_deduction = _d(month_summary["leave_deduction"])

        monthly_series.append({
            "month": m,
            "label": calendar.month_abbr[m],
            "gross": _salary_float(gross),
            "net": _salary_float(net),
            "overtime_pay": _salary_float(month_summary["overtime_pay"]),
            "weekend_holiday_pay": _salary_float(month_summary["weekend_holiday_pay"]),
            "allowance": _salary_float(month_summary["allowance_total"]),
            "deductions": _salary_float(regular_deduction + leave_deduction),
        })

        if m not in months_to_analyze:
            continue

        total_base_salary += _d(month_summary["base_salary"])
        total_overtime_pay += _d(month_summary["overtime_pay"])
        total_weekend_holiday_pay += _d(month_summary["weekend_holiday_pay"])
        total_allowance += _d(month_summary["allowance_total"])
        total_regular_deduction += _d(month_summary["deduction_total"])
        total_leave_deduction += _d(month_summary["leave_deduction"])
        total_gross += gross
        total_net += net

        total_overtime_minutes += int(month_summary["overtime_minutes"] or 0)
        total_weekend_holiday_minutes += int(month_summary["weekend_holiday_minutes"] or 0)
        total_weekend_holiday_days += int(month_summary["weekend_holiday_days"] or 0)
        total_leave_days += int(month_summary["leave_days"] or 0)
        total_penalty_days += int(month_summary["penalty_days"] or 0)
        total_short_minutes += int(month_summary["short_minutes"] or 0)

    adjustments = _salary_adjust_breakdown(_uid(), year, month)
    log_summary = _salary_logs_for_period(_uid(), year, month)

    total_deductions = total_regular_deduction + total_leave_deduction

    summary = {
        "year": year,
        "month": month,
        "mode": "month" if month else "year",

        "base_salary": _salary_float(total_base_salary),
        "overtime_pay": _salary_float(total_overtime_pay),
        "weekend_holiday_pay": _salary_float(total_weekend_holiday_pay),
        "allowance_total": _salary_float(total_allowance),

        "regular_deduction_total": _salary_float(total_regular_deduction),
        "leave_deduction": _salary_float(total_leave_deduction),
        "total_deductions": _salary_float(total_deductions),

        "gross": _salary_float(total_gross),
        "net": _salary_float(total_net),

        "overtime_hours": _salary_hours_from_minutes(total_overtime_minutes),
        "weekend_holiday_hours": _salary_hours_from_minutes(total_weekend_holiday_minutes),
        "weekend_holiday_days": total_weekend_holiday_days,
        "leave_days": total_leave_days,
        "penalty_days": total_penalty_days,
        "short_hours": _salary_hours_from_minutes(total_short_minutes),
    }

    insights = _salary_analysis_insights(summary, adjustments)

    return jsonify({
        "ok": True,
        "summary": summary,
        "monthly_series": monthly_series,
        "adjustments": adjustments,
        "log_summary": log_summary,
        "insights": insights,
    })

@main.route("/salary/paid-leave/update", methods=["POST"])
@login_required
def paid_leave_update():
    year = int(request.form["year"])
    yearly_leave = int(request.form.get("yearly_leave") or 0)
    carried_leave = int(request.form.get("carried_leave") or 0)

    row = get_or_create_paid_leave_balance(_uid(), year)

    row.yearly_leave = max(yearly_leave, 0)
    row.carried_leave = max(carried_leave, 0)

    used = count_paid_leave_days_for_year(_uid(), year)
    row.used_leave = used
    row.remaining_leave = max(row.yearly_leave + row.carried_leave - used, 0)

    db.session.commit()

    return redirect(url_for("main.salary_page", year=year, month=request.form.get("month", date.today().month)))