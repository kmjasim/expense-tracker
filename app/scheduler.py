"""Run catch-up independently per user. Each transaction locks its own rules."""
import logging
from apscheduler.schedulers.background import BackgroundScheduler
from .extensions import db
from .models import RecurringRule
from .services.recurring import run_due_rules_for_user, seoul_today

log = logging.getLogger(__name__)


def _run_all_due_today(app):
    with app.app_context():
        today = seoul_today()
        try:
            ids = db.session.query(RecurringRule.user_id).filter(
                RecurringRule.next_run <= today, RecurringRule.is_enabled.is_(True)
            ).distinct().all()
        except Exception:
            log.exception("Could not list due rules")
            return
        for uid, in ids:
            try:
                result = run_due_rules_for_user(uid, today)
                if result['errors']:
                    log.warning("Recurring rules skipped for user %s: %s", uid, result["errors"])
            except Exception:
                db.session.rollback()
                log.exception("Recurring run rolled back for user %s", uid)


def start_scheduler(app):
    if app.extensions.get('recurring_worker'):
        return
    scheduler = BackgroundScheduler(timezone='Asia/Seoul')
    scheduler.add_job(_run_all_due_today, 'cron', args=[app], hour=1, minute=10,
                      coalesce=True, max_instances=1, misfire_grace_time=3600)
    app.extensions['recurring_worker'] = scheduler
    scheduler.start()
    _run_all_due_today(app)
