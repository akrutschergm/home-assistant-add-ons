# Home Assistant add-ons

Repository for the **Planned Heating with Tado°** add-on. It writes tado° heating schedules from fixed weekly schedules, iCal files or URLs, and ChurchTools resource bookings.

Add this repository in Home Assistant under **Settings → Add-ons → Add-on store → ⋮ → Repositories**:

```
https://github.com/akrutschergm/planned-heating-with-tado-ha-add-on
```

The add-on lives in [`planned-heating`](planned-heating/). Configuration schema: [`planned-heating/config.yaml`](planned-heating/config.yaml). Sample config: [`planned-heating/config/sample.yaml`](planned-heating/config/sample.yaml). Changelog: [`planned-heating/CHANGELOG.md`](planned-heating/CHANGELOG.md).

Local setup needs **Python 3.11–3.14**. Python 3.15 cannot install the pinned `pydantic_core` (no wheel, and the bundled PyO3 stops at 3.14). On Windows:

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\activate
pip install -r .\planned-heating\requirements.txt
```

How to run and test it: [CONTRIBUTING.md](CONTRIBUTING.md).

Maintainer: Andreas Krutscher. License: MIT.
