import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from datetime import time
import tempfile
import unittest

from models.settings import AssignmentSettings, CoreSettings, HeatingSettings
from services.core import Message, Worker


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
