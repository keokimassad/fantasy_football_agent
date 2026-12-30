"""Inspect public nflverse and DynastyProcess CSV datasets without retaining them."""

import argparse
import csv
import io
import json
import sys
from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from http.client import HTTPException, HTTPSConnection
from urllib.parse import urljoin, urlsplit

RELEASE_BASE = "https://github.com/nflverse/nflverse-data/releases/download"
PLAYER_IDS_URL = (
    "https://raw.githubusercontent.com/dynastyprocess/data/master/files/db_playerids.csv"
)
ALLOWED_HOSTS = frozenset(
    {
        "github.com",
        "raw.githubusercontent.com",
        "release-assets.githubusercontent.com",
        "objects.githubusercontent.com",
        "github-releases.githubusercontent.com",
    }
)
MAX_RESPONSE_BYTES = 32 * 1024 * 1024
MAX_REDIRECTS = 3
DATASETS = ("schedules", "player-ids", "player-stats", "team-stats")
TEAM_STAT_FIELDS = (
    "def_sacks",
    "def_interceptions",
    "fumble_recovery_opp",
    "def_tds",
    "special_teams_tds",
    "def_safeties",
    "def_punt_blocks",
    "def_fg_blocks",
    "def_pat_blocks",
    "def_2pt_made",
    "def_qb_hits",
    "def_fumbles_forced",
    "passing_yards",
    "rushing_yards",
    "sack_yards_lost",
    "sacks_suffered",
    "passing_interceptions",
    "fumbles_lost_total",
    "passing_tds",
    "rushing_tds",
)
REQUIRED_FIELDS = {
    "schedules": (
        "game_id",
        "season",
        "week",
        "game_type",
        "gameday",
        "gametime",
        "home_team",
        "away_team",
    ),
    "player-ids": ("gsis_id", "yahoo_id", "fantasypros_id", "sleeper_id"),
    "player-stats": ("player_id", "game_id", "season", "week", "position", "team"),
    "team-stats": ("game_id", "season", "week", "team", "opponent_team"),
}
OPTIONAL_FIELDS = {
    "schedules": ("home_score", "away_score", "roof", "temp", "wind", "stadium"),
    "player-ids": ("name", "position", "team", "draft_year", "espn_id"),
    "player-stats": (
        "passing_yards",
        "passing_tds",
        "rushing_yards",
        "rushing_tds",
        "receiving_yards",
        "receiving_tds",
        "receptions",
        "targets",
    ),
    "team-stats": TEAM_STAT_FIELDS,
}
IDENTITY_FIELDS = {
    "schedules": ("game_id",),
    "player-ids": ("gsis_id", "yahoo_id", "fantasypros_id", "sleeper_id"),
    "player-stats": ("player_id", "game_id"),
    "team-stats": ("team", "game_id"),
}


class NFLverseProbeError(Exception):
    """Represent a retrieval or dataset validation failure without raw data."""


@dataclass(frozen=True)
class DatasetReport:
    """Summarize dataset structure and nonmissing field coverage."""

    dataset: str
    season: int | None
    response_bytes: int
    column_count: int
    total_rows: int
    selected_rows: int
    recognized_fields: tuple[str, ...]
    missing_optional_fields: tuple[str, ...]
    nonmissing_counts: dict[str, int]
    distinct_id_counts: dict[str, int]
    joint_coverage: dict[str, int]


def dataset_url(dataset: str, season: int | None) -> str:
    """Resolve a known public dataset and validate its season selector."""
    if dataset not in DATASETS:
        raise NFLverseProbeError("Unknown dataset.")
    if dataset == "player-ids":
        if season is not None:
            raise NFLverseProbeError("Player IDs are a cross-season dataset; omit --season.")
        return PLAYER_IDS_URL
    if type(season) is not int or not 1999 <= season <= 9999:
        raise NFLverseProbeError("A four-digit season from 1999 onward is required.")
    if dataset == "schedules":
        return f"{RELEASE_BASE}/schedules/games.csv"
    if dataset == "team-stats":
        return f"{RELEASE_BASE}/stats_team/stats_team_week_{season}.csv"
    return f"{RELEASE_BASE}/stats_player/stats_player_week_{season}.csv"


def _download_csv(url: str) -> bytes:
    """Retrieve an HTTPS dataset with bounded GitHub asset redirects and no retries."""
    for _ in range(MAX_REDIRECTS + 1):
        parsed = urlsplit(url)
        if parsed.scheme != "https" or parsed.netloc not in ALLOWED_HOSTS:
            raise NFLverseProbeError("Dataset URL or redirect is not an approved HTTPS host.")

        target = parsed.path + (f"?{parsed.query}" if parsed.query else "")
        try:
            with closing(HTTPSConnection(parsed.netloc, timeout=30)) as connection:
                connection.request("GET", target)
                response = connection.getresponse()
                if response.status in (301, 302, 303, 307, 308):
                    location = response.getheader("Location")
                    if not location:
                        raise NFLverseProbeError("Dataset redirect did not include a destination.")
                    url = urljoin(url, location)
                    continue
                if response.status != 200:
                    raise NFLverseProbeError(f"Dataset server returned HTTP {response.status}.")
                body = response.read(MAX_RESPONSE_BYTES + 1)
        except (OSError, HTTPException):
            raise NFLverseProbeError("Dataset HTTPS request failed or timed out.") from None

        if len(body) > MAX_RESPONSE_BYTES:
            raise NFLverseProbeError("Dataset exceeded the probe size limit.")
        return body
    raise NFLverseProbeError("Dataset exceeded the allowed number of redirects.")


