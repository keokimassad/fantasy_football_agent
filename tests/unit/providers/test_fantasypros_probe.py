"""Offline tests for the read-only FantasyPros metadata probe."""

import io
import json
import os
from contextlib import redirect_stderr, redirect_stdout
from http.client import HTTPException
from unittest import TestCase
from unittest.mock import MagicMock, patch

from fantasy_football_agent.providers.fantasypros_probe import (
    API_HOST,
    API_KEY_ENV,
    MAX_RESPONSE_BYTES,
    PLAYERS_PATH,
    FantasyProsProbeError,
    main,
    probe_players,
)

_MODULE = "fantasy_football_agent.providers.fantasypros_probe"
_KEY = "synthetic-test-key"


def _response(body: object, status: int = 200) -> MagicMock:
    """Return a synthetic HTTP response, never a provider payload."""
    response = MagicMock()
    response.status = status
    response.read.return_value = json.dumps(body).encode("utf-8")
    return response


class TestFantasyProsProbe(TestCase):
    """Exercise the single-request and safe-diagnostics boundaries."""

    def test_dry_run_has_no_network_access(self) -> None:
        """
        GIVEN: the CLI is invoked without explicit execution
        WHEN: the dry-run plan is displayed
        THEN: no connection is opened
        """
        with patch(f"{_MODULE}.HTTPSConnection") as connection, redirect_stdout(io.StringIO()):
            assert main([]) == 0

        connection.assert_not_called()

    def test_missing_or_invalid_key_has_no_network_access(self) -> None:
        """
        GIVEN: the API key is missing or cannot safely be sent as a header
        WHEN: a probe is attempted
        THEN: it fails before opening a connection
        """
        with patch(f"{_MODULE}.HTTPSConnection") as connection:
            for key in ("", "bad key", "bad\nkey", "非ascii"):
                with self.subTest(key=key), self.assertRaises(FantasyProsProbeError):
                    probe_players(key)

        connection.assert_not_called()

    def test_one_get_returns_only_summary(self) -> None:
        """
        GIVEN: a synthetic players response with a larger reported count
        WHEN: the probe receives metadata including Yahoo identities
        THEN: it makes one GET and reports counts without returning player values
        """
        body = {
            "count": 8,
            "players": [
                {"player_id": 1, "player_name": "Synthetic Alpha", "yahoo_id": "123"},
                {"player_id": 2, "external_ids": {"yahoo": 456}, "private_marker": "secret"},
                {"player_id": 0, "yahoo_player_id": "789"},
                {"player_id": True, "yahoo_id": ""},
            ],
        }
        with patch(f"{_MODULE}.HTTPSConnection") as factory:
            connection = factory.return_value
            connection.getresponse.return_value = _response(body)
            report = probe_players(_KEY)

        factory.assert_called_once_with(API_HOST, timeout=15)
        connection.request.assert_called_once_with(
            "GET",
            PLAYERS_PATH,
            headers={"Accept": "application/json", "x-api-key": _KEY},
        )
        connection.close.assert_called_once()
        assert report.reported_count == 8
        assert report.returned_count == 4
        assert report.player_id_count == 2
        assert report.yahoo_id_count == 3
        assert report.count_comparison == "reported_count_exceeds_returned"
        assert report.unrecognized_player_field_count == 1
        assert "private_marker" not in report.recognized_player_fields
        assert "Synthetic Alpha" not in repr(report)
        assert _KEY not in repr(report)

    def test_count_matches_does_not_guarantee_completeness(self) -> None:
        """
        GIVEN: the reported count equals the number of returned records
        WHEN: the response is summarized
        THEN: completeness remains unverified
        """
        with patch(f"{_MODULE}.HTTPSConnection") as factory:
            factory.return_value.getresponse.return_value = _response(
                {"count": 1, "players": [{"player_id": "1"}]}
            )
            report = probe_players(_KEY)

        assert report.count_comparison == "counts_match_completeness_unverified"
        assert report.player_id_count == 1

    def test_missing_and_inconsistent_counts_are_distinguished(self) -> None:
        """
        GIVEN: an absent, invalid, or unexpectedly small reported count
        WHEN: the probe summarizes synthetic records
        THEN: the count comparison accurately represents the discrepancy
        """
        for raw_count, comparison in (
            (None, "unknown"),
            (True, "unknown"),
            (-1, "unknown"),
            (0, "reported_count_less_than_returned"),
        ):
            with self.subTest(raw_count=raw_count), patch(f"{_MODULE}.HTTPSConnection") as factory:
                factory.return_value.getresponse.return_value = _response(
                    {"count": raw_count, "players": [{"player_id": 1}]}
                )
                assert probe_players(_KEY).count_comparison == comparison

    def test_http_errors_never_follow_redirects_or_retry(self) -> None:
        """
        GIVEN: a redirect, authorization failure, or rate-limit response
        WHEN: a probe is executed
        THEN: it reports only the status and makes no additional request
        """
        for status in (302, 401, 403, 429, 500):
            with self.subTest(status=status), patch(f"{_MODULE}.HTTPSConnection") as factory:
                response = _response({"message": _KEY}, status)
                connection = factory.return_value
                connection.getresponse.return_value = response
                with self.assertRaisesRegex(FantasyProsProbeError, f"HTTP {status}"):
                    probe_players(_KEY)

                connection.request.assert_called_once()
                response.read.assert_not_called()
                connection.close.assert_called_once()

    def test_transport_failure_has_safe_message(self) -> None:
        """
        GIVEN: a network or protocol error with potentially sensitive details
        WHEN: a probe fails
        THEN: the original error text is not included in the diagnostic
        """
        for error in (OSError(_KEY), HTTPException(_KEY)):
            with (
                self.subTest(error_type=type(error)),
                patch(f"{_MODULE}.HTTPSConnection") as factory,
            ):
                factory.return_value.request.side_effect = error
                with self.assertRaises(FantasyProsProbeError) as result:
                    probe_players(_KEY)

                assert _KEY not in str(result.exception)
                factory.return_value.close.assert_called_once()

    def test_oversized_response_is_rejected(self) -> None:
        """
        GIVEN: the response exceeds the configured byte limit
        WHEN: its body is read
        THEN: the probe rejects it without parsing or persisting it
        """
        response = MagicMock(status=200)
        response.read.return_value = b"x" * (MAX_RESPONSE_BYTES + 1)
        with patch(f"{_MODULE}.HTTPSConnection") as factory:
            factory.return_value.getresponse.return_value = response
            with self.assertRaisesRegex(FantasyProsProbeError, "size limit"):
                probe_players(_KEY)

        response.read.assert_called_once_with(MAX_RESPONSE_BYTES + 1)

    def test_invalid_json_and_invalid_players_are_rejected(self) -> None:
        """
        GIVEN: malformed JSON or an unexpected player envelope
        WHEN: a probe receives HTTP 200
        THEN: it does not present the response as a successful diagnostic
        """
        for body in (b"invalid json", b"\xff", b"[]", b"{}", b'{"players":[]}', b'{"players":[1]}'):
            with self.subTest(body=body), patch(f"{_MODULE}.HTTPSConnection") as factory:
                response = MagicMock(status=200)
                response.read.return_value = body
                factory.return_value.getresponse.return_value = response
                with self.assertRaises(FantasyProsProbeError):
                    probe_players(_KEY)

    def test_cli_emits_sanitized_json(self) -> None:
        """
        GIVEN: a local key and valid synthetic response
        WHEN: the CLI is explicitly executed
        THEN: it emits only a structural JSON report
        """
        output = io.StringIO()
        with (
            patch.dict(os.environ, {API_KEY_ENV: _KEY}),
            patch(f"{_MODULE}.HTTPSConnection") as factory,
            redirect_stdout(output),
        ):
            factory.return_value.getresponse.return_value = _response(
                {"count": 1, "players": [{"player_id": "1", "player_name": "Hidden Name"}]}
            )
            assert main(["--execute"]) == 0

        assert json.loads(output.getvalue())["returned_count"] == 1
        assert "Hidden Name" not in output.getvalue()
        assert _KEY not in output.getvalue()

    def test_cli_missing_key_exits_safely(self) -> None:
        """
        GIVEN: no local API key in the environment
        WHEN: the CLI explicitly executes
        THEN: it fails safely without making a request
        """
        with (
            patch.dict(os.environ, {}, clear=True),
            patch(f"{_MODULE}.HTTPSConnection") as factory,
            redirect_stderr(io.StringIO()) as output,
        ):
            assert main(["--execute"]) == 1

        factory.assert_not_called()
        assert "missing or has an invalid format" in output.getvalue()
