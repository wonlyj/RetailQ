"""Standalone flywheel polling loop."""
import asyncio
import logging
from pathlib import Path

from retailq.errors import ServiceError
from retailq.flywheel.queue import FlywheelQueue


logger = logging.getLogger(__name__)


async def run_worker(queue: FlywheelQueue, *, poll_seconds: float, batch_size: int):
    while True:
        try:
            batch = await queue.process_batch(limit=batch_size)
            if batch.processed or batch.failed:
                logger.info('flywheel batch processed=%s created=%s merged=%s failed=%s',
                            batch.processed, batch.created, batch.merged, batch.failed)
        except ServiceError as exc:
            logger.warning('flywheel polling failed code=%s', exc.code)
        await asyncio.sleep(poll_seconds)


async def run_evaluation_worker(evaluator, output_root: Path):
    while True:
        try:
            await evaluator.run_due(output_root)
        except (ServiceError, OSError, ValueError) as exc:
            logger.warning('flywheel scheduled evaluation failed code=%s',
                           exc.code if isinstance(exc, ServiceError) else type(exc).__name__)
        await asyncio.sleep(min(60, evaluator.settings.flywheel_eval_interval_seconds))
