from hashlib import sha256
from pathlib import Path

import pytest
from sqlalchemy import inspect, text


def test_ddl_is_original_source_bytes_and_has_no_foreign_keys():
    from retailq.tools.models import ToolAuditLog
    from scripts.migrate_tools import DDL_SHA256

    original_hash = 'de6402db511e4e29558b74fd267aaa43a8c8ba8073b1e943f19179058c7837fc'
    assert sha256(Path('db/init/08-tool-audit.sql').read_bytes()).hexdigest() == original_hash == DDL_SHA256
    assert not ToolAuditLog.__table__.foreign_keys


@pytest.mark.mysql
def test_migration_reentry_preserves_rows_and_detects_wrong_schema(test_database):
    from scripts.migrate_tools import migrate_tools
    path=Path('db/init/08-tool-audit.sql')
    migrate_tools(test_database,path)
    with test_database.engine.begin() as c:
        c.execute(text("INSERT INTO tool_audit_logs(tool_name,tool_source,status) VALUES ('probe','builtin','权限拒绝')"))
    migrate_tools(test_database,path)
    with test_database.engine.connect() as c:
        assert c.scalar(text("SELECT COUNT(*) FROM tool_audit_logs WHERE tool_name='probe'"))==1
        assert inspect(c).get_foreign_keys('tool_audit_logs')==[]
        status=next(v for v in inspect(c).get_columns('tool_audit_logs') if v['name']=='status')
        assert status['type'].enums==['成功','失败','超时','校验拦下','权限拒绝']
    from retailq.errors import ServiceError
    with test_database.engine.begin() as c:
        c.exec_driver_sql('ALTER TABLE tool_audit_logs MODIFY error_message VARCHAR(511) NULL')
    try:
        with pytest.raises(ServiceError):migrate_tools(test_database,path)
    finally:
        with test_database.engine.begin() as c:
            c.exec_driver_sql('ALTER TABLE tool_audit_logs MODIFY error_message VARCHAR(512) NULL')
