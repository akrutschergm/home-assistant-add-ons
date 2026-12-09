import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from datetime import date, datetime, time, timedelta
from dateutil import tz
import json
import os
import tempfile
import unittest

from models.adhoc import (
    FILENAME,
    AdHocBooking,
    AdHocBookings,
    AdHocStore,
    editable_calendar_names,
    parse_booking,
)
from models.events import AllCalendarEvents, CalendarEvents, Event
from models.schedules import DailySchedule
from models.settings import CoreSettings, ICalSettings, SchedulesSettings


MONDAY = date(2026, 12, 7)


def _at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute)).replace(tzinfo=tz.tzlocal())


def _booking(booking_id: str, day: date, start: time, end: time, names: list[str]) -> AdHocBooking:
    return AdHocBooking(id=booking_id, date=day, start=start, end=end, calendar_names=names)


class AdHocStoreTest(unittest.TestCase):

    def test_roundtrip_sorts_and_keeps_umlauts(self):
        with tempfile.TemporaryDirectory() as directory:
            store = AdHocStore(directory)
            self.assertEqual(store.load().bookings, [])
            later = _booking("b" * 32, MONDAY, time(19, 0), time(21, 30), ["Küche"])
            earlier = _booking("a" * 32, MONDAY, time(9, 0), time(12, 30), ["Saal", "Küche"])
            store.add(later)
            store.add(earlier)

            loaded = store.load()
            self.assertEqual([booking.id for booking in loaded.bookings], ["a" * 32, "b" * 32])
            self.assertEqual(loaded.bookings[0].calendar_names, ["Saal", "Küche"])

            with open(os.path.join(directory, FILENAME), encoding="utf-8") as stream:
                raw = stream.read()
            self.assertIn("Küche", raw)
            self.assertNotIn("\\u", raw)

            self.assertTrue(store.replace(_booking("b" * 32, MONDAY, time(18, 0), time(19, 0), ["Saal"])))
            self.assertEqual(store.load().bookings[1].start, time(18, 0))
            self.assertFalse(store.replace(_booking("c" * 32, MONDAY, time(10, 0), time(11, 0), ["Saal"])))

            self.assertTrue(store.delete("a" * 32))
            self.assertFalse(store.delete("a" * 32))
            self.assertEqual([booking.id for booking in store.load().bookings], ["b" * 32])

    def test_broken_file_is_ignored(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, FILENAME)
            with open(path, "w", encoding="utf-8") as stream:
                stream.write("{")
            self.assertEqual(AdHocStore(directory).load().bookings, [])


class ParseBookingTest(unittest.TestCase):

    def setUp(self):
        self.known = {"Saal", "Küche"}
        self.now = datetime(2026, 12, 7, 8, 0, tzinfo=tz.tzlocal())

    def _parse(self, payload, booking_id=None, now=None):
        return parse_booking(payload, self.known, booking_id, now=self.now if now is None else now)

    def test_accepts_a_clock_and_dedupes_calendars_in_order(self):
        booking = self._parse({
            "date": "2026-12-07",
            "start": "09:00:30",
            "end": "12:30",
            "calendar_names": ["Küche", "Saal", "Küche"],
        })
        self.assertEqual(booking.date, MONDAY)
        self.assertEqual(booking.start, time(9, 0))
        self.assertEqual(booking.end, time(12, 30))
        self.assertEqual(booking.calendar_names, ["Küche", "Saal"])
        self.assertEqual(len(booking.id), 32)

    def test_rejects_missing_or_unknown_fields(self):
        with self.assertRaisesRegex(ValueError, "Uhrzeiten"):
            self._parse({"date": "07.12.2026", "start": "09:00", "end": "12:00", "calendar_names": ["Saal"]})
        with self.assertRaisesRegex(ValueError, "Endzeit"):
            self._parse({"date": "2026-12-07", "start": "12:00", "end": "09:00", "calendar_names": ["Saal"]})
        with self.assertRaisesRegex(ValueError, "Kalender auswählen"):
            self._parse({"date": "2026-12-07", "start": "09:00", "end": "12:00", "calendar_names": []})
        with self.assertRaisesRegex(ValueError, "vorhandene Kalender"):
            self._parse({"date": "2026-12-07", "start": "09:00", "end": "12:00", "calendar_names": ["Flur"]})
        with self.assertRaisesRegex(ValueError, "nicht gefunden"):
            self._parse(
                {"date": "2026-12-07", "start": "09:00", "end": "12:00", "calendar_names": ["Saal"]},
                booking_id="nope",
            )

    def test_rejects_an_end_that_is_already_past(self):
        payload = {"date": "2026-12-07", "start": "09:00", "end": "12:30", "calendar_names": ["Saal"]}
        with self.assertRaisesRegex(ValueError, "Vergangenheit"):
            self._parse(payload, now=datetime(2026, 12, 7, 12, 31, tzinfo=tz.tzlocal()))
        with self.assertRaisesRegex(ValueError, "Vergangenheit"):
            self._parse({**payload, "date": "2026-12-06"})
        kept = self._parse(payload, now=datetime(2026, 12, 7, 12, 30, tzinfo=tz.tzlocal()))
        self.assertEqual(kept.end, time(12, 30))


class ApplyAdHocTest(unittest.TestCase):

    def test_bookings_join_each_calendar_inside_the_window_and_heat_with_it(self):
        choir = Event(start=_at(MONDAY, 18), end=_at(MONDAY, 20), name="Chor")
        events = AllCalendarEvents(events={
            "Saal": CalendarEvents(name="Saal", events=[choir]),
        })
        bookings = AdHocBookings(bookings=[
            _booking("a" * 32, MONDAY, time(9, 0), time(12, 30), ["Saal", "Küche", "Saal"]),
            _booking("b" * 32, MONDAY + timedelta(days=8), time(9, 0), time(10, 0), ["Saal"]),
            _booking("c" * 32, MONDAY - timedelta(days=1), time(9, 0), time(10, 0), ["Saal"]),
        ])

        bookings.apply_to(events, MONDAY, MONDAY + timedelta(days=6))

        self.assertEqual([event.name for event in events.events["Saal"].events], ["Chor", "Ad-hoc"])
        self.assertEqual(len(events.events["Küche"].events), 1)
        self.assertEqual(events.events["Küche"].events[0].start.hour, 9)
        self.assertIsNot(events.events["Saal"].events[1], events.events["Küche"].events[0])

        schedule = DailySchedule.from_events(
            MONDAY, events.select_events(["Saal"]), warm=21, cold=17, earlystart=time(0, 0),
        )
        blocks = list(schedule.blocks.values())
        self.assertTrue(any(
            block.start == time(9, 0) and block.end == time(12, 30) and block.temperature == 21
            for block in blocks
        ))
        self.assertTrue(any(
            block.start == time(18, 0) and block.end == time(20, 0) and block.temperature == 21
            for block in blocks
        ))

    def test_editable_names_keep_config_order_and_stored_extras(self):
        config = CoreSettings(
            schedules=[SchedulesSettings(name="Saal", start=time(8, 0), end=time(18, 0), days_of_week="Mon")],
            ical_calendars=[ICalSettings(name="Küche", source="https://example.invalid/kueche.ics")],
        )
        bookings = AdHocBookings(bookings=[
            _booking("a" * 32, MONDAY, time(9, 0), time(10, 0), ["Archiv", "Saal"]),
        ])
        self.assertEqual(editable_calendar_names(config, bookings), ("Küche", "Archiv"))


if __name__ == "__main__":
    unittest.main()
