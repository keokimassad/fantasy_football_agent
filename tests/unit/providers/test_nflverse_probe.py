"""Offline coverage of the public nflverse dataset capability probe."""

import io
import json
from contextlib import redirect_stderr, redirect_stdout
from http.client import HTTPException
from unittest import TestCase
from unittest.mock import MagicMock, patch

from fantasy_football_agent.providers.nflverse_probe import (
    MAX_REDIRECTS,
    MAX_RESPONSE_BYTES,
    NFLverseProbeError,
    dataset_url,
    main,
    probe_dataset,
    summarize_csv,
)

_MODULE = "fantasy_football_agent.providers.nflverse_probe"
_IDS = (
    b"gsis_id,yahoo_id,fantasypros_id,sleeper_id,name\n"
    b"00-1,10,20,30,Synthetic Alpha\n"
    b"00-1,NA,21,31,Synthetic Beta\n"
    b",11,NULL,32,Synthetic Gamma\n"
)
_SCHEDULES = (
    b"game_id,season,week,game_type,gameday,gametime,home_team,away_team,home_score,away_score\n"
    b"2025_01_A_B,2025,1,REG,2025-09-01,20:00,A,B,7,0\n"
    b"2026_01_A_B,2026,1,REG,2026-09-01,20:00,A,B,0,0\n"
    b"2026_02_C_D,2026,2,REG,2026-09-08,,C,D,,NA\n"
)
_STATS = (
    b"player_id,game_id,season,week,position,team,receiving_yards,receptions\n"
    b"00-1,2026_01_A_B,2026,1,WR,A,0,0\n"
    b"00-1,2026_02_C_D,2026,2,WR,A,15,1\n"
)


def _response(body: bytes = b"", status: int = 200, location: str | None = None) -> MagicMock:
    """Create a mocked HTTP response without external access."""
    response = MagicMock(status=status)
    response.read.return_value = body
    response.getheader.return_value = location
    return response


