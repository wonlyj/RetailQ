"""Apply the supplied chapter-nine DDL and recover an incomplete migration."""
import argparse
from hashlib import sha256
from pathlib import Path
import re

from sqlalchemy import inspect, text

from retailq.config import Settings
from retailq.db import Database
from retailq.errors import ServiceError
from retailq.flywheel.models import EvalRun, ReviewQueueItem
from retailq.knowledge.rag_models import FLYWHEEL_POOL_COLUMNS, LowConfidenceQuestion
from scripts.migrate_knowledge import verify
from scripts.migrate_workflow import validate_scope


DDL_SHA256 = 'e01bdef18afa89ba6d565d1f9a3442456a042b9bbd25bafa9254f57ed910a42c'
DDL_PATH = Path(__file__).resolve().parents[1] / 'db/init/09-flywheel.sql'
LOCK_NAME = "SHA2(CONCAT('retailq:ch09:migrate:', DATABASE()), 256)"
ALTER_PREFIX = 'ALTER TABLE low_confidence_questions'
ALTER_IDENTITIES = ('retrieved_chunks', 'matched_review_id', 'idx_matched_review_id', 'fk_lcq_review')


def _verify_table(connection, table):
    verify(connection, table)
    inspector = inspect(connection)
    options = inspector.get_table_options(table.name)
    actual = {(index['name'], tuple(index['column_names']), bool(index.get('unique')))
              for index in inspector.get_indexes(table.name)}
    expected = {(index.name, tuple(column.name for column in index.columns), bool(index.unique))
                for index in table.indexes}
    if (actual != expected or options.get('mysql_engine') != 'InnoDB'
            or options.get('mysql_default charset') != 'utf8mb4'):
        raise ServiceError('flywheel_schema_mismatch', 409, f'飞轮表 {table.name} 结构不符合原始 DDL。')


def _pool_components(connection):
    table = LowConfidenceQuestion.__table__
    inspector = inspect(connection)
    if not inspector.has_table(table.name):
        raise ServiceError('flywheel_pool_missing', 409, '请先执行第 4 章知识库迁移。')
    columns = {col['name'] for col in inspector.get_columns(table.name)}
    indexes = {item['name']: item for item in inspector.get_indexes(table.name)}
    foreign_keys = {item['name'] for item in inspector.get_foreign_keys(table.name)}
    index = indexes.get('idx_matched_review_id')
    if index is not None and index.get('unique'):
        raise ServiceError('flywheel_schema_mismatch', 409, '问题池归并索引不可为唯一索引。')
    present = (columns & FLYWHEEL_POOL_COLUMNS) | ({'idx_matched_review_id'} & indexes.keys())
    present |= {'fk_lcq_review'} & foreign_keys
    verify(
        connection, table,
        excluded_columns=FLYWHEEL_POOL_COLUMNS - present,
        excluded_indexes={'idx_matched_review_id'} - present,
        excluded_foreign_keys={'fk_lcq_review'} - present,
    )
    return present


def migrate_flywheel(database: Database, ddl_path: Path) -> None:
    raw = ddl_path.read_bytes()
    if sha256(raw).hexdigest() != DDL_SHA256:
        raise ValueError('chapter nine DDL checksum mismatch')
    ddl = re.sub(r'(?m)^--.*$', '', raw.decode('utf-8-sig'))
    set_names, review_ddl, eval_ddl, alter = (
        statement.strip() for statement in re.split(r";(?=(?:[^']*'[^']*')*[^']*$)", ddl)
        if statement.strip()
    )
    tables = ((ReviewQueueItem.__table__, review_ddl), (EvalRun.__table__, eval_ddl))
    clauses = [line.strip().removesuffix(',') for line in alter.splitlines()[1:]]
    with database.engine.begin() as connection:
        if connection.scalar(text(f'SELECT GET_LOCK({LOCK_NAME}, 2)')) != 1:
            raise ServiceError('flywheel_migration_busy', 409, '另一进程正在迁移第 9 章数据库。')
        try:
            connection.exec_driver_sql(set_names)
            present = _pool_components(connection)
            existing = {table.name for table, _ in tables if inspect(connection).has_table(table.name)}
            for table, _ in tables:
                if table.name in existing:
                    _verify_table(connection, table)
            for table, statement in tables:
                if table.name not in existing:
                    connection.exec_driver_sql(statement)
                _verify_table(connection, table)
            missing = [clause for name, clause in zip(ALTER_IDENTITIES, clauses, strict=True) if name not in present]
            if missing:
                connection.exec_driver_sql(ALTER_PREFIX + ' ' + ',\n'.join(missing))
            if _pool_components(connection) != set(ALTER_IDENTITIES):
                raise ServiceError('flywheel_schema_mismatch', 409, '第 9 章问题池迁移未完成。')
        finally:
            if not connection.invalidated:
                connection.execute(text(f'SELECT RELEASE_LOCK({LOCK_NAME})'))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scope', choices=('test', 'acceptance', 'demo'), required=True)
    args = parser.parse_args(argv)
    settings = Settings()
    validate_scope(settings, args.scope)
    database = Database(settings)
    try:
        migrate_flywheel(database, DDL_PATH)
        print('Chapter nine flywheel migration verified.')
    finally:
        database.close()


if __name__ == '__main__':
    main()
