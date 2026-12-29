"""Offline tests for the API-Sports account and schedule capability probe."""

import io
import json
import os
from contextlib import redirect_stderr, redirect_stdout
from http.client import HTTPException
from unittest import TestCase
from unittest.mock import MagicMock, patch

from fantasy_football_agent.providers.apisports_probe import (
    API_HOST,
    API_KEY_ENV,
    MAX_RESPONSE_BYTES,
    APISportsProbeError,
    main,
    probe_games,
    probe_status,
)

_MODULE = "fantasy_football_agent.providers.apisports_probe"
_KEY = "synthetic-api-key"


def _response(body: object, status: int = 200) -> MagicMock:
    """Build a synthetic response with known quota headers."""
    response = MagicMock(status=status)
    response.read.return_value = json.dumps(body).encode("utf-8")
    headers = {
        "x-ratelimit-requests-limit": "100",
        "x-ratelimit-requests-remaining": "98",
        "x-ratelimit-limit": "60",
        "x-ratelimit-remaining": "58",
    }
    response.getheader.side_effect = headers.get
    return response


def _status_payload() -> dict[str, object]:
    """Create status data with fake account information to detect disclosure."""
    return {
        "get": "status",
        "errors": [],
        "response": {
            "account": {"email": "private@example.invalid", "firstname": "Private Name"},
            "subscription": {"plan": "Free", "active": True},
            "requests": {"current": 2, "limit_day": 100},
        },
    }


