"""Offline validation of schedule/team statistics joins for D/ST coverage."""

import io
import json
from contextlib import redirect_stderr, redirect_stdout
from unittest import TestCase
from unittest.mock import call, patch

from fantasy_football_agent.providers.nflverse_dst_probe import main, probe_dst, summarize_dst
from fantasy_football_agent.providers.nflverse_probe import (
    TEAM_STAT_FIELDS,
    NFLverseProbeError,
    dataset_url,
    summarize_csv,
)

_MODULE = "fantasy_football_agent.providers.nflverse_dst_probe"
_SCHEDULE_HEADER = (
    b"game_id,season,week,game_type,gameday,gametime,home_team,away_team,home_score,away_score\n"
)
_SCHEDULES = (
    _SCHEDULE_HEADER + b"game-a,2026,1,REG,2026-09-01,20:00,A,B,0,7\n"
    b"game-b,2026,2,REG,2026-09-08,20:00,A,C,7,0\n"
    b"game-c,2026,3,REG,2026-09-15,20:00,B,C,NA,\n"
    b"game-old,2025,1,REG,2025-09-01,20:00,A,D,7,0\n"
)
_STAT_HEADER = (
    b"game_id,season,week,team,opponent_team,def_sacks,def_interceptions,"
    b"passing_yards,rushing_yards,sack_yards_lost\n"
)
_STATS = (
    _STAT_HEADER + b"game-a,2026,1,A,B,2,1,100,50,-7\n"
    b"game-a,2026,1,B,A,0,0,150,80,0\n"
    b"game-b,2026,2,A,C,1,0,300,50,-2\n"
    b"game-b,2026,2,C,A,3,2,80,150,-5\n"
    b"game-old,2025,1,D,A,5,1,100,50,-3\n"
)


