"""Offline coverage for schedule, player-stat and fantasy ID join diagnostics."""

import io
import json
from contextlib import redirect_stderr, redirect_stdout
from unittest import TestCase
from unittest.mock import call, patch

from fantasy_football_agent.providers.nflverse_join_probe import main, probe_joins, summarize_joins
from fantasy_football_agent.providers.nflverse_probe import NFLverseProbeError

_MODULE = "fantasy_football_agent.providers.nflverse_join_probe"
_SCHEDULE_HEADER = (
    b"game_id,season,week,game_type,gameday,gametime,home_team,away_team,home_score,away_score\n"
)
_SCHEDULES = (
    _SCHEDULE_HEADER + b"game-a,2026,1,REG,2026-09-01,20:00,A,B,0,7\n"
    b"game-b,2026,2,REG,2026-09-08,20:00,C,D,NA,\n"
    b"game-c,2026,3,REG,2026-09-15,20:00,A,C,7,0\n"
    b"game-old,2025,1,REG,2025-09-01,20:00,A,B,7,0\n"
)
_ID_HEADER = b"gsis_id,yahoo_id,fantasypros_id,sleeper_id\n"
_IDS = (
    _ID_HEADER + b"alpha, 10 ,20,30\n"
    b"alpha,10,20,30\n"  # Repeated identical pair, not an ambiguity.
    b"beta,NA,21,31\n"
    b"gamma,12,22,32\n"
    b"gamma,13,22,32\n"  # One GSIS, multiple Yahoo IDs.
    b"delta,14,23,33\n"
    b"historical,14,24,34\n"  # Multiple GSIS, one Yahoo ID, including historical players.
    b"kappa,15,25,35\n"
    b",16,26,36\n"
)
_STATS_HEADER = b"player_id,game_id,season,week,position,team\n"
_STATS = (
    _STATS_HEADER + b"alpha,game-a,2026,1,WR,A\n"
    b"alpha,game-b,2026,2,RB,C\n"
    b"beta,game-a,2026,1,QB,B\n"
    b"gamma,game-a,2026,1,TE,A\n"
    b"delta,game-a,2026,1,RB,B\n"
    b"epsilon,game-unknown,2026,1,FB,D\n"
    b"kappa,game-a,2026,1,K,B\n"
    b"historical,game-old,2025,1,QB,A\n"
)


