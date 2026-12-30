"""Measure cross-dataset NFL game and Yahoo player ID join coverage in memory."""

import argparse
import json
import sys
from collections import Counter, defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import asdict, dataclass

from fantasy_football_agent.providers.nflverse_probe import (
    NFLverseProbeError,
    dataset_url,
    download_dataset,
    has_value,
    read_dataset_csv,
)

POSITIONS = ("QB", "RB", "WR", "TE", "K", "OTHER", "UNKNOWN")
IDENTITY_STATUSES = (
    "unique_yahoo_mapping",
    "missing_crosswalk_gsis",
    "missing_yahoo_id",
    "ambiguous_yahoo_mapping",
)


@dataclass(frozen=True)
class JoinReport:
    """Report game joins and player identity coverage without exposing individual records."""

    season: int
    response_bytes: dict[str, int]
    games: dict[str, int]
    identities: dict[str, int]
    identities_by_position: dict[str, dict[str, int]]


def _selected_rows(
    dataset: str, season: int | None, body: bytes, fields: tuple[str, ...]
) -> Iterator[dict[str, str]]:
    """Select the requested fields and season, normalizing only whitespace and nulls."""
    with read_dataset_csv(dataset, season, body, additional_required=fields) as (header, rows):
        indexes = {field: header.index(field) for field in fields}
        season_index = header.index("season") if season is not None else None
        for row in rows:
            if season_index is not None and row[season_index] != str(season):
                continue
            yield {
                field: row[index].strip() if has_value(row[index]) else ""
                for field, index in indexes.items()
            }


def _identity_maps(body: bytes) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """Index distinct GSIS/Yahoo pairs in both directions over the entire crosswalk."""
    yahoo_by_gsis: dict[str, set[str]] = defaultdict(set)
    gsis_by_yahoo: dict[str, set[str]] = defaultdict(set)
    for row in _selected_rows("player-ids", None, body, ("gsis_id", "yahoo_id")):
        gsis, yahoo = row["gsis_id"], row["yahoo_id"]
        if gsis:
            matches = yahoo_by_gsis[gsis]
            if yahoo:
                matches.add(yahoo)
                gsis_by_yahoo[yahoo].add(gsis)
    return yahoo_by_gsis, gsis_by_yahoo


def _identity_status(
    player_id: str, yahoo_by_gsis: dict[str, set[str]], gsis_by_yahoo: dict[str, set[str]]
) -> str:
    """Classify an exact match conservatively, checking both mapping directions."""
    if player_id not in yahoo_by_gsis:
        return "missing_crosswalk_gsis"
    yahoo_ids = yahoo_by_gsis[player_id]
    if not yahoo_ids:
        return "missing_yahoo_id"
    if len(yahoo_ids) > 1 or len(gsis_by_yahoo[next(iter(yahoo_ids))]) > 1:
        return "ambiguous_yahoo_mapping"
    return "unique_yahoo_mapping"


def _identity_counts(player_ids: set[str], statuses: dict[str, str]) -> dict[str, int]:
    """Count mutually exclusive identity classifications for a selected group."""
    counts = dict.fromkeys(IDENTITY_STATUSES, 0)
    for player_id in player_ids:
        counts[statuses[player_id]] += 1
    return {"distinct_players": len(player_ids), **counts}


