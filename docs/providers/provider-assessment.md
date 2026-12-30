# In-Season Provider Assessment

**Decision date:** 2026-12-29

**Baseline:** v0.2.0 draft assistant; initial provider diagnostics at 824312b.

The in-season agent is a personal, read-only decision-support extension. The
existing draft engine and gateway remain intact. Provider capability probes
are explicit, development-only diagnostics; they are not production ingestion
adapters or a recurring polling mechanism.

## Observed capabilities and decisions

These are observations from the account entitlements and 2026 data available
during validation on December 28–29, 2026 (HST), not guaranteed future service
levels. Live datasets can change; tests use synthetic inputs.

| Source | Observed result | Decision |
| --- | --- | --- |
| [nflverse schedules and player stats](nflverse-probe.md) | 272 scheduled game IDs; 240 with both score fields and player stats; 16,606 player/game rows | Primary candidate for NFL schedule and historical statistical facts |
| [DynastyProcess ID crosswalk](nflverse-join-probe.md) | 1,012 of 1,977 season-observed players have unique bidirectional Yahoo mappings; 446 of 664 across QB/RB/WR/TE/K position groups (67.2%) | Supplemental cross-platform identity resolution; missing mappings must remain explicit |
| [nflverse team stats](nflverse-dst-probe.md) | 32 teams, 480 matched scored team/game records with reciprocal opponent pairs; all 20 selected statistical columns present and numeric | Primary candidate for team-level and D/ST analysis inputs |
| [FantasyPros](fantasypros-probe.md) | Metadata GET succeeded, but only 10 of a reported 8,564 players were returned; personal free account has a limited daily request budget | Supplemental source only; do not assume usable full rankings/projections or complete identity coverage |
| [API-Sports](apisports-probe.md) | Free status GET succeeded; 2026 NFL games GET produced a plan-classified error envelope despite HTTP 200 | Deprioritize for current-season schedules; no paid upgrade recommended |
| Yahoo Fantasy | Current authoritative live league access unavailable | Still the desired league-state authority; accept explicitly user-provided snapshots in the interim |

### Join evidence

- All 240 scored schedule game IDs matched player-stat game IDs, with no
  missing/duplicate game keys, duplicate player/game keys, or observed
  week/team mismatches among the 16,606 player-stat rows.
- The individual player crosswalk had no ambiguous bidirectional mappings
  for observed players, but 965 observed players lacked a unique Yahoo ID.
  Of the five position groups above, 3 lacked a GSIS entry and 215 had a GSIS
  entry without a Yahoo ID. No claim is made about the complete Yahoo player
  pool; a player without a season stat row is outside the denominator.
- Team statistics covered all 480 expected team/game keys for the 240
  scored schedule games. No schedule or team-stat duplicates, invalid keys,
  or week/opponent mismatches were observed. All 480 had reciprocal opponent
  records with numeric candidate yardage inputs.

A scored schedule row has both scores present; this is not an independent
guarantee of game finality. Field availability and matching identifiers do
not independently prove statistical or semantic accuracy.

## Architecture decisions for the next increment

1. Preserve source-specific adapters and keep deterministic analysis separate
   from CLI/gateway/LLM presentation. Do not rewrite the draft engine to fit
   the in-season workflow.
2. Model an NFL player's identity using GSIS when known; preserve external
   provider IDs as optional, source-qualified identities. Unknown identities
   remain unresolved rather than guessed or silently dropped. Treat D/ST as a
   distinct team-level entity, with season-aware team identity/alias handling.
   Yahoo D/ST keys remain unverified.
3. Keep NFL player positions separate from fantasy roster slot eligibility.
   FLEX, superflex, bench and IR are league-specific slots/rules rather than
   additional NFL player identities.
4. Distinguish NFL facts from league/platform state and projections. Schedule
   data and stat rows do not imply fantasy ownership, availability, injury
   eligibility, waivers, scoring rules, or latest data freshness. Retain
   source and as-of metadata; incomplete snapshots must be marked incomplete.
5. Develop a bounded local ingestion/cache design before any periodic
   retrieval. Honor entitlement, request limits, permitted use, and
   dataset-specific licensing and attribution. No raw provider records,
   account-specific credentials, or private league logs belong in Git.
   Avoid additional requests or subscriptions unless a specific gap warrants
   them and the user approves any cost.

## Scope and unresolved questions

- External integrations are read-only by standing design. Never place waiver
  claims, add/drop players, make trades, change lineups, or alter league
  settings. A proposed write capability requires separate explicit approval,
  a necessity justification, and a cost/benefit comparison with read-only
  alternatives.
- The next priority is typed in-season facts and league-state contracts,
  followed by a bounded read-only ingestion path and a first D/ST/matchup
  analysis vertical slice. Do not introduce a production data store, generic
  provider framework, or scheduling service before the first slice needs it.
- Confirm exact league-specific scoring (including D/ST points allowed and
  yards allowed), identity aliases, roster slots, waiver timing, and stale
  or incomplete data behavior before issuing actionable recommendations.
  Scoreboard points are not necessarily fantasy D/ST points allowed; event
  attribution from play-by-play may be needed.
- Availability of rankings, projections, injury/news, current fantasy
  ownership, and live league state is not established by these probes.
  Evaluate additional sources only for identified gaps.

The provider discovery phase passed 325 offline tests with 93.82% total
branch-enabled coverage, including existing draft functionality. The project
requires at least 90% coverage and the existing Ruff, strict mypy and
GIVEN/WHEN/THEN test documentation checks.
