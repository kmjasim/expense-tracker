"""Salary, overtime and leave calculations."""
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from flask_login import login_required, current_user
from sqlalchemy import func
from ..extensions import db
from ..models import SalarySettings, WorkLog, Holiday, SalaryAdjust, PaidLeaveBalance
import calendar


def count_paid_leave_days_for_year(user_id: int, year: int) -> int:
    start = date(year, 1, 1)
    end = date(year + 1, 1, 1)

    holiday_rows = (
        db.session.query(Holiday.holiday_date)
        .filter(
            Holiday.user_id == user_id,
            Holiday.holiday_date >= start,
            Holiday.holiday_date < end,
        )
        .all()
    )
    holiday_set = {row[0] for row in holiday_rows}

    logs = (
        WorkLog.query
        .filter(
            WorkLog.user_id == user_id,
            WorkLog.work_date >= start,
            WorkLog.work_date < end,
            WorkLog.is_full_day_leave.is_(True),
            WorkLog.leave_type == "paid",
        )
        .all()
    )

    count = 0
    for log in logs:
        d = log.work_date

        # Paid leave should count only on normal working days
        if d.weekday() >= 5:
            continue

        if d in holiday_set:
            continue

        count += 1

    return count


def get_or_create_paid_leave_balance(user_id: int, year: int) -> PaidLeaveBalance:
    row = PaidLeaveBalance.query.filter_by(user_id=user_id, year=year).first()

    if row:
        return row

    prev = PaidLeaveBalance.query.filter_by(user_id=user_id, year=year - 1).first()
    carried = int(prev.remaining_leave or 0) if prev else 0

    row = PaidLeaveBalance(
        user_id=user_id,
        year=year,
        yearly_leave=15,
        carried_leave=carried,
        used_leave=0,
        remaining_leave=15 + carried,
    )

    db.session.add(row)
    db.session.commit()

    return row


def sync_paid_leave_balance(user_id: int, year: int) -> PaidLeaveBalance:
    row = get_or_create_paid_leave_balance(user_id, year)

    used = count_paid_leave_days_for_year(user_id, year)
    row.used_leave = used
    row.remaining_leave = max(
        int(row.yearly_leave or 0) + int(row.carried_leave or 0) - used,
        0
    )

    db.session.commit()
    return row


def is_paid_leave(log) -> bool:
    return (
        log
        and log.is_full_day_leave
        and (getattr(log, "leave_type", "unpaid") or "unpaid") == "paid"
    )


def iter_months(y1, m1, y2, m2):
    y, m = y1, m1
    while (y < y2) or (y == y2 and m <= m2):
        yield y, m
        m += 1
        if m == 13:
            m = 1
            y += 1


def _uid():
    return current_user.id


def _d(v) -> Decimal:
    return v if isinstance(v, Decimal) else (Decimal(str(v)) if v is not None else Decimal("0"))


def fmt_krw(v: Decimal) -> str:
    try:
        return f"{int(v):,}₩"
    except Exception:
        return "0₩"


def fmt_hours_from_minutes(mins: int) -> str:
    h = Decimal(mins) / Decimal(60)
    # show 0.0, 1.5, 12.0 style
    return f"{h:.1f}"


def get_or_create_settings(user_id: int) -> SalarySettings:
    s = (
        SalarySettings.query
        .filter_by(user_id=user_id)
        .order_by(SalarySettings.effective_from.desc(), SalarySettings.id.desc())
        .first()
    )
    if not s:
        s = SalarySettings(user_id=user_id)  # uses your defaults
        db.session.add(s)
        db.session.commit()
    return s


def month_bounds(year: int, month: int):
    start = date(year, month, 1)
    if month == 12:
        end = date(year + 1, 1, 1)
    else:
        end = date(year, month + 1, 1)
    return start, end


def month_start(d: date) -> date:
    return date(d.year, d.month, 1)


def get_current_settings(user_id: int) -> SalarySettings:
    today = month_start(date.today())
    s = (
        SalarySettings.query
        .filter(SalarySettings.user_id == user_id,
                SalarySettings.effective_from <= today)
        .order_by(SalarySettings.effective_from.desc(), SalarySettings.id.desc())
        .first()
    )
    if not s:
        s = SalarySettings(user_id=user_id, effective_from=today)
        db.session.add(s)
        db.session.commit()
    return s


