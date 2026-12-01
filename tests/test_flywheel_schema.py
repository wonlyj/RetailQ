from hashlib import sha256
from pathlib import Path

import pytest
from sqlalchemy import inspect, text

from retailq.errors import ServiceError


DDL = Path('db/init/09-flywheel.sql')


def test_flywheel_ddl_matches_attachment():
    assert DDL.exists(), 'The supplied chapter nine DDL has not been integrated'
    assert sha256(DDL.read_bytes()).hexdigest() == (
        'e01bdef18afa89ba6d565d1f9a3442456a042b9bbd25bafa9254f57ed910a42c'
    )


@pytest.mark.mysql
def test_flywheel_ddl_matches_attachment_and_schema(test_database):
    with test_database.engine.connect() as connection:
        inspector = inspect(connection)
        assert inspector.has_table('review_queue')
        assert inspector.has_table('eval_runs')

    from retailq.flywheel.models import EvalRun, ReviewQueueItem
    from retailq.knowledge.rag_models import LowConfidenceQuestion

    with test_database.sessions.begin() as session:
        review = ReviewQueueItem(normalized_question='这项服务如何使用？')
        evaluation = EvalRun(dataset_size=80, metrics={'mrr': 0.9})
        session.add_all((review, evaluation))
        session.flush()
        pool = LowConfidenceQuestion(
            raw_question='怎么用',
            source='user_feedback',
            retrieved_chunks=None,
            matched_review_id=review.id,
        )
        session.add(pool)
        session.flush()
        assert review.review_status == '待审'
        assert review.occurrence_count == 1
        assert evaluation.triggered_by == '定时'
        session.delete(review)
        session.flush()
        assert session.execute(text(
            'SELECT retrieved_chunks IS NULL, matched_review_id'
            ' FROM low_confidence_questions WHERE id=:id'
        ), {'id': pool.id}).one() == (1, None)


@pytest.mark.mysql
@pytest.mark.parametrize('partial', [False, True])
def test_migrate_resumes_and_preserves_old_pool_rows(test_database, partial):
    with test_database.engine.connect() as connection:
        assert inspect(connection).has_table('review_queue'), 'Chapter nine bootstrap is missing'

    from scripts.migrate_flywheel import migrate_flywheel
    from scripts.migrate_rag import migrate_rag

    # These tables are empty after the guarded 3307 test fixture reset.
    with test_database.engine.begin() as connection:
        connection.exec_driver_sql(
            'ALTER TABLE low_confidence_questions DROP FOREIGN KEY fk_lcq_review,'
            ' DROP INDEX idx_matched_review_id, DROP COLUMN matched_review_id,'
            ' DROP COLUMN retrieved_chunks'
        )
        connection.exec_driver_sql('DROP TABLE eval_runs')
        if partial:
            connection.exec_driver_sql(
                "ALTER TABLE low_confidence_questions ADD COLUMN retrieved_chunks JSON NULL"
                " COMMENT '落池时的召回片段快照:Top 几条的原文与得分,审核页展示用;没走检索为 NULL' AFTER reason"
            )
        else:
            connection.exec_driver_sql('DROP TABLE review_queue')
        receipt = connection.execute(text(
            "INSERT INTO low_confidence_questions (raw_question, source) VALUES ('历史提问', 'self_check')"
        )).lastrowid

    if not partial:
        migrate_rag(test_database, Path('db/init/04-rag.sql'))
    migrate_flywheel(test_database, DDL)
    migrate_flywheel(test_database, DDL)
    migrate_rag(test_database, Path('db/init/04-rag.sql'))
    with test_database.engine.connect() as connection:
        assert connection.execute(text(
            'SELECT raw_question, source, retrieved_chunks, matched_review_id'
            ' FROM low_confidence_questions WHERE id=:id'
        ), {'id': receipt}).one() == ('历史提问', 'self_check', None, None)


@pytest.mark.mysql
def test_migration_rejects_malformed_existing_index_before_ddl(test_database):
    with test_database.engine.connect() as connection:
        assert inspect(connection).has_table('eval_runs'), 'Chapter nine bootstrap is missing'

    from scripts.migrate_flywheel import migrate_flywheel

    with test_database.engine.begin() as connection:
        connection.exec_driver_sql(
            'ALTER TABLE eval_runs DROP INDEX idx_created_at, ADD INDEX idx_created_at (dataset_size)'
        )
    try:
        with pytest.raises(ServiceError):
            migrate_flywheel(test_database, DDL)
    finally:
        with test_database.engine.begin() as connection:
            connection.exec_driver_sql(
                'ALTER TABLE eval_runs DROP INDEX idx_created_at, ADD INDEX idx_created_at (created_at)'
            )