class TestNFLverseJoins(TestCase):
    """Check conservative identity matches and exact game-level join diagnostics."""

    def test_exact_game_sets_distinguish_scored_and_unscored(self) -> None:
        """
        GIVEN: overlapping game IDs and one missing game on each side of the join
        WHEN: the selected season is compared
        THEN: set differences expose gaps that equal game counts could hide
        """
        report = summarize_joins(2026, _SCHEDULES, _IDS, _STATS)
        assert report.games["scheduled_games"] == 3
        assert report.games["schedule_games_with_both_scores"] == 2
        assert report.games["stats_games"] == 3
        assert report.games["stats_games_matching_schedule"] == 2
        assert report.games["stats_games_missing_schedule"] == 1
        assert report.games["scored_schedule_games_missing_stats"] == 1
        assert report.games["stats_games_with_schedule_but_without_both_scores"] == 1
        assert report.games["stats_rows"] == 7
        assert report.games["stats_rows_with_unique_schedule_row"] == 6
        assert report.games["stats_rows_with_missing_or_mismatched_week"] == 0
        assert report.games["stats_rows_with_missing_or_mismatched_team"] == 0

    def test_identity_classifications_check_both_directions(self) -> None:
        """
        GIVEN: exact IDs, missing IDs, duplicate pairs and bidirectional collisions
        WHEN: distinct season-observed players are mapped
        THEN: only one-to-one crosswalk pairs count as unique mappings
        """
        report = summarize_joins(2026, _SCHEDULES, _IDS, _STATS)
        assert report.identities == {
            "distinct_players": 6,
            "unique_yahoo_mapping": 2,
            "missing_crosswalk_gsis": 1,
            "missing_yahoo_id": 1,
            "ambiguous_yahoo_mapping": 2,
        }
        assert report.identities_by_position["WR"]["unique_yahoo_mapping"] == 1
        assert report.identities_by_position["RB"]["unique_yahoo_mapping"] == 1
        assert report.identities_by_position["RB"]["ambiguous_yahoo_mapping"] == 1
        assert report.identities_by_position["QB"]["missing_yahoo_id"] == 1
        assert report.identities_by_position["TE"]["ambiguous_yahoo_mapping"] == 1
        assert report.identities_by_position["K"]["unique_yahoo_mapping"] == 1
        assert report.identities_by_position["OTHER"]["missing_crosswalk_gsis"] == 1
        assert report.identities_by_position["UNKNOWN"]["distinct_players"] == 0

    def test_diagnostics_detect_duplicates_and_missing_keys(self) -> None:
        """
        GIVEN: duplicate schedule rows, repeated player/game rows and blank keys
        WHEN: their join coverage is summarized
        THEN: anomalies are counted without fabricating identities or game IDs
        """
        schedules = _SCHEDULES + (
            b"game-a,2026,1,REG,2026-09-01,20:00,A,B,7,0\nNA,2026,4,REG,2026-09-22,20:00,A,B,0,0\n"
        )
        stats = _STATS + (
            b"alpha,game-a,2026,1,WR,A\n"
            b"beta,NA,2026,1,QB,A\n"
            b"NA,game-b,2026,2,WR,C\n"
            b"alpha,game-c,2026,NA,NA,Z\n"
            b"kappa,game-c,2026,99,K,NA\n"
        )
        report = summarize_joins(2026, schedules, _IDS, stats)
        assert report.games["duplicate_schedule_game_id_rows"] == 1
        assert report.games["schedule_rows_missing_game_id"] == 1
        assert report.games["duplicate_player_game_rows"] == 1
        assert report.games["stats_rows_missing_game_id"] == 1
        assert report.games["stats_rows_missing_player_id"] == 1
        assert report.games["stats_rows_with_unique_schedule_row"] == 4
        assert report.games["stats_rows_with_missing_or_mismatched_week"] == 2
        assert report.games["stats_rows_with_missing_or_mismatched_team"] == 2
        assert report.identities_by_position["UNKNOWN"]["distinct_players"] == 1
        assert report.identities["distinct_players"] == 6

    def test_missing_score_columns_are_not_assumed_unscored(self) -> None:
        """
        GIVEN: a schedule missing score columns required for the comparison
        WHEN: the cross-dataset diagnostic is requested
        THEN: it refuses to infer scored game coverage
        """
        schedules = _SCHEDULE_HEADER.replace(b",home_score,away_score", b"")
        with self.assertRaises(NFLverseProbeError):
            summarize_joins(2026, schedules, _IDS, _STATS)

    def test_empty_selected_season_is_not_treated_as_a_successful_join(self) -> None:
        """
        GIVEN: datasets with no stats or schedule rows for the selected season
        WHEN: the join is requested
        THEN: the probe fails explicitly rather than asserting complete coverage
        """
        for schedules, stats in ((_SCHEDULE_HEADER, _STATS), (_SCHEDULES, _STATS_HEADER)):
            with (
                self.subTest(schedules=schedules, stats=stats),
                self.assertRaisesRegex(NFLverseProbeError, "No schedule or player-stat rows"),
            ):
                summarize_joins(2026, schedules, _IDS, stats)

    def test_malformed_crosswalk_is_rejected(self) -> None:
        """
        GIVEN: an invalid identity crosswalk
        WHEN: otherwise valid schedule and stats data are compared
        THEN: structural validation rejects malformed data
        """
        for ids in (b"\xff", _ID_HEADER + b"alpha,10\n", _ID_HEADER + b'"unterminated'):
            with self.subTest(ids=ids), self.assertRaises(NFLverseProbeError):
                summarize_joins(2026, _SCHEDULES, ids, _STATS)

    def test_probe_downloads_each_dataset_once(self) -> None:
        """
        GIVEN: three mocked public dataset responses
        WHEN: the diagnostic is explicitly executed
        THEN: it requests exactly one retrieval per dataset via the shared transport
        """
        with patch(f"{_MODULE}.download_dataset", side_effect=[_SCHEDULES, _IDS, _STATS]) as load:
            report = probe_joins(2026)
        assert load.call_args_list == [
            call("schedules", 2026),
            call("player-ids", None),
            call("player-stats", 2026),
        ]
        assert report.response_bytes == {
            "schedules": len(_SCHEDULES),
            "player-ids": len(_IDS),
            "player-stats": len(_STATS),
        }

    def test_cli_dry_run_does_not_download(self) -> None:
        """
        GIVEN: a dry run and an invalid season
        WHEN: the CLI parses its arguments
        THEN: it reports the planned downloads or rejects the season without networking
        """
        with (
            patch(f"{_MODULE}.download_dataset") as load,
            redirect_stdout(io.StringIO()) as output,
            redirect_stderr(io.StringIO()),
        ):
            assert main(["--season", "2026"]) == 0
            assert main(["--season", "26", "--execute"]) == 1
        load.assert_not_called()
        assert output.getvalue().count("Dry run: GET ") == 3
        assert "No data downloaded" in output.getvalue()

    def test_cli_output_exposes_counts_only(self) -> None:
        """
        GIVEN: a successful explicit retrieval of synthetic datasets
        WHEN: the CLI emits its join report
        THEN: it returns structural JSON with no individual IDs
        """
        with (
            patch(f"{_MODULE}.download_dataset", side_effect=[_SCHEDULES, _IDS, _STATS]),
            redirect_stdout(io.StringIO()) as output,
        ):
            assert main(["--season", "2026", "--execute"]) == 0
        report = json.loads(output.getvalue())
        assert report["identities"]["distinct_players"] == 6
        assert "alpha" not in output.getvalue()
        assert "game-a" not in output.getvalue()

    def test_cli_stops_on_download_failure(self) -> None:
        """
        GIVEN: failure retrieving the first dataset
        WHEN: the CLI is explicitly executed
        THEN: it stops without requesting the other datasets or reporting partial success
        """
        with (
            patch(
                f"{_MODULE}.download_dataset",
                side_effect=NFLverseProbeError("Dataset unavailable."),
            ) as load,
            redirect_stderr(io.StringIO()) as error,
            redirect_stdout(io.StringIO()) as output,
        ):
            assert main(["--season", "2026", "--execute"]) == 1
        load.assert_called_once_with("schedules", 2026)
        assert "Probe failed: Dataset unavailable." in error.getvalue()
        assert not output.getvalue()
