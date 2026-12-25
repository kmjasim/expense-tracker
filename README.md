# Expense Tracker V2

A private Flask tracker for KRW and BDT accounts, remittances, budgets, cards, salary and investments.

## Local development on Windows

Use Python 3.12 and a separate PostgreSQL development database. Keep production credentials out of the development environment. If you already have a working virtual environment, skip its creation.

```powershell
python --version
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

Set DATABASE_URL, SECRET_KEY and SECURITY_PASSWORD_SALT in an untracked local .env. Use unique development secrets. Set FLASK_ENV=development and RUN_SCHEDULER=0 to prevent scheduled transactions while testing. For an existing installation check the schema and follow [the release checklist](docs/release.md) before migrating.

```powershell
$env:RUN_SCHEDULER = "0"
.\.venv\Scripts\python.exe run.py
```

Open http://127.0.0.1:5000 in a browser. Press Ctrl+C to stop. The debug server is for local use only.

## Where to make changes

- app/main handles HTTP requests and registers endpoints. Keep the blueprint and route names stable.
- app/services/finance contains shared spending, delivery and balance rules. Keep KRW and BDT totals separate.
- app/services/payment_entry validates and stages payments. The route owns the transaction commit.
- app/services/transaction_queries and transaction_exports supply the transaction page and downloads.
- app/services/expense_analysis, salary_analysis and report modules supply breakdowns and charts.
- app/templates and app/static contain Jinja pages, styles and JavaScript. Register page scripts in base.html or load them explicitly in the template.
- tests runs against an isolated in-memory database. Verify PostgreSQL migrations, locking and scheduled jobs separately on staging.

Use Lotto Analyzer for manual draws or validated CSV imports. Historical source files and the original one-time seed script are available in Git history at 97ebe1a. Removing tracked files does not delete imported draws.

## Release status

V2 is a development branch. Review the [backup, staging and rollback instructions](docs/release.md) before deployment. Production starts through wsgi.py. Never commit credentials, financial exports or database dumps.
