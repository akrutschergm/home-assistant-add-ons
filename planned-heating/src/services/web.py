import asyncio
from datetime import datetime, timedelta
from html import escape
import json
import logging
import math
import re

from aiohttp import web

from models.adhoc import AdHocStore, editable_calendar_names, parse_booking, valid_booking_id
from models.settings import CoreSettings
from services.activity import Activity
from services.core import Message
from services.overview import (
    WEEKDAY_SHORT,
    Overview,
    build_overview,
    day_peak,
    format_peak,
    format_polling_interval,
    format_timestamp,
    format_week_range,
    temperature_color,
)
from services.runerror import INTERNAL_MESSAGE, user_facing_message
from services.uistatus import UiStatusStore


QUEUE_KEY: web.AppKey[asyncio.Queue] = web.AppKey("queue", asyncio.Queue)
ACTIVITY_KEY: web.AppKey[Activity] = web.AppKey("activity", Activity)
STATUS_KEY: web.AppKey[UiStatusStore] = web.AppKey("status_store", UiStatusStore)
CONFIG_KEY: web.AppKey[str] = web.AppKey("config_file", str)
DATA_DIR_KEY: web.AppKey[str] = web.AppKey("data_dir", str)
UPDATE_COOLDOWN = timedelta(minutes=1)


class Service:
    logger: logging.Logger = logging.getLogger(__name__)

    def __init__(self, queue: asyncio.Queue, activity: Activity, status_store: UiStatusStore,
                 config_file: str, data_dir: str = None, port: int = 8000) -> None:
        self.queue = queue
        self.activity = activity
        self.status_store = status_store
        self.config_file = config_file
        self.data_dir = data_dir
        self.port = port

    async def run(self) -> None:
        app = create_app(self.queue, self.activity, self.status_store, self.config_file, self.data_dir)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        try:
            site = web.TCPSite(runner, "0.0.0.0", self.port)
            await site.start()
            self.logger.info("Web UI listening on 0.0.0.0:%s", self.port)
            await asyncio.Future()
        except asyncio.CancelledError:
            pass
        finally:
            await runner.cleanup()


def create_app(queue: asyncio.Queue, activity: Activity, status_store: UiStatusStore,
               config_file: str, data_dir: str = None) -> web.Application:
    app = web.Application()
    app[QUEUE_KEY] = queue
    app[ACTIVITY_KEY] = activity
    app[STATUS_KEY] = status_store
    app[CONFIG_KEY] = config_file
    app[DATA_DIR_KEY] = data_dir or "./.cache"
    app.router.add_get("/", handle_index)
    app.router.add_get("/api/overview", handle_overview)
    app.router.add_post("/api/refresh", handle_refresh)
    app.router.add_post("/api/full-refresh", handle_full_refresh)
    app.router.add_post("/api/ad-hoc-bookings", handle_create_ad_hoc)
    app.router.add_put("/api/ad-hoc-bookings/{booking_id}", handle_update_ad_hoc)
    app.router.add_delete("/api/ad-hoc-bookings/{booking_id}", handle_delete_ad_hoc)
    return app


def load_overview(app: web.Application) -> Overview:
    activity: Activity = app[ACTIVITY_KEY]
    status_store: UiStatusStore = app[STATUS_KEY]
    try:
        config = CoreSettings.load_from(app[CONFIG_KEY])
        return build_overview(config, app[DATA_DIR_KEY], status_store.status, activity.busy)
    except Exception as exc:
        logging.getLogger(__name__).exception("Could not build the web UI overview")
        return Overview(
            calendars_updated_at=status_store.status.calendars_updated_at,
            tado_updated_at=status_store.status.tado_updated_at,
            running=activity.busy,
            last_error=user_facing_message(exc),
            days=(),
        )


async def handle_index(request: web.Request) -> web.Response:
    overview = load_overview(request.app)
    ingress_path = request.headers.get("X-Ingress-Path", "")
    return web.Response(
        text=render_page(overview, ingress_path),
        content_type="text/html",
        charset="utf-8",
    )


