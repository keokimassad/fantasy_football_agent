"""Check API-Sports NFL access with one read-only request per execution."""

import argparse
import json
import os
import sys
from collections.abc import Sequence
from contextlib import closing
from dataclasses import asdict, dataclass
from http.client import HTTPException, HTTPSConnection

API_HOST = "v1.american-football.api-sports.io"
API_KEY_ENV = "APISPORTS_API_KEY"
NFL_LEAGUE_ID = 1
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
ALLOWED_ERROR_FIELDS = frozenset(
    {
        "access",
        "date",
        "endpoint",
        "key",
        "league",
        "parameter",
        "plan",
        "rateLimit",
        "requests",
        "season",
        "subscription",
        "team",
        "timezone",
        "token",
    }
)


class APISportsProbeError(Exception):
    """Represent a safe diagnostic without response or credential details."""


@dataclass(frozen=True)
class QuotaHeaders:
    """Record numeric rate-limit headers when the provider supplies them."""

    daily_limit: int | None
    daily_remaining: int | None
    minute_limit: int | None
    minute_remaining: int | None


@dataclass(frozen=True)
class AccountReport:
    """Summarize entitlement without including account details."""

    http_status: int
    quota: QuotaHeaders
    subscription_active: bool | None
    plan: str | None
    requests_current: int | None
    requests_limit_day: int | None


@dataclass(frozen=True)
class GameReport:
    """Summarize schedule coverage without returning game records."""

    http_status: int
    quota: QuotaHeaders
    season: int
    reported_count: int | None
    returned_count: int
    game_id_count: int
    kickoff_timestamp_count: int
    game_status_count: int
    both_team_ids_count: int
    both_score_fields_count: int
    count_comparison: str


def _as_mapping(value: object) -> dict[str, object]:
    """Return a JSON mapping or an empty mapping for an unexpected value."""
    return value if isinstance(value, dict) else {}


def _as_count(value: object) -> int | None:
    """Accept nonnegative numeric counts without interpreting booleans as integers."""
    if type(value) is int and value >= 0:
        return value
    return None


def _header_count(value: str | None) -> int | None:
    """Parse a bounded decimal header without echoing unexpected contents."""
    if value is not None and value.isascii() and value.isdecimal() and len(value) <= 10:
        return int(value)
    return None


def _has_id(value: object) -> bool:
    """Recognize a present positive numeric provider identity."""
    return type(value) is int and value > 0


def _error_summary(errors: object) -> str:
    """Report only recognized error fields and the number of unclassified entries."""
    if isinstance(errors, dict):
        fields = sorted(key for key in errors if key in ALLOWED_ERROR_FIELDS)
        unclassified = len(errors) - len(fields)
    else:
        fields = []
        unclassified = len(errors) if isinstance(errors, list) else 0
    field_summary = ", ".join(fields) if fields else "none"
    return (
        f"API-Sports returned an error envelope (HTTP 200; recognized fields: {field_summary}; "
        f"unclassified entries: {unclassified})."
    )


def _request(api_key: str, path: str) -> tuple[dict[str, object], QuotaHeaders]:
    """Send a single HTTPS GET, reject HTTP and API-envelope errors, and discard the body."""
    if (
        not api_key
        or not api_key.isascii()
        or not all(character.isprintable() and not character.isspace() for character in api_key)
    ):
        raise APISportsProbeError("API key is missing or has an invalid format.")

    try:
        with closing(HTTPSConnection(API_HOST, timeout=15)) as connection:
            connection.request("GET", path, headers={"x-apisports-key": api_key})
            response = connection.getresponse()
            if response.status != 200:
                raise APISportsProbeError(f"API-Sports returned HTTP {response.status}.")
            quota = QuotaHeaders(
                daily_limit=_header_count(response.getheader("x-ratelimit-requests-limit")),
                daily_remaining=_header_count(response.getheader("x-ratelimit-requests-remaining")),
                minute_limit=_header_count(response.getheader("x-ratelimit-limit")),
                minute_remaining=_header_count(response.getheader("x-ratelimit-remaining")),
            )
            body = response.read(MAX_RESPONSE_BYTES + 1)
    except (OSError, HTTPException):
        raise APISportsProbeError("HTTPS request failed or timed out.") from None

    if len(body) > MAX_RESPONSE_BYTES:
        raise APISportsProbeError("Response exceeded the probe size limit.")

    try:
        payload = json.loads(body)
    except (UnicodeError, json.JSONDecodeError):
        raise APISportsProbeError("Response was not valid JSON.") from None

    if not isinstance(payload, dict) or not isinstance(payload.get("errors"), (list, dict)):
        raise APISportsProbeError("Response did not contain the expected API envelope.")
    if payload["errors"]:
        raise APISportsProbeError(_error_summary(payload["errors"]))
    if payload.get("get") != path.split("?", 1)[0].lstrip("/"):
        raise APISportsProbeError("API response did not match the requested endpoint.")
    return payload, quota


