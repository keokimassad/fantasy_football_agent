# API-Sports NFL Capability Probe

This development-only diagnostic makes at most one HTTPS GET per execution and
reports entitlement, request quota, and NFL schedule field coverage without
retaining API data. It does not print the account object, API keys, raw
errors, or game records.

## Usage

From the repository root in the project's Python 3.12 environment:

```bash
python -m fantasy_football_agent.providers.apisports_probe
python -m fantasy_football_agent.providers.apisports_probe --endpoint games --season 2026
```

Both commands are dry runs. Supply an authorized API key securely through
the local `APISPORTS_API_KEY` environment variable before explicitly executing:

```bash
python -m fantasy_football_agent.providers.apisports_probe --execute
python -m fantasy_football_agent.providers.apisports_probe --endpoint games --season 2026 --execute
```

The account status request is documented as not counting against the daily quota.
The games request consumes one request and uses the documented NFL league ID (1).
Retain only the sanitized diagnostics. Do not commit credentials, raw provider data,
account information, or private logs.

Matching counts do not demonstrate completeness. Availability and plan
restrictions must be evaluated using actual account responses and provider terms.

See the [API documentation](https://api-sports.io/documentation/nfl/v1) and
[terms of service](https://api-sports.io/terms).

## Offline tests

```bash
python -m pytest tests/unit/providers/test_apisports_probe.py
```

Tests use synthetic data and mocked connections. No external calls are made.