def summarize_joins(
    season: int, schedules_body: bytes, ids_body: bytes, stats_body: bytes
) -> JoinReport:
    """Compare schedule and stats game IDs and map observed players to Yahoo IDs."""
    schedule_counts: Counter[str] = Counter()
    schedule_metadata: dict[str, tuple[str, str, str]] = {}
    scored_games: set[str] = set()
    schedule_rows = 0
    for row in _selected_rows(
        "schedules",
        season,
        schedules_body,
        ("game_id", "home_score", "away_score", "week", "home_team", "away_team"),
    ):
        schedule_rows += 1
        game = row["game_id"]
        if game:
            schedule_counts[game] += 1
            schedule_metadata[game] = (row["week"], row["home_team"], row["away_team"])
            if row["home_score"] and row["away_score"]:
                scored_games.add(game)

    stats_games: set[str] = set()
    players: set[str] = set()
    by_position: dict[str, set[str]] = {position: set() for position in POSITIONS}
    player_games: set[tuple[str, str]] = set()
    stats_rows = 0
    missing_game_rows = 0
    missing_player_rows = 0
    duplicate_player_game_rows = 0
    comparable_schedule_rows = 0
    week_mismatches = 0
    team_mismatches = 0
    for row in _selected_rows(
        "player-stats", season, stats_body, ("game_id", "player_id", "position", "week", "team")
    ):
        stats_rows += 1
        game, player = row["game_id"], row["player_id"]
        if game:
            stats_games.add(game)
        else:
            missing_game_rows += 1
        if player:
            players.add(player)
            position = row["position"].upper()
            bucket = position if position in POSITIONS else ("OTHER" if position else "UNKNOWN")
            by_position[bucket].add(player)
        else:
            missing_player_rows += 1
        if game and player:
            pair = (player, game)
            if pair in player_games:
                duplicate_player_game_rows += 1
            player_games.add(pair)

        if game and schedule_counts[game] == 1:
            comparable_schedule_rows += 1
            week, home, away = schedule_metadata[game]
            if not week or not row["week"] or row["week"] != week:
                week_mismatches += 1
            if not home or not away or row["team"] not in (home, away):
                team_mismatches += 1

    if not schedule_rows or not stats_rows:
        raise NFLverseProbeError("No schedule or player-stat rows for the selected season.")

    yahoo_by_gsis, gsis_by_yahoo = _identity_maps(ids_body)
    statuses = {
        player: _identity_status(player, yahoo_by_gsis, gsis_by_yahoo) for player in players
    }
    scheduled_games = set(schedule_counts)
    return JoinReport(
        season=season,
        response_bytes={
            "schedules": len(schedules_body),
            "player-ids": len(ids_body),
            "player-stats": len(stats_body),
        },
        games={
            "schedule_rows": schedule_rows,
            "schedule_rows_missing_game_id": schedule_rows - sum(schedule_counts.values()),
            "duplicate_schedule_game_id_rows": sum(schedule_counts.values()) - len(scheduled_games),
            "scheduled_games": len(scheduled_games),
            "schedule_games_with_both_scores": len(scored_games),
            "stats_rows": stats_rows,
            "stats_rows_missing_game_id": missing_game_rows,
            "stats_rows_missing_player_id": missing_player_rows,
            "duplicate_player_game_rows": duplicate_player_game_rows,
            "stats_games": len(stats_games),
            "stats_games_matching_schedule": len(stats_games & scheduled_games),
            "stats_games_missing_schedule": len(stats_games - scheduled_games),
            "stats_games_with_schedule_but_without_both_scores": len(
                (stats_games & scheduled_games) - scored_games
            ),
            "scored_schedule_games_missing_stats": len(scored_games - stats_games),
            "stats_rows_with_unique_schedule_row": comparable_schedule_rows,
            "stats_rows_with_missing_or_mismatched_week": week_mismatches,
            "stats_rows_with_missing_or_mismatched_team": team_mismatches,
        },
        identities=_identity_counts(players, statuses),
        identities_by_position={
            position: _identity_counts(by_position[position], statuses) for position in POSITIONS
        },
    )


def probe_joins(season: int) -> JoinReport:
    """Retrieve each of the three explicitly selected public datasets once."""
    schedules = download_dataset("schedules", season)
    ids = download_dataset("player-ids", None)
    stats = download_dataset("player-stats", season)
    return summarize_joins(season, schedules, ids, stats)


def main(argv: Sequence[str] | None = None) -> int:
    """Dry-run by default or execute the three read-only dataset downloads."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--season", type=int, required=True)
    parser.add_argument("--execute", action="store_true", help="Retrieve three public CSVs.")
    args = parser.parse_args(argv)
    try:
        urls = (
            dataset_url("schedules", args.season),
            dataset_url("player-ids", None),
            dataset_url("player-stats", args.season),
        )
        if not args.execute:
            for url in urls:
                print(f"Dry run: GET {url}")
            print("No data downloaded. Use --execute to retrieve the three CSVs.")
            return 0
        report = probe_joins(args.season)
    except NFLverseProbeError as error:
        print(f"Probe failed: {error}", file=sys.stderr)
        return 1

    print(json.dumps(asdict(report), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
