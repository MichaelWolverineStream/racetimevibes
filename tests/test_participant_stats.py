import json
import re
import unittest
from datetime import UTC, datetime
from unittest import mock
from pathlib import Path
from zoneinfo import ZoneInfo

from scripts import (
    avatar_mirror,
    badge_overrides,
    build_stats,
    highlights,
    participant_stats,
    pokemon_avatars,
    race_archive,
    schedule_archive,
    season_ratings,
)


REPO_ROOT = Path(__file__).resolve().parents[1]
SOURCE_URL = "https://racetime.gg/alttpr-ladder/races/data"
GENERATED_AT = datetime(2026, 9, 17, 12, tzinfo=UTC)


def entrant(user_id, *, status="done", place=None, finish_time=None, user=None):
    return {
        "user": {"id": user_id, "name": user_id} if user is None else user,
        "status": {"value": status},
        "place": place,
        "finish_time": finish_time,
    }


def race(
    name,
    *,
    entrants,
    started_at="2026-09-17T20:00:00.000Z",
    ended_at="2026-09-17T22:00:00.000Z",
    mode="simple",
    info=None,
    status="finished",
    entrants_count=None,
):
    return {
        "name": name,
        "status": {"value": status},
        "started_at": started_at,
        "ended_at": ended_at,
        "cancelled_at": None,
        "entrants_count": len(entrants) if entrants_count is None else entrants_count,
        "entrants": entrants,
        "info": info or f"Step Ladder Series - [{mode}] - Open",
    }


def placed_race(name, order, **kwargs):
    entrants = [
        entrant(user_id, place=index + 1, finish_time=f"PT{index + 10}M")
        for index, user_id in enumerate(order)
    ]
    return race(name, entrants=entrants, **kwargs)


def payload(
    races,
    current_names=None,
    avatar_observations=None,
    bios=None,
    pokemon=None,
    schedule=None,
    ledgers=None,
    schedule_modes=None,
    season_names=None,
    badge_overrides=None,
    preset_slots=None,
    schedule_counted_through=None,
):
    # Each race file was fetched when its race ended.
    envelopes = [{"fetched_at": item["ended_at"], "race": item} for item in races]
    if schedule and schedule_modes is None:
        schedule_modes = [{"id": 1, "archetype": 1, "name": "Open"}]
    return participant_stats.build_participant_payload(
        build_stats.included_race_contexts(
            races, schedule_archive.season_spans(schedule or [])
        ),
        source_url=SOURCE_URL,
        timezone_label="Eastern Time",
        timezone_name=build_stats.SCHEDULE_TIMEZONE_NAME,
        generated_at=GENERATED_AT,
        current_names=current_names,
        envelopes=envelopes,
        avatar_observations=avatar_observations,
        bios=bios,
        pokemon=pokemon,
        schedule=schedule,
        ledgers=ledgers,
        schedule_modes=schedule_modes,
        season_names=season_names,
        badge_overrides=badge_overrides,
        preset_slots=preset_slots,
        schedule_counted_through=schedule_counted_through,
    )


def leaderboard(result, mode):
    for board in result["leaderboards"]:
        if board["mode"] == mode:
            return board["rows"]
    raise AssertionError(f"No leaderboard for mode {mode!r}")


def row_for(result, mode, name):
    index = next(
        position
        for position, player in enumerate(result["players"])
        if player["name"] == name
    )
    for row in leaderboard(result, mode):
        if row["p"] == index:
            return row
    raise AssertionError(f"No {mode!r} row for {name!r}")


def ranked_names(result, mode):
    return [result["players"][row["p"]]["name"] for row in leaderboard(result, mode)]


class FinishTimeTests(unittest.TestCase):
    def test_parses_hours_minutes_and_seconds(self):
        self.assertEqual(participant_stats.parse_finish_seconds("PT1H23M45S"), 5025)

    def test_exact_seconds_keep_the_fraction(self):
        self.assertAlmostEqual(participant_stats.parse_finish_seconds("PT1M0.61S"), 60.61)
        self.assertAlmostEqual(participant_stats.parse_finish_seconds("PT45.4S"), 45.4)

    def test_parses_day_component(self):
        self.assertEqual(participant_stats.parse_finish_seconds("P1DT2H"), 93600)

    def test_missing_time_is_none(self):
        self.assertIsNone(participant_stats.parse_finish_seconds(None))

    def test_rejects_malformed_duration(self):
        for value in ("", "P", "PT", "1H23M", "garbage", "PT1X"):
            with self.subTest(value=value):
                with self.assertRaisesRegex(
                    participant_stats.ParticipantDataError, "ISO 8601 duration"
                ):
                    participant_stats.parse_finish_seconds(value)

    def test_rejects_non_string_duration(self):
        with self.assertRaisesRegex(
            participant_stats.ParticipantDataError, "is not a string"
        ):
            participant_stats.parse_finish_seconds(45)


class EntrantNormalizationTests(unittest.TestCase):
    def test_maps_known_and_unknown_statuses(self):
        result = payload(
            [
                race(
                    "statuses",
                    entrants=[
                        entrant("done-racer", place=1, finish_time="PT10M"),
                        entrant("dnf-racer", status="dnf"),
                        entrant("dq-racer", status="dq"),
                        entrant("odd-racer", status="in_progress"),
                    ],
                )
            ]
        )
        codes = {
            result["players"][entry[0]]["name"]: entry[2]
            for entry in result["races"][0]["e"]
        }
        self.assertEqual(codes["done-racer"], 0)
        self.assertEqual(codes["dnf-racer"], 1)
        self.assertEqual(codes["dq-racer"], 2)
        self.assertEqual(codes["odd-racer"], 3)
        self.assertEqual(
            result["diagnostics"]["status_counts"],
            {"done": 1, "dnf": 1, "dq": 1, "in_progress": 1},
        )

    def test_unidentified_entrant_is_dropped_but_still_counted(self):
        result = payload(
            [
                race(
                    "anonymous",
                    entrants=[
                        entrant("known", place=1, finish_time="PT10M"),
                        entrant("ignored", user={"id": None, "name": "Ghost"}),
                    ],
                )
            ]
        )
        self.assertEqual(result["races"][0]["n"], 2)
        self.assertEqual(len(result["races"][0]["e"]), 1)
        self.assertEqual(result["diagnostics"]["unidentified_entry_count"], 1)
        self.assertEqual(len(result["players"]), 1)

    def test_falls_back_to_user_id_when_name_is_missing(self):
        result = payload(
            [
                race(
                    "nameless",
                    entrants=[
                        entrant("abc123", user={"id": "abc123"}),
                        entrant("other", place=1),
                    ],
                )
            ]
        )
        self.assertIn(("abc123", "abc123"), [(p["id"], p["name"]) for p in result["players"]])

    def test_latest_race_name_wins_without_a_current_name(self):
        result = payload(
            [
                placed_race("early", ["ana"], started_at="2026-03-01T20:00:00.000Z")
                | {"entrants": [entrant("ana", user={"id": "ana", "name": "Old Ana"})]},
                placed_race("late", ["ana"], started_at="2026-03-02T20:00:00.000Z")
                | {"entrants": [entrant("ana", user={"id": "ana", "name": "New Ana"})]},
            ]
        )
        self.assertEqual([player["name"] for player in result["players"]], ["New Ana"])

    def test_current_name_overrides_race_names(self):
        result = payload(
            [placed_race("solo", ["ana", "ben"])],
            current_names={"ana": "Renamed Ana", "absent": "Not In Races"},
        )
        self.assertEqual(
            [(player["id"], player["name"]) for player in result["players"]],
            [("ben", "ben"), ("ana", "Renamed Ana")],
        )

    def test_rejects_duplicate_entrant_identity(self):
        with self.assertRaisesRegex(
            participant_stats.ParticipantDataError, "duplicate entrant user ID"
        ):
            payload([race("dupes", entrants=[entrant("same"), entrant("same")])])

    def test_rejects_invalid_place(self):
        with self.assertRaisesRegex(
            participant_stats.ParticipantDataError, "not a positive integer"
        ):
            payload([race("bad-place", entrants=[entrant("racer", place=0)])])


    def test_highlights_status_codes_match(self):
        self.assertEqual(highlights.DONE_STATUS_CODE, participant_stats.STATUS_CODES["done"])
        self.assertEqual(highlights.DNF_STATUS_CODE, participant_stats.STATUS_CODES["dnf"])


def sized_race(name, size, *top, **kwargs):
    """A race of `size` entrants: `top` finish 1st, 2nd, ...; fillers take the rest."""
    fillers = [f"fill-{index}" for index in range(size - len(top))]
    return placed_race(name, [*top, *fillers], **kwargs)


