"""Explicit, reentrant, non-destructive context schema migration."""
import argparse
from hashlib import sha256
from pathlib import Path
import re

from sqlalchemy import inspect, text

from retailq.config import Settings
from retailq.db import Database
from retailq.errors import ServiceError
from retailq.conversation_context.models import ConversationSummary
from scripts.migrate_workflow import validate_scope, verify_workflow

DDL_SHA256 = 'c1e5be7496b6a7a82ca88156d08115ee58be9eadf257fffb42f106db7f35d7b1'
ANCHORS = ('summary_upto_msg_id', 'layer1_from_msg_id')


def verify_anchors(connection, *, allow_missing=False):
    columns = {c['name']: c for c in inspect(connection).get_columns('conversations')}
    for name in ANCHORS:
        found = columns.get(name)
        if found is None and allow_missing:
            continue
        if (found is None or not found['nullable'] or not getattr(found['type'], 'unsigned', False)
                or found['type'].compile(dialect=connection.dialect).lower() != 'bigint unsigned'):
            raise ServiceError('context_schema_mismatch',409,'会话上下文锚点结构不匹配，未继续迁移。')


def migrate_context(database, ddl_path: Path) -> None:
    raw = ddl_path.read_bytes()
    if sha256(raw).hexdigest() != DDL_SHA256:
        raise ValueError('context DDL checksum mismatch')
    statements = [s.strip() for s in re.sub(r'(?m)^--.*$', '', raw.decode('utf-8')).split(';') if s.strip()]
    with database.engine.begin() as connection:
        columns = {c['name'] for c in inspect(connection).get_columns('conversations')}
        if 'summary' in columns and connection.scalar(text("SELECT COUNT(*) FROM conversations WHERE summary IS NOT NULL AND summary<>''")):
            raise ServiceError('context_legacy_summary_conflict',409,'检测到旧滚动摘要，请先确认兼容方案；未改写原摘要。')
        verify_anchors(connection,allow_missing=True)
        if inspect(connection).has_table('conversation_summaries'):
            verify_workflow(connection,ConversationSummary.__table__)
        for statement in statements:
            match = re.match(r'ALTER TABLE conversations ADD COLUMN (\w+) ',statement)
            if match and match[1] in ANCHORS:
                if match[1] not in columns:
                    connection.exec_driver_sql(statement)
            elif statement.startswith('CREATE TABLE conversation_summaries ('):
                if not inspect(connection).has_table('conversation_summaries'):
                    connection.exec_driver_sql(statement)
            elif statement == 'SET NAMES utf8mb4':
                connection.exec_driver_sql(statement)
            else:
                raise ValueError('unexpected context DDL statement')
        verify_anchors(connection)
        verify_workflow(connection,ConversationSummary.__table__)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scope',choices=('test','demo','acceptance'),required=True)
    args = parser.parse_args(argv)
    settings = Settings()
    validate_scope(settings,args.scope)
    database = Database(settings)
    try:
        migrate_context(database,Path(__file__).resolve().parents[1]/'db/init/07-context.sql')
        print('Conversation context migration verified.')
    finally:
        database.close()


if __name__ == '__main__':
    main()