async def handle_overview(request: web.Request) -> web.Response:
    status = request.app[STATUS_KEY].status
    return web.json_response({
        "running": request.app[ACTIVITY_KEY].busy,
        "calendars_updated_at": _iso(status.calendars_updated_at),
        "tado_updated_at": _iso(status.tado_updated_at),
        "last_error": status.last_error,
        "calendars_label": format_timestamp(status.calendars_updated_at),
        "tado_label": format_timestamp(status.tado_updated_at),
    })


def cooldown_seconds(moment: datetime | None, now: datetime | None = None) -> int:
    if moment is None:
        return 0
    now = now or datetime.now().astimezone()
    remaining = UPDATE_COOLDOWN - (now - moment.astimezone())
    if remaining.total_seconds() <= 0:
        return 0
    return math.ceil(remaining.total_seconds())


async def handle_refresh(request: web.Request) -> web.Response:
    return await _enqueue_refresh(request, full_update=False)


async def handle_full_refresh(request: web.Request) -> web.Response:
    return await _enqueue_refresh(request, full_update=True)


async def _enqueue_refresh(request: web.Request, full_update: bool) -> web.Response:
    status = request.app[STATUS_KEY].status
    remaining = cooldown_seconds(status.calendars_updated_at)
    if remaining > 0:
        return web.json_response({"started": False, "retry_after": remaining}, status=429)
    activity: Activity = request.app[ACTIVITY_KEY]
    if not activity.try_reserve_refresh():
        return web.json_response({"started": False}, status=409)
    request.app[QUEUE_KEY].put_nowait(Message(full_update=full_update, manual_refresh=True))
    logging.getLogger(__name__).info(
        "Queued a %s refresh from the web UI", "full" if full_update else "calendar")
    return web.json_response({"started": True})


def request_schedule_update(app: web.Application) -> None:
    """Queue a schedule run that reads the ad-hoc file just written.

    The update buttons wait a minute between calendar fetches. A booking
    change does not. A run that is only queued has not loaded the file yet.
    A run already inside the worker needs one follow-up.
    """
    activity: Activity = app[ACTIVITY_KEY]
    queue: asyncio.Queue = app[QUEUE_KEY]
    if activity.running:
        if not activity.refresh_queued:
            queue.put_nowait(Message(manual_refresh=True))
            activity.refresh_queued = True
        return
    if activity.try_reserve_refresh():
        queue.put_nowait(Message(manual_refresh=True))


def _known_calendar_names(app: web.Application) -> set[str]:
    config = CoreSettings.load_from(app[CONFIG_KEY])
    bookings = AdHocStore(app[DATA_DIR_KEY]).load()
    return set(editable_calendar_names(config, bookings))


async def handle_create_ad_hoc(request: web.Request) -> web.Response:
    return await _save_ad_hoc(request, None)


async def handle_update_ad_hoc(request: web.Request) -> web.Response:
    return await _save_ad_hoc(request, request.match_info["booking_id"])


async def handle_delete_ad_hoc(request: web.Request) -> web.Response:
    booking_id = request.match_info["booking_id"]
    if not valid_booking_id(booking_id):
        return _booking_not_found()
    if not AdHocStore(request.app[DATA_DIR_KEY]).delete(booking_id):
        return _booking_not_found()
    request_schedule_update(request.app)
    logging.getLogger(__name__).info("Queued a schedule update after deleting an ad-hoc booking")
    return web.json_response({"ok": True})


