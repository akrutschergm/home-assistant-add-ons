# Home Assistant add-ons

Repository for publishing Home Assistant add-ons.

Add this repository in Home Assistant under **Settings → Add-ons → Add-on store → ⋮ → Repositories**:

```
https://github.com/akrutschergm/planned-heating-with-tado-ha-add-on
```

## Planned Heating with Tado°

The add-on lives in [`planned-heating`](planned-heating/). It installs [planned-heating](https://github.com/akrutschergm/planned-heating) at the tag pinned by `APP_VERSION` in [`planned-heating/Dockerfile`](planned-heating/Dockerfile). Options and ingress: [`planned-heating/config.yaml`](planned-heating/config.yaml). Changelog for the update dialog: [`planned-heating/CHANGELOG.md`](planned-heating/CHANGELOG.md).

How to build it in the dev container: [CONTRIBUTING.md](CONTRIBUTING.md).

Maintainer: Andreas Krutscher. License: MIT.
