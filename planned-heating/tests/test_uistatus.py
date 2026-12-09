import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from datetime import datetime, timedelta, timezone
import tempfile
import unittest

from services.runerror import (
    INTERNAL_MESSAGE,
    CalendarRetrievalError,
    TadoCommunicationError,
)
from services.uistatus import UiStatusStore


class UiStatusStoreTest(unittest.TestCase):

    def test_success_and_failure_keep_the_agreed_timestamps(self):
        with tempfile.TemporaryDirectory() as directory:
            store = UiStatusStore(directory)
            calendar_time = datetime(2026, 12, 5, 14, 22, tzinfo=timezone(timedelta(hours=1)))
            tado_time = datetime(2026, 12, 5, 14, 23, tzinfo=timezone(timedelta(hours=1)))

            store.record_success(False, now=calendar_time)
            self.assertEqual(store.status.calendars_updated_at, calendar_time)
            self.assertIsNone(store.status.tado_updated_at)
            self.assertIsNone(store.status.last_error)

            store.record_failure(RuntimeError("tado down"))
            reloaded = UiStatusStore(directory)
            self.assertEqual(reloaded.status.calendars_updated_at, calendar_time)
            self.assertIsNone(reloaded.status.tado_updated_at)
            self.assertEqual(reloaded.status.last_error, INTERNAL_MESSAGE)
            self.assertNotIn("tado down", reloaded.status.last_error)

            reloaded.record_success(True, now=tado_time)
            stored = UiStatusStore(directory)
            self.assertEqual(stored.status.calendars_updated_at, tado_time)
            self.assertEqual(stored.status.tado_updated_at, tado_time)
            self.assertIsNone(stored.status.last_error)

    def test_failure_text_names_the_system_and_hides_the_exception(self):
        with tempfile.TemporaryDirectory() as directory:
            store = UiStatusStore(directory)
            store.record_failure(CalendarRetrievalError())
            self.assertEqual(
                store.status.last_error,
                "Fehler beim Abruf der Kalenderdaten. Bitte wende dich an die Ansprechperson.",
            )

            store.record_failure(TadoCommunicationError())
            self.assertEqual(
                store.status.last_error,
                "Fehler bei der Kommunikation mit Tado°. Bitte wende dich an die Ansprechperson.",
            )

            store.record_failure(RuntimeError("Bearer secret-token"))
            self.assertEqual(store.status.last_error, INTERNAL_MESSAGE)
            self.assertNotIn("secret-token", store.status.last_error)


if __name__ == "__main__":
    unittest.main()