async def _save_ad_hoc(request: web.Request, booking_id: str | None) -> web.Response:
    if booking_id is not None and not valid_booking_id(booking_id):
        return _booking_not_found()
    try:
        payload = await request.json()
    except Exception:
        return web.json_response({"error": "Die Buchung konnte nicht gelesen werden."}, status=400)
    try:
        known = _known_calendar_names(request.app)
        booking = parse_booking(payload, known, booking_id)
    except ValueError as exc:
        return web.json_response({"error": str(exc)}, status=400)
    except Exception:
        logging.getLogger(__name__).exception("Could not read an ad-hoc booking")
        return web.json_response({"error": INTERNAL_MESSAGE}, status=500)

    store = AdHocStore(request.app[DATA_DIR_KEY])
    if booking_id is None:
        store.add(booking)
    elif not store.replace(booking):
        return _booking_not_found()
    request_schedule_update(request.app)
    logging.getLogger(__name__).info("Queued a schedule update after saving an ad-hoc booking")
    return web.json_response({"ok": True, "id": booking.id})


def _booking_not_found() -> web.Response:
    return web.json_response({"error": "Die Buchung wurde nicht gefunden."}, status=404)


def _iso(moment) -> str | None:
    if moment is None:
        return None
    return moment.isoformat()


_AD_HOC_STYLE = """
.ad-hoc-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
  margin: 0.55rem 0 0.15rem;
}
.ad-hoc-actions button {
  background: #fff;
  color: #1d4e89;
  border: 1px solid #c5d0db;
  border-radius: 0.4rem;
  padding: 0.28rem 0.7rem;
  font: inherit;
  cursor: pointer;
}
.ad-hoc-actions button:disabled { opacity: 0.55; cursor: default; }
.ad-hoc-when {
  display: flex;
  flex-wrap: wrap;
  gap: 0.75rem 1.1rem;
  align-items: center;
  margin: 0.35rem 0;
}
.ad-hoc-when input,
.ad-hoc-calendars input,
.ad-hoc-pick input { font: inherit; }
.ad-hoc-calendars {
  display: flex;
  flex-wrap: wrap;
  gap: 0.35rem 0.9rem;
  margin: 0.2rem 0 0.35rem;
}
.ad-hoc-calendars label,
.ad-hoc-pick label {
  display: inline-flex;
  gap: 0.35rem;
  align-items: center;
}
.ad-hoc-pick label { display: flex; margin: 0.2rem 0; }
"""

