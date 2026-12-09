from datetime import date, datetime, time
from dateutil import tz
import json
import logging
import os
from pydantic import BaseModel, ValidationError
import re
import uuid

from models.events import AllCalendarEvents, CalendarEvents, Event
from models.settings import CoreSettings


logger = logging.getLogger(__name__)

FILENAME = "ad_hoc_bookings.json"
_BOOKING_ID = re.compile(r"^[0-9a-f]{32}$")


class AdHocBooking(BaseModel):
    """One extra booking for a single day, assigned to one or more calendars."""

    id: str
    date: date
    start: time
    end: time
    calendar_names: list[str]


class AdHocBookings(BaseModel):
    bookings: list[AdHocBooking] = []

    def apply_to(self, all_events: AllCalendarEvents, first: date, last: date) -> None:
        """Add bookings in the work window to each named calendar.

        Rooms heat a calendar's own entries and these bookings together.
        A booking outside the window stays in the file and is skipped here.
        """
        applied = 0
        for booking in self.bookings:
            if booking.date < first or booking.date > last or booking.end <= booking.start:
                continue
            event = Event(
                start=datetime.combine(booking.date, booking.start).replace(tzinfo=tz.tzlocal()),
                end=datetime.combine(booking.date, booking.end).replace(tzinfo=tz.tzlocal()),
                name="Ad-hoc",
            )
            names = [name for name in dict.fromkeys(booking.calendar_names) if name]
            if not names:
                continue
            for name in names:
                calendar = all_events.events.get(name)
                if calendar is None:
                    calendar = CalendarEvents(name=name, events=[])
                    all_events.events[name] = calendar
                calendar.events.append(event.model_copy())
            applied += 1
        if applied:
            logger.debug("Applied %s ad-hoc booking(s)", applied)


class AdHocStore:
    """JSON file of ad-hoc bookings in the data directory."""

    def __init__(self, data_dir: str = None) -> None:
        self.data_dir = data_dir or "./.cache"
        self.path = os.path.join(self.data_dir, FILENAME)

    def load(self) -> AdHocBookings:
        try:
            with open(self.path, "r", encoding="utf-8") as stream:
                return AdHocBookings(**json.load(stream))
        except FileNotFoundError:
            return AdHocBookings()
        except (json.JSONDecodeError, ValidationError, TypeError) as exc:
            logger.error("Could not read %s: %s", self.path, exc)
            return AdHocBookings()

    def save(self, bookings: AdHocBookings) -> None:
        os.makedirs(self.data_dir, exist_ok=True)
        bookings.bookings = sorted(
            bookings.bookings,
            key=lambda booking: (booking.date, booking.start, booking.end, booking.id),
        )
        temporary = self.path + ".tmp"
        with open(temporary, "w", encoding="utf-8") as stream:
            json.dump(bookings.model_dump(mode="json"), stream, ensure_ascii=False)
            stream.write("\n")
        os.replace(temporary, self.path)

    def add(self, booking: AdHocBooking) -> None:
        current = self.load()
        current.bookings.append(booking)
        self.save(current)

    def replace(self, booking: AdHocBooking) -> bool:
        current = self.load()
        for index, existing in enumerate(current.bookings):
            if existing.id == booking.id:
                current.bookings[index] = booking
                self.save(current)
                return True
        return False

    def delete(self, booking_id: str) -> bool:
        current = self.load()
        remaining = [booking for booking in current.bookings if booking.id != booking_id]
        if len(remaining) == len(current.bookings):
            return False
        current.bookings = remaining
        self.save(current)
        return True

    def delete_before(self, day: date) -> int:
        """Remove bookings from before this day. Yesterday is one day behind today."""
        current = self.load()
        remaining = [booking for booking in current.bookings if booking.date >= day]
        removed = len(current.bookings) - len(remaining)
        if not removed:
            return 0
        current.bookings = remaining
        self.save(current)
        logger.info("Removed %s ad-hoc booking(s) from before %s", removed, day.isoformat())
        return removed


def ical_calendar_names(config: CoreSettings) -> tuple[str, ...]:
    """iCal calendar names in config order. Fixed schedules are not calendars here."""
    names: list[str] = []
    seen: set[str] = set()
    for calendar in config.ical_calendars or []:
        if calendar.name not in seen:
            seen.add(calendar.name)
            names.append(calendar.name)
    return tuple(names)


def editable_calendar_names(config: CoreSettings, bookings: AdHocBookings) -> tuple[str, ...]:
    """iCal calendars, plus stored names that are not fixed schedules."""
    names = list(ical_calendar_names(config))
    seen = set(names)
    fixed = {schedule.name for schedule in config.schedules or []}
    for booking in bookings.bookings:
        for name in booking.calendar_names:
            if name and name not in seen and name not in fixed:
                seen.add(name)
                names.append(name)
    return tuple(names)


def valid_booking_id(booking_id: str) -> bool:
    return bool(_BOOKING_ID.match(booking_id or ""))


def parse_booking(payload: object, known_names: set[str], booking_id: str | None = None,
                  now: datetime | None = None) -> AdHocBooking:
    """Build a booking from the day-view form. Raises ValueError with a German sentence."""
    if not isinstance(payload, dict):
        raise ValueError("Die Buchung konnte nicht gelesen werden.")
    try:
        day = date.fromisoformat(str(payload.get("date", "")))
        start = _parse_clock(payload.get("start"))
        end = _parse_clock(payload.get("end"))
    except (TypeError, ValueError):
        raise ValueError("Bitte Datum und Uhrzeiten prüfen.") from None
    if end <= start:
        raise ValueError("Die Endzeit muss nach der Startzeit liegen.")
    moment = now or datetime.now().astimezone()
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=tz.tzlocal())
    else:
        moment = moment.astimezone()
    if datetime.combine(day, end).replace(tzinfo=tz.tzlocal()) < moment:
        raise ValueError("Das Ende liegt in der Vergangenheit.")
    names = payload.get("calendar_names")
    if not isinstance(names, list) or not names:
        raise ValueError("Bitte mindestens einen Kalender auswählen.")
    cleaned: list[str] = []
    for name in names:
        if not isinstance(name, str) or name not in known_names:
            raise ValueError("Bitte nur vorhandene Kalender auswählen.")
        if name not in cleaned:
            cleaned.append(name)
    if booking_id is None:
        booking_id = uuid.uuid4().hex
    elif not valid_booking_id(booking_id):
        raise ValueError("Die Buchung wurde nicht gefunden.")
    return AdHocBooking(
        id=booking_id,
        date=day,
        start=start,
        end=end,
        calendar_names=cleaned,
    )


def _parse_clock(value: object) -> time:
    if not isinstance(value, str) or not value:
        raise ValueError
    parsed = time.fromisoformat(value)
    return parsed.replace(second=0, microsecond=0)