class LeaderboardTests(unittest.TestCase):
    def test_counts_medals_per_mode_and_overall(self):
        result = payload(
            [
                sized_race("r1", 6, "ana", "ben", "cid", mode="keys"),
                sized_race("r2", 6, "ben", "ana", "cid", mode="fun"),
                sized_race("r3", 4, "cid", "ana", mode="fun"),
            ]
        )
        self.assertEqual(result["modes"], ["fun", "keys"])

        keys_row = row_for(result, "keys", "ana")
        self.assertEqual((keys_row["wins"], keys_row["gold"], keys_row["silver"]), (1, 1, 0))

        overall_row = row_for(result, "all", "ana")
        self.assertEqual(
            (overall_row["wins"], overall_row["gold"], overall_row["silver"], overall_row["races"]),
            (1, 1, 2, 3),
        )
        self.assertEqual(overall_row["podiums"], 3)
        cid = row_for(result, "all", "cid")
        self.assertEqual((cid["wins"], cid["gold"], cid["bronze"], cid["podiums"]), (1, 1, 2, 3))

    def test_first_in_a_big_field_is_a_win_and_a_diamond(self):
        result = payload([sized_race("big", 10, "ana", "ben", "cid", "dee", "eve")])
        expected = {
            "ana": (1, 1, 0, 0, 0),
            "ben": (0, 0, 1, 0, 0),
            "cid": (0, 0, 0, 1, 0),
            "dee": (0, 0, 0, 0, 1),
            "eve": (0, 0, 0, 0, 0),
        }
        for name, counts in expected.items():
            row = row_for(result, "all", name)
            keys = ("wins", "diamond", "gold", "silver", "bronze")
            self.assertEqual(tuple(row[key] for key in keys), counts, name)
            self.assertEqual(row["podiums"], sum(counts[1:]), name)

    def test_second_of_two_earns_no_medal(self):
        result = payload([sized_race("duel", 2, "ana", "ben")])
        ben = row_for(result, "all", "ben")
        self.assertEqual((ben["races"], ben["wins"], ben["podiums"]), (1, 0, 0))
        self.assertEqual(row_for(result, "all", "ana")["gold"], 1)

    def test_sorts_by_medal_then_races_then_name(self):
        races = [
            sized_race("g1", 10, "zed"),
            sized_race("g2", 6, "aaa"),
            sized_race("g3", 6, "aaa"),
            sized_race("g4", 6, "bbb"),
            sized_race("g5", 6, "fill-x", "bbb"),
            sized_race("g6", 6, "ccc"),
            sized_race("g7", 6, "fill-x", "fill-y", "ccc"),
            sized_race("g8", 6, "ddd"),
            sized_race("g9", 6, "fill-x", "fill-y", "ddd"),
            sized_race("g10", 6, "fill-x", "fill-y", "fill-z", "ddd"),
            sized_race("g11", 6, "eee"),
            sized_race("g12", 6, "fill-x", "fill-y", "eee"),
            sized_race("g13", 6, "mmm"),
            sized_race("g14", 6, "fill-x", "fill-y", "mmm"),
        ]
        tracked = {"zed", "aaa", "bbb", "ccc", "ddd", "eee", "mmm"}
        order = [name for name in ranked_names(payload(races), "all") if name in tracked]
        self.assertEqual(order, ["zed", "aaa", "bbb", "ddd", "ccc", "eee", "mmm"])

    def test_payload_publishes_the_medal_tiers(self):
        result = payload([sized_race("one", 2, "ana", "ben")])
        self.assertEqual(
            result["medal_tiers"], [[f, list(m)] for f, m in highlights.MEDAL_TIERS]
        )

    def test_time_stats_cover_finishers_only(self):
        result = payload(
            [
                race(
                    "times-1",
                    entrants=[
                        entrant("racer", place=1, finish_time="PT10M"),
                        entrant("rival", place=2, finish_time="PT20M"),
                    ],
                ),
                race(
                    "times-2",
                    started_at="2026-09-18T20:00:00.000Z",
                    entrants=[
                        entrant("racer", place=1, finish_time="PT30M"),
                        entrant("rival", status="dnf"),
                    ],
                ),
            ]
        )
        racer = row_for(result, "all", "racer")
        self.assertEqual(racer["median_seconds"], 1200)

        rival = row_for(result, "all", "rival")
        self.assertEqual((rival["races"], rival["dnf"]), (2, 1))
        self.assertEqual(rival["median_seconds"], 1200)

    def test_time_stats_are_null_without_finishes(self):
        result = payload(
            [
                race(
                    "dnf-only",
                    entrants=[
                        entrant("quitter", status="dnf"),
                        entrant("banned", status="dq"),
                    ],
                )
            ]
        )
        quitter = row_for(result, "all", "quitter")
        self.assertIsNone(quitter["median_seconds"])
        self.assertEqual((quitter["dnf"], quitter["dq"]), (1, 0))
        self.assertEqual(row_for(result, "all", "banned")["dq"], 1)

    def test_finisher_without_place_is_not_a_medalist(self):
        result = payload(
            [
                race(
                    "no-place",
                    entrants=[
                        entrant("ghost", finish_time="PT10M"),
                        entrant("solid", place=1, finish_time="PT11M"),
                    ],
                )
            ]
        )
        ghost = row_for(result, "all", "ghost")
        self.assertEqual((ghost["races"], ghost["wins"], ghost["dnf"]), (1, 0, 1))
        self.assertEqual(result["diagnostics"]["finishes_without_place"], 1)


class PayloadShapeTests(unittest.TestCase):
    def test_badges_given_by_hand_unlock_in_the_last_race_that_day_and_publish_their_notes(self):
        races = [
            placed_race("early", ["ana", "bob"], started_at="2026-03-01T20:00:00.000Z"),
            placed_race("late", ["bob", "ana"], started_at="2026-03-01T23:00:00.000Z"),
            placed_race("next day", ["ana", "bob"], started_at="2026-03-02T20:00:00.000Z"),
        ]
        result = payload(
            races,
            badge_overrides=[
                badge_overrides.Override("ana", "hat_trick", "2026-03-01", "Given by hand."),
                badge_overrides.Override("bob", "sniper", "2026-03-01", None),
            ],
        )
        players = {player["id"]: player for player in result["players"]}
        self.assertEqual(players["ana"]["badges"]["hat_trick"], 1)
        self.assertEqual(players["bob"]["badges"]["sniper"], 1)
        self.assertEqual(players["ana"]["badge_notes"], {"hat_trick": "Given by hand."})
        self.assertNotIn("badge_notes", players["bob"])
        self.assertNotIn("badge_notes", payload(races)["players"][0])

    def test_a_badge_given_by_hand_on_a_day_the_racer_missed_fails(self):
        races = [placed_race("only", ["ana"], started_at="2026-03-01T20:00:00.000Z")]
        missed = [badge_overrides.Override("ana", "hat_trick", "2026-03-02", None)]
        with self.assertRaisesRegex(badge_overrides.BadgeOverridesError, "ana entered no included race"):
            payload(races, badge_overrides=missed)

    def test_races_are_ordered_oldest_first(self):
        result = payload(
            [
                placed_race("late", ["ana"], started_at="2026-03-02T20:00:00.000Z"),
                placed_race("early", ["ana"], started_at="2026-03-01T20:00:00.000Z"),
                placed_race("middle", ["ana"], started_at="2026-03-01T23:00:00.000Z"),
            ]
        )
        self.assertEqual(
            [race_row["r"] for race_row in result["races"]],
            ["early", "middle", "late"],
        )

    def test_records_eastern_start_hour_on_both_sides_of_dst(self):
        result = payload(
            [
                placed_race(
                    "winter",
                    ["ana"],
                    started_at="2026-01-15T03:30:00.000Z",
                    ended_at="2026-01-15T05:30:00.000Z",
                ),
                placed_race(
                    "summer",
                    ["ana"],
                    started_at="2026-07-15T03:30:00.000Z",
                    ended_at="2026-07-15T05:30:00.000Z",
                ),
            ]
        )
        self.assertEqual(
            [(race_row["r"], race_row["d"], race_row["u"]) for race_row in result["races"]],
            # Unix seconds of 2026-01-15T03:30Z and 2026-07-15T03:30Z.
            [("winter", "2026-01-14", 1768447800), ("summer", "2026-07-14", 1784086200)],
        )

    def test_filtering_matches_the_dashboard_aggregate(self):
        races = [
            placed_race("keep-1", ["ana", "ben"]),
            placed_race("keep-2", ["ana", "ben"], mode="keys"),
            placed_race("ladder-test", ["ana", "ben"], mode="ladder test"),
            race("cancelled", entrants=[entrant("ana")], status="cancelled"),
        ]
        stats = build_stats.aggregate_races(
            races, schedule=[], modes=[], generated_at=GENERATED_AT
        )
        result = payload(races)
        self.assertEqual(
            len(result["races"]), stats["source"]["included_race_count"]
        )
        self.assertEqual(
            result["diagnostics"]["entry_count"]
            + result["diagnostics"]["unidentified_entry_count"],
            stats["source"]["included_entrant_count"],
        )

    def test_requires_at_least_one_race(self):
        with self.assertRaisesRegex(
            participant_stats.ParticipantDataError, "No races were supplied"
        ):
            payload([])

    def test_omits_sensitive_racetime_fields(self):
        result = payload(
            [
                race(
                    "private",
                    entrants=[
                        {
                            "user": {
                                "id": "abc123",
                                "name": "Visible",
                                "full_name": "Visible#1234",
                                "discriminator": "1234",
                                "avatar": "https://example.test/a.png",
                                "pronouns": "they/them",
                                "flair": "moderator",
                                "twitch_name": "visible",
                                "twitch_channel": "https://twitch.tv/visible",
                            },
                            "status": {"value": "done"},
                            "place": 1,
                            "finish_time": "PT10M",
                            "score": 833,
                            "score_change": 12,
                            "comment": "good race",
                        }
                    ],
                )
            ]
        )
        serialized = json.dumps(result)
        for forbidden in (
            "full_name",
            "discriminator",
            "pronouns",
            "flair",
            "twitch_name",
            "twitch_channel",
            "comment",
            "score",
            "Visible#1234",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, serialized)
        self.assertEqual(
            [(player["id"], player["name"]) for player in result["players"]],
            [("abc123", "Visible")],
        )
        self.assertNotIn("a", result["players"][0])