_AD_HOC_SCRIPT = """
document.querySelectorAll(".ad-hoc").forEach((root) => {
  const list = root.querySelector(".ad-hoc-list");
  const form = root.querySelector(".ad-hoc-form");
  const pick = root.querySelector(".ad-hoc-pick");
  const formError = form.querySelector(".ad-hoc-error");
  const formTitle = form.querySelector(".ad-hoc-form-title");

  function show(mode) {
    list.hidden = mode !== "list";
    form.hidden = mode !== "form";
    if (pick) pick.hidden = mode !== "pick";
  }

  function showFormError(message) {
    formError.textContent = message;
    formError.hidden = false;
  }

  root.querySelector(".ad-hoc-add").addEventListener("click", () => {
    form.reset();
    form.elements.id.value = "";
    formTitle.textContent = "Neue Ad-hoc Buchung";
    formError.hidden = true;
    show("form");
    form.elements.start.focus();
  });

  root.querySelectorAll(".ad-hoc-cancel").forEach((button) => {
    button.addEventListener("click", () => {
      formError.hidden = true;
      if (pick) {
        const pickError = pick.querySelector(".ad-hoc-error");
        if (pickError) pickError.hidden = true;
      }
      show("list");
    });
  });

  const editMode = root.querySelector(".ad-hoc-edit-mode");
  if (editMode && pick) {
    editMode.addEventListener("click", () => show("pick"));
    pick.addEventListener("submit", (event) => event.preventDefault());
    pick.querySelector(".ad-hoc-edit").addEventListener("click", () => {
      const selected = pick.querySelector("input[type=radio]:checked");
      if (!selected) return;
      form.reset();
      form.elements.id.value = selected.value;
      form.elements.start.value = selected.dataset.start;
      form.elements.end.value = selected.dataset.end;
      const names = JSON.parse(selected.dataset.calendars || "[]");
      form.querySelectorAll("input[name=calendar]").forEach((box) => {
        box.checked = names.indexOf(box.value) !== -1;
      });
      formTitle.textContent = "Ad-hoc Buchung bearbeiten";
      formError.hidden = true;
      show("form");
      form.elements.start.focus();
    });
    pick.querySelector(".ad-hoc-delete").addEventListener("click", async () => {
      const selected = pick.querySelector("input[type=radio]:checked");
      if (!selected) return;
      const pickError = pick.querySelector(".ad-hoc-error");
      let response;
      try {
        response = await fetch("api/ad-hoc-bookings/" + selected.value, { method: "DELETE" });
      } catch (error) {
        pickError.textContent = "Die Buchung konnte nicht gelöscht werden.";
        pickError.hidden = false;
        return;
      }
      if (!response.ok) {
        pickError.textContent = "Die Buchung konnte nicht gelöscht werden.";
        pickError.hidden = false;
        return;
      }
      location.reload();
    });
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const names = [];
    form.querySelectorAll("input[name=calendar]:checked").forEach((box) => names.push(box.value));
    const start = form.elements.start.value;
    const end = form.elements.end.value;
    if (!start || !end) {
      showFormError("Bitte eine Uhrzeit von und bis angeben.");
      return;
    }
    if (end <= start) {
      showFormError("Die Endzeit muss nach der Startzeit liegen.");
      return;
    }
    if (!names.length) {
      showFormError("Bitte mindestens einen Kalender auswählen.");
      return;
    }
    const endAt = new Date(root.dataset.date + "T" + end);
    if (Number.isNaN(endAt.getTime()) || endAt.getTime() < Date.now()) {
      showFormError("Das Ende liegt in der Vergangenheit.");
      return;
    }
    formError.hidden = true;
    const id = form.elements.id.value;
    const submit = form.querySelector("button[type=submit]");
    submit.disabled = true;
    let response;
    try {
      response = await fetch(id ? "api/ad-hoc-bookings/" + id : "api/ad-hoc-bookings", {
        method: id ? "PUT" : "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          date: root.dataset.date,
          start: start,
          end: end,
          calendar_names: names,
        }),
      });
    } catch (error) {
      submit.disabled = false;
      showFormError("Die Buchung konnte nicht gespeichert werden.");
      return;
    }
    if (!response.ok) {
      submit.disabled = false;
      let message = "Die Buchung konnte nicht gespeichert werden.";
      try {
        const data = await response.json();
        if (data.error) message = data.error;
      } catch (error) {}
      showFormError(message);
      return;
    }
    location.reload();
  });
});
"""


