"""Shared per-provider limits for chat and agent calls."""
import time
from contextlib import contextmanager

from django.db import connection


def effective_timeout(config, caller_timeout=None):
    configured = (config.extra_config or {}).get('request_timeout_seconds')
    if configured is None:
        return caller_timeout
    return min(configured, caller_timeout) if caller_timeout is not None else configured


@contextmanager
def provider_slot(config, wait_seconds):
    """Hold a PostgreSQL session lock during a call, across workers and routers."""
    limit = (config.extra_config or {}).get('max_concurrency')
    if limit is None:
        yield
        return
    if connection.vendor != 'postgresql':
        raise RuntimeError('Provider concurrency limits require PostgreSQL.')

    from apps.queue_management.services import task_deadline

    deadline = time.monotonic() + wait_seconds
    task_end = task_deadline.get()
    if task_end is not None:
        deadline = min(deadline, task_end)
    # Two integer keys use a distinct PostgreSQL advisory-lock namespace.
    # Slot keys are negative to avoid clashes with other application locks.
    slot = None
    try:
        while slot is None:
            for number in range(1, limit + 1):
                with connection.cursor() as cursor:
                    cursor.execute('SELECT pg_try_advisory_lock(%s, %s)', [config.pk, -number])
                    if cursor.fetchone()[0]:
                        slot = -number
                        break
            if slot is None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError('Timed out waiting for provider concurrency capacity.')
                time.sleep(min(0.25, remaining))
        yield
    finally:
        if slot is not None:
            with connection.cursor() as cursor:
                cursor.execute('SELECT pg_advisory_unlock(%s, %s)', [config.pk, slot])
