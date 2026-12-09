import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from datetime import datetime, time, timedelta
import json
import os
import tempfile
from unittest.mock import patch
import unittest

from models.adhoc import AdHocBooking, AdHocStore
from models.tadoschedules import HomeSchedules
from models.settings import (
    AssignmentSettings,
    CoreSettings,
    HeatingSettings,
    ICalSettings,
    SchedulesSettings,
)
from services.core import Message, Worker
from services.runerror import (
    CALENDAR_MESSAGE,
    INTERNAL_MESSAGE,
    TADO_MESSAGE,
    CalendarRetrievalError,
    TadoCommunicationError,
)
from services.uistatus import UiStatusStore


class RecordingTado:
    def __init__(self) -> None:
        self.day_calls = []
        self.all_zone_calls = 0

    def get_zone_id(self, zone_name: str) -> int:
        return 3

    def set_schedules_for_all_zones(self, home_schedules) -> None:
        self.all_zone_calls += 1

    def set_schedule_for_zone_and_day(self, zone_name, zone_id, weekday, schedule) -> None:
        self.day_calls.append((zone_name, weekday))


class WorkerUpdateTest(unittest.TestCase):

    def test_poll_writes_only_a_schedule_that_differs_and_full_update_always_writes(self):
        with tempfile.TemporaryDirectory() as directory:
            tado = RecordingTado()
            settings = CoreSettings(
                heating=HeatingSettings(warm=20.0, cold=17.0, earlystart=time(0, 30)),
                assignments=[AssignmentSettings(tadozone="Wohnzimmer")],
            )
            worker = Worker(settings, tado, directory)

            self.assertTrue(worker.execute(Message()))
            self.assertEqual(len(tado.day_calls), 7)
            self.assertEqual(tado.all_zone_calls, 0)

            tado.day_calls.clear()
            self.assertFalse(worker.execute(Message()))
            self.assertEqual(tado.day_calls, [])

            self.assertTrue(worker.execute(Message(full_update=True)))
            self.assertEqual(tado.all_zone_calls, 1)
            self.assertEqual(tado.day_calls, [])

            settings.heating.cold = 15.0
            self.assertTrue(worker.execute(Message()))
            self.assertEqual(len(tado.day_calls), 7)

    def test_ad_hoc_booking_heats_only_the_rooms_of_its_calendars(self):
        today = datetime.now().date()
        with tempfile.TemporaryDirectory() as directory:
            AdHocStore(directory).add(AdHocBooking(
                id="a" * 32, date=today, start=time(9, 0), end=time(12, 0), calendar_names=["Saal"],
            ))
            AdHocStore(directory).add(AdHocBooking(
                id="b" * 32, date=today, start=time(14, 0), end=time(16, 0), calendar_names=["Küche"],
            ))
            settings = CoreSettings(
                heating=HeatingSettings(warm=21.0, cold=17.0, earlystart=time(0, 0)),
                assignments=[
                    AssignmentSettings(tadozone="Saal", calendar_names=["Saal"]),
                    AssignmentSettings(tadozone="Flur"),
                ],
            )
            self.assertTrue(Worker(settings, RecordingTado(), directory).execute(Message()))
            with open(os.path.join(directory, "tado_schedules.json"), encoding="utf-8") as stream:
                home = HomeSchedules(**json.load(stream))

        saal = list(home.schedules["Saal"].daily_schedules[today.weekday()].blocks.values())
        flur = list(home.schedules["Flur"].daily_schedules[today.weekday()].blocks.values())
        self.assertTrue(any(
            block.start == time(9, 0) and block.end == time(12, 0) and block.temperature == 21
            for block in saal
        ))
        self.assertFalse(any(block.start == time(14, 0) and block.temperature == 21 for block in saal))
        self.assertTrue(all(block.temperature == 17 for block in flur))

    def test_run_drops_ad_hoc_bookings_from_before_today(self):
        today = datetime.now().date()
        with tempfile.TemporaryDirectory() as directory:
            store = AdHocStore(directory)
            store.add(AdHocBooking(
                id="a" * 32, date=today - timedelta(days=1), start=time(9, 0), end=time(12, 0),
                calendar_names=["Saal"],
            ))
            store.add(AdHocBooking(
                id="b" * 32, date=today, start=time(18, 0), end=time(20, 0), calendar_names=["Saal"],
            ))
            settings = CoreSettings(
                heating=HeatingSettings(warm=21.0, cold=17.0, earlystart=time(0, 0)),
                assignments=[AssignmentSettings(tadozone="Saal", calendar_names=["Saal"])],
            )
            Worker(settings, RecordingTado(), directory).execute(Message())
            remaining = store.load().bookings

        self.assertEqual([booking.id for booking in remaining], ["b" * 32])
        self.assertEqual(remaining[0].date, today)


