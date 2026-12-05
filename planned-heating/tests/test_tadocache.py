import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from datetime import time
import tempfile
import unittest

from adapter.tadocache import CachingTadoAdapter
from models.schedules import Block, DailySchedule
from models.tadoschedules import HomeSchedules, ZoneSchedules


class FakeTado:
    def __init__(self) -> None:
        self.all_zone_calls = 0
        self.day_calls = []

    def set_schedules_for_all_zones(self, home_schedules) -> None:
        self.all_zone_calls += 1

    def set_schedules_for_zone(self, zone_schedules) -> None:
        raise AssertionError("unexpected zone write")

    def set_schedule_for_zone_and_day(self, zone_name, zone_id, weekday, schedule) -> None:
        self.day_calls.append((zone_name, weekday))


def _home(warm_monday: bool = False) -> HomeSchedules:
    schedules = [DailySchedule() for _ in range(7)]
    if warm_monday:
        monday = DailySchedule()
        monday.insert_block(Block(start=time(8, 0), end=time(16, 0), temperature=20))
        schedules[0] = monday
    home = HomeSchedules()
    home.insert(ZoneSchedules(name="Wohnzimmer", id=3, daily_schedules=schedules))
    return home


class CachingTadoWriteTest(unittest.TestCase):

    def test_reports_whether_a_zone_day_was_sent_to_tado(self):
        with tempfile.TemporaryDirectory() as directory:
            fake = FakeTado()
            first = CachingTadoAdapter(fake, data_dir=directory, full_update=False)
            self.assertTrue(first.set_schedules_for_all_zones(_home()))
            self.assertEqual(len(fake.day_calls), 7)
            self.assertEqual(fake.all_zone_calls, 0)

            unchanged = CachingTadoAdapter(FakeTado(), data_dir=directory, full_update=False)
            second_fake = unchanged.tado_adapter
            self.assertFalse(unchanged.set_schedules_for_all_zones(_home()))
            self.assertEqual(second_fake.day_calls, [])

            changed = CachingTadoAdapter(FakeTado(), data_dir=directory, full_update=False)
            self.assertTrue(changed.set_schedules_for_all_zones(_home(warm_monday=True)))
            self.assertIn(("Wohnzimmer", 0), changed.tado_adapter.day_calls)
            self.assertLess(len(changed.tado_adapter.day_calls), 7)

            full = CachingTadoAdapter(FakeTado(), data_dir=directory, full_update=True)
            self.assertTrue(full.set_schedules_for_all_zones(_home()))
            self.assertEqual(full.tado_adapter.all_zone_calls, 1)
            self.assertEqual(full.tado_adapter.day_calls, [])

            empty = CachingTadoAdapter(FakeTado(), data_dir=directory, full_update=True)
            self.assertFalse(empty.set_schedules_for_all_zones(HomeSchedules()))
            self.assertEqual(empty.tado_adapter.all_zone_calls, 0)


if __name__ == "__main__":
    unittest.main()
