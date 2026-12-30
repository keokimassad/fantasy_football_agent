# nflverse Cross-Dataset Join Probe

This read-only development diagnostic compares the public datasets already
validated by the [nflverse capability probe](nflverse-probe.md). It needs no
credentials, makes no fantasy-platform calls, and retains no downloaded data.
Default execution is a dry run. One explicit execution retrieves schedules,
the DynastyProcess player ID crosswalk, and the selected season's player
statistics, once each using the existing bounded HTTPS transport. Release asset
redirects may require additional GETs. There are no retries or new dependencies.

## Usage

```bash
python -m fantasy_football_agent.providers.nflverse_join_probe --season 2026
python -m fantasy_football_agent.providers.nflverse_join_probe --season 2026 --execute
```

## Interpret the aggregate diagnostics

- **Games:** compare exact schedule and stats game-ID sets, not just their
  sizes. A scored game means a schedule row with both score fields present;
  this is not an independent assertion that the game is final. Report
  missing keys, repeated schedule IDs, repeated player/game pairs, games
  absent from either relevant set, and missing or mismatched week/team
  metadata where a stats row joins exactly one schedule row. Duplicate
  counts represent extra rows beyond the first for a key.
- **Player identities:** take distinct nonmissing stats player IDs observed
  during the selected season. Compare them to the crosswalk's GSIS IDs.
  Classify each as missing GSIS, present GSIS with no Yahoo ID, ambiguous
  mapping, or a unique Yahoo mapping. A unique mapping requires exactly
  one Yahoo ID for the GSIS ID and exactly one GSIS ID for that Yahoo ID
  across the entire crosswalk, including historical entries. Identical
  repeated pairs are not ambiguous. No name matching or numeric conversion
  is attempted; IDs are opaque strings, with whitespace trimmed and
  conventional null markers ignored.
- **Positions:** count distinct players within QB, RB, WR, TE, K, OTHER and
  UNKNOWN groups using the positions in the stats source. A player can
  appear in multiple groups, so their totals need not sum to the overall
  unique player count. D/ST is a team-level concept and is not validated by
  this individual-player crosswalk. A player with no stat row is outside
  the denominator; successful matching does not establish completeness
  for Yahoo's roster or player pool.

These counts are diagnostics, not a guarantee of semantic identity accuracy,
league availability, live-data freshness or completeness. Empty selected
schedule or stats datasets and malformed CSV are rejected. Review gaps before
using a join for recommendations; do not silently drop or guess unmatched IDs.
Only aggregate JSON is emitted, with no individual records.

The source links, licensing considerations, and synthetic-fixture policy are
documented in the [capability probe](nflverse-probe.md). Do not add recurring
downloads or a persistent cache without a deliberate data-layer design.

## Offline tests

```bash
python -m pytest tests/unit/providers/test_nflverse_probe.py tests/unit/providers/test_nflverse_join_probe.py
```