class SchemaThreeTests(unittest.TestCase):
    def avatar_races(self):
        def with_avatar(user_id, avatar):
            return entrant(
                user_id,
                place=1 if user_id == "ana" else 2,
                finish_time="PT10M" if user_id == "ana" else "PT11M",
                user={"id": user_id, "name": user_id, "avatar": avatar},
            )

        return [
            race(
                "early",
                started_at="2026-03-01T20:00:00.000Z",
                ended_at="2026-03-01T22:00:00.000Z",
                entrants=[
                    with_avatar("ana", "https://racetime.gg/media/old.png"),
                    with_avatar("ben", "https://evil.example/x.png"),
                ],
            ),
            race(
                "late",
                started_at="2026-03-02T20:00:00.000Z",
                ended_at="2026-03-02T22:00:00.000Z",
                entrants=[
                    with_avatar("ana", "https://racetime.gg/media/new-1.jpg"),
                    with_avatar("ben", "https://racetime.gg/media/../x.png"),
                ],
            ),
        ]

    @staticmethod
    def avatars(result):
        return {player["name"]: player.get("a") for player in result["players"]}

    def test_avatar_is_the_mirror_name_of_the_latest_race_avatar(self):
        result = payload(self.avatar_races())
        self.assertEqual(
            self.avatars(result),
            {
                "ana": avatar_mirror.mirror_name("https://racetime.gg/media/new-1.jpg"),
                "ben": None,
            },
        )
        self.assertRegex(self.avatars(result)["ana"], r"^[0-9a-f]{16}\.webp$")

    def test_avatar_precedence_among_races_and_observations(self):
        latest = avatar_mirror.mirror_name("https://racetime.gg/media/new-1.jpg")
        fresh = "https://racetime.gg/media/fresh.png"
        stale = "https://racetime.gg/media/stale.png"
        cases = {
            "an off-origin latest avatar drops an older one": (
                "https://evil.example/x.png",
                {},
                None,
            ),
            "a newer leaderboard observation beats the latest race": (
                None,
                {"ana": [fresh, "2026-03-05T00:00:00Z"]},
                avatar_mirror.mirror_name(fresh),
            ),
            "an older leaderboard observation loses to the latest race": (
                None,
                {"ana": [stale, "2026-03-01T00:00:00Z"]},
                latest,
            ),
            "a newer null observation removes the avatar": (
                None,
                {"ana": [None, "2026-03-05T00:00:00Z"]},
                None,
            ),
        }
        for label, (late_avatar, observations, expected) in cases.items():
            with self.subTest(label):
                races = self.avatar_races()
                if late_avatar:
                    races[1]["entrants"][0]["user"]["avatar"] = late_avatar
                result = payload(races, avatar_observations=observations)
                ana = next(player for player in result["players"] if player["id"] == "ana")
                if expected is None:
                    self.assertNotIn("a", ana)
                else:
                    self.assertEqual(ana["a"], expected)

    def test_percent_encoded_avatar_is_published(self):
        races = self.avatar_races()
        races[1]["entrants"][1]["user"]["avatar"] = (
            "https://racetime.gg/media/Petit_chat_pott%C3%A9.jpg"
        )
        self.assertRegex(self.avatars(payload(races))["ben"], r"^[0-9a-f]{16}\.webp$")

    def test_observations_for_unknown_racers_add_no_player(self):
        result = payload(
            self.avatar_races(),
            avatar_observations={
                "ghost": ["https://racetime.gg/media/g.png", "2026-03-05T00:00:00Z"]
            },
        )
        self.assertEqual({player["id"] for player in result["players"]}, {"ana", "ben"})

    @staticmethod
    def two_races_one_with_a_preset():
        return payload(
            [
                placed_race("one", ["ana", "ben", "cid"], info="Step Ladder Series - [keys] - Open"),
                placed_race(
                    "two",
                    ["ben", "ana"],
                    started_at="2026-09-18T20:00:00.000Z",
                    info="Step Ladder Series - [simple]",
                ),
            ]
        )

    def test_the_payload_carries_the_schema_version(self):
        result = self.two_races_one_with_a_preset()
        self.assertEqual(result["schema_version"], participant_stats.PARTICIPANT_SCHEMA_VERSION)

    def test_players_carry_rating_fields_and_none_of_the_retired_ones(self):
        result = self.two_races_one_with_a_preset()
        for player in result["players"]:
            for key in ("rating", "mu", "sigma", "finishes", "mode_ratings", "badges",
                        "badge_counts", "progress", "streaks"):
                self.assertIn(key, player)
            self.assertNotIn("rd", player)
            self.assertNotIn("pbs", player)
            self.assertNotIn("best_preset", player)
            self.assertNotIn("provisional", player)

    def test_race_rows_carry_integer_ratings_and_no_season_without_a_schedule(self):
        result = self.two_races_one_with_a_preset()
        for race_row in result["races"]:
            self.assertNotIn("s", race_row)
            for entry in race_row["e"]:
                self.assertEqual(len(entry), 8)
                self.assertIsInstance(entry[4], int)
                self.assertIsInstance(entry[5], int)
                # Without a schedule no race has a season.
                self.assertEqual(entry[6:], [None, None])
        self.assertEqual(result["seasons"], [])

    def test_a_race_without_a_preset_has_no_preset_index_and_is_counted(self):
        result = self.two_races_one_with_a_preset()
        self.assertEqual(result["races"][1]["p"], None)
        self.assertEqual(result["diagnostics"]["races_without_preset"], 1)

    def test_mode_ratings_cover_only_the_modes_a_racer_raced(self):
        result = payload(
            [
                placed_race("one", ["ana", "ben", "cid"], info="Step Ladder Series - [keys] - Open"),
                placed_race(
                    "two",
                    ["ben", "ana"],
                    started_at="2026-09-18T20:00:00.000Z",
                    info="Step Ladder Series - [simple]",
                ),
                placed_race(
                    "three",
                    ["ana", "ben"],
                    started_at="2026-09-19T20:00:00.000Z",
                    info="Step Ladder Series - [simple]",
                ),
            ]
        )
        by_id = {player["id"]: player for player in result["players"]}
        modes = {row["m"] for row in result["races"]}
        self.assertEqual(len(modes), 2)
        self.assertEqual(list(by_id["cid"]["mode_ratings"]), [str(result["races"][0]["m"])])
        self.assertEqual(set(by_id["ana"]["mode_ratings"]), {str(mode) for mode in modes})
        last = {}
        for race_row in result["races"]:
            for entry in race_row["e"]:
                last[(entry[0], race_row["m"])] = entry[5]
        index = {player["id"]: i for i, player in enumerate(result["players"])}
        for player_id, player in by_id.items():
            self.assertEqual(
                list(player["mode_ratings"]), sorted(player["mode_ratings"], key=int)
            )
            for key, fields in player["mode_ratings"].items():
                self.assertEqual(set(fields), {"rating", "finishes"})
                self.assertEqual(fields["rating"], last[(index[player_id], int(key))])
        simple = str(result["races"][1]["m"])
        self.assertEqual(by_id["ana"]["mode_ratings"][simple]["finishes"], 2)
        self.assertEqual(by_id["ana"]["finishes"], 3)

    def test_presets_are_sorted_by_mode_then_name_and_indexed_by_races(self):
        result = payload(
            [
                placed_race("a", ["ana", "ben"], mode="keys",
                            info="Step Ladder Series - [keys] - beta"),
                placed_race("b", ["ana", "ben"], mode="fun",
                            info="Step Ladder Series - [fun] - Zed",
                            started_at="2026-09-18T20:00:00.000Z"),
                placed_race("c", ["ana", "ben"], mode="keys",
                            info="Step Ladder Series - [keys] - Alpha",
                            started_at="2026-09-19T20:00:00.000Z"),
            ]
        )
        self.assertEqual(
            [(preset["m"], preset["n"]) for preset in result["presets"]],
            [(0, "Zed"), (1, "Alpha"), (1, "beta")],
        )
        self.assertEqual([race_row["p"] for race_row in result["races"]], [2, 0, 1])
        self.assertEqual(result["diagnostics"]["races_without_preset"], 0)

    def test_comment_text_is_never_published(self):
        result = payload(
            [
                race(
                    "chatty",
                    entrants=[
                        {**entrant("ana", place=1, finish_time="PT10M"), "comment": "secret"},
                        entrant("ben", place=2, finish_time="PT11M"),
                    ],
                )
            ]
        )
        self.assertNotIn("secret", json.dumps(result))
        self.assertNotIn('"comment"', json.dumps(result))

    def test_a_comment_that_is_not_blank_counts_toward_yap(self):
        result = payload(
            [
                race(
                    "chatty",
                    entrants=[
                        {**entrant("ana", place=1, finish_time="PT10M"), "comment": "gg"},
                        {**entrant("ben", place=2, finish_time="PT11M"), "comment": "   "},
                    ],
                )
            ]
        )
        progress = {player["id"]: player["progress"] for player in result["players"]}
        self.assertEqual(progress["ana"]["yap"], 1)
        self.assertEqual(progress["ben"]["yap"], 0)

    def test_alphabetical_badges_keep_the_names_of_race_time(self):
        entrants = [
            entrant(
                f"id-{name}",
                place=index + 1,
                finish_time=f"PT{index + 10}M",
                user={"id": f"id-{name}", "name": name},
            )
            for index, name in enumerate(["ana", "ben", "cid", "dee", "eve"])
        ]
        result = payload([race("abc", entrants=entrants)], current_names={"id-ana": "Zed"})
        self.assertIn("Zed", [player["name"] for player in result["players"]])
        for player in result["players"]:
            self.assertIn("step_letter", player["badges"])
        self.assertNotIn('"ana"', json.dumps(result))


