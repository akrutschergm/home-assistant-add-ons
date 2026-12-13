# Add-on development

https://developers.home-assistant.io/docs/add-ons/testing/

The application source, tests, and standalone runs live in [planned-heating](https://github.com/akrutschergm/planned-heating). This repository is the Home Assistant package. `planned-heating/Dockerfile` downloads the tag `v` + `APP_VERSION` while building the image.

## Setup the environment

1. Install [VS Code](https://code.visualstudio.com/) or VS Code Insiders and the [Dev Containers](https://marketplace.visualstudio.com/items?itemName=ms-vscode-remote.remote-containers) extension.
2. Install and configure Docker. Enable the [Windows WSL2 back-end](https://aka.ms/vscode-remote/containers/docker-wsl2).

## Testing the add-on locally with the Dev Container

Push the application tag before building. The image build requests `https://github.com/akrutschergm/planned-heating/archive/refs/tags/v<APP_VERSION>.tar.gz`. A missing tag fails the build.

Open this repository in the dev container, not the application repository. The first start can take a while. Then run the task **Start Home Assistant** (Terminal → Run Task). That bootstraps Supervisor and Home Assistant.

Home Assistant is at http://localhost:7123/. Add-ons in the repository root appear in the local add-on repository.

Install **Planned heating with Tado°** from that local repository. The build installs the pinned application, then the add-on options, and starts it. The sidebar entry **Heizplan** is the ingress page. Port 8000 is not published on the host.

When this local add-on is already installed, rebuild it from the add-on page after the Dockerfile, `run.sh`, or `config.yaml` changes. The installed image does not pick up a new pin on its own. `version` in `config.yaml` only decides whether a published store offers an update.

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

When the add-on release tracks an application release, set `APP_VERSION` in the Dockerfile to that application version and use the same number in `config.yaml`. Push the application tag before publishing the add-on, so the store build can download it.
