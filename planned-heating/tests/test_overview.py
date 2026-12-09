import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from datetime import date, datetime, time, timedelta
from dateutil import tz
import json
import os
import tempfile
import unittest

from models.adhoc import AdHocBooking, AdHocStore
from models.events import AllCalendarEvents, CalendarEvents, Event
from models.schedules import Block, DailySchedule
from models.settings import AssignmentSettings, CoreSettings, SchedulesSettings
from models.tadoschedules import HomeSchedules, ZoneSchedules
from services.overview import (
    AdHocEntry,
    CalendarEntry,
    DayOverview,
    Overview,
    RoomTimeline,
    TimelineSegment,
    build_overview,
    day_peak,
    entries_for_day,
    format_day_heading,
    format_peak,
    format_polling_interval,
    format_timestamp,
    format_week_range,
    segments_from_schedule,
    temperature_color,
)
from services.uistatus import UiStatus
from services.web import render_page


MONDAY = date(2026, 12, 7)
TUESDAY = date(2026, 12, 8)


def _at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute)).replace(tzinfo=tz.tzlocal())


def _events(name: str, items: list[Event]) -> AllCalendarEvents:
    return AllCalendarEvents(events={name: CalendarEvents(name=name, events=items)})


class OverviewFormattingTest(unittest.TestCase):

    def test_day_heading_and_timestamp_use_german_labels(self):
        self.assertEqual(format_day_heading(date(2026, 12, 5)), "Samstag, 5. Dezember 2026")
        self.assertEqual(
            format_week_range(date(2026, 12, 5), date(2026, 12, 11)),
            "Samstag, 5. Dezember - Freitag, 11. Dezember",
        )
        self.assertEqual(format_peak(21), "21°")
        self.assertEqual(format_peak(18.5), "18.5°")
        self.assertEqual(format_peak(None), "Aus")
        moment = datetime(2026, 12, 5, 14, 22, tzinfo=tz.tzlocal())
        self.assertEqual(format_timestamp(moment), "5. Dez 2026, 14:22")
        self.assertEqual(format_timestamp(None), "noch nie")
        self.assertEqual(format_polling_interval(15), "Eine Aktualisierung erfolgt alle 15 Minuten.")
        self.assertEqual(format_polling_interval(1), "Eine Aktualisierung erfolgt jede Minute.")
        self.assertEqual(format_day_heading(date(2026, 3, 1)), "Sonntag, 1. März 2026")
        march = datetime(2026, 3, 1, 9, 5, tzinfo=tz.tzlocal())
        self.assertEqual(format_timestamp(march), "1. Mär 2026, 09:05")


