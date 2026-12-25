from datetime import date
from decimal import Decimal

from sqlalchemy import func

from ..models import SalaryAdjust, WorkLog
from ..services.payroll import _d, month_bounds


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
        query.with_entities(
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
        result.append(
            {
                "kind": row.kind,
                "label": row.label,
                "amount": _salary_float(row.total_amount),
                "count": int(row.count or 0),
            }
        )

    return result


def _salary_logs_for_period(user_id, year, month=None):
    if month:
        start, end = month_bounds(year, month)
    else:
        start = date(year, 1, 1)
        end = date(year + 1, 1, 1)

    logs = WorkLog.query.filter(
        WorkLog.user_id == user_id,
        WorkLog.work_date >= start,
        WorkLog.work_date < end,
    ).all()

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
        insights.append(
            {
                "type": "warning",
                "title": "High deduction ratio",
                "text": f"Your total deductions are {deduction_rate}% of gross salary. Check insurance, tax, leave, and short-hour deductions.",
            }
        )
    else:
        insights.append(
            {
                "type": "success",
                "title": "Deduction ratio looks controlled",
                "text": f"Your total deductions are {deduction_rate}% of gross salary.",
            }
        )

    deduction_items = [item for item in adjustments if item["kind"] == "deduction"]

    if deduction_items:
        top = max(deduction_items, key=lambda item: item["amount"])
        insights.append(
            {
                "type": "info",
                "title": "Biggest deduction",
                "text": f"{top['label']} is your biggest deduction: {int(top['amount']):,}₩.",
            }
        )

    if summary["overtime_pay"] > 0:
        insights.append(
            {
                "type": "primary",
                "title": "Overtime impact",
                "text": f"Overtime added {int(summary['overtime_pay']):,}₩ to your salary.",
            }
        )

    if summary["leave_deduction"] > 0:
        insights.append(
            {
                "type": "danger",
                "title": "Leave / short-hour deduction",
                "text": f"Leave and short-hour deduction reduced salary by {int(summary['leave_deduction']):,}₩.",
            }
        )

    if net > 0 and gross > 0:
        insights.append(
            {
                "type": "secondary",
                "title": "Net salary ratio",
                "text": f"Your net salary is {round((net / gross) * 100, 2)}% of gross salary.",
            }
        )

    return insights