def probe_status(api_key: str) -> AccountReport:
    """Verify account access and report quota and subscription metadata only."""
    payload, quota = _request(api_key, "/status")
    response = _as_mapping(payload.get("response"))
    subscription = _as_mapping(response.get("subscription"))
    requests = _as_mapping(response.get("requests"))
    if not subscription or not requests:
        raise APISportsProbeError("Status response did not include subscription and request data.")

    plan = subscription.get("plan")
    active = subscription.get("active")
    return AccountReport(
        http_status=200,
        quota=quota,
        subscription_active=active if isinstance(active, bool) else None,
        plan=plan if isinstance(plan, str) and plan in {"Free", "Pro", "Ultra", "Mega"} else None,
        requests_current=_as_count(requests.get("current")),
        requests_limit_day=_as_count(requests.get("limit_day")),
    )


def _games_path(season: int) -> str:
    """Build a fixed NFL schedule path for an explicitly selected four-digit season."""
    if type(season) is not int or not 1900 <= season <= 9999:
        raise APISportsProbeError("Season must be a four-digit integer.")
    return f"/games?league={NFL_LEAGUE_ID}&season={season}"


def _has_team_ids(record: dict[str, object]) -> bool:
    """Verify that both team identity fields are present."""
    teams = _as_mapping(record.get("teams"))
    return _has_id(_as_mapping(teams.get("home")).get("id")) and _has_id(
        _as_mapping(teams.get("away")).get("id")
    )


def probe_games(api_key: str, season: int) -> GameReport:
    """Check schedule access and field coverage without retaining game data."""
    payload, quota = _request(api_key, _games_path(season))
    records = payload.get("response")
    if not isinstance(records, list) or any(not isinstance(record, dict) for record in records):
        raise APISportsProbeError("Games response did not contain the expected records array.")

    games = [_as_mapping(record.get("game")) for record in records]
    reported_count = _as_count(payload.get("results"))
    returned_count = len(records)
    if reported_count is None:
        comparison = "unknown"
    elif reported_count != returned_count:
        comparison = "counts_differ"
    else:
        comparison = "counts_match_completeness_unverified"

    return GameReport(
        http_status=200,
        quota=quota,
        season=season,
        reported_count=reported_count,
        returned_count=returned_count,
        game_id_count=sum(_has_id(game.get("id")) for game in games),
        kickoff_timestamp_count=sum(
            _has_id(_as_mapping(game.get("date")).get("timestamp")) for game in games
        ),
        game_status_count=sum(bool(_as_mapping(game.get("status")).get("short")) for game in games),
        both_team_ids_count=sum(_has_team_ids(record) for record in records),
        both_score_fields_count=sum(
            {"home", "away"}.issubset(_as_mapping(record.get("scores"))) for record in records
        ),
        count_comparison=comparison,
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Display a dry run or execute one explicitly selected request."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", choices=("status", "games"), default="status")
    parser.add_argument("--season", type=int, help="Four-digit season; required for games.")
    parser.add_argument("--execute", action="store_true", help="Make one HTTPS request.")
    args = parser.parse_args(argv)
    if args.endpoint == "games" and args.season is None:
        parser.error("--season is required for the games endpoint.")
    if args.endpoint == "status" and args.season is not None:
        parser.error("--season applies only to the games endpoint.")

    try:
        path = "/status" if args.endpoint == "status" else _games_path(args.season)
        if not args.execute:
            print(f"Dry run: GET https://{API_HOST}{path}")
            print("No request made. Use --execute to perform one request.")
            return 0

        api_key = os.environ.get(API_KEY_ENV, "")
        report: AccountReport | GameReport
        if args.endpoint == "status":
            report = probe_status(api_key)
        else:
            report = probe_games(api_key, args.season)
    except APISportsProbeError as error:
        print(f"Probe failed: {error}", file=sys.stderr)
        return 1

    print(json.dumps(asdict(report), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
