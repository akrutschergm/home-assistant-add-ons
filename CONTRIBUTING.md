# AddOn development

https://developers.home-assistant.io/docs/add-ons/testing/

## Setup the environment

- Follow the instructions to download and install the [Remote Containers](https://marketplace.visualstudio.com/items?itemName=ms-vscode-remote.remote-containers) VS Code extension:

  To get started, follow these steps:

  1. Install [VS Code](https://code.visualstudio.com/) or VS Code Insiders and the [Dev Containers](https://marketplace.visualstudio.com/items?itemName=ms-vscode-remote.remote-containers) extension.

  2. Install and configure Docker for your operating system. Enable the [Windows WSL2 back-end](https://aka.ms/vscode-remote/containers/docker-wsl2).

## Testing the Add-On locally with the Dev Container

- When VS Code has opened your folder in the container (which can take some time for the first run) you'll need to run the task (Terminal -> Run Task) 'Start Home Assistant', which will bootstrap Supervisor and Home Assistant.

- You'll then be able to access the normal onboarding process via the Home Assistant instance at http://localhost:7123/.

- The add-on(s) found in your root folder will automatically be found in the Local Add-ons repository.

## Create and activate a virtual environment

Create the environment:
```
python -m venv .venv
```

If VS Code not automatically detects it:
Ctrl + Shift + P → Python: Select Interpreter → ./.venv/bin/python
Or in a new terminal type:
```
.\.venv\Scripts\activate
```

Restore libraries
```
pip install -r ./planned-heating/requirements.txt
```

## Run outside Home Assistant

`planned-heating` is a normal Python process. Home Assistant is only required for the add-on path, where `run.sh` passes `/data/options.json` and `/data`. Locally, start `planned-heating/src/main.py` with a YAML or JSON file.

Imports are top-level (`services`, `adapter`, `models`), so `planned-heating/src` has to be on `PYTHONPATH`. From the repository root, with the virtual environment active:

```powershell
New-Item -ItemType Directory -Force .cache | Out-Null
$env:PYTHONPATH = "planned-heating/src"
python planned-heating/src/main.py -c planned-heating/config/sample.yaml -d .cache --log-level INFO
```

`-d` / `--data-dir` must already exist. It holds `tado_refresh_token.json`, `tado_schedules.json`, `ical_calendar_events.json`, `churchtools_resource_events.json`, and `ui_status.json`. Without `-d`, those files go to `./.cache` under the current working directory.

- `-c` / `--config-file`: YAML (`.yaml`, `.yml`) or JSON settings. The process has no built-in config path.
- `--log-level`: `DEBUG`, `INFO`, `WARNING`, `ERROR`, or `CRITICAL`. Default is `INFO`.
- `-l` / `--log-file`: optional daily log, seven backups. The parent directory must already exist.
- `--web-port`: port of the German web UI. Default is `8000`. In Home Assistant that port is the sidebar ingress and is not published on the host. Locally the page is at `http://localhost:8000`.

Startup logs in to tado through the device flow. A pending device prints a verification URL and waits until activation finishes. The refresh token is written into the data directory. About ten seconds later the timer runs the first update. `full_update_on_first_run` defaults to `true`, so that run sends a schedule for every assignment. Later runs still call `set_schedule` for every zone-day that differs from `tado_schedules.json`. An empty cache counts as different, so the first successful run writes the live tado home either way.

`assignments.tadozone` must match the zone names of that home exactly.

## Configurations

The repository ships one runtime example, `planned-heating/config/sample.yaml`. It points at `https://example.com/ical/metering_room_bookings.ics`, leaves `churchtools` empty, and assigns the zones `Office Room` and `Meeting Room`. Copy it to an untracked file such as `planned-heating/config/home.yaml` and replace the placeholder URL, credentials, and zone names before using a real home.

`.vscode/launch.json` launches `planned-heating/src/main.py` with `-c ./planned-heating/config/home.yaml` and `-l ./.log/home.log`. Create that YAML file and the `.log` directory first. The launch configuration does not set `PYTHONPATH`; point it at `planned-heating/src`, otherwise `import services` fails. This debugger session performs the same tado login and schedule writes as the command above.

Schedule calculation without tado is the unit-test suite. It never starts `main.py` and never calls the tado API. `test_schedules.py` covers time blocks. `test_daily_schedule_from_events.py` covers `DailySchedule.from_events`. `test_main.py` contains no tests.

```powershell
python -m unittest discover -s planned-heating/tests -p "test_*.py" -v
```

The workspace settings already discover these tests with unittest.

## Version and changelog

Home Assistant offers an add-on update when `version` in `planned-heating/config.yaml` differs from the installed add-on. Bump that field for every release. The Supervisor does not read the changelog to decide that an update exists.

The same release needs a new section at the top of `planned-heating/CHANGELOG.md`. The Supervisor publishes that file from the add-on folder. The update dialog then cuts out the notes between the offered version and the installed one. Home Assistant Core matches the start of that slice with `^#* <version>` followed by a newline (`homeassistant/components/hassio/update.py`, `async_release_notes`). The heading is therefore the bare version and nothing else:

```markdown
## 0.5.9

2026-01-05

### Added

- Config option `log_level`.

### Changed

- **Breaking:** Config elements changed.

### Fixed

- Schedule calculation for overnight events when the timezone does not match.
```

Put the release date on the next line as `YYYY-MM-DD`. Newest version first. The heading version and `config.yaml` use the same number.

Under the date, group every bullet under exactly one of these headings, in this order. Leave out a heading that has no bullets.

- `### Added` — a new option or behavior.
- `### Changed` — a change to existing behavior. Start the bullet with `**Breaking:**` when an existing config or behavior is incompatible.
- `### Fixed` — a defect correction.

The bullet states the change once. It does not repeat the group name (`New:`, `Changed`, `Fixed:`). Entries before 0.5.0 stay in their original form.

These headings do not match, so the dialog falls back to the whole file:

```markdown
## [0.5.9] - 2026-01-05
## 0.5.9 (2026-01-05)
```

The [add-on presentation docs](https://developers.home-assistant.io/docs/add-ons/presentation/) point at Keep a Changelog. That site uses the bracketed heading above. This repository keeps the bare heading so the update dialog can slice one release, and keeps the date on the following line.

Dates from 0.3.0 upward come from the version-bump commits and the git tags. 0.1.0 and 0.2.0 were already listed when this repository gained the add-on, and it has no release date for them. Every newer version gets a date.