def render_page(overview: Overview, ingress_path: str = "", now: datetime | None = None) -> str:
    prefix = (ingress_path or "").rstrip("/")
    base = escape(f"{prefix}/" if prefix else "/", quote=True)
    running = "true" if overview.running else "false"
    cooldown = cooldown_seconds(overview.calendars_updated_at, now)
    disabled = " disabled" if overview.running or cooldown else ""
    error = ""
    if overview.last_error:
        error = f'<p class="error">Aktualisierung fehlgeschlagen: {escape(overview.last_error)}</p>'

    intro = _render_markdown_block(overview.intro, "intro")
    outtro = _render_markdown_block(overview.outtro, "outtro")
    polling = ""
    if overview.polling_minutes:
        polling = f'<p class="status">{escape(format_polling_interval(overview.polling_minutes))}</p>'
    selected = overview.days[0].day if overview.days else None
    week = _render_week(overview.days)
    days = "\n".join(
        _render_day(day, day.day == selected, overview.calendar_names) for day in overview.days
    )
    return f"""<!DOCTYPE html>
<html lang="de">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<base href="{base}">
<title>Heizplan</title>
<style>
:root {{
  color-scheme: light;
  --off: #e3eaf1;
  --off-text: #4c5d6e;
  --on-text: #fff;
  --ink: #1c2834;
  --muted: #66788a;
  --bg: #f3f6f9;
  --danger: #9d2436;
}}
* {{ box-sizing: border-box; }}
body {{
  margin: 0;
  font: 16px/1.45 system-ui, sans-serif;
  color: var(--ink);
  background: var(--bg);
}}
main {{ max-width: 42rem; margin: 0 auto; padding: 1.25rem 1rem 2.5rem; }}
h1 {{ font-size: 1.35rem; margin: 0 0 0.8rem; }}
h2 {{ font-size: 1.15rem; margin: 1.6rem 0 0.6rem; }}
h3 {{ font-size: 0.95rem; margin: 0.9rem 0 0.4rem; color: var(--muted); font-weight: 650; }}
.status {{ margin: 0.15rem 0; }}
.actions {{
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
  margin-top: 0.7rem;
}}
.actions button {{
  background: #1d4e89;
  color: #fff;
  border: 0;
  border-radius: 0.4rem;
  padding: 0.45rem 0.85rem;
  font: inherit;
  cursor: pointer;
}}
.actions button:disabled {{ opacity: 0.55; cursor: default; }}
.intro p, .outtro p {{ margin: 0.35rem 0 0.7rem; }}
.intro a, .outtro a {{ color: #1d4e89; }}
.outtro {{ margin-top: 0.75rem; }}
.week-range {{ margin: 1.3rem 0 0.7rem; font-size: 1.05rem; font-weight: 700; }}
.week-grid {{
  display: grid;
  grid-template-columns: repeat(7, 1fr);
  column-gap: 2px;
  row-gap: 0.35rem;
}}
.dow {{
  grid-row: 1;
  text-align: center;
  color: #8a8a8a;
  font-size: 0.85rem;
}}
.week-day {{
  margin: 0;
  padding: 0;
  border: 0;
  background: transparent;
  font: inherit;
  cursor: pointer;
  color: inherit;
}}
.week-day .temp {{
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 2.75rem;
  border-radius: 2px;
  font-weight: 650;
  color: #fff;
}}
.week-day.off .temp {{
  background: #d9d9d9;
  color: #5a5a5a;
  font-weight: 400;
}}
.week-day.is-selected .temp {{
  outline: 2px solid var(--ink);
  outline-offset: 1px;
}}
.error {{ color: var(--danger); margin: 0.7rem 0 0; }}
.events {{ margin: 0; padding-left: 1.15rem; }}
.events li {{ margin: 0.2rem 0; }}
.when {{ font-variant-numeric: tabular-nums; }}
.cals {{ color: var(--muted); }}
.cals::before {{ content: "("; }}
.cals::after {{ content: ")"; }}
.empty {{ margin: 0.2rem 0 0; color: var(--muted); }}
.room {{ margin: 0.85rem 0 1.1rem; }}
.room-name {{ font-weight: 700; margin: 0 0 0.35rem; }}
.bar {{
  display: flex;
  width: 100%;
  height: 1.2rem;
  border-radius: 0.25rem;
  overflow: hidden;
  background: var(--bg);
}}
.seg {{
  display: flex;
  align-items: center;
  justify-content: center;
  min-width: 0;
  height: 100%;
  overflow: hidden;
  container-type: inline-size;
  box-sizing: border-box;
}}
.seg + .seg {{ border-left: 1px solid var(--bg); }}
.seg.off {{ background: var(--off); color: var(--off-text); }}
.seg.on {{ color: var(--on-text); }}
.seg .label {{ display: none; font-size: 0.75rem; font-weight: 700; line-height: 1; white-space: nowrap; }}
.seg.off .label {{ font-weight: 400; }}
@container (min-width: 3.25rem) {{
  .seg .label {{ display: block; }}
}}
.axis {{
  display: flex;
  justify-content: space-between;
  margin-top: 0.2rem;
  color: var(--muted);
  font-size: 0.75rem;
  font-variant-numeric: tabular-nums;
}}
{_AD_HOC_STYLE}
</style>
</head>
<body data-running="{running}" data-cooldown="{cooldown}">
<main>
  <h1>Heizplan</h1>
  {intro}
  {polling}
  <p class="status">Kalender aktualisiert: <strong id="calendars">{escape(format_timestamp(overview.calendars_updated_at))}</strong></p>
  <p class="status">tado° aktualisiert: <strong id="tado">{escape(format_timestamp(overview.tado_updated_at))}</strong></p>
  <div class="actions">
    <button id="refresh" type="button"{disabled}>Jetzt aktualisieren</button>
    <button id="full-refresh" type="button"{disabled}>Vollständig aktualisieren</button>
  </div>
  {error}
  {outtro}
  {week}
  {days}
</main>
<script>
const button = document.getElementById("refresh");
const fullButton = document.getElementById("full-refresh");
const weekDays = document.querySelectorAll(".week-day");
function setButtonsDisabled(disabled) {{
  button.disabled = disabled;
  fullButton.disabled = disabled;
}}
let cooling = false;
const cooldown = Number(document.body.dataset.cooldown || "0");
if (cooldown > 0) {{
  cooling = true;
  setButtonsDisabled(true);
  setTimeout(() => {{
    cooling = false;
    if (document.body.dataset.running !== "true") setButtonsDisabled(false);
  }}, cooldown * 1000);
}}
const details = document.querySelectorAll(".day-detail");
function selectDay(iso) {{
  let found = false;
  details.forEach((section) => {{
    const match = section.dataset.date === iso;
    section.hidden = !match;
    if (match) found = true;
  }});
  if (!found) return;
  weekDays.forEach((item) => {{
    const match = item.dataset.date === iso;
    item.classList.toggle("is-selected", match);
    item.setAttribute("aria-pressed", match ? "true" : "false");
  }});
  try {{ sessionStorage.setItem("heizplan-day", iso); }} catch (error) {{}}
}}
weekDays.forEach((item) => {{
  item.addEventListener("click", () => selectDay(item.dataset.date));
}});
try {{
  const stored = sessionStorage.getItem("heizplan-day");
  if (stored) selectDay(stored);
}} catch (error) {{}}
async function poll() {{
  try {{
    const response = await fetch("api/overview");
    const data = await response.json();
    if (data.running) {{
      setButtonsDisabled(true);
      setTimeout(poll, 1000);
      return;
    }}
  }} catch (error) {{
    setTimeout(poll, 1000);
    return;
  }}
  location.reload();
}}
async function startRefresh(url) {{
  setButtonsDisabled(true);
  let response;
  try {{
    response = await fetch(url, {{ method: "POST" }});
  }} catch (error) {{
    setButtonsDisabled(cooling || document.body.dataset.running === "true");
    return;
  }}
  if (response.ok || response.status === 409) {{
    document.body.dataset.running = "true";
    poll();
    return;
  }}
  setButtonsDisabled(cooling || document.body.dataset.running === "true");
}}
button.addEventListener("click", () => startRefresh("api/refresh"));
fullButton.addEventListener("click", () => startRefresh("api/full-refresh"));
if (document.body.dataset.running === "true") {{
  setButtonsDisabled(true);
  poll();
}}
{_AD_HOC_SCRIPT}
</script>
</body>
</html>
"""