class OverviewEntriesTest(unittest.TestCase):

    def test_merges_same_title_and_time_and_keeps_source_order(self):
        start = _at(MONDAY, 19)
        end = _at(MONDAY, 21)
        probe = Event(start=start, end=end, name="Probe")
        earlier = Event(start=_at(MONDAY, 18), end=start, name="Aufbau")
        sources = [
            _events("Plan", [probe]),
            _events("Jugend", [earlier, probe]),
            _events("Kirche", [probe]),
        ]

        entries = entries_for_day(sources, MONDAY)

        self.assertEqual([entry.title for entry in entries], ["Aufbau", "Probe"])
        self.assertEqual(entries[0].when, "18:00–19:00")
        self.assertEqual(entries[0].calendars, ("Jugend",))
        self.assertEqual(entries[1].when, "19:00–21:00")
        self.assertEqual(entries[1].calendars, ("Plan", "Jugend", "Kirche"))

    def test_clips_overnight_and_all_day_events_to_the_local_day(self):
        overnight = Event(start=_at(MONDAY, 22), end=_at(TUESDAY, 1).replace(minute=30), name="Nacht")
        all_day = Event(start=_at(MONDAY, 0), end=_at(TUESDAY, 0), name="Ganz")
        source = _events("Kalender", [overnight, all_day])

        monday = entries_for_day([source], MONDAY)
        tuesday = entries_for_day([source], TUESDAY)

        self.assertEqual([(entry.title, entry.when) for entry in monday], [
            ("Ganz", "00:00–24:00"),
            ("Nacht", "22:00–24:00"),
        ])
        self.assertEqual([(entry.title, entry.when) for entry in tuesday], [
            ("Nacht", "00:00–01:30"),
        ])

    def test_build_includes_cache_files_ad_hoc_bookings_and_zone_order(self):
        with tempfile.TemporaryDirectory() as directory:
            self._write_json(os.path.join(directory, "ical_calendar_events.json"), AllCalendarEvents(events={
                "Jugend": CalendarEvents(name="Jugend", events=[
                    Event(start=_at(MONDAY, 19), end=_at(MONDAY, 21), name="Plan"),
                ]),
                "Saal": CalendarEvents(name="Saal", events=[
                    Event(start=_at(MONDAY, 10), end=_at(MONDAY, 11), name="Chor"),
                ]),
            }))
            self._write_json(os.path.join(directory, "tado_schedules.json"), self._home_schedules())
            AdHocStore(directory).add(AdHocBooking(
                id="a" * 32, date=MONDAY, start=time(9, 0), end=time(12, 30),
                calendar_names=["Saal", "Küche"],
            ))
            AdHocStore(directory).add(AdHocBooking(
                id="b" * 32, date=TUESDAY, start=time(19, 0), end=time(21, 30),
                calendar_names=["Küche"],
            ))

            config = CoreSettings(
                schedules=[SchedulesSettings(name="Plan", start=time(19, 0), end=time(21, 0), days_of_week="Mon")],
                assignments=[
                    AssignmentSettings(tadozone="Wohnzimmer", calendar_names=["Plan"]),
                    AssignmentSettings(tadozone="Küche", calendar_names=["Saal"]),
                ],
            )
            overview = build_overview(config, directory, UiStatus(), running=False, today=MONDAY)

        self.assertEqual(overview.days[0].heading, "Montag, 7. Dezember 2026")
        self.assertEqual(len(overview.days), 7)
        self.assertEqual(overview.days[1].heading, "Dienstag, 8. Dezember 2026")
        self.assertEqual(overview.days[2].heading, "Mittwoch, 9. Dezember 2026")
        self.assertEqual(overview.days[6].heading, "Sonntag, 13. Dezember 2026")
        self.assertEqual(day_peak(overview.days[0].rooms), 20.0)
        self.assertIsNone(day_peak(overview.days[1].rooms))
        monday = overview.days[0].entries
        self.assertEqual([(entry.title, entry.when, entry.calendars) for entry in monday], [
            ("Chor", "10:00–11:00", ("Saal",)),
            ("Plan", "19:00–21:00", ("Jugend",)),
        ])
        self.assertEqual(
            [(entry.when, entry.calendars) for entry in overview.days[0].ad_hoc_entries],
            [("09:00–12:30", ("Saal", "Küche"))],
        )
        self.assertEqual(
            [(entry.when, entry.calendars) for entry in overview.days[1].ad_hoc_entries],
            [("19:00–21:30", ("Küche",))],
        )
        self.assertEqual(overview.days[2].ad_hoc_entries, ())
        self.assertEqual(overview.calendar_names, ("Saal", "Küche"))
        self.assertEqual(overview.days[1].entries, ())
        self.assertEqual(overview.days[2].entries, ())
        self.assertEqual(overview.days[0].rooms[0].name, "Wohnzimmer")
        self.assertEqual([segment.label for segment in overview.days[0].rooms[0].segments], ["Aus", "20.0°", "Aus"])
        self.assertEqual(overview.days[0].rooms[0].segments[1].color, "#FFB900")
        self.assertIsNone(overview.days[0].rooms[0].segments[0].color)
        self.assertAlmostEqual(overview.days[0].rooms[0].segments[1].width_percent, 480 / 1440 * 100)
        self.assertIsNone(overview.days[0].rooms[1].segments)
        self.assertEqual([segment.label for segment in overview.days[1].rooms[0].segments], ["Aus"])
        self.assertIsNone(overview.days[1].rooms[1].segments)

    def _home_schedules(self) -> HomeSchedules:
        monday = DailySchedule()
        monday.insert_block(Block(start=time(8, 0), end=time(16, 0), temperature=20))
        schedules = [DailySchedule() for _ in range(7)]
        schedules[0] = monday
        home = HomeSchedules()
        home.insert(ZoneSchedules(name="Wohnzimmer", id=1, daily_schedules=schedules))
        return home

    def _write_json(self, path: str, model) -> None:
        with open(path, "w", encoding="utf-8") as stream:
            json.dump(model.model_dump(mode="json"), stream)


