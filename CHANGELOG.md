# Changelog

All notable changes are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]
### Changed
- Dependencies are locked with hashes, and the image is built on Python 3.13.
- CI also runs the tests and migrations on PostgreSQL, checks types and audits dependencies.
- Workflow actions are pinned to commits, and dependency updates arrive grouped.

### Fixed
- Creation timestamps are NOT NULL in the database, as the models already declared.

### Removed
- The Dependabot auto-merge workflow, which never started and held write access.

### Security
- The service no longer starts with a missing or placeholder `API_KEY`.

## [1.0.0] - 2026-12-01
### Added
- Initial public release.
