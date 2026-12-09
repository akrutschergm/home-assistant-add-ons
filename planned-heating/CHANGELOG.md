# Changelog

## 0.7.0

2026-12-09

### Added

- Optional `outtro` in Markdown, shown after the update buttons on the sidebar page and the direct page. The week overview and the selected day follow it.
- Ad-hoc bookings with a date, a start and an end time, and one or more iCal calendars. Fixed schedules cannot be selected. An end in the past is rejected. They are stored in the data directory and heat the rooms of those calendars in addition to the calendar entries. The selected day can add, edit, and delete them, and a change updates the schedules immediately. A regular update deletes bookings from before today.

### Changed

- **Breaking:** `home_assistant_url` is removed. The Home Assistant link belongs in `outtro`.
- **Breaking:** ChurchTools resource bookings are removed. Schedules come from fixed weekly blocks and iCal calendars. Drop the `churchtools` option.
- The day view shows ad-hoc bookings instead of fixed schedules.

## 0.6.2

2026-12-06

### Added

- Optional schedule `temperature`. It replaces the cold temperature for that block, stays on the clock, and bookings still overlay the warm temperature.
- Optional `home_assistant_url`. The page links to Home Assistant when the address is set.
- Optional `intro` in Markdown, shown under the page heading. Paragraphs and links are rendered.
- Button to send the calculated schedules to tado° even when they match the cache.

### Changed

- A poll and the refresh button write a zone-day whenever the calculated schedule differs from the tado° cache.
- Both update buttons stay disabled until one minute after the last calendar update.
- The page states the polling interval above the timestamps.
- Fixed weekly schedules are listed under their own heading, separate from calendar bookings. Their name is shown once.
- The Home Assistant link is introduced by a sentence about the settings made there.

## 0.6.1

2026-12-05

### Fixed

- Week overview shows today and the next six calendar days, in one row when that window starts on Monday.

## 0.6.0

2026-12-05

### Added

- Home Assistant sidebar page shows a seven-day heating overview and the selected day's calendar entries and room timelines.
- Button on that page reloads calendars and writes tado° only when those calendars changed.

### Changed

- Update the pinned Python packages. Local setup needs Python 3.11–3.15.
- Store ChurchTools bookings in the data directory.
- Serve the web UI on port 8000 inside the add-on. The port is no longer published on the host.

### Fixed

- A schedule block rejects a temperature outside 0.0 or 5.0–25.0.

## 0.5.11

2026-12-05

### Fixed

- Pin the Home Assistant base image so the add-on builds on Supervisor 2026.04 and newer.

## 0.5.10

2026-12-05

### Fixed

- A repeated booking no longer ends a warm block before midnight.

## 0.5.9

2026-01-05

### Changed

- Round schedule begin and end times to 5 minutes.

### Fixed

- Schedule calculation for overnight events when the timezone does not match.

## 0.5.8

2026-01-01

### Added

- Config option `log_level`.

## 0.5.7

2025-12-05

### Added

- Save the tado refresh token, cached schedules, and iCal data in the persistent data folder.
- Set the cache folder by argument on installations outside Home Assistant.

## 0.5.6

2025-12-01

### Added

- Use a refresh token for the tado login.

## 0.5.5

2025-11-30

### Fixed

- tado day type.

## 0.5.4

2025-11-30

### Fixed

- Updating tado zones.

## 0.5.3

2025-11-29

### Fixed

- Convert iCal events to local time.

## 0.5.2

2025-11-29

### Changed

- Set tado schedules only when updates are available.

## 0.5.1

2025-11-29

### Fixed

- ChurchTools settings are optional again.

## 0.5.0

2025-11-29

### Added

- Fixed schedules.
- iCal support for files and URLs.

### Changed

- **Breaking:** Config elements changed.

## 0.4.4

2025-03-22

- Fixed not having integrated both fixes

## 0.4.3

2025-03-22

- Fixed another bug when getting Tado zone ids

## 0.4.2

2025-03-22

- Fixed a bug when getting Tado zone ids

## 0.4.1

2025-03-22

- Reduced multiple API calls to get Tado zones

## 0.4.0

2025-03-22

- Tado device flow now replaces username and password login procedure

## 0.3.0

2025-03-19

- Now runs as Home Assistant add-on
- Changed initialization of logging and added some logging

## 0.2.0

- Added PlannedHeatingWithTado

## 0.1.0

- Initial version