def avatar_change_races():
    """Four racers over three races. ana, ben and dan change avatar; cid never does.

    The races end at 22:00Z, except the one that shows ben's new avatar, which ends at
    02:00Z the next day: still the previous evening in Eastern Time.
    """
    def with_avatar(user_id, place, avatar):
        return entrant(
            user_id,
            place=place,
            finish_time=f"PT{10 + place}M",
            user={"id": user_id, "name": user_id, "avatar": avatar},
        )

    def day(name, start, end, avatars):
        return race(
            name,
            started_at=start,
            ended_at=end,
            entrants=[with_avatar(u, i + 1, a) for i, (u, a) in enumerate(avatars)],
        )

    m = "https://racetime.gg/media/"
    return [
        day(
            "one",
            "2026-03-01T20:00:00.000Z",
            "2026-03-01T22:00:00.000Z",
            [("ana", f"{m}a1.png"), ("ben", f"{m}b1.png"), ("cid", f"{m}c1.png"), ("dan", f"{m}d1.png")],
        ),
        day(
            "two",
            "2026-03-02T20:00:00.000Z",
            "2026-03-02T22:00:00.000Z",
            [("ana", f"{m}a2.png"), ("ben", f"{m}b1.png"), ("cid", f"{m}c1.png"), ("dan", f"{m}d1.png")],
        ),
        day(
            "three",
            "2026-03-03T00:30:00.000Z",
            "2026-03-04T02:00:00.000Z",
            [("ana", f"{m}a2.png"), ("ben", f"{m}b2.png"), ("cid", f"{m}c1.png"), ("dan", f"{m}d2.png")],
        ),
    ]


def schedule_slot(slot_id, season, when):
    seconds = int(datetime.fromisoformat(when.replace("Z", "+00:00")).timestamp())
    return {"id": slot_id, "raceId": None, "season": season, "time": str(seconds), "mode": 1}


# Season 1 runs daily slots from 2026-09-01, season 2 from 2026-09-15, at 20:00 UTC.
SEASON_SCHEDULE = [
    schedule_slot(day, 1, f"2026-09-{day:02d}T20:00:00Z") for day in range(1, 11)
] + [schedule_slot(day, 2, f"2026-09-{day:02d}T20:00:00Z") for day in range(15, 25)]


class SeasonPayloadTests(unittest.TestCase):
    def races(self):
        return [
            placed_race("early", ["ana", "ben"], started_at="2026-08-20T20:00:00.000Z"),
            placed_race("one-a", ["ana", "ben", "cid"], started_at="2026-09-01T20:00:00.000Z"),
            placed_race(
                "one-b",
                ["ben", "ana"],
                started_at="2026-09-02T20:00:00.000Z",
                info="Step Ladder Series - [keys]",
            ),
            placed_race("break", ["cid", "ana"], started_at="2026-09-12T20:00:00.000Z"),
            placed_race("two-a", ["cid", "ana", "ben"], started_at="2026-09-15T20:00:00.000Z"),
            placed_race("two-b", ["ana", "cid"], started_at="2026-09-16T20:00:00.000Z"),
        ]

    def by_name(self, result):
        return {race_row["r"]: race_row for race_row in result["races"]}

    def test_each_race_gets_the_season_it_started_in(self):
        result = payload(self.races(), schedule=SEASON_SCHEDULE)
        seasons = {name: race_row.get("s") for name, race_row in self.by_name(result).items()}
        # The race in the break between the seasons is left out altogether.
        self.assertEqual(
            seasons,
            {"early": None, "one-a": 1, "one-b": 1, "two-a": 2, "two-b": 2},
        )
        self.assertEqual(
            result["seasons"],
            [
                {"n": 1, "first": "2026-09-01", "last": "2026-09-02", "ended": True},
                {"n": 2, "first": "2026-09-15", "last": "2026-09-16", "ended": False},
            ],
        )
        self.assertEqual(self.by_name(result)["early"]["e"][0][6:], [None, None])
        self.assertEqual(
            result["diagnostics"]["seasons"],
            {
                "stray_slots": 0,
                "races_without_season": 1,
                "left_out_of_locked_seasons": 0,
                "mismatched_locked_races": 0,
            },
        )

    def test_a_season_is_rated_on_its_races_alone(self):
        races = self.races()
        result = self.by_name(payload(races, schedule=SEASON_SCHEDULE))
        alone = self.by_name(payload(races[4:]))
        for name in ("two-a", "two-b"):
            season_points = [entry[6:] for entry in result[name]["e"]]
            overall_alone = [entry[4:6] for entry in alone[name]["e"]]
            self.assertEqual(season_points, overall_alone)
        # A veteran of season 1 restarts like a newcomer in season 2.
        self.assertNotEqual(result["two-a"]["e"][1][4], result["two-a"]["e"][1][6])

    def test_a_season_mode_rating_is_per_mode_inside_the_season(self):
        result = self.by_name(payload(self.races(), schedule=SEASON_SCHEDULE))
        # one-b is ana's and ben's first keys race of season 1, so their mode points
        # are a debut, while their season points carry one-a.
        alone = self.by_name(payload([self.races()[2]]))["one-b"]
        self.assertEqual([entry[7] for entry in result["one-b"]["e"]], [entry[4] for entry in alone["e"]])
        self.assertNotEqual([entry[6] for entry in result["one-b"]["e"]], [entry[7] for entry in result["one-b"]["e"]])

    def ledger(self, result, season, bump):
        """A ledger of `season` as `result` publishes it, with every point raised by `bump`."""
        races = [race_row for race_row in result["races"] if race_row.get("s") == season]
        ledger = season_ratings.ledger_payload(
            season,
            datetime(2026, 9, 1, 20, tzinfo=UTC),
            datetime(2026, 9, 15, 20, tzinfo=UTC),
            result,
            races,
        )
        for race_row in ledger["races"]:
            for entry in race_row["e"]:
                entry[1] += bump
                entry[2] += bump
        return season_ratings.parse_ledger(ledger, "test ledger")

    def test_a_locked_season_keeps_its_ledger_points_whatever_the_rating_says(self):
        races = self.races()
        open_result = payload(races, schedule=SEASON_SCHEDULE)
        locked = payload(races, schedule=SEASON_SCHEDULE, ledgers={1: self.ledger(open_result, 1, 7)})
        before, after = self.by_name(open_result), self.by_name(locked)
        for name in ("one-a", "one-b"):
            self.assertEqual(
                [[points + 7 for points in entry[6:]] for entry in before[name]["e"]],
                [entry[6:] for entry in after[name]["e"]],
            )
        for name in ("two-a", "two-b"):
            self.assertEqual(before[name], after[name])

    def test_a_ledger_of_the_same_rating_changes_nothing(self):
        races = self.races()
        open_result = payload(races, schedule=SEASON_SCHEDULE)
        locked = payload(races, schedule=SEASON_SCHEDULE, ledgers={1: self.ledger(open_result, 1, 0)})
        self.assertEqual(open_result, locked)

    def test_a_race_a_locked_season_does_not_hold_gets_no_season(self):
        races = self.races()
        ledger = self.ledger(payload(races, schedule=SEASON_SCHEDULE), 1, 0)
        late = placed_race("late", ["ben", "cid"], started_at="2026-09-05T20:00:00.000Z")
        result = payload(races + [late], schedule=SEASON_SCHEDULE, ledgers={1: ledger})
        self.assertNotIn("s", self.by_name(result)["late"])
        self.assertEqual(result["diagnostics"]["seasons"]["left_out_of_locked_seasons"], 1)

    def test_a_locked_race_that_no_longer_matches_its_ledger_gets_no_season(self):
        races = self.races()
        ledger = self.ledger(payload(races, schedule=SEASON_SCHEDULE), 1, 0)
        races[1] = placed_race(
            "one-a",
            ["ana", "ben", "cid"],
            started_at="2026-09-01T20:00:00.000Z",
            info="Step Ladder Series - [inverted]",
        )
        result = payload(races, schedule=SEASON_SCHEDULE, ledgers={1: ledger})
        self.assertNotIn("s", self.by_name(result)["one-a"])
        self.assertEqual(result["diagnostics"]["seasons"]["mismatched_locked_races"], 1)


class AvatarChangesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalogue = pokemon_avatars.load_catalogue()

    def changes(self, **kwargs):
        result = payload(avatar_change_races(), **kwargs)
        names = [player["name"] for player in result["players"]]
        return result, [[names[index], date] for index, date in result["avatar_changes"]]

    def test_changes_are_newest_first_with_eastern_dates(self):
        _result, changes = self.changes()
        # ben and dan changed at 02:00Z on 03-04, which is 21:00 on 03-03 in Eastern Time.
        # They tie, so the lower player index (ben) goes first; ana changed on 03-02.
        self.assertEqual(
            changes, [["ben", "2026-03-03"], ["dan", "2026-03-03"], ["ana", "2026-03-02"]]
        )

    def test_a_favourite_hides_the_upload_change(self):
        # ana's upload changed on 03-02, but her favourite Pokémon replaces it.
        bios = {"ana": ["My favourite pokemon is: Pikachu", "2026-03-05T00:00:00Z", None, []]}
        result, changes = self.changes(bios=bios, pokemon=self.catalogue)
        self.assertEqual({player["id"]: player.get("a") for player in result["players"]}["ana"], "pokemon-25.png")
        self.assertEqual([name for name, _date in changes], ["ben", "dan"])

    def test_a_random_favourite_hides_the_upload_change(self):
        bios = {"ana": ["fav pokemon: random", "2026-03-05T00:00:00Z", None, []]}
        result, changes = self.changes(bios=bios, pokemon=self.catalogue)
        avatar = {player["id"]: player.get("a") for player in result["players"]}["ana"]
        self.assertIsNotNone(pokemon_avatars.sprite_path(avatar))
        self.assertEqual([name for name, _date in changes], ["ben", "dan"])

    def test_naming_random_is_listed_at_its_eastern_date(self):
        bios = {"ana": ["fav pokemon: random", "2026-03-08T00:00:00Z", "2026-03-07T15:00:00Z", [["hi", None]]]}
        _result, changes = self.changes(bios=bios, pokemon=self.catalogue)
        self.assertEqual(changes[0], ["ana", "2026-03-07"])

    def test_a_favourite_holder_with_a_changed_upload_but_the_same_favourite_is_not_listed(self):
        pikachu = "My favourite pokemon is: Pikachu"
        bios = {"ana": [pikachu + "!", "2026-03-09T00:00:00Z", "2026-03-08T00:00:00Z", [[pikachu, None]]]}
        _result, changes = self.changes(bios=bios, pokemon=self.catalogue)
        self.assertNotIn("ana", [name for name, _date in changes])

    def test_an_added_favourite_is_listed_at_its_eastern_date(self):
        # 03:00Z on 03-07 is 22:00 on 03-06 in Eastern Time (still standard time).
        bios = {"cid": ["My favourite pokemon is: Pikachu", "2026-03-08T00:00:00Z", "2026-03-07T03:00:00Z", [[None, None]]]}
        result, changes = self.changes(bios=bios, pokemon=self.catalogue)
        self.assertEqual(changes[0], ["cid", "2026-03-06"])
        avatars = {player["id"]: player.get("a") for player in result["players"]}
        self.assertEqual(avatars["cid"], "pokemon-25.png")

    def test_a_removed_favourite_is_listed(self):
        bios = {"cid": ["no favourite", "2026-03-08T00:00:00Z", "2026-03-07T15:00:00Z", [["My favourite pokemon is: Pikachu", None]]]}
        _result, changes = self.changes(bios=bios, pokemon=self.catalogue)
        self.assertEqual(changes[0], ["cid", "2026-03-07"])

    def test_a_removed_upload_with_a_random_pokemon_is_listed(self):
        races = avatar_change_races()
        # cid's avatar is removed in the last race, so a random Pokémon takes its place.
        for item in races[-1]["entrants"]:
            if item["user"]["id"] == "cid":
                item["user"]["avatar"] = None
        result = payload(races, pokemon=self.catalogue)
        names = [player["name"] for player in result["players"]]
        changes = [[names[index], date] for index, date in result["avatar_changes"]]
        self.assertIn(["cid", "2026-03-03"], changes)
        avatars = {player["id"]: player.get("a") for player in result["players"]}
        self.assertTrue(avatars["cid"].startswith("pokemon-"))

    def test_a_random_pokemon_alone_is_never_listed(self):
        races = avatar_change_races()
        for item in races:
            for entry in item["entrants"]:
                entry["user"]["avatar"] = None
        result = payload(races, pokemon=self.catalogue)
        self.assertEqual(result["avatar_changes"], [])

    def test_a_leaderboard_sighting_dates_a_change(self):
        url = "https://racetime.gg/media/cid2.png"
        result, changes = self.changes(avatar_observations={"cid": [url, "2026-03-09T05:00:00Z"]})
        self.assertEqual(changes[0], ["cid", "2026-03-09"])

    def test_racers_missing_from_the_players_are_excluded(self):
        # A ghost with a mirrorable racetime avatar and a change time, but no races the
        # payload keeps, must be skipped rather than looked up among the players.
        url = "https://racetime.gg/media/g.png"
        real = avatar_mirror.avatar_change_times

        def with_ghost(envelopes, observations):
            return real(envelopes, observations) | {"ghost": datetime(2026, 3, 9, tzinfo=UTC)}

        with mock.patch.object(participant_stats.avatar_mirror, "avatar_change_times", with_ghost):
            result, changes = self.changes(
                avatar_observations={"ghost": [url, "2026-03-09T00:00:00Z"]}
            )
        self.assertNotIn("ghost", [player["id"] for player in result["players"]])
        self.assertEqual([name for name, _date in changes], ["ben", "dan", "ana"])


class PokemonAvatarTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalogue = pokemon_avatars.load_catalogue()

    @staticmethod
    def races():
        """ana has a racetime.gg avatar; ben and cid have none. cid races first."""
        def with_avatar(user_id, place, avatar=None):
            return entrant(
                user_id,
                place=place,
                finish_time=f"PT{10 + place}M",
                user={"id": user_id, "name": user_id, "avatar": avatar},
            )

        return [
            race(
                "early",
                started_at="2026-03-01T20:00:00.000Z",
                ended_at="2026-03-01T22:00:00.000Z",
                entrants=[
                    with_avatar("ana", 1, "https://racetime.gg/media/ana.png"),
                    with_avatar("cid", 2),
                ],
            ),
            race(
                "late",
                started_at="2026-03-02T20:00:00.000Z",
                ended_at="2026-03-02T22:00:00.000Z",
                entrants=[
                    with_avatar("ben", 1),
                    with_avatar("ana", 2, "https://racetime.gg/media/ana.png"),
                ],
            ),
        ]

    def avatars(self, bios=None):
        result = payload(self.races(), bios=bios or {}, pokemon=self.catalogue)
        return {player["id"]: player.get("a") for player in result["players"]}

    def test_racers_without_an_avatar_get_distinct_random_pokemon(self):
        avatars = self.avatars()
        self.assertEqual(
            avatars["ana"], avatar_mirror.mirror_name("https://racetime.gg/media/ana.png")
        )
        for user_id in ("ben", "cid"):
            with self.subTest(user_id=user_id):
                self.assertIsNotNone(pokemon_avatars.sprite_path(avatars[user_id]))
        self.assertNotEqual(avatars["ben"], avatars["cid"])

    def test_a_favourite_replaces_a_racetime_avatar(self):
        bios = {"ana": ["My favourite pokemon is: Pikachu", "2026-03-03T00:00:00Z", None, []]}
        self.assertEqual(self.avatars(bios)["ana"], "pokemon-25.png")

    def test_a_random_favourite_replaces_a_racetime_avatar(self):
        bios = {"ana": ["My favourite pokemon is random", "2026-03-03T00:00:00Z", None, []]}
        expected = pokemon_avatars.assign(["ana", "cid", "ben"], set(), {}, self.catalogue)
        avatars = self.avatars(bios)
        self.assertEqual(avatars, expected)
        self.assertEqual(len(set(avatars.values())), 3)

    def test_racers_are_ordered_by_their_first_race_then_id(self):
        bios = {"ben": ["fav pokemon: unown", "2026-03-03T00:00:00Z", None, []]}
        expected = pokemon_avatars.assign(
            ["ana", "cid", "ben"], {"ana"}, bios, self.catalogue
        )
        avatars = self.avatars(bios)
        self.assertEqual({user_id: avatars[user_id] for user_id in expected}, expected)
        self.assertTrue(avatars["ben"].startswith("pokemon-201"))

    def test_without_a_catalogue_no_pokemon_is_given(self):
        result = payload(self.races())
        avatars = {player["id"]: player.get("a") for player in result["players"]}
        self.assertEqual(
            avatars,
            {
                "ana": avatar_mirror.mirror_name("https://racetime.gg/media/ana.png"),
                "ben": None,
                "cid": None,
            },
        )

    def test_bio_text_is_never_published(self):
        bios = {"cid": ["Secret plans. My favourite pokemon is Mew", "2026-03-03T00:00:00Z", None, []]}
        result = payload(self.races(), bios=bios, pokemon=self.catalogue)
        self.assertNotIn("Secret plans", json.dumps(result))
        self.assertEqual(
            {player["id"]: player.get("a") for player in result["players"]}["cid"],
            "pokemon-151.png",
        )


class CommittedParticipantDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.participants = json.loads(
            (REPO_ROOT / "site" / "data" / "participants.json").read_text(
                encoding="utf-8"
            )
        )
        cls.stats = json.loads(
            (REPO_ROOT / "site" / "data" / "race-stats.json").read_text(encoding="utf-8")
        )

    def test_repeat_entries_match_badge_counts(self):
        repeatable = {badge.id for badge in highlights.BADGES if badge.repeatable}
        found = {}
        for index, race_row in enumerate(self.participants["races"]):
            for player, badge, count in race_row.get("b", []):
                self.assertIn(badge, repeatable)
                found.setdefault((player, badge), []).append((index, count))
        for player_index, player in enumerate(self.participants["players"]):
            for badge in repeatable:
                total = player["badge_counts"].get(badge, 0)
                entries = found.pop((player_index, badge), [])
                self.assertEqual(len(entries), max(total - 1, 0), (player_index, badge))
                self.assertEqual([c for _, c in entries], list(range(2, total + 1)))
                first = player["badges"].get(badge)
                for race_index, _ in entries:
                    self.assertGreater(race_index, first)
        self.assertEqual(found, {})

    def test_reconciles_with_the_dashboard_dataset(self):
        source = self.stats["source"]
        diagnostics = self.participants["diagnostics"]
        self.assertEqual(len(self.participants["races"]), source["included_race_count"])
        self.assertEqual(
            diagnostics["entry_count"] + diagnostics["unidentified_entry_count"],
            source["included_entrant_count"],
        )

    def test_indexes_stay_within_range(self):
        player_count = len(self.participants["players"])
        mode_count = len(self.participants["modes"])
        for race_row in self.participants["races"]:
            self.assertTrue(0 <= race_row["m"] < mode_count)
            self.assertEqual(len(race_row["e"]), len(set(entry[0] for entry in race_row["e"])))
            for entry in race_row["e"]:
                self.assertTrue(0 <= entry[0] < player_count)

    def test_every_race_has_a_start_time(self):
        eastern = ZoneInfo("America/New_York")
        for race_row in self.participants["races"]:
            self.assertIsInstance(race_row["u"], int)
            started = datetime.fromtimestamp(race_row["u"], eastern)
            self.assertEqual(started.date().isoformat(), race_row["d"])

    def test_every_mode_has_a_leaderboard(self):
        modes = [board["mode"] for board in self.participants["leaderboards"]]
        self.assertEqual(modes, ["all", *self.participants["modes"]])

    def test_mode_races_sum_to_the_overall_total(self):
        per_mode = {}
        for board in self.participants["leaderboards"]:
            if board["mode"] == "all":
                continue
            for row in board["rows"]:
                per_mode[row["p"]] = per_mode.get(row["p"], 0) + row["races"]
        for row in leaderboard(self.participants, "all"):
            self.assertEqual(per_mode[row["p"]], row["races"])

    def test_schema_version_and_top_level_keys(self):
        self.assertEqual(
            self.participants["schema_version"], participant_stats.PARTICIPANT_SCHEMA_VERSION
        )
        for key in (
            "presets",
            "hardest_preset",
            "avatar_changes",
            "badges",
            "records",
            "facts",
            "featured",
            "rating",
            "seasons",
            "season_names",
            "upcoming",
            "preset_slots",
            "medal_tiers",
        ):
            self.assertIn(key, self.participants)
        self.assertIn("highlights", self.participants["diagnostics"])
        for key in ("presets", "seasons"):
            self.assertIn(key, self.participants["records"])

    def test_badge_rules_use_names_that_exist_in_the_data(self):
        for mode in (
            highlights.GLITCHED_MODE,
            highlights.ENTRANCE_MODE,
            highlights.MYSTERY_MODE,
            highlights.SPOILER_MODE,
            highlights.INVERTED_MODE,
            highlights.KEYS_MODE,
            highlights.SIMPLE_MODE,
            highlights.FUN_MODE,
        ):
            self.assertIn(mode, self.participants["modes"])
        preset_names = {preset["n"] for preset in self.participants["presets"]}
        self.assertIn(highlights.CASUAL_BOOTS_PRESET, preset_names)
        season_numbers = {season["n"] for season in self.participants["seasons"]}
        self.assertIn(highlights.PANDAMONIUM_SEASON, season_numbers)

    def test_preset_slots_reconcile_with_the_dashboard_dataset(self):
        published = self.participants["preset_slots"]
        rows = published["rows"]
        schedule = self.stats["diagnostics"]["schedule"]
        self.assertEqual(published["counted_through"], self.stats["source"]["schedule_counted_through"])
        self.assertEqual(sum(row[3] for row in rows), schedule["scheduled_count"])
        self.assertEqual(sum(row[4] for row in rows), schedule["started_count"])
        for season in self.stats["seasons"]:
            season_rows = [row for row in rows if row[0] == season["season"]]
            self.assertEqual(sum(row[3] for row in season_rows), season["scheduled_count"])
            self.assertEqual(sum(row[4] for row in season_rows), season["started_count"])

    def test_preset_slot_rows_are_consistent_with_the_presets(self):
        modes = self.participants["modes"]
        known = {(preset["m"], preset["n"]) for preset in self.participants["presets"]}
        for season, mode, preset, scheduled, started in self.participants["preset_slots"]["rows"]:
            with self.subTest(row=[season, mode, preset]):
                self.assertLessEqual(started, scheduled)
                if started and mode is not None and preset is not None:
                    self.assertIn((mode, preset), known)
                if mode is not None:
                    self.assertLess(mode, len(modes))

    def test_avatars_are_mirror_names_or_sprites(self):
        pattern = re.compile(r"^[0-9a-f]{16}\.webp$")
        for player in self.participants["players"]:
            if "a" in player and pokemon_avatars.sprite_path(player["a"]) is None:
                self.assertRegex(player["a"], pattern)

    def test_no_comment_key_anywhere(self):
        def walk(value):
            if isinstance(value, dict):
                self.assertNotIn("comment", value)
                for item in value.values():
                    walk(item)
            elif isinstance(value, list):
                for item in value:
                    walk(item)

        walk(self.participants)

    def test_preset_and_tag_indexes_stay_within_range(self):
        player_count = len(self.participants["players"])
        preset_count = len(self.participants["presets"])
        mode_count = len(self.participants["modes"])
        for preset in self.participants["presets"]:
            self.assertTrue(0 <= preset["m"] < mode_count)
        for race_row in self.participants["races"]:
            self.assertTrue(race_row["p"] is None or 0 <= race_row["p"] < preset_count)
            for tag in race_row.get("t", []):
                self.assertTrue(tag)
                self.assertTrue(0 <= tag[1] < player_count)

    def test_rating_after_is_an_int_on_every_entry(self):
        for race_row in self.participants["races"]:
            for entry in race_row["e"]:
                self.assertEqual(len(entry), 8)
                self.assertIsInstance(entry[4], int)
                self.assertIsInstance(entry[5], int)

    def test_season_points_are_ints_exactly_in_races_with_a_season(self):
        for race_row in self.participants["races"]:
            for entry in race_row["e"]:
                if "s" in race_row:
                    self.assertIsInstance(entry[6], int)
                    self.assertIsInstance(entry[7], int)
                else:
                    self.assertEqual(entry[6:], [None, None])

    def test_seasons_list_every_season_with_a_race_in_order(self):
        seasons = self.participants["seasons"]
        numbers = [season["n"] for season in seasons]
        self.assertGreaterEqual(len(numbers), 10)
        self.assertEqual(numbers, sorted(set(numbers)))
        self.assertEqual(
            set(numbers), {race_row["s"] for race_row in self.participants["races"] if "s" in race_row}
        )
        for season in seasons[:-1]:
            self.assertTrue(season["ended"])
        for season in seasons:
            dates = [r["d"] for r in self.participants["races"] if r.get("s") == season["n"]]
            self.assertEqual((season["first"], season["last"]), (min(dates), max(dates)))

    def test_seasons_follow_each_other_in_time(self):
        last_date = ""
        last_season = 0
        for race_row in self.participants["races"]:
            if "s" not in race_row:
                continue
            self.assertGreaterEqual(race_row["s"], last_season, race_row["r"])
            self.assertGreaterEqual(race_row["d"], last_date)
            last_season, last_date = race_row["s"], race_row["d"]

    def season_walk(self, points_index, key):
        """Yield (race, entry, the racer's points before the race) in one season track;
        a racer's first race in the track starts from the base rating."""
        last = {}
        base = self.participants["rating"]["base"]
        for race_row in self.participants["races"]:
            if "s" not in race_row:
                continue
            for entry in race_row["e"]:
                slot = key(race_row, entry)
                yield race_row, entry, last.get(slot, base)
                last[slot] = entry[points_index]

    def test_no_winner_ever_loses_season_points(self):
        tracks = (
            (6, lambda race_row, entry: (race_row["s"], entry[0])),
            (7, lambda race_row, entry: (race_row["s"], race_row["m"], entry[0])),
        )
        for points_index, key in tracks:
            winners = 0
            for race_row, entry, before in self.season_walk(points_index, key):
                if entry[1] == 1 and entry[2] == 0:
                    winners += 1
                    self.assertGreaterEqual(entry[points_index], before, race_row["r"])
            self.assertGreater(winners, 3000)

    def archived_starts(self):
        """Each archived race's start, and the seasons' spans, from the committed archive."""
        starts = {
            envelope["race"]["name"]: race_archive.parse_timestamp(
                envelope["race"]["started_at"], "started_at"
            )
            for envelope in race_archive.load_races()
        }
        return starts, schedule_archive.season_spans(schedule_archive.load_schedule())

    def test_no_published_race_started_in_a_season_break(self):
        starts, spans = self.archived_starts()
        for race_row in self.participants["races"]:
            self.assertFalse(
                schedule_archive.in_season_break(starts[race_row["r"]], spans), race_row["r"]
            )

    def test_committed_ledgers_match_the_published_points(self):
        ledgers = season_ratings.load_ledgers(REPO_ROOT / season_ratings.LEDGER_DIRECTORY)
        players = self.participants["players"]
        modes = self.participants["modes"]
        published = {race_row["r"]: race_row for race_row in self.participants["races"]}
        starts, spans = self.archived_starts()
        unpublished = set()
        for season, ledger in ledgers.items():
            for name, locked in ledger.races.items():
                with self.subTest(season=season, race=name):
                    if name not in published:
                        # Only a race in a season break may leave a locked season.
                        self.assertTrue(schedule_archive.in_season_break(starts[name], spans))
                        unpublished.add(name)
                        continue
                    race_row = published[name]
                    self.assertEqual(race_row["s"], season)
                    self.assertEqual(modes[race_row["m"]], locked.mode)
                    self.assertEqual(
                        {players[entry[0]]["id"]: (entry[6], entry[7]) for entry in race_row["e"]},
                        locked.points,
                    )
        # Season 10 was locked before races in a season break were excluded.
        self.assertEqual(
            unpublished,
            {
                "alttpr-ladder/wonderful-bugnet-5002",
                "alttpr-ladder/scruffy-structuralmike-9862",
            },
        )
        self.assertEqual(self.participants["diagnostics"]["seasons"]["left_out_of_locked_seasons"], 0)
        self.assertEqual(self.participants["diagnostics"]["seasons"]["mismatched_locked_races"], 0)

    def test_every_player_has_the_rating_fields(self):
        for player in self.participants["players"]:
            for key in ("rating", "mu", "sigma", "finishes", "mode_ratings", "badges",
                        "badge_counts", "progress", "streaks"):
                self.assertIn(key, player)
            self.assertNotIn("rd", player)
            self.assertNotIn("pbs", player)
            self.assertNotIn("best_preset", player)
            self.assertNotIn("provisional", player)
            self.assertIsInstance(player["rating"], int)
            self.assertIsInstance(player["mu"], float)
            self.assertIsInstance(player["sigma"], float)
            self.assertGreaterEqual(player["sigma"], self.participants["rating"]["sigma_floor"])

    def test_rating_params_describe_the_model(self):
        params = self.participants["rating"]
        self.assertEqual(params["model"], "bradley-terry")
        self.assertEqual(params["base"], 1000)
        for key in ("scale", "k", "mu0", "beta", "sigma0", "sigma_floor", "kappa",
                    "provisional_finishes"):
            self.assertIn(key, params)
        self.assertNotIn("anchor", params)

    def test_a_players_rating_is_their_last_entry_rating(self):
        last = {}
        for race_row in self.participants["races"]:
            for entry in race_row["e"]:
                last[entry[0]] = entry[4]
        for index, player in enumerate(self.participants["players"]):
            self.assertEqual(player["rating"], last[index])

    def test_every_mode_rating_matches_the_racers_last_entry_in_that_mode(self):
        last = {}
        raced = {}
        for race_row in self.participants["races"]:
            for entry in race_row["e"]:
                last[(entry[0], race_row["m"])] = entry[5]
                raced.setdefault(entry[0], set()).add(race_row["m"])
        for index, player in enumerate(self.participants["players"]):
            mode_ratings = player["mode_ratings"]
            self.assertEqual(list(mode_ratings), [str(m) for m in sorted(raced.get(index, ()))])
            for key, fields in mode_ratings.items():
                self.assertEqual(fields["rating"], last[(index, int(key))])

    def test_mode_finishes_sum_to_the_overall_finishes(self):
        for player in self.participants["players"]:
            total = sum(fields["finishes"] for fields in player["mode_ratings"].values())
            self.assertEqual(total, player["finishes"])

    def test_published_keys_match_privacy_allowlist(self):
        self.assertEqual(
            set(self.participants),
            {
                "schema_version",
                "generated_at",
                "source_url",
                "timezone",
                "modes",
                "presets",
                "hardest_preset",
                "preset_min_races",
                "blowout_min_field",
                "medal_tiers",
                "players",
                "avatar_changes",
                "races",
                "leaderboards",
                "badges",
                "records",
                "facts",
                "featured",
                "rating",
                "seasons",
                "season_names",
                "upcoming",
                "preset_slots",
                "diagnostics",
            },
        )
        self.assertEqual(set(self.participants["timezone"]), {"label", "name"})
        preset_keys = {
            "m",
            "n",
            "races",
            "dnf_rate",
            "median_seconds",
            "median_win_seconds",
            "mean_field",
            "best",
        }
        for preset in self.participants["presets"]:
            self.assertEqual(set(preset), preset_keys)
        required_player_keys = {
            "id",
            "name",
            "rating",
            "mu",
            "sigma",
            "finishes",
            "mode_ratings",
            "badges",
            "badge_counts",
            "badge_items",
            "progress",
            "streaks",
            "claim",
        }
        allowed_player_keys = required_player_keys | {"a", "badge_notes"}
        mode_rating_keys = {"rating", "finishes"}
        for player in self.participants["players"]:
            self.assertTrue(required_player_keys <= set(player) <= allowed_player_keys)
            for fields in player["mode_ratings"].values():
                self.assertEqual(set(fields), mode_rating_keys)
        required_race_keys = {"r", "m", "d", "u", "n", "p", "e"}
        allowed_race_keys = required_race_keys | {"s", "t", "b"}
        for race_row in self.participants["races"]:
            self.assertTrue(required_race_keys <= set(race_row) <= allowed_race_keys)
        leaderboard_row_keys = {
            "p",
            "races",
            "wins",
            "diamond",
            "gold",
            "silver",
            "bronze",
            "podiums",
            "dnf",
            "dq",
            "median_seconds",
        }
        for board in self.participants["leaderboards"]:
            self.assertEqual(set(board), {"mode", "rows"})
            for row in board["rows"]:
                self.assertEqual(set(row), leaderboard_row_keys)
        for badge in self.participants["badges"]:
            self.assertEqual(
                set(badge),
                {"id", "label", "description", "target", "repeatable", "item_kind", "image", "still"},
            )
            self.assertIsInstance(badge["repeatable"], bool)
        for season in self.participants["seasons"]:
            self.assertEqual(set(season), {"n", "first", "last", "ended"})
        for entry in self.participants["season_names"].values():
            self.assertTrue({"kind", "text"} <= set(entry) <= {"kind", "text", "full"})

    def test_badge_counts_cover_exactly_the_repeatable_badges_a_racer_holds(self):
        repeatable = {badge["id"] for badge in self.participants["badges"] if badge["repeatable"]}
        self.assertTrue(repeatable)
        for player in self.participants["players"]:
            counts = player["badge_counts"]
            self.assertEqual(set(counts), repeatable & set(player["badges"]))
            for badge_id, times in counts.items():
                with self.subTest(player=player["id"], badge=badge_id):
                    self.assertIs(type(times), int)
                    self.assertGreaterEqual(times, 1)

    def test_mirrored_leaderboard_constants(self):
        source = (REPO_ROOT / "site" / "leaderboard.js").read_text(encoding="utf-8")
        version = re.search(
            r"^const PARTICIPANT_SCHEMA_VERSION = (\d+);", source, re.MULTILINE
        )
        self.assertIsNotNone(version)
        self.assertEqual(
            int(version.group(1)), participant_stats.PARTICIPANT_SCHEMA_VERSION
        )
        medals = re.search(r"^const MEDALS = (\[[^\]]+\]);", source, re.MULTILINE)
        self.assertIsNotNone(medals)
        self.assertEqual(tuple(json.loads(medals.group(1))), highlights.MEDALS)


