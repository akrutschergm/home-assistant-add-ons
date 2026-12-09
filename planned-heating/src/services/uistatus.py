from datetime import datetime
import json
import logging
import os
from pydantic import BaseModel, ValidationError
from services.runerror import user_facing_message
from typing import Optional


class UiStatus(BaseModel):
    calendars_updated_at: Optional[datetime] = None
    tado_updated_at: Optional[datetime] = None
    last_error: Optional[str] = None


class UiStatusStore:
    logger: logging.Logger = logging.getLogger(__name__)

    def __init__(self, data_dir: str = None) -> None:
        self.data_dir = data_dir or "./.cache"
        self.path = os.path.join(self.data_dir, "ui_status.json")
        self.status = self._load()

    def _load(self) -> UiStatus:
        try:
            with open(self.path, "r", encoding="utf-8") as stream:
                return UiStatus(**json.load(stream))
        except FileNotFoundError:
            return UiStatus()
        except (json.JSONDecodeError, ValidationError) as exc:
            self.logger.error("Could not read %s: %s", self.path, exc)
            return UiStatus()

    def save(self) -> None:
        os.makedirs(self.data_dir, exist_ok=True)
        temporary = self.path + ".tmp"
        with open(temporary, "w", encoding="utf-8") as stream:
            json.dump(self.status.model_dump(mode="json"), stream)
        os.replace(temporary, self.path)

    def record_success(self, wrote_to_tado: bool, now: datetime = None) -> None:
        moment = now or datetime.now().astimezone()
        self.status.calendars_updated_at = moment
        self.status.last_error = None
        if wrote_to_tado:
            self.status.tado_updated_at = moment
        self.save()

    def record_failure(self, error: BaseException) -> None:
        self.status.last_error = user_facing_message(error)
        self.save()
