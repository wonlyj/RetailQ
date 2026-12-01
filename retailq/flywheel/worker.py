"""Standalone flywheel polling loop."""
import asyncio
import logging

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
