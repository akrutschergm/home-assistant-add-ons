import sys
from pathlib import Path

# Add schedules directory to path to import models
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from datetime import date, datetime, time
import pytz
from adapter.event_generator import EventGenerator
from models.events import Event
from models.schedules import DailySchedule, Block
from models.settings import SchedulesSettings
import unittest


class TestDailyScheduleFromEvents(unittest.TestCase):
    """Test cases for DailySchedule.from_events method"""

    def setUp(self):
        """Set up test fixtures"""
        self.maxDiff = None
        self.events = [
            Event(
                start=datetime(2025, 1, 19, 19, 0, tzinfo=pytz.UTC),
                end=datetime(2025, 1, 20, 1, 0, tzinfo=pytz.UTC),
                name="Meeting"),
            Event(
                start=datetime(2025, 1, 20, 9, 0, tzinfo=pytz.UTC),
                end=datetime(2025, 1, 20, 17, 0, tzinfo=pytz.UTC),
                name="Meeting"),
            Event(
                start=datetime(2025, 1, 20, 19, 0, tzinfo=pytz.UTC),
                end=datetime(2025, 1, 21, 1, 0, tzinfo=pytz.UTC),
                name="Meeting"),
        ]

    def run_test(self, date_: date, expected_blocks: dict, events: list[Event] = None,
                 warm: float = 22.0, cold: float = None, earlystart: time = None):
        """Helper method to run a test case"""
        schedule = DailySchedule.from_events(
            date_=date_,
            events=events or self.events,
            warm=warm,
            cold=cold,
            earlystart=earlystart
        )
        
        expected = DailySchedule(blocks=expected_blocks)
        print ("expected: " + expected.to_string())
        print ("actual:   " + schedule.to_string())

        self.assertIsNotNone(schedule)
        self.assertIsInstance(schedule, DailySchedule)
        self.assertEqual(schedule.blocks, expected.blocks)

    def test_schedule_minutes_precision_handling(self):
        """Test schedule creation with events having 5 minute precision"""
        events = [
            Event(
                start=datetime(2025, 1, 22, 10, 7, tzinfo=pytz.UTC),
                end=datetime(2025, 1, 22, 10, 53, tzinfo=pytz.UTC),
                name="Meeting")]
        expected_blocks={
            time(0, 0): Block(start=time(0, 0), end=time(10, 5), temperature=0.0),
            time(10, 5): Block(start=time(10, 5), end=time(10, 55), temperature=22.0),
            time(10, 55): Block(start=time(10, 55), end=time(0, 0), temperature=0.0),
        }
        self.run_test(date(2025, 1, 22), expected_blocks, events)
        
    def test_sunday_schedule_with_evening_event(self):
        """Test schedule for Sunday Jan 19 which has an evening event"""
        expected_blocks={
            time(0, 0): Block(start=time(0, 0), end=time(19, 0), temperature=0.0),
            time(19, 0): Block(start=time(19, 0), end=time(0, 0), temperature=22.0),
        }
        self.run_test(date(2025, 1, 19), expected_blocks)

    def test_monday_schedule_with_two_events(self):
        """Test schedule for Monday Jan 20 which has day and evening events"""
        expected_blocks={
            time(0, 0): Block(start=time(0, 0), end=time(1, 0), temperature=22.0),
            time(1, 0): Block(start=time(1, 0), end=time(9, 0), temperature=0.0),
            time(9, 0): Block(start=time(9, 0), end=time(17, 0), temperature=22.0),
            time(17, 0): Block(start=time(17, 0), end=time(19, 0), temperature=0.0),
            time(19, 0): Block(start=time(19, 0), end=time(0, 0), temperature=22.0),
        }
        self.run_test(date(2025, 1, 20), expected_blocks)

    def test_monday_schedule_with_earlystart(self):
        """Test schedule for Monday Jan 20 with earlystart"""
        expected_blocks={
            time(0, 0): Block(start=time(0, 0), end=time(1, 0), temperature=22.0),
            time(1, 0): Block(start=time(1, 0), end=time(7, 0), temperature=0.0),
            time(7, 0): Block(start=time(7, 0), end=time(17, 0), temperature=22.0),
            time(17, 0): Block(start=time(17, 0), end=time(0, 0), temperature=22.0),
        }
        self.run_test(date(2025, 1, 20), expected_blocks, earlystart=time(2, 0))

    def test_monday_schedule_with_overlaping_earlystart(self):
        """Test schedule for Monday Jan 20 with earlystart"""
        expected_blocks={
            time(0, 0): Block(start=time(0, 0), end=time(1, 0), temperature=22.0),
            time(1, 0): Block(start=time(1, 0), end=time(6, 0), temperature=0.0),
            time(6, 0): Block(start=time(6, 0), end=time(0, 0), temperature=22.0),
        }
        self.run_test(date(2025, 1, 20), expected_blocks, earlystart=time(3, 0))

    def test_tuesday_schedule_with_event_spanning_day(self):
        """Test schedule for Tuesday Jan 21 which has event starting at midnight"""
        expected_blocks={
            time(0, 0): Block(start=time(0, 0), end=time(1, 0), temperature=22.0),
            time(1, 0): Block(start=time(1, 0), end=time(0, 0), temperature=0.0),
        }
        self.run_test(date(2025, 1, 21), expected_blocks)

    def test_schedule_with_custom_cold_temperature(self):
        """Test that custom cold temperature is respected"""
        cold_temp = 10.0
        schedule = DailySchedule.from_events(
            date_=date(2025, 1, 19),
            events=self.events,
            warm=22.0,
            cold=cold_temp
        )
        
        self.assertIsNotNone(schedule)
        
        # Verify cold blocks have the custom temperature
        cold_blocks = [b for b in schedule.blocks.values() if b.temperature == cold_temp]
        self.assertGreater(len(cold_blocks), 0)

    def test_schedule_validity(self):
        """Test that schedule is valid (blocks are contiguous from 00:00 to 00:00)"""
        schedule = DailySchedule.from_events(
            date_=date(2025, 1, 20),
            events=self.events,
            warm=22.0
        )
        
        # Should not raise ValueError during validation
        schedule._validate_blocks()
        
        # Verify schedule spans entire day
        self.assertEqual(list(schedule.blocks.keys())[0], time.min)
        self.assertEqual(list(schedule.blocks.values())[-1].end, time.min)

    def test_schedule_with_no_matching_events(self):
        """Test schedule creation when no events match the date"""
        schedule = DailySchedule.from_events(
            date_=date(2025, 1, 25),  # Date with no events
            events=self.events,
            warm=22.0
        )
        
        self.assertIsNotNone(schedule)
        # Should have at least the default cold block
        self.assertGreater(len(schedule.blocks), 0)
        
        # All blocks should be cold temperature (0.0)
        for block in schedule.blocks.values():
            self.assertEqual(block.temperature, 0.0)

    def test_schedule_string_representation(self):
        """Test that schedule can be converted to string"""
        schedule = DailySchedule.from_events(
            date_=date(2025, 1, 20),
            events=self.events,
            warm=22.0
        )
        
        schedule_str = schedule.to_string()
        self.assertIsInstance(schedule_str, str)
        self.assertGreater(len(schedule_str), 0)
        # Should contain time format and temperature
        self.assertIn(":", schedule_str)
        self.assertIn("°C", schedule_str)

    def test_repeated_brunch_and_overnight_party_keeps_the_full_day(self):
        """A shorter repeated booking must not cut a warm block off before midnight.

        On 2026-12-05 the iCal cache has Brunch4Kids (09:30–13:00) and
        Private Feier (14:00 until 06:00 the next day) on Saal, Kleiner Saal
        and Küche. Zones that listen to all three calendars therefore insert
        each booking three times. earlystart 03:00 pulls the party back to
        11:00, so it joins the brunch and runs until midnight. A later copy
        of the brunch must leave that warm block intact.
        """
        brunch = Event(
            start=datetime.fromisoformat("2026-12-05T09:30:00+01:00"),
            end=datetime.fromisoformat("2026-12-05T13:00:00+01:00"),
            name="Brunch4Kids")
        party = Event(
            start=datetime.fromisoformat("2026-12-05T14:00:00+01:00"),
            end=datetime.fromisoformat("2026-12-06T06:00:00+01:00"),
            name="Private Feier")
        events = []
        for _ in range(3):
            events.append(brunch)
            events.append(party)

        expected_blocks = {
            time(0, 0): Block(start=time(0, 0), end=time(6, 30), temperature=0.0),
            time(6, 30): Block(start=time(6, 30), end=time(0, 0), temperature=19.0),
        }
        self.run_test(
            date(2026, 12, 5), expected_blocks, events,
            warm=19.0, cold=0.0, earlystart=time(3, 0))
        self.run_test(
            date(2026, 12, 5), expected_blocks, list(reversed(events)),
            warm=19.0, cold=0.0, earlystart=time(3, 0))

    def test_fixed_temperature_replaces_cold_and_bookings_stay_warm(self):
        """A fixed temperature holds the clock times and yields to a booking."""
        baseline = Event(
            start=datetime(2026, 12, 7, 6, 0, tzinfo=pytz.UTC),
            end=datetime(2026, 12, 7, 22, 0, tzinfo=pytz.UTC),
            name="Kinder- und Jugendraum tagsüber",
            temperature=15.0)
        booking = Event(
            start=datetime(2026, 12, 7, 10, 0, tzinfo=pytz.UTC),
            end=datetime(2026, 12, 7, 12, 0, tzinfo=pytz.UTC),
            name="Kinderstunde")
        expected_blocks = {
            time(0, 0): Block(start=time(0, 0), end=time(6, 0), temperature=10.0),
            time(6, 0): Block(start=time(6, 0), end=time(7, 0), temperature=15.0),
            time(7, 0): Block(start=time(7, 0), end=time(12, 0), temperature=20.0),
            time(12, 0): Block(start=time(12, 0), end=time(22, 0), temperature=15.0),
            time(22, 0): Block(start=time(22, 0), end=time(0, 0), temperature=10.0),
        }
        self.run_test(
            date(2026, 12, 7), expected_blocks, [booking, baseline],
            warm=20.0, cold=10.0, earlystart=time(3, 0))

    def test_fixed_temperature_is_not_shifted_by_earlystart(self):
        baseline = Event(
            start=datetime(2026, 12, 7, 6, 0, tzinfo=pytz.UTC),
            end=datetime(2026, 12, 7, 22, 0, tzinfo=pytz.UTC),
            name="Kinder- und Jugendraum tagsüber",
            temperature=15.0)
        expected_blocks = {
            time(0, 0): Block(start=time(0, 0), end=time(6, 0), temperature=10.0),
            time(6, 0): Block(start=time(6, 0), end=time(22, 0), temperature=15.0),
            time(22, 0): Block(start=time(22, 0), end=time(0, 0), temperature=10.0),
        }
        self.run_test(
            date(2026, 12, 7), expected_blocks, [baseline],
            warm=20.0, cold=10.0, earlystart=time(3, 0))

    def test_schedule_temperature_is_copied_onto_events(self):
        generated = EventGenerator([
            SchedulesSettings(
                name="Kinder- und Jugendraum tagsüber",
                start=time(6, 0),
                end=time(22, 0),
                days_of_week="Mon-Sun",
                temperature=15,
            )
        ]).generate_events(date(2026, 12, 7), date(2026, 12, 13))
        events = generated.events["Kinder- und Jugendraum tagsüber"].events
        self.assertEqual(len(events), 7)
        self.assertTrue(all(event.temperature == 15 for event in events))
        self.assertTrue(all(event.start.time() == time(6, 0) and event.end.time() == time(22, 0) for event in events))

    def test_multiple_schedules_match_main_output(self):
        """Test that the three main schedules are created correctly"""
        sunday = DailySchedule.from_events(
            date_=date(2025, 1, 19),
            events=self.events,
            warm=22.0
        )
        monday = DailySchedule.from_events(
            date_=date(2025, 1, 20),
            events=self.events,
            warm=22.0
        )
        tuesday = DailySchedule.from_events(
            date_=date(2025, 1, 21),
            events=self.events,
            warm=22.0
        )
        
        # All should be valid
        for schedule in [sunday, monday, tuesday]:
            self.assertIsNotNone(schedule)
            self.assertIsInstance(schedule, DailySchedule)
            schedule._validate_blocks()


if __name__ == '__main__':
    unittest.main()
