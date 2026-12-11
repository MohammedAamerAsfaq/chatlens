import asyncio
import logging
import signal

from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from apps.channel_accounts.telegram_listener.runner import Supervisor

# Two listeners on the same login would fight over Telegram's update stream
# (AUTH_KEY_DUPLICATED) and send queued replies twice, so only one may run.
ADVISORY_LOCK_KEY = 0x7E1E_6A11


class Command(BaseCommand):
    help = 'Keep connected personal Telegram accounts synced into the Telegram Inbox and send queued replies.'

    def handle(self, *args, **options):
        logging.getLogger('telethon').setLevel(logging.WARNING)
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_try_advisory_lock(%s)', [ADVISORY_LOCK_KEY])
            if not cursor.fetchone()[0]:
                raise CommandError('Another Telegram listener is already running (database lock is held).')
        self.stdout.write('Telegram listener started.')
        try:
            asyncio.run(self._run())
        finally:
            with connection.cursor() as cursor:
                cursor.execute('SELECT pg_advisory_unlock(%s)', [ADVISORY_LOCK_KEY])
        self.stdout.write('Telegram listener stopped.')

    async def _run(self):
        stop_event = asyncio.Event()
        loop = asyncio.get_running_loop()

        def stop(*_args):
            loop.call_soon_threadsafe(stop_event.set)

        signal.signal(signal.SIGINT, stop)
        signal.signal(signal.SIGTERM, stop)
        if hasattr(signal, 'SIGBREAK'):  # what NSSM's console stop sends on Windows
            signal.signal(signal.SIGBREAK, stop)
        await Supervisor().run_forever(stop_event)