def _render_week(days) -> str:
    if not days:
        return ""
    placed = {item.day.weekday(): item for item in days}
    start = days[0].day
    next_monday = start + timedelta(days=(7 - start.weekday()) % 7)
    labels = []
    cells = []
    for index in range(7):
        item = placed.get(index)
        if item is None:
            continue
        column = index + 1
        row = 2 if next_monday == start or item.day < next_monday else 3
        labels.append(f'<span class="dow" style="grid-column:{column}">{WEEKDAY_SHORT[index]}</span>')
        peak = day_peak(item.rooms)
        selected = item.day == days[0].day
        kind = "off" if peak is None else "on"
        band = "weekend" if index >= 5 else "weekday"
        chosen = " is-selected" if selected else ""
        background = "" if peak is None else f" style=\"background:{temperature_color(peak)}\""
        cells.append(
            f'<button type="button" class="week-day {kind} {band}{chosen}" '
            f'style="grid-column:{column};grid-row:{row}" '
            f'data-date="{item.day.isoformat()}" aria-pressed="{"true" if selected else "false"}">'
            f'<span class="temp"{background}>{escape(format_peak(peak))}</span></button>'
        )
    heading = escape(format_week_range(days[0].day, days[-1].day))
    return (
        f'<section class="week"><h2 class="week-range">{heading}</h2>'
        f'<div class="week-grid">{"".join(labels)}{"".join(cells)}</div></section>'
    )


