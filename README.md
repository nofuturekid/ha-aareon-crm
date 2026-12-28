# Aareon Mieterportal for Home Assistant

Imports the monthly Techem consumption (heating and hot water, in kWh) shown in an
Aareon CRM tenant portal into Home Assistant as long-term statistics, including the
full history the portal offers (for example back to 2022). The portal's
"standardized user" comparison values are imported as well.

The only tenant-specific input is the portal URL (for example
`https://example-town-crm.aareon.com`). A link that redirects to the portal, such as the
`…-crmportal.aareon.com` login link on a landlord's website, is resolved to the portal
during setup.

Portals known to work:

| Landlord | Portal URL | Status |
| --- | --- | --- |
| WoBau Bernau | `https://wobau-bernau-crm.aareon.com` | tested by the maintainer |
| LEG Wohnen | `https://portal.leg-wohnen.de` | reported by a user ([#3](https://github.com/nofuturekid/ha-aareon-crm/issues/3)) |

**Disclaimer:** this is an unofficial, community-made integration. It is not
affiliated with, endorsed by or supported by Aareon or Techem; use it at your own risk.

## Installation

HACS: add `https://github.com/nofuturekid/ha-aareon-crm` as a custom repository
(category "Integration"), install, restart Home Assistant. Manual: copy `custom_components/aareon_crm` to
`<config>/custom_components/`.

Then add the integration under Settings, Devices & services, enter portal URL,
username and password, and pick the contracts to import (contracts with consumption
data are preselected). Contracts can be changed later in the integration options.

## What you get

Statistics (usable in the Energy dashboard as a data source or in statistics graph
cards), unit kWh, one row per month at the first hour of the month in the local time
zone, cumulative `sum`, `state` = monthly amount:

| Statistic id | Content |
| --- | --- |
| `aareon_crm:<contract number>_heating` | heating |
| `aareon_crm:<contract number>_hot_water` | hot water |
| `aareon_crm:<contract number>_heating_standardized` | heating of the portal's standardized user |
| `aareon_crm:<contract number>_hot_water_standardized` | hot water of the standardized user |

`<contract number>` is the number as a slug: characters other than letters and digits
become `_` (`1234/5678.000012.34` becomes `1234_5678_000012_34`).

Only services a contract actually has data for are created. The full history is
recomputed and re-imported on every update, so the import is idempotent.

Sensors (one device per contract, value of the last complete month, attribute `period`):
heating, hot water, and the standardized values, plus a diagnostic sensor "Last
successful update".

"Account balance" (per contract, in EUR) shows the rent account balance exactly as
shown by the portal; the integration does not interpret the sign. It is financial data,
so the sensor is disabled by default: enable it under the contract device if you want
it. Contracts for which the portal reports no balance get no such sensor.

The consumption sensors have no state class, so the recorder keeps no statistics
for them: use the statistics above for history and the Energy dashboard. Before
0.1.1 they had the state class `measurement`; their old statistics show up as
"no longer has a state class" under Developer tools, Statistics, where they can be
deleted with "Fix issue".

## Requests

The account device (the one with "Last successful update") also shows the requests and
damage reports you filed in the portal:

- Sensor "Open requests": number of requests that are not closed. A request counts as
  closed if its status id is 3 (what the portal's web app treats as closed) or its
  status label is "Closed", "Erledigt" or "Abgeschlossen" (any case); any other or
  unknown status counts as open. Attributes: `total_requests`,
  `latest_request_created`, `latest_request_subject`, `latest_landlord_response`.
- Event entity "Request update" with the event types `created` (new request),
  `status_changed` and `landlord_response` (a new reply from the landlord; your own
  replies do not count). Event data: `claim_id`, `subject`, `status` (label) and
  `time` (creation time, time of the reply, or the latest activity for a status
  change, as reported by the portal).

What was last seen is stored per account in Home Assistant's `.storage`, so a reply
that arrives while Home Assistant is restarting is still reported after the start. The
first update after installing only records the current requests; no events are fired
for old ones. Removing the integration deletes the stored data. If the portal has no
requests module or the request fails, the consumption import continues, the sensor
keeps its last value (or stays unavailable), and the failure is logged once.

Example automation that sends a notification:

```yaml
alias: Tenant portal request update
triggers:
  - trigger: state
    entity_id: event.example_town_crm_aareon_com_request_update
    not_from: unavailable
actions:
  - action: notify.notify
    data:
      title: "Tenant portal: {{ trigger.to_state.attributes.event_type }}"
      message: >-
        {{ trigger.to_state.attributes.subject }}
        ({{ trigger.to_state.attributes.status }})
```

`not_from: unavailable` keeps the automation quiet when Home Assistant starts and the
entity restores its last event.

Privacy: the request texts and the messages are never put into states, attributes,
events, the stored data or diagnostics. The subject is shown (latest request, event
data) because it is what a notification needs.

## News

The landlord's news from the portal (for example water shut-offs or construction work)
show up on the account device as well:

- Sensor "Latest news": title of the newest published item (cut to 255 characters).
  Attributes: `published` (creation date) and `url` (the item in the portal).
- Event entity "News" with the event type `published` for every item that was not
  there before. Event data: `title`, `date`, `summary` (plain text, at most 200
  characters).

Only items the portal marks as published count. Like requests, the seen items are
stored, a fresh install only records a baseline, and a failing news request does not
affect the consumption import. To get notified, use the automation above with
`event.example_town_crm_aareon_com_news` and `trigger.to_state.attributes.title` /
`summary`.

## Naming

On setup (and later in the options) you choose a device name prefix, preset from the
portal's company name (for example "Acme"), and a short name per contract, preset from
the usage category (for example "Wohnung" or "Gewerbe"). The device is called
"prefix name" and entity ids follow from it. Renaming in the options renames the
devices; existing entity ids and unique ids are not touched.

## Icon

`custom_components/aareon_crm/brand/` holds `icon.png` and `icon@2x.png`; Home Assistant
2026.10 serves brand images of custom integrations from there, so no extra step is needed
locally. The artwork (source: `assets/icon.svg`) is neutral and contains no third-party
marks. To show the icon in HACS and on brands.home-assistant.io for everybody, add the
same two files under `custom_integrations/aareon_crm/` in a pull request to
`home-assistant/brands`.

## Behaviour and limits

- Polls every 6 hours (the data changes monthly). Every update logs in freshly and logs
  out again; credentials are stored in the config entry only.
- The portal sometimes lists a month twice per service (two meter ids, identical
  values); only the first row is used.
- Rows flagged `estimated` are imported (they are the portal's own figure) and marked
  in the sensor attribute `estimated`. Rows flagged as not tracked or without an amount
  are skipped; the cumulative sum simply carries over.
- Wrong credentials start the reauthentication flow; no automatic retries, to avoid
  locking the account.
- A selected contract that disappears from the portal raises a repair issue.
- Diagnostics download contains no credentials, contract numbers, names or addresses,
  and of the requests and news only counts and status labels.

## Development

```
uv venv .venv && uv pip install -r requirements-test.txt
.venv/bin/ruff check . && .venv/bin/pytest
```

Tests use recorded, anonymised fixtures (`tests/fixtures`); the live portal is never
contacted.

## Releasing

`main` accepts only signed commits with a green `required` check; the rules shared by all
repositories are in [repo-standards](https://github.com/nofuturekid/repo-standards).

Every pull request adds its line under `## [Unreleased]` in `CHANGELOG.md`
([Keep a Changelog](https://keepachangelog.com/en/1.1.0/)). For a release, turn that
section into `## [x.y.z] - date`.

HACS installs from GitHub releases. Set `version` in `manifest.json`, merge to `main`,
then push a matching tag (`git tag -s v0.1.1 && git push origin v0.1.1`). The `release`
workflow checks that tag and manifest version agree and creates the GitHub release with
generated notes.

## License

MIT
