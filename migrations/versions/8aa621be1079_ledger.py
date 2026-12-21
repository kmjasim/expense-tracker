"""Adopt existing feature tables and record scheduled executions."""
from alembic import op
import sqlalchemy as sa

revision = '8aa621be1079'
down_revision = '5cf812c157b8'
branch_labels = depends_on = None


def upgrade():
    from app.investments import Plan, Value, Project
    from app.main.lotto import Ticket, Limit
    from app.models import RecurringExecution
    bind = op.get_bind()
    for model in (Plan, Value, Project, Ticket, Limit, RecurringExecution):
        model.__table__.create(bind, checkfirst=True)
    for cur in ('krw', 'bdt'):
        table = 'transactions_' + cur
        index = 'ix_t_' + cur + '_user_group'
        if index not in {i['name'] for i in sa.inspect(bind).get_indexes(table)}:
            op.create_index(index, table, ['user_id', 'transfer_group_id'])


def downgrade():
    # Keep execution history and feature data for safe code rollback.
    pass