_MARKDOWN_LINK = re.compile(r"\[([^\]\n]+)\]\(([^)\s]+)\)")


def _render_markdown_block(source: str | None, css_class: str) -> str:
    paragraphs = _markdown_paragraphs(source)
    if not paragraphs:
        return ""
    return f'<div class="{css_class}">{paragraphs}</div>'


def _markdown_paragraphs(source: str | None) -> str:
    if not source or not source.strip():
        return ""
    return "".join(
        f"<p>{_render_markdown_inline(part.strip())}</p>"
        for part in re.split(r"\n\s*\n", source.strip())
        if part.strip()
    )


def _render_markdown_inline(text: str) -> str:
    pieces = []
    cursor = 0
    for match in _MARKDOWN_LINK.finditer(text):
        pieces.append(escape(text[cursor:match.start()]))
        label, url = match.group(1), match.group(2)
        if url.startswith("emailto:"):
            url = "mailto:" + url[len("emailto:"):]
        if url.startswith(("http://", "https://", "mailto:")):
            target = ' target="_top"' if url.startswith(("http://", "https://")) else ""
            pieces.append(
                f'<a href="{escape(url, quote=True)}"{target}>{escape(label)}</a>'
            )
        else:
            pieces.append(escape(match.group(0)))
        cursor = match.end()
    pieces.append(escape(text[cursor:]))
    return "".join(pieces).replace("\n", "<br>")


def _render_entries(entries, empty: str, *, show_calendars: bool = True) -> str:
    if not entries:
        return f'<p class="empty">{empty}</p>'
    items = "\n".join(
        "<li><span class=\"when\">"
        f"{escape(entry.when)}</span> {escape(entry.title)}"
        f"{_render_calendars(entry) if show_calendars else ''}</li>"
        for entry in entries
    )
    return f"<ul class=\"events\">\n{items}\n</ul>"


def _render_calendars(entry) -> str:
    if not entry.calendars:
        return ""
    return f' <span class="cals">{escape(", ".join(entry.calendars))}</span>'


def _render_day(day, selected: bool, calendar_names: tuple[str, ...] = ()) -> str:
    events = _render_entries(day.entries, "Keine Termine.")
    ad_hoc = _render_ad_hoc(day, calendar_names)
    rooms = "\n".join(_render_room(room) for room in day.rooms)
    hidden = "" if selected else " hidden"
    return f"""<section class="day-detail" data-date="{day.day.isoformat()}"{hidden}>
  <h2>{escape(day.heading)}</h2>
  <h3>Termine</h3>
  {events}
  {ad_hoc}
  <h3>Heizpläne</h3>
  {rooms}
</section>"""


def _render_ad_hoc(day, calendar_names: tuple[str, ...]) -> str:
    return (
        f'<div class="ad-hoc" data-date="{day.day.isoformat()}">'
        f"{_render_ad_hoc_list(day.ad_hoc_entries)}"
        f"{_render_ad_hoc_form(calendar_names)}"
        f"{_render_ad_hoc_pick(day.ad_hoc_entries)}"
        "</div>"
    )


