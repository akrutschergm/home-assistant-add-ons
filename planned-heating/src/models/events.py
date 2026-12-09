from datetime import datetime
from pydantic import BaseModel
from typing import Dict, Optional


class Event(BaseModel):
    """A calendar event that can be serialized with Pydantic.
    """
    start: datetime
    end: datetime
    name: str
    temperature: Optional[float] = None

    # todo: validate end to be > begin

    def to_string(self) -> str:
        return f'{self.start.isoformat()} - {self.end.isoformat()} {self.name}'


class CalendarEvents(BaseModel):
    """Models a PyDantic serializeable calendar with a list of events.
    """
    name: str
    events: list[Event] = []

    def to_string(self) -> str:
        return self.name + ": " + ' | '.join([e.to_string() for e in self.events]) if self.events else 'no events'


class AllCalendarEvents(BaseModel):
    """Models a PyDantic serializeable dictionary of calendar events.
    """
    events: Dict[str, CalendarEvents] = {}

    def select_events(self, names: list[str]) -> list[Event]:
        """Selects all events of a calendar given by their names.

        Args:
            names (list[str]): Names of the calendar, which events should be returned.

        Returns:
            list[Event]: Concateded list of events.
        """
        events = []
        for name in names:
            events.extend(self.events[name].events)
        return events
