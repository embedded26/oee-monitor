# Security Considerations

This service ingests and reports manufacturing production data. It is not a
control-plane component -- it never writes to a PLC or machine controller --
which substantially limits the blast radius of a compromise, but the data it
holds (production rates, downtime reasons, reject rates) is commercially
sensitive, so it is still treated as a protected asset.

## Threat model (STRIDE summary)

| Threat | Example | Mitigation |
|---|---|---|
| Spoofing | Unauthenticated client reports fake events | API key on every non-health route, constant-time compare (`hmac.compare_digest`) |
| Tampering | Modified event history to hide downtime | Events are append-only (no `PATCH`/`DELETE` on `state_events`/`count_events`); corrections are new events, not edits |
| Repudiation | Unclear who changed master data | Request log with request id, method, path, status code |
| Information disclosure | Stack traces leak internals | Generic 500 body; details only in server logs |
| Denial of service | Unbounded-range OEE/Pareto queries | Queries are indexed on `(machine_id, ts)`; a reverse proxy should still rate-limit and cap request size |
| Elevation of privilege | N/A (no write path to field equipment) | This service is a pure data sink/aggregator; it has no outbound control channel |

## Built-in controls

- Secrets only via environment; `.env` is git-ignored and generated with
  random values by `./entry.sh setup`.
- Container runs as a non-root user; minimal `python:slim` base; multi-stage
  build.
- Input validation on every request body (enum states, required reason codes,
  range-checked thresholds and cycle times, name patterns).
- SQL access only through SQLAlchemy (parameterised queries; no raw string
  interpolation).
- Dependabot updates for pip packages, GitHub Actions and base images.

- The page `/explain` holds no data. It keeps the API key in `sessionStorage`, so the key is gone when
  the tab is closed, and its content security policy allows connections to this service only.
- The sync only reads from the gateway. The simulated plant has no write function and is not published
  to the host.

## Hardening checklist for production

- [ ] Generate a long `API_KEY` (`openssl rand -hex 32`) and rotate it
      periodically.
- [ ] Terminate TLS at a reverse proxy; do not expose port 8004 directly.
- [ ] Restrict PostgreSQL to the compose network (no published port).
- [ ] If multiple plants/lines share one deployment, consider a per-line API
      key and a scoping middleware (not included by default -- a single
      shared key matches the rest of this portfolio's services).
- [ ] Enable log shipping and alert on repeated 401 responses.
- [ ] Back up the database and test restores.

## Known limitation: single shared API key

Like the sibling projects in this portfolio, authentication is a single
shared API key rather than per-user accounts or per-line scoping. This is
appropriate for a single-plant deployment behind a private network / VPN; a
multi-tenant SaaS deployment would need per-tenant keys or OAuth2/OIDC, which
is out of scope here (see [requirements.md](requirements.md#out-of-scope)).
