import asyncio
from html import escape
import logging

from aiohttp import web

from models.settings import CoreSettings
from services.activity import Activity
from services.core import Message
from services.overview import Overview, build_overview, format_timestamp
from services.uistatus import UiStatusStore


QUEUE_KEY: web.AppKey[asyncio.Queue] = web.AppKey("queue", asyncio.Queue)
ACTIVITY_KEY: web.AppKey[Activity] = web.AppKey("activity", Activity)
STATUS_KEY: web.AppKey[UiStatusStore] = web.AppKey("status_store", UiStatusStore)
CONFIG_KEY: web.AppKey[str] = web.AppKey("config_file", str)
DATA_DIR_KEY: web.AppKey[str] = web.AppKey("data_dir", str)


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
            last_error=str(exc).strip() or exc.__class__.__name__,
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


async def handle_refresh(request: web.Request) -> web.Response:
    activity: Activity = request.app[ACTIVITY_KEY]
    if not activity.try_reserve_refresh():
        return web.json_response({"started": False}, status=409)
    request.app[QUEUE_KEY].put_nowait(Message(manual_refresh=True))
    logging.getLogger(__name__).info("Queued a calendar refresh from the web UI")
    return web.json_response({"started": True})


def _iso(moment) -> str | None:
    if moment is None:
        return None
    return moment.isoformat()


def render_page(overview: Overview, ingress_path: str = "") -> str:
    prefix = (ingress_path or "").rstrip("/")
    base = escape(f"{prefix}/" if prefix else "/", quote=True)
    running = "true" if overview.running else "false"
    disabled = " disabled" if overview.running else ""
    error = ""
    if overview.last_error:
        error = f'<p class="error">Aktualisierung fehlgeschlagen: {escape(overview.last_error)}</p>'

    days = "\n".join(_render_day(day) for day in overview.days)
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
button {{
  margin-top: 0.7rem;
  background: #1d4e89;
  color: #fff;
  border: 0;
  border-radius: 0.4rem;
  padding: 0.45rem 0.85rem;
  font: inherit;
  cursor: pointer;
}}
button:disabled {{ opacity: 0.55; cursor: default; }}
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
</style>
</head>
<body data-running="{running}">
<main>
  <h1>Heizplan</h1>
  <p class="status">Kalender aktualisiert: <strong id="calendars">{escape(format_timestamp(overview.calendars_updated_at))}</strong></p>
  <p class="status">tado° aktualisiert: <strong id="tado">{escape(format_timestamp(overview.tado_updated_at))}</strong></p>
  <button id="refresh" type="button"{disabled}>Jetzt aktualisieren</button>
  {error}
  {days}
</main>
<script>
const button = document.getElementById("refresh");
async function poll() {{
  try {{
    const response = await fetch("api/overview");
    const data = await response.json();
    if (data.running) {{
      button.disabled = true;
      setTimeout(poll, 1000);
      return;
    }}
  }} catch (error) {{
    setTimeout(poll, 1000);
    return;
  }}
  location.reload();
}}
button.addEventListener("click", async () => {{
  button.disabled = true;
  try {{
    await fetch("api/refresh", {{ method: "POST" }});
  }} catch (error) {{
    button.disabled = false;
    return;
  }}
  poll();
}});
if (document.body.dataset.running === "true") {{
  button.disabled = true;
  poll();
}}
</script>
</body>
</html>
"""


def _render_day(day) -> str:
    if day.entries:
        items = "\n".join(
            "<li><span class=\"when\">"
            f"{escape(entry.when)}</span> {escape(entry.title)} "
            f"<span class=\"cals\">{escape(', '.join(entry.calendars))}</span></li>"
            for entry in day.entries
        )
        events = f"<ul class=\"events\">\n{items}\n</ul>"
    else:
        events = "<p class=\"empty\">Keine Termine.</p>"

    rooms = "\n".join(_render_room(room) for room in day.rooms)
    return f"""<section>
  <h2>{escape(day.heading)}</h2>
  <h3>Termine</h3>
  {events}
  <h3>Heizpläne</h3>
  {rooms}
</section>"""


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