class TestAPISportsProbe(TestCase):
    """Check read-only request behavior and safe structural summaries."""

    def test_status_reports_quota_without_account_data(self) -> None:
        """
        GIVEN: synthetic account and request metadata
        WHEN: the account endpoint is probed
        THEN: a single GET returns only permitted structural diagnostics
        """
        with patch(f"{_MODULE}.HTTPSConnection") as factory:
            connection = factory.return_value
            connection.getresponse.return_value = _response(_status_payload())
            report = probe_status(_KEY)

        factory.assert_called_once_with(API_HOST, timeout=15)
        connection.request.assert_called_once_with(
            "GET", "/status", headers={"x-apisports-key": _KEY}
        )
        connection.close.assert_called_once()
        assert report.plan == "Free"
        assert report.subscription_active is True
        assert report.requests_current == 2
        assert report.requests_limit_day == 100
        assert report.quota.daily_remaining == 98
        assert report.quota.minute_limit == 60
        assert "private@example.invalid" not in repr(report)
        assert "Private Name" not in repr(report)
        assert _KEY not in repr(report)

    def test_games_reports_field_coverage(self) -> None:
        """
        GIVEN: a synthetic schedule with complete and partial records
        WHEN: the NFL schedule endpoint is probed
        THEN: metadata coverage and count discrepancies are reported
        """
        payload = {
            "get": "games",
            "errors": {},
            "results": 3,
            "response": [
                {
                    "game": {"id": 1, "date": {"timestamp": 1234}, "status": {"short": "NS"}},
                    "teams": {"home": {"id": 1}, "away": {"id": 2}},
                    "scores": {"home": {}, "away": {}},
                },
                {"game": {"id": 2, "date": {}, "status": {}}},
            ],
        }
        with patch(f"{_MODULE}.HTTPSConnection") as factory:
            connection = factory.return_value
            connection.getresponse.return_value = _response(payload)
            report = probe_games(_KEY, 2026)

        connection.request.assert_called_once_with(
            "GET", "/games?league=1&season=2026", headers={"x-apisports-key": _KEY}
        )
        assert report.returned_count == 2
        assert report.reported_count == 3
        assert report.game_id_count == 2
        assert report.kickoff_timestamp_count == 1
        assert report.game_status_count == 1
        assert report.both_team_ids_count == 1
        assert report.both_score_fields_count == 1
        assert report.count_comparison == "counts_differ"

    def test_matching_or_missing_game_counts_do_not_prove_completeness(self) -> None:
        """
        GIVEN: empty schedule results with a matching or unreported result count
        WHEN: the schedule response is summarized
        THEN: the diagnostic preserves uncertainty
        """
        for count, expected in ((0, "counts_match_completeness_unverified"), (True, "unknown")):
            with self.subTest(count=count), patch(f"{_MODULE}.HTTPSConnection") as factory:
                factory.return_value.getresponse.return_value = _response(
                    {"get": "games", "errors": [], "results": count, "response": []}
                )
                report = probe_games(_KEY, 2026)
                assert report.count_comparison == expected
                assert report.returned_count == 0

    def test_unexpected_status_fields_are_not_echoed(self) -> None:
        """
        GIVEN: malformed headers and arbitrary provider-returned account fields
        WHEN: the status response is summarized
        THEN: unknown values are represented as absent and are not disclosed
        """
        response = _response(
            {
                "get": "status",
                "errors": [],
                "response": {
                    "subscription": {"plan": _KEY, "active": "yes"},
                    "requests": {"current": -1, "limit_day": True},
                },
            }
        )
        response.getheader.side_effect = lambda name: _KEY
        with patch(f"{_MODULE}.HTTPSConnection") as factory:
            factory.return_value.getresponse.return_value = response
            report = probe_status(_KEY)

        assert report.plan is None
        assert report.subscription_active is None
        assert report.requests_current is None
        assert report.requests_limit_day is None
        assert report.quota.daily_limit is None
        assert _KEY not in repr(report)

    def test_key_and_season_validation_precede_network(self) -> None:
        """
        GIVEN: an invalid key or a malformed season
        WHEN: a probe is called
        THEN: it fails without connecting
        """
        with patch(f"{_MODULE}.HTTPSConnection") as factory:
            for key in ("", "bad key", "nonasciié"):
                with self.subTest(key=key), self.assertRaises(APISportsProbeError):
                    probe_status(key)
            with self.assertRaises(APISportsProbeError):
                probe_games(_KEY, 26)

        factory.assert_not_called()

    def test_http_and_transport_errors_do_not_retry(self) -> None:
        """
        GIVEN: an HTTP redirect, quota failure, or network error
        WHEN: the probe attempts a request
        THEN: it fails without retrying or reading an HTTP error body
        """
        for status in (302, 401, 403, 429, 500):
            with self.subTest(status=status), patch(f"{_MODULE}.HTTPSConnection") as factory:
                response = _response({"secret": _KEY}, status)
                connection = factory.return_value
                connection.getresponse.return_value = response
                with self.assertRaisesRegex(APISportsProbeError, f"HTTP {status}"):
                    probe_status(_KEY)
                connection.request.assert_called_once()
                response.read.assert_not_called()
                connection.close.assert_called_once()

        for error in (OSError(_KEY), HTTPException(_KEY)):
            with (
                self.subTest(error_type=type(error)),
                patch(f"{_MODULE}.HTTPSConnection") as factory,
            ):
                factory.return_value.request.side_effect = error
                with self.assertRaises(APISportsProbeError) as caught:
                    probe_status(_KEY)
                assert _KEY not in str(caught.exception)

    def test_http_200_error_envelope_is_not_success(self) -> None:
        """
        GIVEN: API-Sports encodes an error in an HTTP 200 response
        WHEN: the probe validates the documented envelope
        THEN: it rejects the response without printing the raw message
        """
        with patch(f"{_MODULE}.HTTPSConnection") as factory:
            factory.return_value.getresponse.return_value = _response(
                {"get": "status", "errors": {"plan": _KEY}, "response": []}
            )
            with self.assertRaises(APISportsProbeError) as caught:
                probe_status(_KEY)

        assert "error envelope" in str(caught.exception)
        assert "recognized fields: plan" in str(caught.exception)
        assert "unclassified entries: 0" in str(caught.exception)
        assert _KEY not in str(caught.exception)

    def test_error_summary_does_not_disclose_unknown_keys_or_values(self) -> None:
        """
        GIVEN: provider errors include unknown keys or free-form messages
        WHEN: the probe classifies the error envelope
        THEN: only recognized categories and unclassified counts are disclosed
        """
        for errors in ({_KEY: "private message"}, ["private message", _KEY]):
            with self.subTest(errors=errors), patch(f"{_MODULE}.HTTPSConnection") as factory:
                factory.return_value.getresponse.return_value = _response(
                    {"get": "games", "errors": errors, "response": []}
                )
                with self.assertRaises(APISportsProbeError) as caught:
                    probe_games(_KEY, 2026)

                message = str(caught.exception)
                assert "recognized fields: none" in message
                assert f"unclassified entries: {len(errors)}" in message
                assert _KEY not in message
                assert "private message" not in message

    def test_malformed_response_envelopes_are_rejected(self) -> None:
        """
        GIVEN: malformed JSON or unexpected response structures
        WHEN: the account endpoint is probed
        THEN: invalid responses do not appear successful
        """
        for body in (
            b"not-json",
            b"\xff",
            b"[]",
            b"{}",
            b'{"get":"games","errors":[],"response":[]}',
            b'{"get":"status","errors":[],"response":[]}',
        ):
            with self.subTest(body=body), patch(f"{_MODULE}.HTTPSConnection") as factory:
                response = _response({})
                response.read.return_value = body
                factory.return_value.getresponse.return_value = response
                with self.assertRaises(APISportsProbeError):
                    probe_status(_KEY)

        with patch(f"{_MODULE}.HTTPSConnection") as factory:
            factory.return_value.getresponse.return_value = _response(
                {"get": "games", "errors": [], "response": [1]}
            )
            with self.assertRaises(APISportsProbeError):
                probe_games(_KEY, 2026)

    def test_oversized_response_is_rejected(self) -> None:
        """
        GIVEN: a response exceeds the configured byte ceiling
        WHEN: the body is read
        THEN: it is rejected before JSON parsing
        """
        with patch(f"{_MODULE}.HTTPSConnection") as factory:
            response = _response({})
            response.read.return_value = b"x" * (MAX_RESPONSE_BYTES + 1)
            factory.return_value.getresponse.return_value = response
            with self.assertRaisesRegex(APISportsProbeError, "size limit"):
                probe_status(_KEY)
        response.read.assert_called_once_with(MAX_RESPONSE_BYTES + 1)

    def test_cli_dry_run_and_argument_validation_have_no_network_access(self) -> None:
        """
        GIVEN: dry-run or invalid endpoint arguments
        WHEN: the CLI is invoked
        THEN: no connection is opened
        """
        with (
            patch(f"{_MODULE}.HTTPSConnection") as factory,
            redirect_stdout(io.StringIO()),
            redirect_stderr(io.StringIO()),
        ):
            assert main([]) == 0
            assert main(["--endpoint", "games", "--season", "2026"]) == 0
            assert main(["--endpoint", "games", "--season", "26"]) == 1
            for args in (["--endpoint", "games"], ["--season", "2026"]):
                with self.assertRaises(SystemExit):
                    main(args)
        factory.assert_not_called()

    def test_cli_explicit_execution_outputs_sanitized_json(self) -> None:
        """
        GIVEN: a local environment key and valid account metadata
        WHEN: one account request is explicitly executed
        THEN: output includes quota but not account details or keys
        """
        output = io.StringIO()
        with (
            patch.dict(os.environ, {API_KEY_ENV: _KEY}),
            patch(f"{_MODULE}.HTTPSConnection") as factory,
            redirect_stdout(output),
        ):
            factory.return_value.getresponse.return_value = _response(_status_payload())
            assert main(["--execute"]) == 0
        report = json.loads(output.getvalue())
        assert report["quota"]["daily_limit"] == 100
        assert "private@example.invalid" not in output.getvalue()
        assert _KEY not in output.getvalue()

    def test_cli_games_execution_and_missing_key(self) -> None:
        """
        GIVEN: a requested schedule season or an absent API key
        WHEN: explicit CLI execution is attempted
        THEN: the selected endpoint is probed or the call is rejected safely
        """
        with (
            patch.dict(os.environ, {API_KEY_ENV: _KEY}),
            patch(f"{_MODULE}.HTTPSConnection") as factory,
            redirect_stdout(io.StringIO()) as output,
        ):
            factory.return_value.getresponse.return_value = _response(
                {"get": "games", "errors": [], "response": [], "results": 0}
            )
            assert main(["--endpoint", "games", "--season", "2026", "--execute"]) == 0
        assert json.loads(output.getvalue())["season"] == 2026

        with (
            patch.dict(os.environ, {}, clear=True),
            patch(f"{_MODULE}.HTTPSConnection") as factory,
            redirect_stderr(io.StringIO()),
        ):
            assert main(["--execute"]) == 1
            factory.assert_not_called()