def _heating() -> CoreSettings:
    return CoreSettings(
        heating=HeatingSettings(warm=20.0, cold=17.0, earlystart=time(0, 30)),
        assignments=[AssignmentSettings(tadozone="Wohnzimmer")],
    )


class WorkerFailureTest(unittest.TestCase):

    def test_ical_failure_stays_calendar_retrieval(self):
        with tempfile.TemporaryDirectory() as directory:
            store = UiStatusStore(directory)

            class BrokenCalendar:
                def __init__(self, *args, **kwargs):
                    pass

                def retrieve_events(self, *args, **kwargs):
                    raise RuntimeError("404 for https://example.invalid/secret.ics")

            settings = CoreSettings(ical_calendars=[
                ICalSettings(source="https://example.invalid/secret.ics", name="Gemeinde"),
            ])
            with patch("services.core.ICalRetriever", BrokenCalendar):
                with self.assertRaises(CalendarRetrievalError) as caught:
                    Worker(settings, RecordingTado(), directory).execute(Message())
            self.assertIn("secret.ics", str(caught.exception.__cause__))
            store.record_failure(caught.exception)
            self.assertEqual(store.status.last_error, CALENDAR_MESSAGE)
            self.assertNotIn("secret.ics", store.status.last_error)

    def test_schedule_and_zone_lookup_stay_internal(self):
        with tempfile.TemporaryDirectory() as directory:
            store = UiStatusStore(directory)
            settings = CoreSettings(schedules=[
                SchedulesSettings(start=time(8, 0), end=time(12, 0), days_of_week="Nope", name="Probe"),
            ])
            with self.assertRaises(ValueError) as caught:
                Worker(settings, RecordingTado(), directory).execute(Message())
            self.assertIn("Nope", str(caught.exception))
            store.record_failure(caught.exception)
            self.assertEqual(store.status.last_error, INTERNAL_MESSAGE)
            self.assertNotIn("Nope", store.status.last_error)

            class UnknownZone:
                def get_zone_id(self, zone_name: str) -> int:
                    raise KeyError(zone_name)

            with self.assertRaises(KeyError) as caught:
                Worker(_heating(), UnknownZone(), directory).execute(Message())
            store.record_failure(caught.exception)
            self.assertEqual(store.status.last_error, INTERNAL_MESSAGE)
            self.assertNotIn("Wohnzimmer", store.status.last_error)

    def test_tado_api_failure_hides_the_response_and_skips_the_cache_write(self):
        class FailingTado(RecordingTado):
            def set_schedule_for_zone_and_day(self, zone_name, zone_id, weekday, schedule) -> None:
                raise RuntimeError("Bearer secret-token")

        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(TadoCommunicationError) as caught:
                Worker(_heating(), FailingTado(), directory).execute(Message())
            self.assertIn("secret-token", str(caught.exception.__cause__))
            store = UiStatusStore(directory)
            store.record_failure(caught.exception)
            self.assertEqual(store.status.last_error, TADO_MESSAGE)
            self.assertNotIn("secret-token", store.status.last_error)
            self.assertFalse((Path(directory) / "tado_schedules.json").exists())
