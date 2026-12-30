# nflverse Dataset Capability Probe

This development-only diagnostic retrieves public nflverse schedules, weekly
player statistics, and the DynastyProcess fantasy player IDs crosswalk.
No account or API key is needed. It emits structural counts only, discards
the downloaded CSV, and does not persist records or perform fantasy transactions.
GitHub release asset redirects are allowed only to approved HTTPS hosts,
with a fixed redirect and body-size limit.

## Usage

From the repository root with Python 3.12 activated, first inspect a dry run:

```bash
python -m fantasy_football_agent.providers.nflverse_probe --dataset schedules --season 2026
```

Explicitly retrieve each dataset separately:

```bash
python -m fantasy_football_agent.providers.nflverse_probe --dataset schedules --season 2026 --execute
python -m fantasy_football_agent.providers.nflverse_probe --dataset player-ids --execute
python -m fantasy_football_agent.providers.nflverse_probe --dataset player-stats --season 2026 --execute
```

The schedules CSV spans multiple seasons; the probe filters its summary to the
selected season. The ID crosswalk includes historical players, so its coverage
is not necessarily representative of an active roster. Weekly statistics
may be incomplete for the current week or subject to stat corrections.
Nonmissing and distinct ID counts do not establish that an identity join is correct.

Source documentation:

- [nflverse datasets and licenses](https://nflverse.com/data.html).
- [nflreadr schedules](https://nflreadr.nflverse.com/reference/load_schedules.html).
- [nflreadr weekly player statistics](https://nflreadr.nflverse.com/reference/load_player_stats.html).
- [DynastyProcess open data repository](https://github.com/dynastyprocess/data).
- [Fantasy player ID dictionary](https://nflreadr.nflverse.com/articles/dictionary_ff_playerids.html).

Respect source-specific licensing and attribution. Do not commit raw data
or provider response files as test fixtures; use synthetic records.

## Offline tests

```bash
python -m pytest tests/unit/providers/test_nflverse_probe.py
```
