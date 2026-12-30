"""Measure team/game join coverage and D/ST statistical field availability."""

import argparse
import json
import math
import sys
from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict, dataclass

from fantasy_football_agent.providers.nflverse_probe import (
    TEAM_STAT_FIELDS,
    NFLverseProbeError,
    dataset_url,
    download_dataset,
    has_value,
    read_dataset_csv,
)

OPPONENT_YARD_FIELDS = frozenset({"passing_yards", "rushing_yards", "sack_yards_lost"})


@dataclass(frozen=True)
class DSTReport:
    """Aggregate team and stat coverage without revealing individual game records."""

    season: int
    response_bytes: dict[str, int]
    games: dict[str, int]
    teams: dict[str, int]
    missing_stat_columns: tuple[str, ...]
    nonmissing_stat_counts: dict[str, int]
    numeric_stat_counts: dict[str, int]


@dataclass(frozen=True)
class _ScheduledTeamGame:
    """The schedule metadata expected for one team in one game."""

    opponent: str
    week: str
    both_scores_present: bool


@dataclass(frozen=True)
class _TeamStats:
    """The observed join metadata and available numeric columns of a team row."""

    opponent: str
    week: str
    numeric_fields: frozenset[str]


def _finite_number(value: str) -> bool:
    """Recognize finite numeric data, not missing markers or nonnumeric strings."""
    if not has_value(value):
        return False
    try:
        return math.isfinite(float(value))
    except ValueError:
        return False


def _schedule_index(
    season: int, body: bytes
) -> tuple[dict[tuple[str, str], _ScheduledTeamGame], dict[str, int]]:
    """Index each valid, uniquely identified schedule game in both team directions."""
    game_counts: Counter[str] = Counter()
    games: dict[str, tuple[str, str, str, bool]] = {}
    total = invalid = 0
    with read_dataset_csv(
        "schedules", season, body, additional_required=("home_score", "away_score")
    ) as (header, rows):
        indexes = {
            field: header.index(field)
            for field in (
                "season",
                "game_id",
                "week",
                "home_team",
                "away_team",
                "home_score",
                "away_score",
            )
        }
        for row in rows:
            if row[indexes["season"]] != str(season):
                continue
            total += 1
            game = row[indexes["game_id"]].strip()
            home = row[indexes["home_team"]].strip()
            away = row[indexes["away_team"]].strip()
            if has_value(game):
                game_counts[game] += 1
            if not all(has_value(value) for value in (game, home, away)) or home == away:
                invalid += 1
                continue
            games[game] = (
                home,
                away,
                row[indexes["week"]].strip(),
                has_value(row[indexes["home_score"]]) and has_value(row[indexes["away_score"]]),
            )

    index: dict[tuple[str, str], _ScheduledTeamGame] = {}
    for game, (home, away, week, scored) in games.items():
        if game_counts[game] == 1:
            index[game, home] = _ScheduledTeamGame(away, week, scored)
            index[game, away] = _ScheduledTeamGame(home, week, scored)
    return index, {
        "schedule_rows": total,
        "schedule_rows_with_invalid_game_or_teams": invalid,
        "duplicate_schedule_game_id_rows": sum(game_counts.values()) - len(game_counts),
    }


