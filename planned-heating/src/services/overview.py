from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from dateutil import tz
import json
import logging
import os
from pydantic import ValidationError
from typing import Optional

from models.adhoc import AdHocBookings, AdHocStore, editable_calendar_names
from models.events import AllCalendarEvents, Event
from models.schedules import DailySchedule, end_minutes
from models.settings import CoreSettings
from models.tadoschedules import HomeSchedules
from services.uistatus import UiStatus


WEEKDAYS = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
WEEKDAY_SHORT = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]
MONTHS = [
    "Januar", "Februar", "März", "April", "Mai", "Juni",
    "Juli", "August", "September", "Oktober", "November", "Dezember",
]
MONTHS_SHORT = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"]

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CalendarEntry:
    start_minute: int
    end_minute: int
    title: str
    calendars: tuple[str, ...]

    @property
    def when(self) -> str:
        return f"{format_clock(self.start_minute)}–{format_clock(self.end_minute)}"


@dataclass(frozen=True)
class TimelineSegment:
    width_percent: float
    off: bool
    label: str
    color: Optional[str] = None
    temperature: float = 0.0


@dataclass(frozen=True)
class RoomTimeline:
    name: str
    segments: Optional[tuple[TimelineSegment, ...]]


@dataclass(frozen=True)
class AdHocEntry:
    id: str
    start_minute: int
    end_minute: int
    calendars: tuple[str, ...]

    @property
    def when(self) -> str:
        return f"{format_clock(self.start_minute)}–{format_clock(self.end_minute)}"

    @property
    def start_clock(self) -> str:
        return format_clock(self.start_minute)

    @property
    def end_clock(self) -> str:
        return format_clock(self.end_minute)


@dataclass(frozen=True)
class DayOverview:
    day: date
    heading: str
    entries: tuple[CalendarEntry, ...]
    rooms: tuple[RoomTimeline, ...]
    ad_hoc_entries: tuple[AdHocEntry, ...] = ()


@dataclass(frozen=True)
class Overview:
    calendars_updated_at: Optional[datetime]
    tado_updated_at: Optional[datetime]
    running: bool
    last_error: Optional[str]
    days: tuple[DayOverview, ...]
    polling_minutes: Optional[int] = None
    intro: Optional[str] = None
    outtro: Optional[str] = None
    calendar_names: tuple[str, ...] = ()


def format_clock(minutes: int) -> str:
    if minutes >= 24 * 60:
        return "24:00"
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def format_day_heading(day: date) -> str:
    return f"{WEEKDAYS[day.weekday()]}, {day.day}. {MONTHS[day.month - 1]} {day.year}"


def format_week_range(first: date, last: date) -> str:
    start = f"{WEEKDAYS[first.weekday()]}, {first.day}. {MONTHS[first.month - 1]}"
    end = f"{WEEKDAYS[last.weekday()]}, {last.day}. {MONTHS[last.month - 1]}"
    if first.year != last.year:
        return f"{start} {first.year} - {end} {last.year}"
    return f"{start} - {end}"


def format_peak(temperature: Optional[float]) -> str:
    if temperature is None or temperature < 5.0:
        return "Aus"
    if temperature == int(temperature):
        return f"{int(temperature)}°"
    return f"{temperature:.1f}°"


def day_peak(rooms: tuple[RoomTimeline, ...]) -> Optional[float]:
    peak = None
    for room in rooms:
        if not room.segments:
            continue
        for segment in room.segments:
            if segment.off or segment.temperature < 5.0:
                continue
            if peak is None or segment.temperature > peak:
                peak = segment.temperature
    return peak


def format_polling_interval(minutes: int) -> str:
    if minutes == 1:
        return "Eine Aktualisierung erfolgt jede Minute."
    return f"Eine Aktualisierung erfolgt alle {minutes} Minuten."


def format_timestamp(moment: Optional[datetime]) -> str:
    if moment is None:
        return "noch nie"
    local = moment.astimezone()
    return f"{local.day}. {MONTHS_SHORT[local.month - 1]} {local.year}, {local.strftime('%H:%M')}"


# Sampled from the tado swatches. Below 19 °C the scale stays turquoise to green
# and does not blend into the yellow that starts at 19 °C.
_COOL_STOPS = (
    (5.0, (0x37, 0x99, 0x8C)),
    (9.0, (0x34, 0xA9, 0x84)),
    (15.0, (0x2F, 0xBE, 0x7D)),
    (18.5, (0x2A, 0xCA, 0x79)),
)
_WARM_STOPS = (
    (19.0, (0xFF, 0xC5, 0x00)),
    (21.0, (0xFF, 0xAD, 0x00)),
    (23.0, (0xFF, 0x95, 0x00)),
    (25.0, (0xFF, 0x77, 0x00)),
)


def temperature_color(temperature: float) -> str:
    stops = _COOL_STOPS if temperature < 19.0 else _WARM_STOPS
    red, green, blue = _interpolate(stops, temperature)
    return f"#{red:02X}{green:02X}{blue:02X}"


def _interpolate(stops: tuple[tuple[float, tuple[int, int, int]], ...], temperature: float) -> tuple[int, int, int]:
    if temperature <= stops[0][0]:
        return stops[0][1]
    if temperature >= stops[-1][0]:
        return stops[-1][1]
    for (left_temp, left), (right_temp, right) in zip(stops, stops[1:]):
        if temperature <= right_temp:
            blend = (temperature - left_temp) / (right_temp - left_temp)
            return tuple(round(left[channel] + (right[channel] - left[channel]) * blend) for channel in range(3))
    return stops[-1][1]


