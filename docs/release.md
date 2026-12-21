# Money review release

KRW is the default. Each gross spending figure includes outgoing payments to people, purchases (including pending card purchases) and fees. Card settlement is excluded. Refunds remain separate in the net reports. KRW spending includes all Korea-to-Bangladesh transfers. Own local transfers and incoming deliveries are excluded. Recipient totals combine direct BDT deliveries to others with local BDT transfers to people. Never sum currency amounts across currencies. Review ambiguous historical transfers manually. There is no bulk rewrite or automatic balance reset.

## Rehearsal before merging

1. Pause scheduled runs and other writers. Record the deployed commit, current migration version, active balances, pending card amounts, due dates and row counts for each currency.
2. Use a provider snapshot or run `bash scripts/backup.sh` with PostgreSQL client settings (PGHOST, PGUSER, PGDATABASE and a private password file) and BACKUP_DIR outside the repo. Store the archive privately on encrypted storage. Listing the archive alone does not prove recoverability.
3. Restore to an empty isolated staging database with `pg_restore --exit-on-error --no-owner --no-acl --dbname=STAGING_DB ARCHIVE.dump`. Check counts and balances against the source. Keep credentials and financial records out of Git.
4. Use Python 3.12 and install requirements.txt. Set DATABASE_URL to staging, RUN_SCHEDULER=0, FLASK_ENV=production, SECRET_KEY and SECURITY_PASSWORD_SALT. Use HTTPS. Run `flask --app wsgi db current`. Expected parent is 5cf812c157b8. Stop on unexpected schema drift. Never blindly stamp a version.
5. Run `flask --app wsgi db upgrade` then verify 8aa621be1079. Index creation can block writes. Compare the same records again. Check recurring rules for already posted due dates since execution tracking begins at upgrade.
6. Run `python -m unittest discover -s tests` (isolated SQLite). On staging test two simultaneous recurring runs, an own remittance, an external remittance, local BDT payment, card settlement, reports, mobile layout, login and exports. Verify balances after delete and restore. Review unconfirmed records under Money review. The read-only session endpoint is /api/v1/summary?period=2026-12.
7. Only after staging passes, take a fresh production backup, repeat the paused migration against production, deploy and check before resuming writes. Enable RUN_SCHEDULER=1 on one worker. Startup catches up eligible payments and the daily run uses Seoul time.

## Rollback

Pause writes and scheduler. Roll back application code first. The added tables and indexes can stay. Downgrade deliberately preserves execution history. Reconcile any post-release entries before enabling the old scheduler. If recovery is needed restore to a separate database, verify and reconcile subsequent writes before switching connections. Never overwrite a live database with a stale dump.