class UpcomingPayloadTests(unittest.TestCase):
    # archetype 1 is "simple", 2 is "entrance", the next one after the map has none.
    MODES = [
        {"id": 1, "archetype": 1, "name": "Open"},
        {"id": 2, "archetype": 2, "name": "Entrance Open"},
        {"id": 3, "archetype": max(schedule_archive.ARCHETYPE_CATEGORIES) + 1, "name": "Odd"},
    ]
    NEWEST = "2026-09-17T20:00:00Z"

    def races(self):
        return [placed_race("one", ["ana", "ben"], started_at="2026-09-17T20:00:00.000Z")]

    def result(self, rows, modes=None, **kwargs):
        return payload(
            self.races(),
            schedule=rows,
            schedule_modes=self.MODES if modes is None else modes,
            **kwargs,
        )

    def test_rows_are_the_slot_at_the_newest_race_then_a_capped_run_after_it(self):
        base = int(datetime(2026, 9, 17, 20, tzinfo=UTC).timestamp())
        rows = [
            {"id": number, "raceId": None, "season": 1, "time": str(base + 3600 * (number - 2)), "mode": 1}
            for number in range(1, participant_stats.UPCOMING_SLOTS + 10)
        ]
        upcoming = self.result(rows)["upcoming"]
        self.assertEqual(len(upcoming), participant_stats.UPCOMING_SLOTS + 1)
        # Slot 2 starts exactly with the race, so it is the latest started slot; slot 1 is left out.
        self.assertEqual(upcoming[0][0], base)
        self.assertEqual(upcoming[1][0], base + 3600)
        self.assertEqual(upcoming, sorted(upcoming))

    def test_season_comes_from_the_rule_and_modes_map_to_indexes(self):
        rows = [
            schedule_slot(1, 1, "2026-09-01T20:00:00Z"),
            schedule_slot(5, 1, "2026-09-02T20:00:00Z"),
            schedule_slot(6, 2, "2026-09-10T20:00:00Z"),
            schedule_slot(7, 2, "2026-09-11T20:00:00Z"),
            schedule_slot(2, 2, "2026-09-18T20:00:00Z") | {"mode": 2},
            schedule_slot(4, 1, "2026-09-18T22:00:00Z"),
            schedule_slot(3, 2, "2026-09-19T20:00:00Z") | {"mode": 3},
            # A misfiled season-1 slot after season 2's last slot sits in a break.
            schedule_slot(8, 1, "2026-09-25T20:00:00Z"),
        ]
        result = self.result(rows)
        self.assertEqual(result["modes"], ["simple"])
        simple = result["modes"].index("simple")
        stamp = lambda text: int(datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp())
        self.assertEqual(
            result["upcoming"],
            [
                # The latest slot at or before the newest race, which started on 2026-09-17.
                [stamp("2026-09-11T20:00:00Z"), "Open", simple, 2],
                # The entrance category is not published, as no race was run in it.
                [stamp("2026-09-18T20:00:00Z"), "Entrance Open", None, 2],
                # Filed under season 1, but the rule puts it in season 2's span.
                [stamp("2026-09-18T22:00:00Z"), "Open", simple, 2],
                [stamp("2026-09-19T20:00:00Z"), "Odd", None, 2],
                [stamp("2026-09-25T20:00:00Z"), "Open", simple, None],
            ],
        )

    def test_an_unlisted_slot_mode_raises(self):
        rows = [schedule_slot(1, 1, "2026-09-01T20:00:00Z"), schedule_slot(7, 1, "2026-09-18T20:00:00Z") | {"mode": 99}]
        with self.assertRaisesRegex(participant_stats.ParticipantDataError, "slot 7.*mode 99"):
            self.result(rows)

    def test_without_a_schedule_there_is_nothing_upcoming(self):
        self.assertEqual(payload(self.races())["upcoming"], [])

    def test_preset_slots_are_published_as_encoded_rows(self):
        rows = [
            {"season": 1, "mode": "simple", "preset": "Open", "scheduled_count": 3, "started_count": 2},
            {"season": 1, "mode": "entrance", "preset": None, "scheduled_count": 1, "started_count": 0},
            {"season": None, "mode": "simple", "preset": "Cancelled", "scheduled_count": 1, "started_count": 0},
        ]
        result = payload(
            self.races(), preset_slots=rows, schedule_counted_through="2026-09-17T20:00:00Z"
        )
        simple = result["modes"].index("simple")
        self.assertEqual(
            result["preset_slots"],
            {
                "counted_through": "2026-09-17T20:00:00Z",
                "rows": [
                    [1, simple, "Open", 3, 2],
                    # The entrance category is not published, as no race was run in it.
                    [1, None, None, 1, 0],
                    [None, simple, "Cancelled", 1, 0],
                ],
            },
        )

    def test_without_preset_slots_there_are_no_rows(self):
        self.assertEqual(
            payload(self.races())["preset_slots"], {"counted_through": None, "rows": []}
        )

    def test_season_names_are_published(self):
        names = self.result([], season_names={11: "Panda"})["season_names"]
        self.assertEqual(list(names), [str(season) for season in range(1, 12)])
        self.assertEqual(names["11"], {"kind": "champion", "text": "Panda"})
        self.assertEqual(payload(self.races())["season_names"]["10"]["kind"], "retro")


if __name__ == "__main__":
    unittest.main()
