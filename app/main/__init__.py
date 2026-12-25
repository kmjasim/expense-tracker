"""Register feature routes on the shared main blueprint."""

from flask import Blueprint

main = Blueprint("main", __name__)

# Import after creating the blueprint so decorators can register endpoints.
from . import (  # noqa: E402, F401
    accounts,
    budget,
    categories,
    debt,
    expense_analysis_api,
    finance_score,
    index,
    integrity,
    lotto,
    payments,
    recipients,
    recurring,
    reports,
    salary,
    transactions,
    transaction_actions,
    transfers,
)
