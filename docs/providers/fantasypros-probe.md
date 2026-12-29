# FantasyPros Metadata Capability Probe

This is a development-only, read-only diagnostic. It establishes whether an authorized
FantasyPros key can retrieve NFL player metadata with Yahoo external IDs. It does not
download historical statistics, store raw data, poll the API, or run any fantasy
transactions.

## Usage

From the repository root with the project's Python 3.12 environment active:

```bash
python -m fantasy_football_agent.providers.fantasypros_probe
```

The default is a dry run. To consume one request, supply the key securely through the
local `FANTASYPROS_API_KEY` environment variable, then explicitly execute:

```bash
python -m fantasy_football_agent.providers.fantasypros_probe --execute
```

Never commit the key, paste it into a command, or share it with another party.
The probe does not print API credentials, player values, raw response bodies, or provider
error bodies. It discards the response instead of saving it. It never retries or follows
redirects, including when the server returns an authorization or rate limit error.

The request is `GET /public/v2/json/nfl/players?external_ids=yahoo` at
`https://api.fantasypros.com`. See the
[API documentation](https://api.fantasypros.com/public/v2/docs) and
[terms of use](https://api.fantasypros.com/public/v2/terms-of-use).
Account-specific request limits and response truncation still apply; matching reported and
returned counts do not establish dataset completeness. Only the provider's permitted
uses and actual account entitlements govern subsequent integrations.

## Offline tests

```bash
python -m pytest tests/unit/providers/test_fantasypros_probe.py
```

These tests use synthetic responses and make no external requests.
