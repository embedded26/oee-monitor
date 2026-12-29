# Changelog

All notable changes are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- Explanations of a line's loss: `GET /lines/{id}/explanation` splits the lost parts between the causes, with a trace to the origin of a wait and a page that replays the shift.
- A certificate for each explanation, and a verifier that checks it without the engine.
- Raw signals (`POST /lines/{id}/samples`), from which state and count events are derived.
- `gateway_sync`, which copies signals from the industrial telemetry gateway.
- A simulated line with injected faults, `./entry.sh demo` and `./entry.sh factory`, and an accuracy benchmark.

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