def has_value(value: str) -> bool:
    """Treat blank and conventional CSV null markers as missing, but retain zero."""
    return value.strip().casefold() not in {"", "na", "n/a", "null", "nan"}


def _joint_columns(dataset: str) -> dict[str, tuple[str, ...]]:
    """Identify relevant multi-field coverage checks for each dataset."""
    if dataset == "player-ids":
        return {
            "gsis_and_yahoo": ("gsis_id", "yahoo_id"),
            "yahoo_and_fantasypros": ("yahoo_id", "fantasypros_id"),
            "gsis_and_sleeper": ("gsis_id", "sleeper_id"),
        }
    if dataset == "schedules":
        return {
            "kickoff_date_and_time": ("gameday", "gametime"),
            "both_teams": ("home_team", "away_team"),
            "both_scores": ("home_score", "away_score"),
        }
    if dataset == "team-stats":
        return {
            "team_and_game": ("team", "game_id"),
            "team_and_opponent": ("team", "opponent_team"),
        }
    return {"player_and_game": ("player_id", "game_id")}


def download_dataset(dataset: str, season: int | None) -> bytes:
    """Download one known public CSV using the bounded HTTPS transport."""
    return _download_csv(dataset_url(dataset, season))


@contextmanager
def read_dataset_csv(
    dataset: str,
    season: int | None,
    body: bytes,
    *,
    additional_required: tuple[str, ...] = (),
) -> Iterator[tuple[list[str], Iterator[list[str]]]]:
    """Yield a validated header and row iterator without retaining parsed rows."""
    dataset_url(dataset, season)
    try:
        reader = csv.reader(io.StringIO(body.decode("utf-8-sig"), newline=""), strict=True)
        header = next(reader, None)
        if not header or len(header) != len(set(header)):
            raise NFLverseProbeError("Dataset CSV header is missing or contains duplicate fields.")

        required = (*REQUIRED_FIELDS[dataset], *additional_required)
        if not set(required).issubset(header):
            raise NFLverseProbeError("Dataset is missing one or more required CSV columns.")

        def validated_rows() -> Iterator[list[str]]:
            """Reject malformed rows, including rows outside the requested season."""
            for row in reader:
                if len(row) != len(header):
                    raise NFLverseProbeError("Dataset contains a malformed CSV row.")
                yield row

        yield header, validated_rows()
    except (UnicodeError, csv.Error):
        raise NFLverseProbeError("Dataset was not a valid UTF-8 CSV.") from None


def summarize_csv(dataset: str, season: int | None, body: bytes) -> DatasetReport:
    """Validate a CSV and count selected field coverage without exposing row values."""
    with read_dataset_csv(dataset, season, body) as (header, rows):
        fields = (*REQUIRED_FIELDS[dataset], *OPTIONAL_FIELDS[dataset])
        recognized = tuple(sorted(set(fields).intersection(header)))
        missing = tuple(sorted(set(OPTIONAL_FIELDS[dataset]).difference(header)))
        indexes = {field: header.index(field) for field in recognized}
        nonmissing = dict.fromkeys(recognized, 0)
        unique: dict[str, set[str]] = {field: set() for field in IDENTITY_FIELDS[dataset]}
        groups = _joint_columns(dataset)
        joint = dict.fromkeys(groups, 0)
        total_rows = 0
        selected_rows = 0

        for row in rows:
            total_rows += 1
            if season is not None and row[indexes["season"]] != str(season):
                continue
            selected_rows += 1

            for field, index in indexes.items():
                if has_value(row[index]):
                    nonmissing[field] += 1
                    if field in unique:
                        unique[field].add(row[index].strip())
            for group, columns in groups.items():
                if all(column in indexes and has_value(row[indexes[column]]) for column in columns):
                    joint[group] += 1

    return DatasetReport(
        dataset=dataset,
        season=season,
        response_bytes=len(body),
        column_count=len(header),
        total_rows=total_rows,
        selected_rows=selected_rows,
        recognized_fields=recognized,
        missing_optional_fields=missing,
        nonmissing_counts=nonmissing,
        distinct_id_counts={field: len(values) for field, values in unique.items()},
        joint_coverage=joint,
    )


def probe_dataset(dataset: str, season: int | None) -> DatasetReport:
    """Retrieve and summarize one explicitly selected public dataset."""
    body = download_dataset(dataset, season)
    return summarize_csv(dataset, season, body)


def main(argv: Sequence[str] | None = None) -> int:
    """Display a dry run or retrieve a single explicitly selected CSV."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", choices=DATASETS, required=True)
    parser.add_argument("--season", type=int, help="Required for schedules and player stats.")
    parser.add_argument("--execute", action="store_true", help="Retrieve the public CSV.")
    args = parser.parse_args(argv)
    try:
        url = dataset_url(args.dataset, args.season)
        if not args.execute:
            print(f"Dry run: GET {url}")
            print("No data downloaded. Use --execute to retrieve the selected CSV.")
            return 0
        report = probe_dataset(args.dataset, args.season)
    except NFLverseProbeError as error:
        print(f"Probe failed: {error}", file=sys.stderr)
        return 1

    print(json.dumps(asdict(report), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