class TestNFLverseDSTProbe(TestCase):
    """Check the team-game key, reciprocal schedule joins and stat availability."""

    def test_complete_team_pairs_and_season_filter(self) -> None:
        """
        GIVEN: two scored games and an unscored future matchup
        WHEN: team statistics are joined by team and game
        THEN: both sides of scored matchups align and historical records are excluded
        """
        report = summarize_dst(2026, _SCHEDULES, _STATS)
        assert report.games["schedule_rows"] == 3
        assert report.games["schedule_games_with_unique_valid_team_pairs"] == 3
        assert report.games["scored_schedule_games_with_unique_valid_team_pairs"] == 2
        assert report.games["expected_scored_team_games"] == 4
        assert report.games["distinct_team_games"] == 4
        assert report.games["team_games_matching_schedule"] == 4
        assert report.games["scored_schedule_team_games_missing_stats"] == 0
        assert report.games["scored_team_games_with_consistent_opponent_pair"] == 4
        assert report.games["scored_team_games_with_opponent_yard_inputs"] == 4
        assert report.teams == {
            "schedule_teams": 3,
            "team_stats_teams": 3,
            "schedule_teams_missing_stats": 0,
            "stats_teams_missing_schedule": 0,
        }

    def test_missing_columns_and_nonnumeric_values_are_distinguished(self) -> None:
        """
        GIVEN: optional columns absent and values missing, nonnumeric or nonfinite
        WHEN: a team-stat report is produced
        THEN: numeric availability is tracked separately from mere presence
        """
        stats = _STATS.replace(
            b"game-a,2026,1,A,B,2,1,100,50,-7",
            b"game-a,2026,1,A,B,NA,invalid,100,inf,-7",
        )
        report = summarize_dst(2026, _SCHEDULES, stats)
        assert "special_teams_tds" in report.missing_stat_columns
        assert "def_interceptions" not in report.missing_stat_columns
        assert report.nonmissing_stat_counts["def_sacks"] == 3
        assert report.numeric_stat_counts["def_sacks"] == 3
        assert report.nonmissing_stat_counts["def_interceptions"] == 4
        assert report.numeric_stat_counts["def_interceptions"] == 3
        assert report.numeric_stat_counts["rushing_yards"] == 3
        assert report.numeric_stat_counts["sack_yards_lost"] == 4
        assert report.numeric_stat_counts["special_teams_tds"] == 0
        assert report.games["scored_team_games_with_opponent_yard_inputs"] == 3

    def test_missing_and_extra_team_keys_are_counted_explicitly(self) -> None:
        """
        GIVEN: one missing side of a scored matchup and unrelated or future stats
        WHEN: exact team/game keys are compared
        THEN: the report identifies missing, unexpected and unscored matches
        """
        stats = (
            _STATS.replace(b"game-b,2026,2,C,A,3,2,80,150,-5\n", b"")
            + b"game-a,2026,1,X,A,0,0,1,2,0\n"
            b"game-c,2026,3,B,C,0,0,1,2,0\n"
            b"game-x,2026,4,X,B,0,0,1,2,0\n"
        )
        report = summarize_dst(2026, _SCHEDULES, stats)
        assert report.games["scored_schedule_team_games_missing_stats"] == 1
        assert report.games["team_games_missing_schedule"] == 2
        assert report.games["team_games_matching_unscored_schedule"] == 1
        assert report.games["team_games_with_consistent_opponent_pair"] == 2
        assert report.teams["schedule_teams_missing_stats"] == 1
        assert report.teams["stats_teams_missing_schedule"] == 1

    def test_duplicate_or_invalid_keys_not_used_as_consistent_pairs(self) -> None:
        """
        GIVEN: repeated games, invalid keys and duplicate team-stat records
        WHEN: the datasets are compared
        THEN: ambiguous schedule and team/stat keys are excluded from valid pair counts
        """
        schedules = _SCHEDULES + (
            b"game-a,2026,1,REG,2026-09-01,20:00,A,B,0,7\n"
            b"NA,2026,4,REG,2026-09-22,20:00,A,B,0,0\n"
            b"game-d,2026,4,REG,2026-09-22,20:00,A,A,0,0\n"
        )
        stats = _STATS + b"game-b,2026,2,A,C,1,0,300,50,-2\nNA,2026,4,B,A,0,0,1,1,0\n"
        report = summarize_dst(2026, schedules, stats)
        assert report.games["duplicate_schedule_game_id_rows"] == 1
        assert report.games["schedule_rows_with_invalid_game_or_teams"] == 2
        assert report.games["duplicate_team_game_rows"] == 1
        assert report.games["team_stats_rows_missing_game_or_team"] == 1
        assert report.games["unique_matched_team_games"] == 1
        assert report.games["team_games_with_consistent_opponent_pair"] == 0

    def test_mismatched_week_and_opponent_prevent_pairing(self) -> None:
        """
        GIVEN: keyed team-stat rows with an inconsistent week or opponent
        WHEN: schedule metadata are checked
        THEN: neither side is accepted into a consistent opponent pair
        """
        stats = _STATS.replace(b"game-a,2026,1,A,B", b"game-a,2026,9,A,C").replace(
            b"game-b,2026,2,C,A", b"game-b,2026,NA,C,A"
        )
        report = summarize_dst(2026, _SCHEDULES, stats)
        assert report.games["unique_matched_team_games_with_opponent_mismatch"] == 1
        assert report.games["unique_matched_team_games_with_week_mismatch"] == 2
        assert report.games["scored_team_games_with_consistent_opponent_pair"] == 0

    def test_schema_and_empty_season_fail_safely(self) -> None:
        """
        GIVEN: a missing required field, malformed CSV or empty season
        WHEN: the D/ST probe is run
        THEN: it rejects unusable data rather than reporting a complete join
        """
        for schedules, stats in (
            (_SCHEDULE_HEADER, _STATS),
            (_SCHEDULES, _STAT_HEADER),
            (_SCHEDULES, _STAT_HEADER.replace(b",opponent_team", b"")),
            (_SCHEDULES, _STATS + b"unexpected,row\n"),
            (_SCHEDULE_HEADER.replace(b",home_score", b""), _STATS),
        ):
            with (
                self.subTest(schedules=schedules, stats=stats),
                self.assertRaises(NFLverseProbeError),
            ):
                summarize_dst(2026, schedules, stats)

    def test_generic_team_stats_capability_support(self) -> None:
        """
        GIVEN: the seasonal team-stat dataset
        WHEN: the generic capability probe summarizes it
        THEN: it recognizes the new dataset without changing the other selectors
        """
        report = summarize_csv("team-stats", 2026, _STATS)
        assert report.selected_rows == 4
        assert report.distinct_id_counts == {"game_id": 2, "team": 3}
        assert report.joint_coverage == {"team_and_game": 4, "team_and_opponent": 4}
        assert report.nonmissing_counts["def_sacks"] == 4
        assert set(TEAM_STAT_FIELDS).issuperset(report.missing_optional_fields)
        assert dataset_url("team-stats", 2026).endswith("/stats_team/stats_team_week_2026.csv")

    def test_probe_uses_two_approved_data_retrievals(self) -> None:
        """
        GIVEN: mocked schedule and team-stat responses
        WHEN: the D/ST probe executes
        THEN: it calls the shared transport for each dataset exactly once
        """
        with patch(f"{_MODULE}.download_dataset", side_effect=[_SCHEDULES, _STATS]) as load:
            report = probe_dst(2026)
        assert load.call_args_list == [call("schedules", 2026), call("team-stats", 2026)]
        assert report.response_bytes == {"schedules": len(_SCHEDULES), "team-stats": len(_STATS)}

    def test_dry_run_and_invalid_season_do_not_connect(self) -> None:
        """
        GIVEN: a dry run and an invalid season
        WHEN: the CLI is invoked
        THEN: neither invocation performs a download
        """
        with (
            patch(f"{_MODULE}.download_dataset") as load,
            redirect_stdout(io.StringIO()) as output,
            redirect_stderr(io.StringIO()),
        ):
            assert main(["--season", "2026"]) == 0
            assert main(["--season", "26", "--execute"]) == 1
        load.assert_not_called()
        assert output.getvalue().count("Dry run: GET ") == 2
        assert "No data downloaded" in output.getvalue()

    def test_explicit_execution_reports_only_counts(self) -> None:
        """
        GIVEN: mocked public data containing synthetic game and team records
        WHEN: the CLI explicitly executes
        THEN: the JSON output contains aggregate counts, not individual game IDs
        """
        with (
            patch(f"{_MODULE}.download_dataset", side_effect=[_SCHEDULES, _STATS]),
            redirect_stdout(io.StringIO()) as output,
        ):
            assert main(["--season", "2026", "--execute"]) == 0
        report = json.loads(output.getvalue())
        assert report["games"]["team_stats_rows"] == 4
        assert "game-a" not in output.getvalue()

    def test_cli_stops_after_retrieval_failure(self) -> None:
        """
        GIVEN: the first public dataset retrieval fails
        WHEN: the CLI is explicitly executed
        THEN: it emits a safe error and makes no additional retrieval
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