def get_settings_for_month(user_id: int, year: int, month: int) -> SalarySettings:
    target = date(year, month, 1)
    s = (
        SalarySettings.query
        .filter(SalarySettings.user_id == user_id,
                SalarySettings.effective_from <= target)
        .order_by(SalarySettings.effective_from.desc(), SalarySettings.id.desc())
        .first()
    )
    if not s:
        # fallback: create default effective from target month start
        s = SalarySettings(user_id=user_id, effective_from=target)
        db.session.add(s)
        db.session.commit()
    return s


def is_weekend(d: date) -> bool:
    return d.weekday() >= 5  # Sat=5, Sun=6


def is_holiday(user_id: int, d: date) -> bool:
    return (
        db.session.query(func.count(Holiday.id))
        .filter(Holiday.user_id == user_id, Holiday.holiday_date == d)
        .scalar()
        > 0
    )


def week_start_monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def compute_minutes_for_day(user_id: int, s: SalarySettings, d: date, in_t, out_t, lunch_min: int, full_leave: bool):
    """
    Your rules:
    - If weekend OR holiday: all worked minutes are overtime
    - Else (normal weekday): first 8h regular, extra overtime
    - Full-day leave: minutes = 0 (weekly deduction handled separately)
    """
    if full_leave:
        return 0, 0, 0

    if not in_t or not out_t:
        return 0, 0, 0

    # basic same-day shift only (if you later need overnight, we'll add a toggle)
    dt_in = datetime.combine(d, in_t)
    dt_out = datetime.combine(d, out_t)
    if dt_out <= dt_in:
        # invalid (or overnight) -> treat as 0 for now
        return 0, 0, 0

    total_minutes = int((dt_out - dt_in).total_seconds() // 60)
    total_minutes = max(0, total_minutes - int(lunch_min or 0))

    if total_minutes <= 0:
        return 0, 0, 0

    weekend_or_holiday = is_weekend(d) or is_holiday(user_id, d)

    if weekend_or_holiday:
        return total_minutes, 0, total_minutes

    # weekday: 8h regular cap
    regular_cap = int(Decimal(s.hours_per_day) * 60)  # 8h -> 480 mins
    regular_minutes = min(total_minutes, regular_cap)
    overtime_minutes = max(0, total_minutes - regular_minutes)
    return total_minutes, regular_minutes, overtime_minutes


def calc_month_summary(user_id: int, year: int, month: int):
    s = get_settings_for_month(user_id, year, month)
    start, end = month_bounds(year, month)

    logs = (
        WorkLog.query
        .filter(WorkLog.user_id == user_id, WorkLog.work_date >= start, WorkLog.work_date < end)
        .order_by(WorkLog.work_date.desc())
        .all()
    )

    # overtime totals (minutes)
    # overtime totals (minutes) - ONLY weekday overtime (Mon–Fri, non-holiday)
    total_ot_minutes = 0
    for l in logs:
        d = l.work_date
        if is_weekend(d) or is_holiday(user_id, d):
            continue
        if l.is_full_day_leave:
            continue
        total_ot_minutes += int(l.overtime_minutes or 0)


    # weekend/holiday days count (worked > 0 on weekend/holiday)
    weekend_holiday_days = 0
    weekend_holiday_minutes = 0
    for l in logs:
        if (l.worked_minutes or 0) > 0 and (is_weekend(l.work_date) or is_holiday(user_id, l.work_date)):
            weekend_holiday_days += 1
            weekend_holiday_minutes += int(l.worked_minutes or 0)

    # weekly unpaid leave + penalty
    # paid annual leave does NOT create deduction or penalty
    leave_days = 0          # unpaid leave days only
    paid_leave_days = 0     # paid annual leave days this month
    penalty_days = 0

    week_map = {}

    for l in logs:
        d = l.work_date

        if is_weekend(d) or is_holiday(user_id, d):
            continue

        if not l.is_full_day_leave:
            continue

        if is_paid_leave(l):
            paid_leave_days += 1
            continue

        # unpaid leave only
        ws = week_start_monday(d)
        week_map.setdefault(ws, 0)
        week_map[ws] += 1

    for ws, L in week_map.items():
        if L > 0:
            leave_days += L
            penalty_days += 1  # if any unpaid leave in a week, count 1 penalty day for that week

    # money math
    hourly = _d(s.hourly_rate)
    ot_rate = hourly * _d(s.overtime_multiplier)

    overtime_pay = (Decimal(total_ot_minutes) / Decimal(60)) * ot_rate

    # leave deduction = (leave_days + penalty_days) * hours/day * hourly_rate
    hours_per_day = _d(s.hours_per_day)
    leave_deduction = Decimal(leave_days + penalty_days) * hours_per_day * hourly
    # weekday short-hours deduction (worked < 8h)
    short_minutes = 0

    regular_cap = int(Decimal(s.hours_per_day) * 60)  # 8h -> 480 mins

    for l in logs:
        d = l.work_date

        # only weekdays, non-holiday, not full-day leave
        if is_weekend(d) or is_holiday(user_id, d):
            continue
        if l.is_full_day_leave:
            continue

        # must have time entry (otherwise we don't assume anything)
        if not l.in_time or not l.out_time:
            continue

        worked = int(l.worked_minutes or 0)
        if worked < regular_cap:
            short_minutes += (regular_cap - worked)

    short_hours_deduction = (Decimal(short_minutes) / Decimal(60)) * hourly

    # monthly adjustments
    allowance_total = (
        db.session.query(func.coalesce(func.sum(SalaryAdjust.amount), 0))
        .filter_by(user_id=user_id, year=year, month=month, kind="allowance")
        .scalar()
    )
    deduction_total = (
        db.session.query(func.coalesce(func.sum(SalaryAdjust.amount), 0))
        .filter_by(user_id=user_id, year=year, month=month, kind="deduction")
        .scalar()
    )

    allowance_total = _d(allowance_total)
    deduction_total = _d(deduction_total)

    base_salary = _d(s.base_salary)
    weekend_holiday_pay = (Decimal(weekend_holiday_minutes) / Decimal(60)) * ot_rate
    # net = base + OT + allowance - (deductions + leave_deduction)
    gross= base_salary + weekend_holiday_pay + overtime_pay + allowance_total
    net = base_salary + weekend_holiday_pay + overtime_pay + allowance_total - (deduction_total + leave_deduction + short_hours_deduction)
    paid_leave_balance = sync_paid_leave_balance(user_id, year)
    paid_leave_used_year = paid_leave_balance.used_leave
    paid_leave_remaining_year = paid_leave_balance.remaining_leave
    paid_leave_yearly_limit = paid_leave_balance.yearly_leave
    paid_leave_carried = paid_leave_balance.carried_leave
    paid_leave_total_available = paid_leave_balance.yearly_leave + paid_leave_balance.carried_leave

    # For your cards:
    return {
        "settings": s,
        "logs": logs,

        "base_salary": base_salary,

        "overtime_minutes": total_ot_minutes,
        "overtime_hours_str": fmt_hours_from_minutes(total_ot_minutes),
        "overtime_pay": overtime_pay,

        "weekend_holiday_days": weekend_holiday_days,
        "weekend_holiday_minutes": weekend_holiday_minutes,
        "weekend_holiday_hours_str": fmt_hours_from_minutes(weekend_holiday_minutes),
        "weekend_holiday_pay": (Decimal(weekend_holiday_minutes) / Decimal(60)) * ot_rate,  # info card

        "allowance_total": allowance_total,
        "deduction_total": deduction_total,

        "leave_days": leave_days,
        "penalty_days": penalty_days,
        "leave_deduction": leave_deduction + short_hours_deduction,
        "short_minutes": short_minutes,
        "short_hours_deduction": short_hours_deduction,
        "net": net,
        "gross": gross,
        "paid_leave_days": paid_leave_days,
        "paid_leave_used_year": paid_leave_used_year,
        "paid_leave_remaining_year": paid_leave_remaining_year,
        "paid_leave_yearly_limit": paid_leave_yearly_limit,
        "paid_leave_carried": paid_leave_carried,
        "paid_leave_total_available": paid_leave_total_available,
    }
