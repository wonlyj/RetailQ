"""Explicit non-destructive audit-table migration from the supplied chapter DDL."""
import argparse
from hashlib import sha256
from pathlib import Path
import re

from sqlalchemy import inspect
from retailq.config import Settings
from retailq.db import Database
from retailq.errors import ServiceError
from retailq.tools.models import ToolAuditLog
from scripts.migrate_workflow import validate_scope, verify_workflow

DDL_SHA256 = 'de6402db511e4e29558b74fd267aaa43a8c8ba8073b1e943f19179058c7837fc'


def verify_tools(connection):
    verify_workflow(connection,ToolAuditLog.__table__)
    options=inspect(connection).get_table_options('tool_audit_logs')
    if options.get('mysql_engine')!='InnoDB' or not options.get('mysql_default charset','').startswith('utf8mb4'):
        raise ServiceError('tool_schema_mismatch',409,'工具审计表引擎或字符集不匹配。')


def migrate_tools(database,ddl_path: Path) -> None:
    raw=ddl_path.read_bytes()
    if sha256(raw).hexdigest()!=DDL_SHA256:raise ValueError('tool DDL checksum mismatch')
    statements=[s.strip() for s in re.sub(r'(?m)^--.*$','',raw.decode('utf-8-sig')).split(';') if s.strip()]
    with database.engine.begin() as connection:
        if inspect(connection).has_table('tool_audit_logs'):verify_tools(connection)
        for statement in statements:
            if statement=='SET NAMES utf8mb4':connection.exec_driver_sql(statement)
            elif statement.startswith('CREATE TABLE tool_audit_logs ('):
                if not inspect(connection).has_table('tool_audit_logs'):connection.exec_driver_sql(statement)
            else:raise ValueError('unexpected tool DDL statement')
        verify_tools(connection)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scope',choices=('test','demo','acceptance'),required=True)
    args=parser.parse_args(argv);settings=Settings();validate_scope(settings,args.scope)
    database=Database(settings)
    try:
        migrate_tools(database,Path(__file__).resolve().parents[1]/'db/init/08-tool-audit.sql')
        print('Tool audit migration verified.')
    finally:database.close()


if __name__=='__main__':main()
