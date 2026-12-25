import json
from datetime import date as calendar_date
from math import ceil

from flask import Response, abort, make_response, render_template, request, url_for
from flask_login import current_user, login_required

from app.services.report_explorer_exports import _csv, _pdf

from ..services.report_explorer import (
    GROUPS,
    OPERATORS,
    RULE_FIELDS,
    VIEWS,
    ReportError,
    build_report,
    choices,
    parse_filters,
)
from ..services.report_insight_exports import csv_export as insight_csv
from ..services.report_insight_exports import pdf_export as insight_pdf
from ..services.report_insights import build_insights, recipient_options
from ..services.report_insights import filters as insight_filters
from . import main

COLUMNS = [
    ("date", "Date"),
    ("currency", "Currency"),
    ("type", "Type"),
    ("account", "Account"),
    ("recipient", "Recipient"),
    ("category", "Category"),
    ("amount", "Signed amount"),
    ("status", "Status"),
    ("target", "Destination"),
    ("note", "Note"),
    ("country", "Recipient country"),
    ("method", "Method"),
    ("service", "Service"),
    ("sent_krw", "Recorded KRW sent"),
    ("received_bdt", "Recorded BDT received"),
    ("fee_amount", "Recorded fee"),
    ("fee_currency", "Fee currency"),
    ("fx_rate", "Recorded FX rate"),
    ("account_type", "Account type"),
    ("recipient_kind", "Recipient type"),
    ("created_at", "Created date"),
    ("updated_at", "Updated date"),
    ("external_ref", "External reference"),
    ("transfer_group", "Transfer group"),
    ("key", "Record ID"),
]

DEFAULT_COLUMNS = [
    "date",
    "currency",
    "type",
    "account",
    "recipient",
    "category",
    "amount",
    "status",
    "note",
]


def _columns():
    selected = request.args.getlist("columns") or DEFAULT_COLUMNS
    allowed = dict(COLUMNS)
    if len(selected) > len(allowed) or any(c not in allowed for c in selected):
        raise ReportError("Invalid report columns.")
    return [(k, allowed[k]) for k in dict.fromkeys(selected)]


def _links(endpoint, **changes):
    allowed = {
        "view",
        "currency",
        "from",
        "to",
        "status",
        "deleted",
        "direction",
        "target",
        "accounts",
        "account_types",
        "categories",
        "recipients",
        "types",
        "countries",
        "methods",
        "services",
        "children",
        "q",
        "min",
        "max",
        "rules",
        "rule_mode",
        "group_by",
        "then_by",
        "sort",
        "columns",
        "page",
        "group_page",
    }
    args = {k: request.args.getlist(k) for k in request.args if k in allowed}
    args.update(changes)
    args.pop("page", None) if "page" not in changes else None
    return url_for(endpoint, **args)


def _filter_labels(f, options):
    labels = [
        ("Report", VIEWS[f["view"]]),
        ("Period", f"{f['from'] or 'All time'} to {f['to'] or 'All time'}"),
        ("Currency", f["currency"]),
        ("Status", f["status"]),
        ("Deleted", f["deleted"]),
        ("Direction", f["direction"]),
        ("Destination", f["target"]),
        ("Group", GROUPS[f["group_by"]] + (" / " + GROUPS[f["then_by"]] if f["then_by"] else "")),
    ]
    for field, pool in [
        ("accounts", {str(a.id): a.name for a in options["accounts"]}),
        ("categories", {str(c["id"]): c["name"] for c in options["categories"]}),
        ("recipients", dict(options["recipients"])),
    ]:
        if f[field]:
            labels.append(
                (field.title(), ", ".join(pool.get(x, "Unavailable selection") for x in f[field]))
            )
    for field in ("types", "countries", "services", "methods", "account_types"):
        if f[field]:
            labels.append((field.title(), ", ".join(f[field])))
    if f["categories"]:
        labels.append(("Include child categories", str(f["children"])))
    if f["q"]:
        labels.append(("Search", f["q"]))
    if f["min"] or f["max"]:
        labels.append(
            ("Absolute amount", f"{f['min'] or '0'} to {f['max'] or 'No limit'} (per currency)")
        )
    if f["rules"]:
        labels.append(
            (
                "Advanced rules (" + f["rule_mode"] + ")",
                "; ".join(
                    r["field"] + " " + r["op"] + " " + r.get("value", "") for r in f["rules"]
                ),
            )
        )
    return labels


