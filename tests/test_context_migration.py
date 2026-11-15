from pathlib import Path

import pytest
from sqlalchemy import inspect, text

from retailq.config import Settings
from retailq.errors import ServiceError


def test_context_migration_reentry_preserves_data(test_database):
    from scripts.migrate_context import migrate_context
    path = Path('db/init/07-context.sql')
    with test_database.engine.connect() as connection:
        before = connection.execute(text('SELECT id,role,content FROM messages ORDER BY id')).all()
    migrate_context(test_database, path)
    migrate_context(test_database, path)
    with test_database.engine.connect() as connection:
        assert connection.execute(text('SELECT id,role,content FROM messages ORDER BY id')).all() == before
        columns = {c['name']:c for c in inspect(connection).get_columns('conversations')}
        for name in ('summary_upto_msg_id','layer1_from_msg_id'):
            assert columns[name]['nullable'] and columns[name]['type'].unsigned
        indexes = inspect(connection).get_indexes('conversation_summaries')
        assert {tuple(i['column_names']) for i in indexes if i['unique']} >= {
            ('conversation_id','segment_no'), ('conversation_id','upto_msg_id')}
        assert inspect(connection).get_foreign_keys('conversation_summaries')[0]['referred_table'] == 'conversations'


def test_context_migration_refuses_wrong_scope():
    from scripts.migrate_context import validate_scope
    with pytest.raises(ServiceError):
        validate_scope(Settings(_env_file=None, mysql_port=3306), 'test')


def test_legacy_nonempty_summary_is_not_silently_reinterpreted(test_database):
    from scripts.migrate_context import migrate_context
    # Restore this optional legacy column even if validation fails.
    with test_database.engine.begin() as connection:
        connection.exec_driver_sql('ALTER TABLE conversations ADD COLUMN summary TEXT NULL')
        connection.execute(text("UPDATE conversations SET summary='旧滚动摘要' WHERE id=1"))
    try:
        with pytest.raises(ServiceError) as exc:
            migrate_context(test_database, Path('db/init/07-context.sql'))
        assert exc.value.code == 'context_legacy_summary_conflict'
    finally:
        with test_database.engine.begin() as connection:
            connection.exec_driver_sql('ALTER TABLE conversations DROP COLUMN summary')