def _render_ad_hoc_list(entries) -> str:
    if not entries:
        body = '<p class="empty">Keine Buchungen.</p>'
        actions = '<button type="button" class="ad-hoc-add">Hinzufügen</button>'
    else:
        items = "\n".join(
            "<li><span class=\"when\">"
            f"{escape(entry.when)}</span>{_render_calendars(entry)}</li>"
            for entry in entries
        )
        body = f'<ul class="events">\n{items}\n</ul>'
        actions = (
            '<button type="button" class="ad-hoc-add">Hinzufügen</button>'
            '<button type="button" class="ad-hoc-edit-mode">Bearbeiten</button>'
        )
    return f"""<div class="ad-hoc-list">
  <h3>Ad-hoc Buchungen</h3>
  {body}
  <div class="ad-hoc-actions">{actions}</div>
</div>"""


def _render_ad_hoc_form(calendar_names: tuple[str, ...]) -> str:
    if calendar_names:
        choices = "".join(
            "<label><input type=\"checkbox\" name=\"calendar\" "
            f'value="{escape(name, quote=True)}"> {escape(name)}</label>'
            for name in calendar_names
        )
        calendars = f'<div class="ad-hoc-calendars">{choices}</div>'
    else:
        calendars = '<p class="empty">Keine Kalender konfiguriert.</p>'
    return f"""<form class="ad-hoc-form" hidden>
  <h3 class="ad-hoc-form-title">Neue Ad-hoc Buchung</h3>
  <input type="hidden" name="id" value="">
  <p class="ad-hoc-when">
    <label>von <input type="time" name="start" required step="60"></label>
    <label>bis <input type="time" name="end" required step="60"></label>
  </p>
  {calendars}
  <p class="ad-hoc-error error" hidden></p>
  <div class="ad-hoc-actions">
    <button type="submit">Speichern</button>
    <button type="button" class="ad-hoc-cancel">Abbrechen</button>
  </div>
</form>"""


def _render_ad_hoc_pick(entries) -> str:
    if not entries:
        return ""
    options = []
    for index, entry in enumerate(entries):
        checked = " checked" if index == 0 else ""
        calendars = escape(json.dumps(list(entry.calendars), ensure_ascii=False), quote=True)
        options.append(
            "<label><input type=\"radio\" name=\"booking\" "
            f'value="{escape(entry.id, quote=True)}" '
            f'data-start="{escape(entry.start_clock, quote=True)}" '
            f'data-end="{escape(entry.end_clock, quote=True)}" '
            f'data-calendars="{calendars}"{checked}>'
            f' <span class="when">{escape(entry.when)}</span>'
            f"{_render_calendars(entry)}</label>"
        )
    return f"""<form class="ad-hoc-pick" hidden>
  <h3>Ad-hoc Buchung bearbeiten oder löschen</h3>
  {"".join(options)}
  <p class="ad-hoc-error error" hidden></p>
  <div class="ad-hoc-actions">
    <button type="button" class="ad-hoc-edit">Bearbeiten</button>
    <button type="button" class="ad-hoc-delete">Löschen</button>
    <button type="button" class="ad-hoc-cancel">Abbrechen</button>
  </div>
</form>"""


def _render_room(room) -> str:
    name = escape(room.name)
    if room.segments is None:
        body = "<p class=\"empty\">Noch kein Heizplan.</p>"
    else:
        segments = "".join(_render_segment(segment) for segment in room.segments)
        body = (
            f'<div class="bar">{segments}</div>'
            '<div class="axis"><span>0:00</span><span>8:00</span><span>16:00</span><span>24:00</span></div>'
        )
    return f'<section class="room"><p class="room-name">{name}</p>{body}</section>'


def _render_segment(segment) -> str:
    color = f" background:{segment.color};" if segment.color else ""
    return (
        f'<div class="seg {"off" if segment.off else "on"}" '
        f'style="flex: 0 0 {segment.width_percent:.4f}%; width: {segment.width_percent:.4f}%;{color}">'
        f'<span class="label">{escape(segment.label)}</span></div>'
    )
