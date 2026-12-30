# Contributing

Thanks for your interest in oee-monitor.

## Workflow
1. Fork and create a feature branch: `git checkout -b feat/short-description`.
2. Run `./entry.sh setup` once, then make your change.
3. Add or update tests; run `./entry.sh lint` and `./entry.sh test`.
4. Update the relevant page under `docs/` if behaviour or interfaces change.
5. Open a pull request using the template.

## Conventions
- Python 3.11+, formatted and linted with `ruff`.
- Commit messages follow [Conventional Commits](https://www.conventionalcommits.org/)
  (`feat:`, `fix:`, `docs:`, `test:`, `refactor:`, `chore:`).
- Database changes always ship with an Alembic migration.
- Architectural changes are recorded as an ADR in `docs/adr/`.
- Dependencies are declared as ranges in `requirements.in` and `requirements-dev.in`. The
  `.txt` files are generated with exact versions and hashes: run `./entry.sh lock` after
  editing an `.in` file, and `./entry.sh lock --upgrade` to move to newer releases.

## Releases

1. Set the version in `pyproject.toml` and `__init__.py`, and name the "Unreleased" section of `CHANGELOG.md` after the version, with the date.
2. Write `docs/releases/vX.Y.Z.md`: what is new, how to upgrade, known limits.
3. Start the `Release` workflow on `main` without a version. That is a rehearsal and publishes nothing.
4. Start it again with the version. The workflow pushes the image, signs its build record and leaves a draft release.
5. Read the draft and publish it. That creates the tag `vX.Y.Z`.