class TimelineSegmentTest(unittest.TestCase):

    def test_off_below_five_degrees_and_temperature_label_at_five(self):
        schedule = DailySchedule(blocks={
            time(0, 0): Block(start=time(0, 0), end=time(12, 0), temperature=0.0),
            time(12, 0): Block(start=time(12, 0), end=time(0, 0), temperature=5.0),
        })

        segments = segments_from_schedule(schedule)

        self.assertEqual([(segment.off, segment.label) for segment in segments], [
            (True, "Aus"),
            (False, "5.0°"),
        ])
        self.assertAlmostEqual(sum(segment.width_percent for segment in segments), 100)
        self.assertIsNone(segments[0].color)
        self.assertEqual(segments[1].color, "#37998C")

    def test_temperature_colors_follow_the_tado_swatches(self):
        self.assertEqual(temperature_color(5), "#37998C")
        self.assertEqual(temperature_color(9), "#34A984")
        self.assertEqual(temperature_color(15), "#2FBE7D")
        self.assertEqual(temperature_color(18.5), "#2ACA79")
        self.assertEqual(temperature_color(18.9), "#2ACA79")
        self.assertEqual(temperature_color(19), "#FFC500")
        self.assertEqual(temperature_color(21), "#FFAD00")
        self.assertEqual(temperature_color(23), "#FF9500")
        self.assertEqual(temperature_color(25), "#FF7700")
        self.assertEqual(temperature_color(20), "#FFB900")

    def test_peak_uses_the_hottest_block_of_any_room(self):
        rooms = (
            RoomTimeline("Wohnzimmer", (
                TimelineSegment(40, False, "15.0°", "#2FBE7D", 15),
                TimelineSegment(60, True, "Aus", None, 0),
            )),
            RoomTimeline("Küche", (TimelineSegment(100, False, "21.0°", "#FFAD00", 21),)),
            RoomTimeline("Flur", None),
        )
        self.assertEqual(day_peak(rooms), 21)


