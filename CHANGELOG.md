# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Changed

- One CI workflow for tests, HACS and hassfest, with fixed versions of its actions and test tools.

## [0.2.0] - 2026-12-14

### Added

- News: "Latest news" sensor and "News" event entity (`published`) on the account
  device, with the same stored baseline as requests (#12).
- Requests: "Open requests" sensor and "Request update" event entity (`created`,
  `status_changed`, `landlord_response`) on the account device. Seen state is stored, so
  replies during a restart are reported; a fresh install fires nothing for old
  requests (#11).
- "Account balance" sensor per contract (monetary, EUR, value as reported by the
  portal), disabled by default because it is financial data (#13).

### Changed

- Contracts and consumption are read from the portal's v3 endpoints, which its web app
  uses now; statistic IDs and entity unique IDs are unchanged (#10).

## [0.1.3] - 2026-12-14

### Fixed

- Setup with a landlord's alias link (for example `…-crmportal.aareon.com`) failed
  because its `/api` answers HTTP 500; the config flow now follows the redirect of the
  portal root to the real portal (HTTPS only) and stores that (#9).

### Changed

- The README lists the portals known to work as a table (#7, #8).

## [0.1.2] - 2026-12-14

### Fixed

- Contract numbers with `/` or `.` (LEG Wohnen) broke the statistics import; the number
  is now slugified in statistic IDs, plain numeric numbers keep their ID (#3, #6, thanks
  @s--p).
- The German contract name description showed a translation error because of angle
  brackets (#6).

### Changed

- The README points to Developer tools, Statistics to delete the old sensor
  statistics (#5).

## [0.1.1] - 2026-12-03

### Fixed

- The consumption sensors no longer have the state class `measurement`, which Home
  Assistant rejected for energy sensors with a warning on every start (#4).

### Changed

- CI uses the Node 24 releases of checkout and setup-python and runs hassfest from the
  official action (#2).

## [0.1.0] - 2026-10-21

### Added

- First release: imports the monthly Techem consumption (heating and hot water) of an
  Aareon CRM tenant portal as long-term statistics, with one sensor per service and
  contract, a "Last successful update" sensor, reauthentication, a repair issue for
  vanished contracts and redacted diagnostics (#1).

[Unreleased]: https://github.com/nofuturekid/ha-aareon-crm/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/nofuturekid/ha-aareon-crm/compare/v0.1.3...v0.2.0
[0.1.3]: https://github.com/nofuturekid/ha-aareon-crm/compare/v0.1.2...v0.1.3
[0.1.2]: https://github.com/nofuturekid/ha-aareon-crm/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/nofuturekid/ha-aareon-crm/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/nofuturekid/ha-aareon-crm/releases/tag/v0.1.0
