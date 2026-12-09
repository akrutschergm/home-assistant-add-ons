import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import asyncio
from datetime import datetime, timedelta, time
from dateutil import tz
import json
import os
import tempfile
from unittest import IsolatedAsyncioTestCase, TestCase

from aiohttp.test_utils import TestClient, TestServer
from models.events import AllCalendarEvents, CalendarEvents, Event
from services.activity import Activity
from services.overview import format_day_heading, format_timestamp
from services.runerror import INTERNAL_MESSAGE
from services.uistatus import UiStatusStore
from services.web import create_app


class ActivityTest(TestCase):

    def test_second_refresh_is_reserved_until_the_manual_run_starts(self):
        activity = Activity()

        self.assertTrue(activity.try_reserve_refresh())
        self.assertFalse(activity.try_reserve_refresh())
        self.assertTrue(activity.busy)

        activity.begin(False)
        self.assertTrue(activity.refresh_queued)

        activity.end()
        activity.begin(True)
        self.assertFalse(activity.refresh_queued)
        self.assertTrue(activity.running)

        activity.end()
        self.assertFalse(activity.busy)


class WebUiTest(IsolatedAsyncioTestCase):

    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        today = datetime.now().astimezone().date()
        start = datetime.combine(today, time(18, 0)).replace(tzinfo=tz.tzlocal())
        end = datetime.combine(today, time(20, 0)).replace(tzinfo=tz.tzlocal())
        events = AllCalendarEvents(events={
            "Jugend": CalendarEvents(name="Jugend", events=[
                Event(start=start, end=end, name="Jugendstunde"),
            ]),
        })
        with open(os.path.join(self.directory.name, "ical_calendar_events.json"), "w", encoding="utf-8") as stream:
            json.dump(events.model_dump(mode="json"), stream)
        self.config_file = os.path.join(self.directory.name, "config.yaml")
        with open(self.config_file, "w", encoding="utf-8") as stream:
            stream.write("assignments:\n  - tadozone: Wohnzimmer\n    calendar_names:\n      - Jugend\n")

        self.queue = asyncio.Queue()
        self.activity = Activity()
        self.status = UiStatusStore(self.directory.name)
        self.updated_at = datetime(2026, 12, 5, 14, 22, tzinfo=tz.tzlocal())
        self.status.record_success(False, now=self.updated_at)
        self.app = create_app(self.queue, self.activity, self.status, self.config_file, self.directory.name)
        self.client = TestClient(TestServer(self.app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def test_index_shows_cached_event_and_calendar_timestamp(self):
        async with self.client.get("/") as response:
            text = await response.text()
            self.assertEqual(response.status, 200)

        today = datetime.now().astimezone().date()
        self.assertIn(format_day_heading(today), text)
        self.assertIn("18:00–20:00", text)
        self.assertIn("Jugendstunde", text)
        self.assertIn("Jugend", text)
        self.assertIn(format_timestamp(self.updated_at), text)
        self.assertIn("Jetzt aktualisieren", text)
        self.assertIn("Vollständig aktualisieren", text)
        self.assertIn("Noch kein Heizplan.", text)
        self.assertNotIn("home_assistant_url", text)

    async def test_broken_page_build_names_internal_processing_without_the_exception(self):
        with open(self.config_file, "w", encoding="utf-8") as stream:
            stream.write("assignments:\n  - calendar_names: []\n")

        async with self.client.get("/") as response:
            text = await response.text()
            self.assertEqual(response.status, 200)

        self.assertIn(f"Aktualisierung fehlgeschlagen: {INTERNAL_MESSAGE}", text)
        self.assertNotIn("tadozone", text)
        self.assertNotIn("Field required", text)
        self.assertIsNone(self.status.status.last_error)

    async def test_index_shows_the_outtro_link(self):
        with open(self.config_file, "a", encoding="utf-8") as stream:
            stream.write('outtro: "Siehe [Home Assistant](http://homeassistant.local:8123)"\n')

        async with self.client.get("/") as response:
            text = await response.text()
            self.assertEqual(response.status, 200)

        self.assertLess(text.index("</button>"), text.index('class="outtro"'))
        self.assertIn('href="http://homeassistant.local:8123" target="_top">Home Assistant</a>', text)

    async def test_refresh_enqueues_one_manual_run_and_rejects_the_next_click(self):
        async with self.client.post("/api/refresh") as response:
            body = await response.json()
            self.assertEqual(response.status, 200)
        self.assertEqual(body, {"started": True})

        async with self.client.post("/api/refresh") as response:
            body = await response.json()
            self.assertEqual(response.status, 409)
        self.assertEqual(body, {"started": False})

        message = self.queue.get_nowait()
        self.assertTrue(message.manual_refresh)
        self.assertFalse(message.full_update)
        self.assertTrue(self.queue.empty())

        async with self.client.get("/api/overview") as response:
            overview = await response.json()
        self.assertTrue(overview["running"])
        self.assertEqual(overview["calendars_label"], format_timestamp(self.updated_at))
        self.assertEqual(overview["tado_label"], "noch nie")

        self.activity.begin(message.manual_refresh)
        self.activity.end()
        async with self.client.get("/api/overview") as response:
            overview = await response.json()
        self.assertFalse(overview["running"])

    async def test_full_refresh_enqueues_a_full_update(self):
        async with self.client.post("/api/full-refresh") as response:
            body = await response.json()
            self.assertEqual(response.status, 200)
        self.assertEqual(body, {"started": True})
        message = self.queue.get_nowait()
        self.assertTrue(message.full_update)
        self.assertTrue(message.manual_refresh)

    async def test_either_button_waits_a_minute_after_the_last_update(self):
        self.status.status.calendars_updated_at = datetime.now().astimezone()

        async with self.client.post("/api/refresh") as response:
            body = await response.json()
            self.assertEqual(response.status, 429)
        self.assertFalse(body["started"])
        self.assertGreater(body["retry_after"], 0)
        self.assertTrue(self.queue.empty())

        async with self.client.post("/api/full-refresh") as response:
            self.assertEqual(response.status, 429)
        self.assertTrue(self.queue.empty())
        self.assertFalse(self.activity.busy)

    def _write_calendars(self) -> None:
        with open(self.config_file, "w", encoding="utf-8") as stream:
            stream.write(
                "schedules:\n"
                "  - name: Grundtemperatur\n"
                "    start: \"08:00:00\"\n"
                "    end: \"18:00:00\"\n"
                "    days_of_week: Mon\n"
                "ical_calendars:\n"
                "  - name: Saal\n"
                "    source: https://example.invalid/saal.ics\n"
                "  - name: Küche\n"
                "    source: https://example.invalid/kueche.ics\n"
                "assignments:\n"
                "  - tadozone: Wohnzimmer\n"
                "    calendar_names:\n"
                "      - Saal\n"
            )

    async def test_ad_hoc_booking_is_saved_shown_and_updates_immediately(self):
        self._write_calendars()
        self.status.status.calendars_updated_at = datetime.now().astimezone()
        tomorrow = (datetime.now().astimezone().date() + timedelta(days=1)).isoformat()
        yesterday = (datetime.now().astimezone().date() - timedelta(days=1)).isoformat()

        async with self.client.post("/api/ad-hoc-bookings", json={
            "date": yesterday,
            "start": "09:00",
            "end": "12:00",
            "calendar_names": ["Saal"],
        }) as response:
            rejected = await response.json()
            self.assertEqual(response.status, 400)
        self.assertIn("Vergangenheit", rejected["error"])
        self.assertTrue(self.queue.empty())

        async with self.client.post("/api/ad-hoc-bookings", json={
            "date": tomorrow,
            "start": "09:00",
            "end": "12:00",
            "calendar_names": ["Grundtemperatur"],
        }) as response:
            rejected = await response.json()
            self.assertEqual(response.status, 400)
        self.assertIn("vorhandene Kalender", rejected["error"])

        async with self.client.post("/api/ad-hoc-bookings", json={
            "date": tomorrow,
            "start": "09:00",
            "end": "12:30",
            "calendar_names": ["Saal", "Küche"],
        }) as response:
            body = await response.json()
            self.assertEqual(response.status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(len(body["id"]), 32)
        message = self.queue.get_nowait()
        self.assertTrue(message.manual_refresh)
        self.assertFalse(message.full_update)
        self.assertTrue(self.queue.empty())

        async with self.client.post("/api/ad-hoc-bookings", json={
            "date": tomorrow,
            "start": "19:00",
            "end": "21:30",
            "calendar_names": ["Küche"],
        }) as response:
            self.assertEqual(response.status, 200)
        self.assertTrue(self.queue.empty())

        async with self.client.get("/") as response:
            text = await response.text()
        self.assertIn("09:00–12:30", text)
        self.assertIn("19:00–21:30", text)
        self.assertIn("Saal, Küche", text)
        self.assertIn("Ad-hoc Buchungen", text)
        self.assertNotIn("Feste Termine", text)
        self.assertIn('value="Saal"', text)
        self.assertNotIn('value="Grundtemperatur"', text)

        booking_id = body["id"]
        async with self.client.put(f"/api/ad-hoc-bookings/{booking_id}", json={
            "date": tomorrow,
            "start": "10:00",
            "end": "11:00",
            "calendar_names": ["Saal"],
        }) as response:
            updated = await response.json()
            self.assertEqual(response.status, 200)
        self.assertEqual(updated["id"], booking_id)

        async with self.client.post("/api/ad-hoc-bookings", json={
            "date": tomorrow,
            "start": "12:00",
            "end": "09:00",
            "calendar_names": ["Saal"],
        }) as response:
            rejected = await response.json()
            self.assertEqual(response.status, 400)
        self.assertIn("Endzeit", rejected["error"])

        async with self.client.delete(f"/api/ad-hoc-bookings/{booking_id}") as response:
            self.assertEqual(response.status, 200)
        async with self.client.delete(f"/api/ad-hoc-bookings/{booking_id}") as response:
            self.assertEqual(response.status, 404)

        self.activity.begin(True)
        self.activity.end()
        self.activity.running = True
        async with self.client.delete("/api/ad-hoc-bookings/" + "c" * 32) as response:
            missing = await response.json()
            self.assertEqual(response.status, 404)
        self.assertFalse(self.activity.refresh_queued)

        with open(os.path.join(self.directory.name, "ad_hoc_bookings.json"), encoding="utf-8") as stream:
            stored = json.load(stream)
        self.assertEqual(len(stored["bookings"]), 1)
        self.assertEqual(stored["bookings"][0]["start"], "19:00:00")

    async def test_ad_hoc_change_while_a_run_is_active_queues_one_follow_up(self):
        self._write_calendars()
        self.activity.running = True
        tomorrow = (datetime.now().astimezone().date() + timedelta(days=1)).isoformat()
        payload = {
            "date": tomorrow,
            "start": "09:00",
            "end": "10:00",
            "calendar_names": ["Saal"],
        }
        async with self.client.post("/api/ad-hoc-bookings", json=payload) as response:
            self.assertEqual(response.status, 200)
        self.assertTrue(self.activity.refresh_queued)
        self.assertEqual(self.queue.qsize(), 1)

        async with self.client.post("/api/ad-hoc-bookings", json=payload) as response:
            self.assertEqual(response.status, 200)
        self.assertEqual(self.queue.qsize(), 1)


if __name__ == "__main__":
    import unittest
    unittest.main()