@main.get("/reports/explorer", endpoint="explorer_page")
@login_required
def explorer_page():
    options = choices(current_user.id)
    error = None
    try:
        f = parse_filters(request.args)
        columns = _columns()
        report = build_report(current_user.id, f)
    except ReportError as exc:
        error = str(exc)
        # Keep the submitted values visible; no fallback query or false totals.
        f = request.args.to_dict()
        for key in (
            "accounts",
            "categories",
            "recipients",
            "types",
            "countries",
            "services",
            "methods",
            "account_types",
        ):
            f[key] = request.args.getlist(key)
        f["rules"] = []
        columns, report = [(k, dict(COLUMNS)[k]) for k in DEFAULT_COLUMNS], None
    page = max(1, request.args.get("page", 1, type=int))
    pages = max(1, ceil(report["count"] / 25)) if report else 1
    page = min(page, pages)
    gp = max(1, request.args.get("group_page", 1, type=int))
    group_pages = max(1, ceil(len(report["groups"]) / 10)) if report else 1
    gp = min(gp, group_pages)
    response = make_response(
        render_template(
            "report_explorer.html",
            page_title="Reports & Data Explorer",
            page_slug="reports",
            f=f,
            error=error,
            report=report,
            options=options,
            views=VIEWS,
            group_options=GROUPS,
            columns=columns,
            all_columns=COLUMNS,
            rule_fields=RULE_FIELDS,
            operators=sorted(OPERATORS),
            rules_json=json.dumps(f.get("rules", [])),
            page=page,
            pages=pages,
            group_page=gp,
            group_pages=group_pages,
            rows=report["rows"][(page - 1) * 25 : page * 25] if report else [],
            groups=report["groups"][(gp - 1) * 10 : gp * 10] if report else [],
            link=_links,
            filter_labels=_filter_labels(f, options) if report else [],
        )
    )
    response.headers["Cache-Control"] = "private, no-store"
    return response


@main.get("/reports/explorer/export/<fmt>", endpoint="explorer_export")
@login_required
def explorer_export(fmt):
    if fmt not in ("csv", "pdf"):
        abort(404)
    try:
        f = parse_filters(request.args)
        columns = _columns()
        report = build_report(current_user.id, f)
        labels = _filter_labels(f, choices(current_user.id))
        payload = _csv(report, columns, labels) if fmt == "csv" else _pdf(report, columns, labels)
    except ReportError as exc:
        return Response(str(exc), status=400, mimetype="text/plain")
    response = Response(
        payload,
        mimetype="text/csv" if fmt == "csv" else "application/pdf",
        headers={"Content-Disposition": f'attachment; filename="expense-report.{fmt}"'},
    )
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


def _simple_link(**changes):
    allowed = {
        "mode",
        "recipient",
        "category",
        "currency",
        "from",
        "to",
        "account",
        "status",
        "page",
        "rate",
    }
    params = {k: request.args.get(k) for k in allowed if k in request.args}
    params.update(changes)
    return url_for("main.reports_page", **params)


def _simple_export(fmt):
    allowed = {
        "mode",
        "recipient",
        "category",
        "currency",
        "from",
        "to",
        "account",
        "status",
        "rate",
    }
    params = {k: request.args.get(k) for k in allowed if k in request.args}
    return url_for("main.reports_export", fmt=fmt, **params)


@main.get("/reports", endpoint="reports_page")
@login_required
def reports_page():
    error = None
    insight = None
    try:
        f = insight_filters(request.args)
        insight = build_insights(current_user.id, f)
        options = insight["options"]
    except ReportError as exc:
        error = str(exc)
        f = dict(
            mode=request.args.get("mode", "recipient"),
            recipient=request.args.get("recipient", ""),
            category=request.args.get("category", ""),
            currency=request.args.get("currency", "KRW"),
            account=request.args.get("account", ""),
            status=request.args.get("status", "all"),
            rate=request.args.get("rate", ""),
            **{"from": request.args.get("from", ""), "to": request.args.get("to", "")},
        )
        options = choices(current_user.id)
        options["people"] = recipient_options(options)[0]
    today = calendar_date.today()
    presets = dict(
        month={"from": today.replace(day=1).isoformat(), "to": today.isoformat(), "page": 1},
        year={
            "from": today.replace(month=1, day=1).isoformat(),
            "to": today.isoformat(),
            "page": 1,
        },
        all={"from": "", "to": "", "page": 1},
    )
    count = insight["count"] if insight else 0
    pages = max(1, ceil(count / 20))
    page = min(max(1, request.args.get("page", 1, type=int)), pages)
    response = make_response(
        render_template(
            "reports.html",
            page_title="My Money Reports",
            page_slug="reports",
            f=f,
            insight=insight,
            options=options,
            error=error,
            presets=presets,
            page=page,
            pages=pages,
            events=insight["events"][(page - 1) * 20 : page * 20] if insight else [],
            rows=insight["rows"][(page - 1) * 20 : page * 20] if insight else [],
            simple_link=_simple_link,
            simple_export=_simple_export,
        )
    )
    response.headers["Cache-Control"] = "private, no-store"
    return response


@main.get("/reports/export/<fmt>", endpoint="reports_export")
@login_required
def reports_export(fmt):
    if fmt not in ("csv", "pdf"):
        abort(404)
    try:
        f = insight_filters(request.args)
        insight = build_insights(current_user.id, f)
        payload = insight_csv(insight, f) if fmt == "csv" else insight_pdf(insight, f)
    except ReportError as exc:
        return Response(str(exc), status=400, mimetype="text/plain")
    return Response(
        payload,
        mimetype="text/csv" if fmt == "csv" else "application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="my-money-report.{fmt}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