class RenderPageTest(unittest.TestCase):

    def test_page_escapes_text_and_hides_narrow_labels_with_css(self):
        with tempfile.TemporaryDirectory() as directory:
            config = CoreSettings(assignments=[
                AssignmentSettings(tadozone="Wohnzimmer", calendar_names=[]),
            ])
            overview = build_overview(
                config,
                directory,
                UiStatus(last_error="tado <down>"),
                running=True,
                today=MONDAY,
            )
        overview = _with_entry(overview)

        page = render_page(overview, ingress_path="/api/hassio_ingress/abc")

        self.assertIn('href="/api/hassio_ingress/abc/"', page)
        self.assertIn("Jetzt aktualisieren", page)
        self.assertIn("Kalender aktualisiert", page)
        self.assertIn("tado° aktualisiert", page)
        self.assertIn("noch nie", page)
        self.assertIn("Keine Termine.", page)
        self.assertIn("Noch kein Heizplan.", page)
        self.assertIn("Aktualisierung fehlgeschlagen: tado &lt;down&gt;", page)
        self.assertIn("a&lt;b&gt;c", page)
        self.assertNotIn("a<b>c", page)
        self.assertIn('data-running="true"', page)
        self.assertIn("disabled", page)
        self.assertIn("height: 1.2rem", page)
        self.assertIn(".seg.off .label { font-weight: 400; }", page)
        self.assertIn(".seg + .seg { border-left: 1px solid var(--bg); }", page)
        self.assertIn("@container (min-width: 3.25rem)", page)
        self.assertIn(".seg .label { display: none;", page)
        self.assertIn(">0:00</span><span>8:00</span><span>16:00</span><span>24:00</span>", page)
        self.assertIn("20.0°", page)
        self.assertIn(">Aus</span>", page)
        self.assertIn("Montag, 7. Dezember - Sonntag, 13. Dezember", page)
        self.assertIn('data-date="2026-12-07" aria-pressed="true"', page)
        self.assertIn('data-date="2026-12-12" aria-pressed="false"', page)
        self.assertIn('style="grid-column:1;grid-row:2"', page)
        self.assertIn('style="grid-column:6;grid-row:2"', page)
        self.assertIn('style="grid-column:7;grid-row:2"', page)
        self.assertNotIn("grid-row:3", page)
        self.assertIn('class="day-detail" data-date="2026-12-07"', page)
        self.assertIn('data-date="2026-12-08" hidden', page)

    def test_sunday_keeps_today_above_the_following_week(self):
        sunday = date(2026, 12, 6)
        with tempfile.TemporaryDirectory() as directory:
            overview = build_overview(
                CoreSettings(assignments=[]),
                directory,
                UiStatus(),
                running=False,
                today=sunday,
            )

        page = render_page(overview)

        self.assertIn("Sonntag, 6. Dezember - Samstag, 12. Dezember", page)
        self.assertIn('style="grid-column:7;grid-row:2"', page)
        self.assertIn('style="grid-column:1;grid-row:3"', page)
        self.assertIn('style="grid-column:6;grid-row:3"', page)
        self.assertIn('data-date="2026-12-06" aria-pressed="true"', page)

    def test_both_buttons_stay_disabled_for_a_minute_after_the_last_update(self):
        moment = datetime(2026, 12, 6, 22, 0, tzinfo=tz.tzlocal())
        overview = Overview(moment, None, False, None, ())

        cooling = render_page(overview, now=moment + timedelta(seconds=30))
        ready = render_page(overview, now=moment + timedelta(minutes=1))

        self.assertIn('data-cooldown="30"', cooling)
        self.assertIn('<button id="refresh" type="button" disabled>', cooling)
        self.assertIn('<button id="full-refresh" type="button" disabled>', cooling)
        self.assertIn('data-cooldown="0"', ready)
        self.assertIn('<button id="refresh" type="button">', ready)
        self.assertIn('<button id="full-refresh" type="button">', ready)

    def test_intro_polling_interval_and_ad_hoc_bookings_follow_the_entries(self):
        day = DayOverview(date(2026, 12, 7), "Montag, 7. Dezember 2026", (), ())
        overview = Overview(
            None, None, False, None, (day,),
            polling_minutes=15,
            intro="Zeile\n\n[Login](https://vg-sh.church.tools)\n[Mail](emailto:a@b.de)\n<script>",
        )
        page = render_page(overview)

        self.assertIn("<p>Zeile</p>", page)
        self.assertIn('<a href="https://vg-sh.church.tools" target="_top">Login</a>', page)
        self.assertIn('<a href="mailto:a@b.de">Mail</a>', page)
        self.assertIn("&lt;script&gt;", page)
        self.assertLess(page.index("alle 15 Minuten"), page.index("Kalender aktualisiert"))
        self.assertLess(page.index("<h1>Heizplan</h1>"), page.index("<p>Zeile</p>"))
        self.assertIn("<h3>Ad-hoc Buchungen</h3>", page)
        self.assertIn("Keine Buchungen.", page)
        self.assertIn("Hinzufügen", page)
        self.assertNotIn("Bearbeiten", page)
        self.assertNotIn("Feste Termine", page)
        self.assertLess(page.index("<h3>Termine</h3>"), page.index("<h3>Ad-hoc Buchungen</h3>"))
        self.assertLess(page.index("<h3>Ad-hoc Buchungen</h3>"), page.index("<h3>Heizpläne</h3>"))
        self.assertLess(page.index('class="week-range"'), page.index('class="day-detail"'))

    def test_outtro_is_markdown_before_the_week(self):
        day = DayOverview(date(2026, 12, 7), "Montag, 7. Dezember 2026", (), ())
        overview = Overview(
            None, None, False, None, (day,),
            outtro=(
                "Weitere Einstellungen werden in "
                "[Home Assistant](http://ha.local/?a=1&b=\"2\") vorgenommen.\n"
                "<script>"
            ),
        )

        page = render_page(overview)

        self.assertIn(
            '<a href="http://ha.local/?a=1&amp;b=&quot;2&quot;" target="_top">Home Assistant</a>',
            page,
        )
        self.assertIn("&lt;script&gt;", page)
        self.assertLess(page.index("</button>"), page.index('class="outtro"'))
        self.assertLess(page.index('class="outtro"'), page.index('class="week-range"'))

    def test_ad_hoc_bookings_replace_fixed_schedules_on_the_selected_day(self):
        booking = CalendarEntry(10 * 60, 11 * 60, "Chorprobe", ("Saal",))
        ad_hoc = AdHocEntry("a" * 32, 9 * 60, 12 * 60 + 30, ("Saal", "Küche"))
        later = AdHocEntry("b" * 32, 19 * 60, 21 * 60 + 30, ("Kleiner Saal", "Küche"))
        day = DayOverview(
            date(2026, 12, 7), "Montag, 7. Dezember 2026", (booking,), (), (ad_hoc, later),
        )
        page = render_page(Overview(
            None, None, False, None, (day,),
            calendar_names=("Saal", "Kleiner Saal", "Küche"),
        ))

        self.assertNotIn("Feste Termine", page)
        self.assertNotIn("Grundtemperatur", page)
        section = page.split("<h3>Ad-hoc Buchungen</h3>", 1)[1].split("<h3>Heizpläne</h3>", 1)[0]
        self.assertIn("09:00–12:30", section)
        self.assertIn("19:00–21:30", section)
        self.assertIn('<span class="cals">Saal, Küche</span>', section)
        self.assertIn('<span class="cals">Kleiner Saal, Küche</span>', section)
        self.assertIn("Hinzufügen", section)
        self.assertIn("Bearbeiten", section)
        self.assertIn("Neue Ad-hoc Buchung", section)
        self.assertIn("Ad-hoc Buchung bearbeiten oder löschen", section)
        self.assertIn('value="Saal"', section)
        self.assertIn('value="Kleiner Saal"', section)
        self.assertIn('value="Küche"', section)
        self.assertIn(f'value="{"a" * 32}"', section)
        self.assertIn("checked", section)
        self.assertIn('<span class="cals">Saal</span>', page)


def _with_entry(overview):
    day = overview.days[0]
    titled = DayOverview(
        day=day.day,
        heading=day.heading,
        entries=(CalendarEntry(18 * 60, 20 * 60, "a<b>c", ("Raum A", "Raum B")),),
        rooms=(
            RoomTimeline("Wohnzimmer", (
                TimelineSegment(33.3333, False, "20.0°"),
                TimelineSegment(2.0, True, "Aus"),
            )),
            RoomTimeline("Küche", None),
        ),
    )
    return type(overview)(
        calendars_updated_at=overview.calendars_updated_at,
        tado_updated_at=overview.tado_updated_at,
        running=overview.running,
        last_error=overview.last_error,
        days=(titled, *overview.days[1:]),
    )


if __name__ == "__main__":
    unittest.main()
