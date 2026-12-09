class CalendarRetrievalError(Exception):
    """iCal or ChurchTools retrieval failed. The cause stays in the log."""


class TadoCommunicationError(Exception):
    """A call to the tado API failed. The cause stays in the log."""


_CONTACT = "Bitte wende dich an die Ansprechperson."
CALENDAR_MESSAGE = f"Fehler beim Abruf der Kalenderdaten. {_CONTACT}"
TADO_MESSAGE = f"Fehler bei der Kommunikation mit Tado°. {_CONTACT}"
INTERNAL_MESSAGE = f"Fehler bei der internen Verarbeitung. {_CONTACT}"


def user_facing_message(error: BaseException) -> str:
    if isinstance(error, CalendarRetrievalError):
        return CALENDAR_MESSAGE
    if isinstance(error, TadoCommunicationError):
        return TADO_MESSAGE
    return INTERNAL_MESSAGE