def summarize_dst(season: int, schedules_body: bytes, stats_body: bytes) -> DSTReport:
    """Compare two team/game records per scheduled game and count usable stat fields."""
    expected, game_counts = _schedule_index(season, schedules_body)
    observed: dict[tuple[str, str], _TeamStats] = {}
    counts: Counter[tuple[str, str]] = Counter()
    nonmissing = dict.fromkeys(TEAM_STAT_FIELDS, 0)
    numeric = dict.fromkeys(TEAM_STAT_FIELDS, 0)
    stats_rows = invalid = 0
    with read_dataset_csv("team-stats", season, stats_body) as (header, rows):
        indexes = {
            field: header.index(field)
            for field in ("season", "game_id", "week", "team", "opponent_team")
        }
        stat_indexes = {field: header.index(field) for field in TEAM_STAT_FIELDS if field in header}
        missing_columns = tuple(sorted(set(TEAM_STAT_FIELDS) - stat_indexes.keys()))
        for row in rows:
            if row[indexes["season"]] != str(season):
                continue
            stats_rows += 1
            numeric_fields = set()
            for field, index in stat_indexes.items():
                if has_value(row[index]):
                    nonmissing[field] += 1
                    if _finite_number(row[index]):
                        numeric[field] += 1
                        numeric_fields.add(field)
            game, team = row[indexes["game_id"]].strip(), row[indexes["team"]].strip()
            if not has_value(game) or not has_value(team):
                invalid += 1
                continue
            key = game, team
            counts[key] += 1
            observed[key] = _TeamStats(
                row[indexes["opponent_team"]].strip(),
                row[indexes["week"]].strip(),
                frozenset(numeric_fields),
            )

    if not expected or not stats_rows:
        raise NFLverseProbeError("No valid schedule team games or team-stat rows for the season.")

    expected_keys = set(expected)
    observed_keys = set(observed)
    scored_keys = {key for key, metadata in expected.items() if metadata.both_scores_present}
    matched = expected_keys & observed_keys
    unique_matches = {key for key in matched if counts[key] == 1}
    opponent_mismatches = {
        key for key in unique_matches if expected[key].opponent != observed[key].opponent
    }
    week_mismatches = {
        key
        for key in unique_matches
        if not has_value(expected[key].week) or expected[key].week != observed[key].week
    }
    consistent = unique_matches - opponent_mismatches - week_mismatches
    paired = {key for key in consistent if (key[0], expected[key].opponent) in consistent}
    opponent_yards_available = {
        key
        for key in paired & scored_keys
        if OPPONENT_YARD_FIELDS.issubset(observed[key[0], expected[key].opponent].numeric_fields)
    }
    expected_teams = {team for _, team in expected_keys}
    observed_teams = {team for _, team in observed_keys}
    return DSTReport(
        season=season,
        response_bytes={"schedules": len(schedules_body), "team-stats": len(stats_body)},
        games={
            **game_counts,
            "schedule_games_with_unique_valid_team_pairs": len(expected_keys) // 2,
            "scored_schedule_games_with_unique_valid_team_pairs": len(scored_keys) // 2,
            "expected_scored_team_games": len(scored_keys),
            "team_stats_rows": stats_rows,
            "team_stats_rows_missing_game_or_team": invalid,
            "duplicate_team_game_rows": sum(counts.values()) - len(observed_keys),
            "distinct_team_games": len(observed_keys),
            "team_games_matching_schedule": len(matched),
            "team_games_missing_schedule": len(observed_keys - expected_keys),
            "team_games_matching_unscored_schedule": len(matched - scored_keys),
            "scored_schedule_team_games_missing_stats": len(scored_keys - observed_keys),
            "unique_matched_team_games": len(unique_matches),
            "unique_matched_team_games_with_opponent_mismatch": len(opponent_mismatches),
            "unique_matched_team_games_with_week_mismatch": len(week_mismatches),
            "team_games_with_consistent_opponent_pair": len(paired),
            "scored_team_games_with_consistent_opponent_pair": len(paired & scored_keys),
            "scored_team_games_with_opponent_yard_inputs": len(opponent_yards_available),
        },
        teams={
            "schedule_teams": len(expected_teams),
            "team_stats_teams": len(observed_teams),
            "schedule_teams_missing_stats": len(expected_teams - observed_teams),
            "stats_teams_missing_schedule": len(observed_teams - expected_teams),
        },
        missing_stat_columns=missing_columns,
        nonmissing_stat_counts=nonmissing,
        numeric_stat_counts=numeric,
    )


def probe_dst(season: int) -> DSTReport:
    """Retrieve only the schedule and selected season's public team statistics."""
    schedules = download_dataset("schedules", season)
    stats = download_dataset("team-stats", season)
    return summarize_dst(season, schedules, stats)


def main(argv: Sequence[str] | None = None) -> int:
    """Show a dry run or execute two read-only dataset retrievals."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--season", type=int, required=True)
    parser.add_argument("--execute", action="store_true", help="Retrieve two public CSVs.")
    args = parser.parse_args(argv)
    try:
        urls = (dataset_url("schedules", args.season), dataset_url("team-stats", args.season))
        if not args.execute:
            for url in urls:
                print(f"Dry run: GET {url}")
            print("No data downloaded. Use --execute to retrieve the two CSVs.")
            return 0
        report = probe_dst(args.season)
    except NFLverseProbeError as error:
        print(f"Probe failed: {error}", file=sys.stderr)
        return 1

    print(json.dumps(asdict(report), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