class TestNFLverseProbe(TestCase):
    """Validate CSV field coverage, constrained downloads and safe CLI behavior."""

    def test_schedule_filters_the_explicit_season(self) -> None:
        """
        GIVEN: a synthetic schedule containing more than one season
        WHEN: the selected season is summarized
        THEN: counts reflect selected rows and treat zero scores as present
        """
        report = summarize_csv("schedules", 2026, _SCHEDULES)
        assert report.total_rows == 3
        assert report.selected_rows == 2
        assert report.distinct_id_counts["game_id"] == 2
        assert report.joint_coverage["kickoff_date_and_time"] == 1
        assert report.joint_coverage["both_teams"] == 2
        assert report.joint_coverage["both_scores"] == 1
        assert "roof" in report.missing_optional_fields

    def test_identity_mapping_reports_only_counts(self) -> None:
        """
        GIVEN: synthetic identity rows containing missing and repeated IDs
        WHEN: the cross-platform dataset is summarized
        THEN: present and distinct identities and join coverage are reported
        """
        report = summarize_csv("player-ids", None, _IDS)
        assert report.selected_rows == 3
        assert report.nonmissing_counts["gsis_id"] == 2
        assert report.distinct_id_counts["gsis_id"] == 1
        assert report.nonmissing_counts["yahoo_id"] == 2
        assert report.joint_coverage["gsis_and_yahoo"] == 1
        assert report.joint_coverage["yahoo_and_fantasypros"] == 1
        assert report.joint_coverage["gsis_and_sleeper"] == 2
        assert "Synthetic Alpha" not in repr(report)
        assert "00-1" not in repr(report)

    def test_weekly_stats_verify_keys_and_zero_values(self) -> None:
        """
        GIVEN: weekly player records with repeated identities and zero statistics
        WHEN: the selected season is summarized
        THEN: player and game coverage remains distinct from row counts
        """
        report = summarize_csv("player-stats", 2026, _STATS)
        assert report.selected_rows == 2
        assert report.distinct_id_counts == {"player_id": 1, "game_id": 2}
        assert report.nonmissing_counts["receptions"] == 2
        assert report.joint_coverage["player_and_game"] == 2

    def test_empty_selected_season_is_not_filled_with_other_seasons(self) -> None:
        """
        GIVEN: a valid CSV with no rows in the requested season
        WHEN: the dataset is summarized
        THEN: zero matching rows are reported explicitly
        """
        report = summarize_csv("schedules", 2027, _SCHEDULES)
        assert report.total_rows == 3
        assert report.selected_rows == 0

    def test_invalid_csv_shapes_are_rejected(self) -> None:
        """
        GIVEN: invalid UTF-8, missing or duplicate headers, and malformed rows
        WHEN: a player ID dataset is summarized
        THEN: the probe rejects the data rather than silently skipping errors
        """
        for body in (
            b"",
            b"\xff",
            b"id,id\n1,2\n",
            b"missing_column\n1\n",
            _IDS + b"extra,row\n",
            _IDS + b'"unterminated',
        ):
            with self.subTest(body=body), self.assertRaises(NFLverseProbeError):
                summarize_csv("player-ids", None, body)

    def test_invalid_selectors_do_not_connect(self) -> None:
        """
        GIVEN: unknown datasets or inappropriate seasons
        WHEN: a probe is requested
        THEN: it fails locally without downloading
        """
        with patch(f"{_MODULE}.HTTPSConnection") as factory:
            for name, season in (
                ("unknown", None),
                ("player-ids", 2026),
                ("schedules", None),
                ("player-stats", 26),
            ):
                with self.subTest(name=name, season=season), self.assertRaises(NFLverseProbeError):
                    probe_dataset(name, season)
        factory.assert_not_called()

    def test_player_ids_direct_download_makes_one_get(self) -> None:
        """
        GIVEN: a mock response from the public player ID dataset
        WHEN: the probe executes
        THEN: it reads one GET response without credentials or persistence
        """
        with patch(f"{_MODULE}.HTTPSConnection") as factory:
            connection = factory.return_value
            connection.getresponse.return_value = _response(_IDS)
            report = probe_dataset("player-ids", None)
        factory.assert_called_once_with("raw.githubusercontent.com", timeout=30)
        connection.request.assert_called_once_with(
            "GET", "/dynastyprocess/data/master/files/db_playerids.csv"
        )
        connection.close.assert_called_once()
        assert report.total_rows == 3

    def test_official_asset_redirect_is_followed(self) -> None:
        """
        GIVEN: a GitHub release redirect to an approved HTTPS asset host
        WHEN: the schedule is downloaded
        THEN: the probe follows the redirect and reports the selected season
        """
        first = MagicMock()
        second = MagicMock()
        first.getresponse.return_value = _response(
            status=302,
            location="https://release-assets.githubusercontent.com/asset?signature=example",
        )
        second.getresponse.return_value = _response(_SCHEDULES)
        with patch(f"{_MODULE}.HTTPSConnection", side_effect=[first, second]) as factory:
            assert probe_dataset("schedules", 2026).selected_rows == 2
        assert factory.call_count == 2
        second.request.assert_called_once_with("GET", "/asset?signature=example")

    def test_unsafe_and_missing_redirects_are_rejected(self) -> None:
        """
        GIVEN: a redirect to an unapproved host, insecure URL, or missing destination
        WHEN: the probe encounters the redirect
        THEN: it does not open a second connection
        """
        for location in ("https://example.invalid/data", "http://github.com/data", None):
            with self.subTest(location=location), patch(f"{_MODULE}.HTTPSConnection") as factory:
                factory.return_value.getresponse.return_value = _response(
                    status=302, location=location
                )
                with self.assertRaises(NFLverseProbeError):
                    probe_dataset("schedules", 2026)
                assert factory.call_count == 1

    def test_redirect_loop_is_bounded(self) -> None:
        """
        GIVEN: the release repeatedly redirects to an approved host
        WHEN: the probe reaches its redirect budget
        THEN: it stops rather than issuing unbounded requests
        """
        with patch(f"{_MODULE}.HTTPSConnection") as factory:
            factory.return_value.getresponse.return_value = _response(
                status=302, location="https://github.com/redirect"
            )
            with self.assertRaisesRegex(NFLverseProbeError, "number of redirects"):
                probe_dataset("schedules", 2026)
        assert factory.call_count == MAX_REDIRECTS + 1

    def test_http_transport_and_size_failures_are_safe(self) -> None:
        """
        GIVEN: a non-200 status, connection failure, or oversized CSV
        WHEN: the probe attempts retrieval
        THEN: it rejects the response without disclosing raw data or retrying
        """
        with patch(f"{_MODULE}.HTTPSConnection") as factory:
            response = _response(status=404)
            factory.return_value.getresponse.return_value = response
            with self.assertRaisesRegex(NFLverseProbeError, "HTTP 404"):
                probe_dataset("schedules", 2026)
            response.read.assert_not_called()

        for error in (OSError("private detail"), HTTPException("private detail")):
            with (
                self.subTest(error_type=type(error)),
                patch(f"{_MODULE}.HTTPSConnection") as factory,
            ):
                factory.return_value.request.side_effect = error
                with self.assertRaises(NFLverseProbeError) as caught:
                    probe_dataset("schedules", 2026)
                assert "private detail" not in str(caught.exception)

        with patch(f"{_MODULE}.HTTPSConnection") as factory:
            response = _response(b"x" * (MAX_RESPONSE_BYTES + 1))
            factory.return_value.getresponse.return_value = response
            with self.assertRaisesRegex(NFLverseProbeError, "size limit"):
                probe_dataset("schedules", 2026)
            response.read.assert_called_once_with(MAX_RESPONSE_BYTES + 1)

    def test_cli_dry_run_and_invalid_selector_do_not_connect(self) -> None:
        """
        GIVEN: dry-run arguments and an invalid season selection
        WHEN: the CLI is invoked without a valid explicit execution
        THEN: no connection is opened
        """
        output = io.StringIO()
        with (
            patch(f"{_MODULE}.HTTPSConnection") as factory,
            redirect_stdout(output),
            redirect_stderr(io.StringIO()),
        ):
            assert main(["--dataset", "player-ids"]) == 0
            assert main(["--dataset", "player-stats", "--season", "2026"]) == 0
            assert main(["--dataset", "schedules"]) == 1
        assert "No data downloaded" in output.getvalue()
        factory.assert_not_called()

    def test_cli_explicit_execution_returns_structural_json(self) -> None:
        """
        GIVEN: an explicitly executed player stats probe and a mocked CSV
        WHEN: the CLI completes
        THEN: the JSON diagnostic contains counts and no row values
        """
        with (
            patch(f"{_MODULE}.HTTPSConnection") as factory,
            redirect_stdout(io.StringIO()) as output,
        ):
            factory.return_value.getresponse.return_value = _response(_STATS)
            assert main(["--dataset", "player-stats", "--season", "2026", "--execute"]) == 0
        assert json.loads(output.getvalue())["selected_rows"] == 2
        assert "00-1" not in output.getvalue()
        assert dataset_url("player-stats", 2026).endswith(
            "/stats_player/stats_player_week_2026.csv"
        )
