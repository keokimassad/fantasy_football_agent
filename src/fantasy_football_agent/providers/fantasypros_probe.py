"""Check FantasyPros player metadata access without retaining provider data."""

import argparse
import json
import os
import sys
from collections.abc import Sequence
from contextlib import closing
from dataclasses import asdict, dataclass
from http.client import HTTPException, HTTPSConnection

API_HOST = "api.fantasypros.com"
PLAYERS_PATH = "/public/v2/json/nfl/players?external_ids=yahoo"
API_KEY_ENV = "FANTASYPROS_API_KEY"
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
EXPECTED_PLAYER_FIELDS = frozenset(
    {
        "player_id",
        "player_name",
        "position_id",
        "positions",
        "team_id",
        "yahoo_id",
        "yahoo_player_id",
        "external_ids",
        "sportsdata_player_id",
        "rank_ecr",
        "rank_adp",
        "rank_ecr_half",
    }
)


class FantasyProsProbeError(Exception):
    """Represent a probe failure with a safe, non-secret diagnostic."""


@dataclass(frozen=True)
class PlayerMetadataReport:
    """Summarize the metadata response without returning any player values."""

    http_status: int
    response_bytes: int
    reported_count: int | None
    returned_count: int
    player_id_count: int
    yahoo_id_count: int
    recognized_player_fields: tuple[str, ...]
    unrecognized_player_field_count: int
    count_comparison: str


def _has_id(value: object) -> bool:
    """Determine whether a provider identity is present."""
    if type(value) is int:
        return value > 0
    return isinstance(value, str) and bool(value.strip())


def _has_yahoo_id(player: dict[str, object]) -> bool:
    """Inspect documented-style Yahoo ID fields without exposing their values."""
    external_ids = player.get("external_ids")
    return (
        _has_id(player.get("yahoo_id"))
        or _has_id(player.get("yahoo_player_id"))
        or (isinstance(external_ids, dict) and _has_id(external_ids.get("yahoo")))
    )


def _summarize_players(body: bytes) -> PlayerMetadataReport:
    """Validate the response envelope and summarize only its structural evidence."""
    try:
        payload = json.loads(body)
    except (UnicodeError, json.JSONDecodeError):
        raise FantasyProsProbeError("Response was not valid JSON.") from None

    if not isinstance(payload, dict) or not isinstance(payload.get("players"), list):
        raise FantasyProsProbeError("Response did not contain the expected players array.")

    players = payload["players"]
    if not players or any(not isinstance(player, dict) for player in players):
        raise FantasyProsProbeError("Players array was empty or contained invalid entries.")

    fields = {key for player in players for key in player}
    raw_count = payload.get("count")
    reported_count = raw_count if type(raw_count) is int and raw_count >= 0 else None
    returned_count = len(players)
    if reported_count is None:
        comparison = "unknown"
    elif reported_count > returned_count:
        comparison = "reported_count_exceeds_returned"
    elif reported_count < returned_count:
        comparison = "reported_count_less_than_returned"
    else:
        comparison = "counts_match_completeness_unverified"

    return PlayerMetadataReport(
        http_status=200,
        response_bytes=len(body),
        reported_count=reported_count,
        returned_count=returned_count,
        player_id_count=sum(_has_id(player.get("player_id")) for player in players),
        yahoo_id_count=sum(_has_yahoo_id(player) for player in players),
        recognized_player_fields=tuple(sorted(fields & EXPECTED_PLAYER_FIELDS)),
        unrecognized_player_field_count=len(fields - EXPECTED_PLAYER_FIELDS),
        count_comparison=comparison,
    )


def probe_players(api_key: str) -> PlayerMetadataReport:
    """Make exactly one HTTPS GET request without retries or redirects."""
    if (
        not api_key
        or not api_key.isascii()
        or not all(character.isprintable() and not character.isspace() for character in api_key)
    ):
        raise FantasyProsProbeError("API key is missing or has an invalid format.")

    try:
        with closing(HTTPSConnection(API_HOST, timeout=15)) as connection:
            connection.request(
                "GET",
                PLAYERS_PATH,
                headers={"Accept": "application/json", "x-api-key": api_key},
            )
            response = connection.getresponse()
            if response.status != 200:
                raise FantasyProsProbeError(f"FantasyPros returned HTTP {response.status}.")
            body = response.read(MAX_RESPONSE_BYTES + 1)
    except (OSError, HTTPException):
        raise FantasyProsProbeError("HTTPS request failed or timed out.") from None

    if len(body) > MAX_RESPONSE_BYTES:
        raise FantasyProsProbeError("Response exceeded the probe size limit.")

    return _summarize_players(body)


def main(argv: Sequence[str] | None = None) -> int:
    """Run an explicit one-request probe or describe the harmless dry run."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true", help="Consume one API request.")
    args = parser.parse_args(argv)
    if not args.execute:
        print(f"Dry run: GET https://{API_HOST}{PLAYERS_PATH}")
        print("No request made. Use --execute to perform one request.")
        return 0

    try:
        report = probe_players(os.environ.get(API_KEY_ENV, ""))
    except FantasyProsProbeError as error:
        print(f"Probe failed: {error}", file=sys.stderr)
        return 1

    print(json.dumps(asdict(report), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
