# Changelog

All notable changes are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- `unconfirmed_run_time_s` in the OEE results: run time after the last report of a machine. A machine
  that was silent for seven of eight hours showed an availability of 100 % and nothing else.

### Changed
- Python 3.12 is the minimum now. NumPy no longer supports 3.11, and that stopped the automatic updates. The
  container image is not affected.

### Fixed
- `entry.sh` and the container start in a clone on Windows. Git changed the line endings of the scripts.

### Security
- The [OpenSSF Scorecard](https://scorecard.dev) rates the protection of this repository every week, and the README shows the result.
- The base image is pinned by its digest, so a build always starts from the same image. Dependabot updates it.

## [3.0.0] - 2026-12-30

### Added
- CI follows the simulated production line through the telemetry gateway and expects the breakdown
  to be found.
- `/metrics` in the Prometheus format, with the API key. Requests that crash are now logged and counted.
- CI scans the image for known vulnerabilities, checks the code for security mistakes and fails if test
  coverage drops. A release needs matching versions and a changelog section, and its image has a
  parts list (SBOM) and a build record.
- `./entry.sh backup` and `restore`, tested in CI. The command in the documentation could write a
  damaged file when it was run in a terminal.
- Explanations of a line's loss: `GET /lines/{id}/explanation` splits the lost parts between the causes, with a trace to the origin of a wait and a page that replays the shift.
- A certificate for each explanation, and a verifier that checks it without the engine.
- Raw signals (`POST /lines/{id}/samples`), from which state and count events are derived.
- `gateway_sync`, which copies signals from the industrial telemetry gateway.
- A simulated line with injected faults, `./entry.sh demo` and `./entry.sh factory`, and an accuracy benchmark.
- Each line has a `timezone`. Shift times, break times and `day` are local to it, including changes to and from daylight saving time. `PATCH /lines/{id}` sets it; lines without one stay on UTC.
- `SIGNAL_RETENTION_DAYS` deletes old raw signals, hourly in the sync or with `python -m oee_monitor.purge`.
- A release workflow that builds and signs everything for a version and leaves a draft, which a person reads and publishes. It can be rehearsed.
- CodeQL and a check of new dependencies on every pull request.
- Issue forms, and release notes in `docs/releases/`.

### Changed
- Containers of this project run without extra Linux rights, and their logs are limited to 50 MB each.
- `X-Request-ID` is kept only if it has at most 64 letters, digits, dots, dashes or underscores.
- The image and CI use Python 3.15.
- State and count events more than 5 minutes in the future are refused, as samples already were.
  A state from a wrong clock would hide the real ones.
- Shift and break times with an offset (`06:00+02:00`) are refused. The offset was ignored.
- Limits: `window_hours` up to one leap year, cycle times up to one day, a count up to one billion, and periods
  from 1970 on.

### Fixed
- `scripts/seed_demo.py` no longer prints the API key.
- `./entry.sh setup` repeats an installation that was interrupted, and installs new package versions after an update.
- Signals that arrive late or out of order also correct the state and count events. Before, up to half of the parts could be missing from OEE.
- Ids of raw signals are 64-bit. Signals that are sent again use up ids too, so 32 bits would have lasted about 200 days for ten lines.
- Another `API_PORT` in `.env` moved the port inside the container too, so nothing answered.
- Input that the service cannot use gets a clear 401, 413 or 422 instead of a 500: ids above 32 bits,
  text with NUL characters, NaN and infinity, API keys that are not ASCII.
- The size of a request body is limited before the key is checked.
- A database host that vanished is noticed after 15 seconds, also on an open connection.
- Null for a field of a machine that cannot be empty gave a 500 on update.
- Two evaluations at the same time could open the same finding twice, and every later one then failed.
  The same happened with a rule whose window was longer than a computer can count.
- `weekdays` with repeated days could be too long for the database.

## [0.1.0] - 2026-12-28
First tagged release.

### Changed
- Dependencies are locked with hashes, and the image is built on Python 3.13.
- CI also runs the tests and migrations on PostgreSQL, checks types and audits dependencies.
- Workflow actions are pinned to commits, and dependency updates arrive grouped.

### Fixed
- Parts made outside planned time no longer raise Performance and OEE. They are returned as `unplanned_count`.
- Periods that end in the future are cut off at the current time.
- One-off planned windows no longer make the OEE endpoint fail on SQLite, and timestamps with an offset are read correctly.
- Creation timestamps are NOT NULL in the database, as the models already declared.

### Removed
- The Dependabot auto-merge workflow, which never started and held write access.

### Security
- The service no longer starts with a missing or placeholder `API_KEY`.
