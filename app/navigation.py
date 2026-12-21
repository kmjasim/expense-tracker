# app/navigation.py
MENU = [
    {
        "label": "Main",
        "section": True,  # non-clickable section header
    },
    {
        "label": "Dashboard",
        "icon": "bi bi-speedometer2",
        "endpoint": "main.index",
    },
{
    "label": "Payments",
    "icon": "bi bi-cash-coin",
    "endpoint": "#",   # parent itself doesn’t point anywhere
    "children": [
        {
            "label": "Payments",
            "icon": "bi bi-arrow-left-right",
            "endpoint": "main.payments_page",
        },
        {
            "label": "Transfers",
            "icon": "bi bi-wallet2",
            "endpoint": "main.transfers_page",
        },
        {
            "label": "Recurring",
            "icon": "bi bi-repeat",
            "endpoint": "main.recurring_page",
        },
    ],
},
{
    "label": "Credit Cards",
    "icon": "bi bi-credit-card-2-front",
    "endpoint": "main.credit_cards_page",
},

    {
        "label": "Transactions",
        "icon": "bi bi-journal-text",
        "endpoint": "main.transactions_page",
    },
    {
    "label": "Budget",
    "icon": "bi bi-pie-chart",
    "endpoint": "main.budget_page",
},
    {
        "label": "Debt Tracker",
        "icon": "bi bi-cash-coin",
        "endpoint": "main.debts_page",
    },
{
    "label": "Salary",
    "icon": "bi bi-currency-exchange",
    "endpoint": "#",  # parent itself doesn’t point anywhere
    "children": [
        {
            "label": "Salary Tracker",
            "icon": "bi bi-calendar2-check",
            "endpoint": "main.salary_page",
        },
        {
            "label": "Holidays",
            "icon": "bi bi-calendar-event",
            "endpoint": "main.holidays_page",
        },
        {
            "label": "Settings",
            "icon": "bi bi-sliders",
            "endpoint": "main.salary_settings_page",  # or modal later; page is easiest first
        },
        {
            "label": "Salary Analysis",
            "icon": "bi bi-cash-coin",
            "endpoint": "main.salary_analysis",
        },
    ],
},
{
    "label": "Lotto Analyzer",
    "icon": "bi bi-bar-chart-line",
    "endpoint": "main.lotto_analyzer",
},

{
    "label": "Expense Analysis",
    "icon": "bi bi-graph-up-arrow",
    "endpoint": "main.expense_analysis",
},
{
    "label": "Reports & Data Explorer",
    "icon": "bi bi-sliders2",
    "endpoint": "main.reports_page",
},
]


if not any(item.get("endpoint") == "investments.portfolio" for item in MENU):
    position = next((i+1 for i,item in enumerate(MENU) if item.get("endpoint") == "main.transactions_page"), len(MENU))
    MENU.insert(position, {"label":"Investments", "icon":"bi bi-graph-up-arrow", "endpoint":"investments.portfolio"})

MENU.append({"label": "Money review", "icon": "bi bi-clipboard-check", "endpoint": "main.integrity"})
