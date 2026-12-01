"""Connection-owned MySQL locks shared by background flywheel work."""
from contextlib import contextmanager
from hashlib import sha256

from sqlalchemy import text


@contextmanager
def try_mysql_lock(database, scope: str):
    name = sha256(f'retailq:flywheel:{database.engine.url.database}:{scope}'.encode()).hexdigest()
    with database.engine.connect() as connection:
        acquired = connection.scalar(text('SELECT GET_LOCK(:name, 0)'), {'name': name}) == 1
        try:
            yield acquired
        finally:
            if acquired and not connection.invalidated:
                try:
                    connection.execute(text('SELECT RELEASE_LOCK(:name)'), {'name': name})
                except BaseException:
                    connection.invalidate()
                    raise
