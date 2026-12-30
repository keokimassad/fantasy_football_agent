# nflverse Defense and Special Teams Capability Probe

D/ST represents a team-level fantasy roster entity, not an individual NFL
player. This development-only diagnostic compares weekly team statistics to
the public schedule. No fantasy provider is contacted, no credential is
required, and the two selected CSVs are discarded after processing. It uses
the existing bounded HTTPS transport (release asset redirects may add GETs)
with no retries or new dependencies.

## Usage

```bash
python -m fantasy_football_agent.providers.nflverse_dst_probe --season 2026
python -m fantasy_football_agent.providers.nflverse_dst_probe --season 2026 --execute
```

The generic structural capability probe also supports `--dataset team-stats`,
but a separate download is unnecessary when running the D/ST comparison.

## Diagnostics

- **Schedule and team identities:** a valid schedule row has a nonmissing
  game ID, different nonmissing home/away team IDs, and a unique game ID.
  Generate the two expected (game ID, team) keys with reciprocal opponents.
  Count invalid/duplicate schedule rows, distinct teams in both sources,
  duplicate team/game rows, missing or unexpected keys, and week/opponent
  metadata inconsistencies. Only unique, consistent reciprocal pairs qualify
  as complete opponent pairs; duplicate schedule games are excluded from
  expected keys. A scored schedule game means both score cells are present,
  not an independently verified final result.
- **Fields:** use the documented team-stat column names for sacks,
  interceptions, opponent fumble recoveries, defensive and return touchdowns,
  safeties, blocked kicks, two-point conversion returns, QB hits, and
  opponent offensive inputs. Missing optional columns remain visible in
  the report. Nonmissing and finite numeric counts are separate, and zeros
  are valid numbers. Numeric coverage does not validate stat semantics,
  plausibility, or scoring equivalence.
- **Opponent yardage inputs:** check that each scored team game has a unique
  reciprocal opponent record with numeric passing yards, rushing yards, and
  sack yards lost. These are candidate inputs to a later yards-allowed
  metric, not a precomputed league-specific yards-allowed value.

The schedule's opponent score is a scoreboard total, not necessarily the
fantasy platform's D/ST points-allowed scoring input (for example, points
conceded by a team's own offense may be treated differently). Do not derive
Yahoo D/ST fantasy scores or opponent fantasy points allowed until the
league's exact scoring rules and the source definitions are validated.
Play-by-play data may be needed to resolve categories not expressible from
team totals. Only NFL team abbreviations are validated here; Yahoo D/ST
player keys or team aliases remain unverified until authoritative platform
data is available. Never infer Yahoo IDs from NFL abbreviations.

## Sources

- [nflreadr team-level statistics](https://nflreadr.nflverse.com/reference/load_team_stats.html).
- [nflverse team-stat dictionary](https://nflreadr.nflverse.com/articles/dictionary_team_stats.html).
- [nflverse release assets](https://github.com/nflverse/nflverse-data/releases/tag/stats_team).
- [Existing dataset capability probe and license notes](nflverse-probe.md).

Use synthetic fixtures and respect data source licenses and attribution.

## Offline tests

```bash
python -m pytest tests/unit/providers/test_nflverse_dst_probe.py
```