def segments_from_schedule(schedule: DailySchedule) -> tuple[TimelineSegment, ...]:
    segments = []
    blocks = sorted(schedule.blocks.values(), key=lambda block: (block.start.hour, block.start.minute, block.start.second))
    for block in blocks:
        start_minute = block.start.hour * 60 + block.start.minute
        end_minute = end_minutes(block.end)
        if end_minute <= start_minute:
            continue
        off = block.temperature < 5.0
        label = "Aus" if off else f"{block.temperature:.1f}°"
        width = (end_minute - start_minute) / (24 * 60) * 100
        color = None if off else temperature_color(block.temperature)
        segments.append(TimelineSegment(
            width_percent=width, off=off, label=label, color=color, temperature=block.temperature))
    return tuple(segments)


def entries_for_day(sources: list[AllCalendarEvents], day: date) -> tuple[CalendarEntry, ...]:
    day_start, day_end = _day_bounds(day)
    grouped: dict[tuple, CalendarEntry] = {}
    order: list[tuple] = []

    for source in sources:
        for calendar in source.events.values():
            for event in calendar.events:
                clipped = _clip_event(event, day_start, day_end)
                if clipped is None:
                    continue
                start_minute, end_minute = clipped
                key = (event.name, start_minute, end_minute)
                existing = grouped.get(key)
                if existing is None:
                    grouped[key] = CalendarEntry(
                        start_minute=start_minute,
                        end_minute=end_minute,
                        title=event.name,
                        calendars=(calendar.name,),
                    )
                    order.append(key)
                elif calendar.name not in existing.calendars:
                    grouped[key] = CalendarEntry(
                        start_minute=existing.start_minute,
                        end_minute=existing.end_minute,
                        title=existing.title,
                        calendars=existing.calendars + (calendar.name,),
                    )

    entries = [grouped[key] for key in order]
    entries.sort(key=lambda entry: (entry.start_minute, entry.end_minute, entry.title))
    return tuple(entries)


def ad_hoc_entries_for_day(bookings: AdHocBookings, day: date) -> tuple[AdHocEntry, ...]:
    entries = [
        AdHocEntry(
            id=booking.id,
            start_minute=booking.start.hour * 60 + booking.start.minute,
            end_minute=booking.end.hour * 60 + booking.end.minute,
            calendars=tuple(booking.calendar_names),
        )
        for booking in bookings.bookings
        if booking.date == day
    ]
    entries.sort(key=lambda entry: (entry.start_minute, entry.end_minute, entry.id))
    return tuple(entries)


def build_overview(
    config: CoreSettings,
    data_dir: str,
    status: UiStatus,
    running: bool,
    today: date = None,
) -> Overview:
    today = today or datetime.now().astimezone().date()
    shown_days = tuple(today + timedelta(days=offset) for offset in range(7))
    directory = data_dir or "./.cache"

    bookings = [
        _read_events(os.path.join(directory, "ical_calendar_events.json")),
    ]
    ad_hoc = AdHocStore(directory).load()
    home = _read_home_schedules(os.path.join(directory, "tado_schedules.json"))
    days = tuple(
        DayOverview(
            day=day,
            heading=format_day_heading(day),
            entries=entries_for_day(bookings, day),
            rooms=_rooms_for_day(config, home, day),
            ad_hoc_entries=ad_hoc_entries_for_day(ad_hoc, day),
        )
        for day in shown_days
    )
    return Overview(
        calendars_updated_at=status.calendars_updated_at,
        tado_updated_at=status.tado_updated_at,
        running=running,
        last_error=status.last_error,
        days=days,
        polling_minutes=config.polling_minutes,
        intro=config.intro,
        outtro=config.outtro,
        calendar_names=editable_calendar_names(config, ad_hoc),
    )


def _rooms_for_day(config: CoreSettings, home: HomeSchedules, day: date) -> tuple[RoomTimeline, ...]:
    rooms = []
    for assignment in config.assignments:
        zone = home.schedules.get(assignment.tadozone)
        if zone is None or day.weekday() >= len(zone.daily_schedules):
            rooms.append(RoomTimeline(name=assignment.tadozone, segments=None))
            continue
        rooms.append(RoomTimeline(
            name=assignment.tadozone,
            segments=segments_from_schedule(zone.daily_schedules[day.weekday()]),
        ))
    return tuple(rooms)


def _day_bounds(day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time.min).replace(tzinfo=tz.tzlocal())
    return start, start + timedelta(days=1)


def _as_local(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        return moment.replace(tzinfo=tz.tzlocal())
    return moment.astimezone(tz.tzlocal())


def _clip_event(event: Event, day_start: datetime, day_end: datetime) -> Optional[tuple[int, int]]:
    local_start = _as_local(event.start)
    local_end = _as_local(event.end)
    if local_start >= day_end or local_end <= day_start:
        return None
    shown_start = max(local_start, day_start)
    shown_end = min(local_end, day_end)
    if shown_end <= shown_start:
        return None
    start_minute = shown_start.hour * 60 + shown_start.minute
    end_minute = 24 * 60 if shown_end >= day_end else shown_end.hour * 60 + shown_end.minute
    if end_minute <= start_minute:
        return None
    return start_minute, end_minute


def _read_events(path: str) -> AllCalendarEvents:
    return _read_model(path, AllCalendarEvents)


def _read_home_schedules(path: str) -> HomeSchedules:
    return _read_model(path, HomeSchedules)


def _read_model(path: str, model):
    try:
        with open(path, "r", encoding="utf-8") as stream:
            return model(**json.load(stream))
    except FileNotFoundError:
        return model()
    except (json.JSONDecodeError, ValidationError, TypeError) as exc:
        logger.error("Could not read %s: %s", path, exc)
        return model()
