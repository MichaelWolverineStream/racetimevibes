import json
import re
import tempfile
import unittest
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo
from pathlib import Path

from scripts import build_stats, highlights, participant_stats, race_archive, schedule_archive


DEFAULT_ENTRANTS = object()
# An archetype alttpr.racing lists but the map names no category for.
UNMAPPED_ARCHETYPE = max(schedule_archive.ARCHETYPE_CATEGORIES) + 1
MODES = [
    {"id": 1, "archetype": 1, "name": "Open", "active": True},
    {"id": 4, "archetype": 4, "name": "Keys", "active": True},
    {"id": 8, "archetype": UNMAPPED_ARCHETYPE, "name": "Odd", "active": True},
]


def race(
    name,
    *,
    started_at="2026-09-17T20:00:00.000Z",
    ended_at="2026-09-17T22:00:00.000Z",
    cancelled_at=None,
    entrants_count=4,
    entrants=DEFAULT_ENTRANTS,
    info="Step Ladder Series - [simple] - Open",
    status="finished",
):
    if entrants is DEFAULT_ENTRANTS:
        count = (
            entrants_count
            if isinstance(entrants_count, int)
            and not isinstance(entrants_count, bool)
            and entrants_count >= 0
            else 0
        )
        entrants = [
            {
                "user": {
                    "id": f"{name}-player-{index}",
                    "name": f"Player {index}",
                }
            }
            for index in range(count)
        ]
    return {
        "name": name,
        "status": {"value": status},
        "started_at": started_at,
        "ended_at": ended_at,
        "cancelled_at": cancelled_at,
        "entrants_count": entrants_count,
        "entrants": entrants,
        "info": info,
    }


def seeded(seed, mode="simple"):
    """A race info line with an alttpr.racing seed link for race id `seed`."""
    return (
        f"Step Ladder Series - [{mode}] - Open\n"
        f"open - https://alttpr.racing/getseed.php?race={seed} - (x)"
    )


def slot(slot_id, race_id, started_at, mode=1, season=1):
    moment = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
    return {
        "id": slot_id,
        "raceId": race_id,
        "season": season,
        "time": str(int(moment.timestamp())),
        "mode": mode,
    }


def published_ahead(schedule):
    """The schedule plus one uncreated slot long after every fixture race, filed under
    the newest season.

    alttpr.racing publishes a season's slots ahead, so the newest race falls inside the
    current season's span. A fixture schedule stops early, which would put its newest
    race in a season break. The added slot is never counted, joined or a scheduled day.
    """
    if not schedule:
        return []
    newest_season = schedule_archive.season_starts(schedule)[-1][0]
    return [*schedule, slot(9999, None, "2027-12-31T17:00:00Z", season=newest_season)]


def aggregate(races, schedule=(), modes=MODES, *, ahead=True):
    """Aggregate the races, with the schedule published ahead unless `ahead` is False."""
    return build_stats.aggregate_races(
        list(races),
        schedule=published_ahead(list(schedule)) if ahead else list(schedule),
        modes=modes,
        generated_at=datetime(2026, 9, 17, 12, tzinfo=UTC),
    )


class AggregationTests(unittest.TestCase):
    def test_rejects_dataset_with_no_included_races(self):
        with self.assertRaisesRegex(build_stats.DataError, "No races remained"):
            aggregate([race("cancelled", status="cancelled")])

    def test_extracts_only_leading_normalized_mode(self):
        self.assertEqual(
            build_stats.extract_mode(
                "Step Ladder Series - [ Keys ] - HMG [VT]\nother details"
            ),
            "keys",
        )
        self.assertEqual(build_stats.extract_mode("Different prefix [keys]"), "unknown")

    def test_filters_and_aggregates_finished_races_in_eastern_time(self):
        races = [
            race(
                "keys-late",
                started_at="2026-09-17T02:30:00Z",
                entrants_count=4,
                info="Step Ladder Series - [ Keys ] - HMG [VT]",
            ),
            race(
                "keys-early",
                started_at="2026-09-17T02:45:00+00:00",
                entrants_count=8,
                info="Step Ladder Series - [keys] - Cabookey",
            ),
            race(
                "entrance",
                started_at="2026-09-17T04:00:00Z",
                entrants_count=3,
                info="Step Ladder Series - [entrance] - Crosskeys",
            ),
            race(
                "unknown",
                started_at="2026-09-17T05:00:00Z",
                entrants_count=6,
                info="No bracketed mode here",
            ),
            race("cancelled", status="cancelled"),
            race("missing-start", started_at=None),
            race("bad-count", entrants_count=True),
            race("bad-info", info=None),
        ]

        stats = aggregate(races)

        self.assertEqual(stats["schema_version"], build_stats.SCHEMA_VERSION)
        self.assertEqual(stats["source"]["included_race_count"], 4)
        self.assertEqual(stats["source"]["included_entrant_count"], 21)
        self.assertEqual(stats["source"]["excluded_archived_race_count"], 4)
        self.assertEqual(stats["diagnostics"]["excluded_by_status"], {"cancelled": 1})
        self.assertEqual(
            stats["diagnostics"]["invalid_records"],
            {
                "invalid_entrants_count": 1,
                "invalid_info": 1,
                "invalid_started_at": 1,
            },
        )
        self.assertEqual(stats["diagnostics"]["unknown_mode_count"], 1)
        self.assertEqual(stats["generated_at"], "2026-09-17T12:00:00Z")
        self.assertEqual(stats["timezone"]["name"], "America/New_York")

    def test_buckets_slots_by_eastern_hour_in_winter_and_summer(self):
        stats = aggregate(
            [
                race("winter", started_at="2026-01-15T05:00:00Z", info=seeded(1)),
                race("summer", started_at="2026-07-15T05:00:00Z", info=seeded(2)),
                race("newest", started_at="2026-07-20T05:00:00Z"),
            ],
            [
                slot(1, 1, "2026-01-15T05:00:00Z"),
                slot(2, 2, "2026-07-15T05:00:00Z"),
            ],
        )

        self.assertNotIn("hourly", stats)
        self.assertEqual(sum(item["scheduled_count"] for item in stats["weekday_hourly"]), 2)
        cells = {
            (item["weekday_label"], item["hour"]): item["scheduled_count"]
            for item in stats["weekday_hourly"]
            if item["scheduled_count"]
        }
        self.assertEqual(cells, {("Thursday", 0): 1, ("Wednesday", 1): 1})

    def test_includes_2025_races_excludes_ladder_tests_and_groups_quarters(self):
        stats = aggregate(
            [
                race(
                    "archive-start",
                    started_at="2025-04-20T16:00:00Z",
                    entrants_count=4,
                ),
                race(
                    "late-2025",
                    started_at="2025-12-31T20:00:00Z",
                    entrants_count=5,
                ),
                race(
                    "early-2026",
                    started_at="2026-01-01T05:00:00Z",
                    entrants_count=6,
                    info="Step Ladder Series - [keys]",
                ),
                race(
                    "mid-2026",
                    started_at="2026-07-01T04:00:00Z",
                    entrants_count=8,
                    info="Step Ladder Series - [entrance]",
                ),
                race(
                    "underscore-test",
                    entrants_count=100,
                    info="Step Ladder Series - [ladder_test]",
                ),
                race(
                    "space-test",
                    entrants_count=100,
                    info="Step Ladder Series - [ladder test]",
                ),
            ]
        )

        self.assertEqual(stats["schema_version"], build_stats.SCHEMA_VERSION)
        self.assertEqual(stats["source"]["data_start_local"], "2025-04-20")
        self.assertEqual(stats["source"]["included_race_count"], 4)
        self.assertEqual(stats["source"]["included_entrant_count"], 23)
        self.assertEqual(stats["source"]["excluded_archived_race_count"], 2)
        self.assertNotIn("excluded_before_data_start", stats["diagnostics"])
        self.assertEqual(
            stats["diagnostics"]["excluded_by_mode"],
            {"ladder test": 1, "ladder_test": 1},
        )

        periods = {item["id"]: item for item in stats["periods"]}
        self.assertEqual(
            list(periods), ["2025-Q2", "2025-Q4", "2026-Q1", "2026-Q3"]
        )
        self.assertEqual(periods["2025-Q2"]["label"], "Q2 2025")
        self.assertEqual(
            {period_id: item["is_complete"] for period_id, item in periods.items()},
            {
                "2025-Q2": False,
                "2025-Q4": True,
                "2026-Q1": True,
                "2026-Q3": False,
            },
        )

    def test_periods_span_calendar_quarters_and_months(self):
        quarters = {
            2: ("2026-Q1", "Q1 2026", "2026-01-01", "2026-03-31"),
            4: ("2026-Q2", "Q2 2026", "2026-04-01", "2026-06-30"),
            9: ("2026-Q3", "Q3 2026", "2026-07-01", "2026-09-30"),
            12: ("2026-Q4", "Q4 2026", "2026-10-01", "2026-12-31"),
        }
        for month, (period_id, label, start, end) in quarters.items():
            with self.subTest(month=month):
                period = build_stats.quarter_period(
                    datetime(2026, month, 15, tzinfo=build_stats.SCHEDULE_TIMEZONE)
                )
                self.assertEqual(
                    period,
                    {"id": period_id, "label": label, "start": start, "end": end},
                )

        months = {
            (2024, 2): ("2024-02", "Feb 2024", "2024-02-01", "2024-02-29", "2024-Q1"),
            (2026, 4): ("2026-04", "Apr 2026", "2026-04-01", "2026-04-30", "2026-Q2"),
            (2026, 12): ("2026-12", "Dec 2026", "2026-12-01", "2026-12-31", "2026-Q4"),
        }
        for (year, month), (month_id, label, start, end, quarter_id) in months.items():
            with self.subTest(year=year, month=month):
                period = build_stats.month_period(
                    datetime(year, month, 15, tzinfo=build_stats.SCHEDULE_TIMEZONE)
                )
                self.assertEqual(
                    period,
                    {
                        "id": month_id,
                        "label": label,
                        "start": start,
                        "end": end,
                        "quarter_id": quarter_id,
                    },
                )

    def test_monthly_turnout_covers_every_archive_month(self):
        stats = aggregate(
            [
                race("april", started_at="2025-04-20T16:00:00Z", entrants_count=4, info=seeded(1)),
                race("december", started_at="2025-12-31T20:00:00Z", entrants_count=5, info=seeded(2)),
                race("july", started_at="2026-07-01T04:00:00Z", entrants_count=8, info=seeded(3)),
            ],
            [
                slot(1, 1, "2025-04-20T16:00:00Z"),
                slot(2, 2, "2025-12-31T20:00:00Z"),
                slot(3, 3, "2026-07-01T04:00:00Z"),
            ],
        )

        monthly = {item["id"]: item for item in stats["monthly"]}
        expected_ids = [f"2025-{month:02d}" for month in range(4, 13)] + [
            f"2026-{month:02d}" for month in range(1, 8)
        ]
        self.assertEqual(list(monthly), expected_ids)

        self.assertEqual(monthly["2025-04"]["scheduled_day_count"], 1)
        self.assertFalse(monthly["2025-04"]["is_complete"])
        self.assertEqual(monthly["2025-04"]["entries_per_day"], 4)

        self.assertEqual(monthly["2025-05"]["race_count"], 0)
        self.assertIsNone(monthly["2025-05"]["average_racers"])
        self.assertEqual(monthly["2025-05"]["scheduled_day_count"], 0)
        self.assertIsNone(monthly["2025-05"]["entries_per_day"])

        self.assertTrue(monthly["2025-12"]["is_complete"])
        self.assertEqual(monthly["2025-12"]["scheduled_day_entrant_total"], 5)
        self.assertEqual(monthly["2025-12"]["entries_per_day"], 5)

        self.assertFalse(monthly["2026-07"]["is_complete"])
        self.assertEqual(monthly["2026-07"]["entries_per_day"], 8)

        self.assertEqual(
            sum(item["race_count"] for item in stats["monthly"]),
            stats["source"]["included_race_count"],
        )
        self.assertEqual(
            sum(item["entrant_total"] for item in stats["monthly"]),
            stats["source"]["included_entrant_count"],
        )

    def test_never_serializes_identities(self):
        private_id = "private-player-id"
        private_name = "Private Player"
        stats = aggregate(
            [
                race(
                    "first",
                    entrants_count=2,
                    entrants=[
                        {"user": {"id": private_id, "name": private_name}},
                        {"user": None},
                    ],
                    info=seeded(1),
                ),
                race("newest", started_at="2026-09-20T20:00:00Z"),
            ],
            [slot(1, 1, "2026-09-17T20:00:00Z")],
        )

        serialized = json.dumps(stats)
        self.assertNotIn(private_id, serialized)
        self.assertNotIn(private_name, serialized)
        self.assertNotIn('"entrants"', serialized)

    def test_rejects_an_entrant_count_mismatch(self):
        with self.assertRaisesRegex(build_stats.DataError, "reports 2 entrants"):
            aggregate([race("partial", entrants_count=2, entrants=[])])


# Mondays at 13:00 ET (17:00 UTC) in June 2026, and a race long after them, so the day
# before the newest race never cuts the schedule short.
MONDAYS = ("2026-06-01", "2026-06-08", "2026-06-15", "2026-06-22", "2026-06-29")
NEWEST = race("newest", started_at="2026-08-31T16:00:00Z")


def joined_slot(slot_id, mode_id, started_at, *, preset=None, mode="simple", mode_name="Open", archetype=1):
    """A joined slot that started (a race with `preset`) when `preset` is given."""
    moment = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
    return schedule_archive.JoinedSlot(
        row={"id": slot_id, "mode": mode_id, "raceId": None},
        started_at=moment,
        mode={"id": mode_id, "archetype": archetype, "name": mode_name},
        race={"mode": mode, "preset": preset} if preset else None,
    )


class SlotPresetsTests(unittest.TestCase):
    def test_names_each_slot_by_its_race_or_nearest_started_sibling_or_schedule(self):
        cases = {
            "a started slot takes its race's mode and preset": (
                [joined_slot(1, 1, "2026-06-01T17:00:00Z", preset="Race Name", mode="fun")],
                {1: ("fun", "Race Name")},
            ),
            "a cancelled slot takes the nearest started sibling": (
                [
                    joined_slot(1, 1, "2026-06-01T17:00:00Z", preset="Early"),
                    joined_slot(2, 1, "2026-06-08T17:00:00Z", preset="Late", mode="fun"),
                    joined_slot(3, 1, "2026-06-06T17:00:00Z"),
                ],
                {1: ("simple", "Early"), 2: ("fun", "Late"), 3: ("fun", "Late")},
            ),
            "a cancelled slot before and after every sibling takes the only side": (
                [
                    joined_slot(1, 1, "2026-06-05T17:00:00Z"),
                    joined_slot(2, 1, "2026-06-08T17:00:00Z", preset="Only"),
                    joined_slot(3, 1, "2026-06-20T17:00:00Z"),
                ],
                {1: ("simple", "Only"), 2: ("simple", "Only"), 3: ("simple", "Only")},
            ),
            "a tie goes to the earlier sibling": (
                [
                    joined_slot(1, 1, "2026-06-01T17:00:00Z", preset="Earlier"),
                    joined_slot(2, 1, "2026-06-05T17:00:00Z"),
                    joined_slot(3, 1, "2026-06-09T17:00:00Z", preset="Later"),
                ],
                {1: ("simple", "Earlier"), 2: ("simple", "Earlier"), 3: ("simple", "Later")},
            ),
            "a sibling must share the schedule mode id": (
                [
                    joined_slot(1, 2, "2026-06-01T17:00:00Z", preset="Other"),
                    joined_slot(2, 1, "2026-06-01T17:00:00Z", mode_name="Crosskeys [VT]", archetype=2),
                ],
                {1: ("simple", "Other"), 2: ("entrance", "Crosskeys (VT)")},
            ),
            "with no started sibling the slot has its category and normalized name": (
                [joined_slot(1, 1, "2026-06-01T17:00:00Z", mode_name="Keys  [DR]", archetype=4)],
                {1: ("keys", "Keys (DR)")},
            ),
            "an unmapped archetype is unknown": (
                [joined_slot(1, 1, "2026-06-01T17:00:00Z", archetype=UNMAPPED_ARCHETYPE)],
                {1: ("unknown", "Open")},
            ),
        }
        for name, (joined, expected) in cases.items():
            with self.subTest(name):
                self.assertEqual(build_stats.slot_presets(joined), expected)


class PresetSlotsTests(unittest.TestCase):
    def record(self, started_at, *, started, mode="simple", preset="Open"):
        return {
            "started_at": datetime.fromisoformat(started_at.replace("Z", "+00:00")),
            "started": started,
            "mode": mode,
            "preset": preset,
        }

    def test_counts_slots_per_season_mode_and_preset_in_order(self):
        spans = schedule_archive.season_spans(
            [
                slot(1, None, "2026-06-01T17:00:00Z", season=1),
                slot(2, None, "2026-06-30T17:00:00Z", season=1),
                slot(3, None, "2026-07-15T17:00:00Z", season=2),
            ]
        )
        records = [
            self.record("2026-07-15T17:00:00Z", started=True, mode="keys", preset="b"),
            self.record("2026-06-02T17:00:00Z", started=True),
            self.record("2026-06-03T17:00:00Z", started=False),
            self.record("2026-06-04T17:00:00Z", started=False, preset=None),
            self.record("2026-06-05T17:00:00Z", started=True, preset="Alpha"),
            # Before the first season: no season.
            self.record("2026-01-01T17:00:00Z", started=False),
        ]
        rows = build_stats._preset_slots(records, spans)
        self.assertEqual(
            [(row["season"], row["mode"], row["preset"]) for row in rows],
            [
                (1, "simple", "Alpha"),
                (1, "simple", "Open"),
                (1, "simple", None),
                (2, "keys", "b"),
                (None, "simple", "Open"),
            ],
        )
        self.assertEqual(
            [(row["scheduled_count"], row["started_count"]) for row in rows],
            [(1, 1), (2, 1), (1, 0), (1, 1), (1, 0)],
        )

    def test_aggregation_leaves_out_pulled_slots_and_slots_past_the_counted_through_cut(self):
        races = [
            race("a", started_at="2026-06-01T17:00:00Z", info=seeded(101)),
            race("b", started_at="2026-06-08T17:00:00Z", info=seeded(105)),
            NEWEST,
        ]
        schedule = published_ahead(
            [
                slot(1, 101, "2026-06-01T17:00:00Z"),
                slot(2, 102, "2026-06-01T19:00:00Z"),
                slot(3, None, "2026-06-01T21:00:00Z"),
                slot(5, 105, "2026-06-08T17:00:00Z"),
                slot(6, 106, "2026-08-31T12:00:00Z"),
            ]
        )
        modes = MODES
        spans = schedule_archive.season_spans(schedule)
        _stats, rows = build_stats._aggregate_classified(
            races,
            build_stats.classify_races(races, spans),
            spans=spans,
            schedule=schedule,
            modes=modes,
            generated_at=datetime(2026, 9, 17, 12, tzinfo=UTC),
        )
        self.assertEqual(sum(row["scheduled_count"] for row in rows), 3)
        self.assertEqual(sum(row["started_count"] for row in rows), 2)
        self.assertEqual({row["season"] for row in rows}, {1})


class ScheduleAggregationTests(unittest.TestCase):
    def test_counts_started_never_started_pulled_and_excluded_slots(self):
        stats = aggregate(
            [
                race("a", started_at="2026-06-01T17:00:00Z", entrants_count=6, info=seeded(101)),
                race("test", started_at="2026-06-01T23:00:00Z", info=seeded(104, "ladder_test")),
                race("b", started_at="2026-06-08T17:00:00Z", entrants_count=4, info=seeded(105)),
                NEWEST,
            ],
            [
                slot(1, 101, "2026-06-01T17:00:00Z"),
                slot(2, 102, "2026-06-01T19:00:00Z"),
                slot(3, None, "2026-06-01T21:00:00Z"),
                slot(4, 104, "2026-06-01T23:00:00Z"),
                slot(5, 105, "2026-06-08T17:00:00Z"),
            ],
        )

        self.assertEqual(
            stats["diagnostics"]["schedule"],
            {
                "scheduled_count": 3,
                "started_count": 2,
                "pulled_count": 1,
                "unscheduled_race_count": 0,
            },
        )
        self.assertEqual(stats["source"]["schedule_counted_through"], "2026-06-08T17:00:00Z")
        by_hour = {
            hour: {
                key: sum(
                    item[key] for item in stats["weekday_hourly"] if item["hour"] == hour
                )
                for key in ("scheduled_count", "started_count")
            }
            for hour in (13, 15, 17)
        }
        self.assertEqual(by_hour[13], {"scheduled_count": 2, "started_count": 2})
        self.assertEqual(by_hour[15], {"scheduled_count": 1, "started_count": 0})
        self.assertEqual(by_hour[17], {"scheduled_count": 0, "started_count": 0})
        monday_13 = next(
            item
            for item in stats["weekday_hourly"]
            if item["weekday_label"] == "Monday" and item["hour"] == 13
        )
        self.assertEqual(
            (monday_13["scheduled_count"], monday_13["average_racers"], monday_13["band"]),
            (2, 5, None),
        )

    def test_stops_a_day_before_the_newest_race(self):
        stats = aggregate(
            [
                race("first", started_at="2026-06-01T17:00:00Z"),
                race("newest", started_at="2026-06-10T12:00:00Z"),
            ],
            [
                slot(1, 1, "2026-06-09T11:00:00Z"),
                slot(2, 2, "2026-06-09T13:00:00Z"),
            ],
        )

        self.assertEqual(stats["source"]["schedule_counted_through"], "2026-06-09T12:00:00Z")
        self.assertEqual(stats["diagnostics"]["schedule"]["scheduled_count"], 1)

    def test_stops_at_the_latest_slot_with_a_race_id(self):
        # A stale mirror: the later slots have no race id yet, so they are neither
        # counted as never started nor as pulled.
        stats = aggregate(
            [
                race("a", started_at="2026-06-01T17:00:00Z", info=seeded(1)),
                race("later", started_at="2026-06-03T17:00:00Z", info=seeded(3)),
                NEWEST,
            ],
            [
                slot(1, 1, "2026-06-01T17:00:00Z"),
                slot(2, 2, "2026-06-02T17:00:00Z"),
                slot(3, None, "2026-06-03T17:00:00Z"),
                slot(4, None, "2026-06-04T17:00:00Z"),
            ],
        )

        self.assertEqual(stats["source"]["schedule_counted_through"], "2026-06-02T17:00:00Z")
        self.assertEqual(
            stats["diagnostics"]["schedule"],
            {
                "scheduled_count": 2,
                "started_count": 1,
                "pulled_count": 0,
                "unscheduled_race_count": 0,
            },
        )

    def test_counts_nothing_without_a_slot_that_has_a_race_id(self):
        stats = aggregate(
            [race("a", started_at="2026-06-01T17:00:00Z"), NEWEST],
            [slot(1, None, "2026-06-01T17:00:00Z")],
        )

        self.assertIsNone(stats["source"]["schedule_counted_through"])
        self.assertEqual(
            stats["diagnostics"]["schedule"],
            {
                "scheduled_count": 0,
                "started_count": 0,
                "pulled_count": 0,
                "unscheduled_race_count": 0,
            },
        )

    def test_an_empty_schedule_gives_empty_schedule_panels(self):
        stats = aggregate([race("a", started_at="2026-06-01T17:00:00Z")], [])

        self.assertIsNone(stats["source"]["schedule_counted_through"])
        self.assertTrue(all(item["scheduled_count"] == 0 for item in stats["weekday_hourly"]))
        self.assertTrue(all(item["band"] is None for item in stats["weekday_hourly"]))
        (month,) = stats["monthly"]
        self.assertEqual(month["scheduled_day_count"], 0)
        self.assertIsNone(month["entries_per_day"])
        self.assertIsNone(month["fired_per_day"])
        self.assertEqual(stats["seasons"], [])

    def test_leaves_out_slots_before_the_archive_starts(self):
        stats = aggregate(
            [race("a", started_at="2026-06-01T17:00:00Z", info=seeded(1)), NEWEST],
            [
                slot(1, 900, "2026-05-31T17:00:00Z"),
                slot(2, 1, "2026-06-01T17:00:00Z"),
            ],
        )

        self.assertEqual(stats["diagnostics"]["schedule"]["scheduled_count"], 1)
        self.assertEqual(stats["monthly"][0]["id"], "2026-06")

    def test_an_unmapped_archetype_joins_by_seed(self):
        stats = aggregate(
            [race("odd", started_at="2026-06-01T17:00:00Z", info=seeded(1, "fun")), NEWEST],
            [
                slot(1, 1, "2026-06-01T17:00:00Z", mode=8),
                slot(2, 2, "2026-06-08T17:00:00Z", mode=8),
            ],
        )

        schedule = stats["diagnostics"]["schedule"]
        self.assertEqual((schedule["scheduled_count"], schedule["started_count"]), (2, 1))

    def test_rejects_a_counted_slot_with_an_unlisted_mode(self):
        with self.assertRaisesRegex(build_stats.DataError, "names mode 77, which is not listed"):
            aggregate(
                [race("a", started_at="2026-06-01T17:00:00Z"), NEWEST],
                [slot(1, 1, "2026-06-01T17:00:00Z", mode=77)],
            )

    def test_rejects_a_counted_slot_in_a_quarter_without_races(self):
        with self.assertRaisesRegex(build_stats.DataError, "2026-Q2, which has no finished race"):
            aggregate(
                [
                    race("q1", started_at="2026-03-02T17:00:00Z"),
                    race("q3", started_at="2026-07-13T17:00:00Z"),
                ],
                [slot(1, 1, "2026-05-04T17:00:00Z")],
            )

    def test_bands_weekday_hours_by_quartile(self):
        # Seven Monday hours whose racers per scheduled race are 1 to 7, over five slots
        # each: one race of 5 * value racers and four that never started.
        races, schedule = [NEWEST], []
        for value in range(1, 8):
            hour = 10 + value
            for week, day in enumerate(MONDAYS):
                race_id = value * 10 + week
                started_at = f"{day}T{hour + 4:02d}:00:00Z"
                schedule.append(slot(race_id, race_id, started_at))
                if week == 0:
                    races.append(
                        race(
                            f"r{race_id}",
                            started_at=started_at,
                            entrants_count=5 * value,
                            info=seeded(race_id),
                        )
                    )
        # Four slots are one too few for a band.
        for week, day in enumerate(MONDAYS[:4]):
            schedule.append(slot(900 + week, 900 + week, f"{day}T13:00:00Z"))

        stats = aggregate(races, schedule)

        monday = {
            item["hour"]: item for item in stats["weekday_hourly"] if item["weekday"] == 0
        }
        # The quartiles of 1..7 are 2 and 6; a tie with a quartile takes the outer band.
        self.assertEqual(
            {hour: monday[hour]["band"] for hour in range(9, 18)},
            {
                9: None,
                10: None,
                11: "quiet",
                12: "quiet",
                13: "normal",
                14: "normal",
                15: "normal",
                16: "prime",
                17: "prime",
            },
        )
        self.assertEqual(monday[17]["average_racers"], 7)
        self.assertTrue(all(item["band"] is None for item in stats["weekday_hourly"] if item["weekday"] != 0))

    def test_per_day_entries_count_only_days_with_scheduled_races(self):
        stats = aggregate(
            [
                race("may", started_at="2026-05-20T17:00:00Z", entrants_count=3),
                race("a", started_at="2026-06-01T17:00:00Z", entrants_count=4, info=seeded(1)),
                race("gap", started_at="2026-06-03T17:00:00Z", entrants_count=5),
                # On a scheduled day, but too late to join slot 3: its entries count, but it never fired.
                race("extra", started_at="2026-06-04T20:00:00Z", entrants_count=2),
                race("test", started_at="2026-06-10T17:00:00Z", info=seeded(4, "ladder_test")),
                race("c", started_at="2026-07-02T17:00:00Z", entrants_count=6, info=seeded(5)),
            ],
            [
                slot(1, 1, "2026-06-01T17:00:00Z"),
                slot(2, None, "2026-06-02T17:00:00Z"),
                slot(3, 3, "2026-06-04T17:00:00Z"),
                slot(4, 4, "2026-06-10T17:00:00Z"),
                slot(5, 5, "2026-07-02T17:00:00Z"),
                slot(6, 6, "2026-07-15T17:00:00Z"),
            ],
        )

        monthly = {item["id"]: item for item in stats["monthly"]}
        self.assertEqual(
            {
                month_id: (
                    item["scheduled_day_count"],
                    item["scheduled_day_entrant_total"],
                    item["entrant_total"],
                    item["entries_per_day"],
                    item["fired_race_count"],
                    item["fired_per_day"],
                )
                for month_id, item in monthly.items()
            },
            {
                "2026-05": (0, 0, 3, None, 0, None),
                "2026-06": (3, 6, 11, 2, 1, 1 / 3),
                "2026-07": (1, 6, 6, 6, 1, 1),
            },
        )
        schedule = stats["diagnostics"]["schedule"]
        self.assertEqual(stats["source"]["schedule_counted_through"], "2026-07-01T17:00:00Z")
        self.assertEqual(schedule["unscheduled_race_count"], 3)
        self.assertEqual(schedule["pulled_count"], 1)

    def test_periods_take_slots_by_their_own_quarter(self):
        stats = aggregate(
            [
                race("q2", started_at="2026-06-29T17:00:00Z", entrants_count=4, info=seeded(1)),
                race("q3", started_at="2026-07-06T17:00:00Z", entrants_count=6, info=seeded(2)),
                NEWEST,
            ],
            [
                slot(1, 1, "2026-06-29T17:00:00Z"),
                slot(2, 2, "2026-07-06T17:00:00Z"),
                slot(3, 3, "2026-07-13T17:00:00Z"),
            ],
        )

        periods = {item["id"]: item for item in stats["periods"]}
        self.assertEqual(
            {
                period_id: sum(item["scheduled_count"] for item in period["weekday_hourly"])
                for period_id, period in periods.items()
            },
            {"2026-Q2": 1, "2026-Q3": 2},
        )
        self.assertEqual(sum(item["scheduled_count"] for item in stats["weekday_hourly"]), 3)

    def test_seasons_bucket_slots_and_races_by_their_start(self):
        stats = aggregate(
            [
                race("early", started_at="2026-05-10T17:00:00Z", entrants_count=2),
                race("a", started_at="2026-06-01T17:00:00Z", entrants_count=6, info=seeded(1)),
                race("b", started_at="2026-06-08T17:00:00Z", entrants_count=4, info=seeded(2)),
                race("e", started_at="2026-06-29T17:00:00Z", entrants_count=5, info=seeded(5)),
                race("newest", started_at="2026-07-03T12:00:00Z", entrants_count=3),
            ],
            [
                slot(1, 1, "2026-06-01T17:00:00Z"),
                slot(2, 2, "2026-06-08T17:00:00Z"),
                slot(3, 103, "2026-06-15T17:00:00Z"),
                slot(4, 104, "2026-06-22T17:00:00Z", season=2),
                slot(5, 5, "2026-06-29T17:00:00Z", season=2),
                slot(6, 106, "2026-05-16T17:00:00Z", season=2),
            ],
        )

        self.assertEqual(stats["source"]["schedule_counted_through"], "2026-06-29T17:00:00Z")
        self.assertEqual(
            stats["seasons"],
            [
                {
                    "season": 1,
                    "is_complete": True,
                    "scheduled_count": 3,
                    "started_count": 2,
                    "real_field_count": 2,
                    "race_count": 2,
                    "entrant_total": 10,
                    "scheduled_day_count": 3,
                    "scheduled_day_entrant_total": 10,
                    "fired_race_count": 2,
                    "fired_entrant_total": 10,
                    "racer_count": 10,
                    # Season 1 ends in its 15th season day, which holds its last slot, so
                    # its third week is no full week.
                    "season_day_count": 15,
                    "racer_week_total": 10,
                    "full_week_count": 2,
                    "weekly_racers_min": 4,
                    "weekly_racers_max": 6,
                    "previous_racer_count": None,
                    "returning_count": None,
                    "newcomer_count": 10,
                    "newcomer_matured_count": 0,
                    "newcomer_retained_count": 0,
                },
                {
                    "season": 2,
                    "is_complete": False,
                    "scheduled_count": 2,
                    "started_count": 1,
                    "real_field_count": 1,
                    "race_count": 2,
                    "entrant_total": 8,
                    "scheduled_day_count": 2,
                    "scheduled_day_entrant_total": 5,
                    "fired_race_count": 1,
                    "fired_entrant_total": 5,
                    "racer_count": 8,
                    # Season days start at 12:55 ET from Jun 22. The newest race, at 08:00 ET
                    # on Jul 3, ends 10 of them: week 1 has no racer, and the Jun 29 race
                    # falls in the partial week 2.
                    "season_day_count": 10,
                    "racer_week_total": 5,
                    "full_week_count": 1,
                    "weekly_racers_min": 0,
                    "weekly_racers_max": 0,
                    "previous_racer_count": 10,
                    "returning_count": 0,
                    "newcomer_count": 8,
                    "newcomer_matured_count": 0,
                    "newcomer_retained_count": 0,
                },
            ],
        )
        self.assertEqual(
            stats["diagnostics"]["seasons"],
            {"races_without_season": 1, "slots_without_season": 1},
        )

    def test_season_per_day_counts_use_the_seasons_own_scheduled_days(self):
        stats = aggregate(
            [
                race("may", started_at="2026-05-10T17:00:00Z", entrants_count=2),
                race("a", started_at="2026-06-01T17:00:00Z", entrants_count=6, info=seeded(1)),
                # On a scheduled day, but too late to join its slot: entries count, it never fired.
                race("extra", started_at="2026-06-01T20:00:00Z", entrants_count=2),
                # On the day of a pulled slot, which is still a scheduled day.
                race("pulled-day", started_at="2026-06-02T20:00:00Z", entrants_count=7),
                # In season 1's span, on a day without a slot: season 1's, on none of its scheduled days.
                race("gap", started_at="2026-06-03T12:00:00Z", entrants_count=9),
                race("d", started_at="2026-06-08T17:00:00Z", entrants_count=4, info=seeded(8)),
                # Its slot is after the schedule counted through, but its day is still scheduled.
                race("e", started_at="2026-06-15T17:00:00Z", entrants_count=5, info=seeded(15)),
                # Within 30 minutes of season 2's last slot, on its scheduled day; it joins no slot.
                race("newest", started_at="2026-06-15T17:20:00Z", entrants_count=3),
            ],
            [
                slot(1, 1, "2026-06-01T17:00:00Z"),
                slot(2, None, "2026-06-02T17:00:00Z"),
                slot(3, 3, "2026-06-04T17:00:00Z"),
                slot(4, 8, "2026-06-08T17:00:00Z", season=2),
                slot(5, 15, "2026-06-15T17:00:00Z", season=2),
                # Misfiled before season 1: a scheduled day that belongs to no season.
                slot(6, 20, "2026-05-20T17:00:00Z", season=2),
                # Season 3's first slot, on the newest race's day but after counted through: season 3
                # has no race or counted slot, so it gets no row.
                slot(7, 107, "2026-06-15T23:00:00Z", season=3),
            ],
        )

        self.assertEqual(stats["source"]["schedule_counted_through"], "2026-06-14T17:20:00Z")
        keys = (
            "scheduled_day_count",
            "scheduled_day_entrant_total",
            "fired_race_count",
            "fired_entrant_total",
        )
        self.assertEqual(
            {item["season"]: {key: item[key] for key in keys} for item in stats["seasons"]},
            {
                1: {
                    "scheduled_day_count": 3,
                    "scheduled_day_entrant_total": 15,
                    "fired_race_count": 1,
                    "fired_entrant_total": 6,
                },
                2: {
                    "scheduled_day_count": 2,
                    "scheduled_day_entrant_total": 12,
                    "fired_race_count": 2,
                    "fired_entrant_total": 9,
                },
            },
        )
        monthly = {item["id"]: item for item in stats["monthly"]}
        self.assertEqual(monthly["2026-05"]["scheduled_day_count"], 1)
        # Jun 1, 2, 4, 8 and 15.
        self.assertEqual(monthly["2026-06"]["scheduled_day_count"], 5)


def crowd(*ids, anonymous=0):
    """Race keywords for entrants with the given user ids, plus anonymous ones."""
    entrants = [{"user": {"id": user_id, "name": user_id.title()}} for user_id in ids]
    entrants += [{"user": None} for _ in range(anonymous)]
    return {"entrants": entrants, "entrants_count": len(entrants)}


# The newest race: far later and with no identified racer, so it never cuts the schedule
# short and never adds a racer.
LATE = race("late", started_at="2026-08-31T16:00:00Z", **crowd(anonymous=1))


def newest(started_at):
    """The newest race, with no identified racer: its start is the season-week cutoff."""
    return race("newest", started_at=started_at, **crowd(anonymous=1))


def season_row(races, slots, number=1, newest_race=LATE):
    stats = aggregate([*races, newest_race], slots)
    return next(row for row in stats["seasons"] if row["season"] == number)


def weekly(row):
    return (
        row["season_day_count"],
        row["racer_week_total"],
        row["full_week_count"],
        row["weekly_racers_min"],
        row["weekly_racers_max"],
    )


def at(day, hour=17):
    """A race start on a day of 2026-06 at `hour` UTC."""
    return f"2026-06-{day:02d}T{hour:02d}:00:00Z"


class SeasonRacerTests(unittest.TestCase):
    def test_a_racer_counts_once_per_week_and_racers_are_unioned(self):
        row = season_row(
            [
                race("r1", started_at=at(1), **crowd("ann", "bob"), info=seeded(1)),
                race("r2", started_at=at(3), **crowd("ann", "cy")),
                race("r3", started_at=at(5), **crowd("ann")),
                race("r4", started_at=at(9), **crowd("dee")),
            ],
            [slot(1, 1, at(1)), slot(2, 2, at(9))],
            newest_race=newest(at(9)),
        )

        # Season days start at 12:55 ET, 5 minutes before the first slot. The newest race,
        # at 13:00 ET on Jun 9, ends 8 of them, so only week 1 is full, and the Jun 9 race
        # is past the days counted.
        self.assertEqual(weekly(row), (8, 3, 1, 3, 3))
        self.assertEqual(row["racer_count"], 4)

    def test_a_partial_last_week_counts_by_its_days_but_not_in_the_range(self):
        row = season_row(
            [
                race("r1", started_at=at(2), **crowd("ann")),
                race("r2", started_at=at(9), **crowd("ann", "bob")),
                race("r3", started_at=at(15), **crowd("eve")),
            ],
            [slot(1, 1, at(1)), slot(2, 2, at(16))],
            newest_race=newest(at(16)),
        )

        # The newest race, on Jun 16, ends 15 season days: two full weeks and one day.
        # Eve's Jun 15 race, in that day, adds to the total, not to the range.
        self.assertEqual(weekly(row), (15, 4, 2, 1, 2))
        self.assertEqual(row["racer_count"], 3)

    def test_a_season_without_a_full_week_has_a_total_but_no_range(self):
        row = season_row(
            [race("r1", started_at=at(2), **crowd("ann"))],
            [slot(1, 1, at(1)), slot(2, 2, at(5))],
            newest_race=newest(at(5)),
        )

        # The newest race, on Jun 5, ends 4 season days.
        self.assertEqual(weekly(row), (4, 1, 0, None, None))
        self.assertEqual(row["racer_count"], 1)

    def test_weeks_end_at_the_seasons_last_slot_whatever_the_count(self):
        stats = aggregate(
            [
                race("r1", started_at=at(2), **crowd("ann", "bob")),
                race("r2", started_at=at(9), **crowd("bob", "cy")),
                race("r3", started_at=at(15), **crowd("dee")),
                # After season 1's last slot and before season 2's first: in the break.
                race("r4", started_at=at(18, 12), **crowd("fred")),
                race("r5", started_at=at(22), **crowd("ann", "gus")),
                newest(at(29)),
            ],
            [
                slot(1, 1, at(1)),
                slot(2, 2, at(8)),
                slot(3, 3, at(15)),
                slot(4, 4, at(22), season=2),
                slot(5, 5, at(29), season=2),
            ],
        )
        first, second = stats["seasons"]

        self.assertTrue(first["is_complete"])
        # Season 1 ends with its 15th season day, which holds its last slot: its third week
        # is cut short, although the newest race is on Jun 29 and season 2 starts only on
        # Jun 22. That one day still adds Dee to the total.
        self.assertEqual(weekly(first), (15, 5, 2, 2, 2))
        self.assertEqual(first["racer_count"], 4)
        self.assertFalse(second["is_complete"])
        # The newest race, at 13:00 ET on Jun 29, ends season 2's first full week.
        self.assertEqual(weekly(second), (7, 2, 1, 2, 2))
        self.assertEqual(second["racer_count"], 2)
        self.assertEqual(stats["diagnostics"]["excluded_in_season_breaks"], 1)

    def test_the_first_season_has_no_returning_count_and_the_second_counts_returners(self):
        stats = aggregate(
            [
                race("r1", started_at=at(2), **crowd("ann", "bob")),
                race("r2", started_at=at(9), **crowd("bob", "cy")),
                race("r3", started_at=at(15), **crowd("dee")),
                race("r5", started_at=at(19), **crowd("ann", "gus")),
                LATE,
            ],
            [
                slot(1, 1, at(1)),
                slot(2, 2, at(8)),
                slot(3, 3, at(15)),
                slot(4, 4, at(18), season=2),
                slot(5, 5, at(25), season=2),
            ],
        )
        first, second = stats["seasons"]

        self.assertEqual((first["previous_racer_count"], first["returning_count"]), (None, None))
        self.assertEqual((second["previous_racer_count"], second["returning_count"]), (4, 1))

    def test_anonymous_entrants_fill_the_field_but_are_not_racers(self):
        row = season_row(
            [race("r1", started_at=at(2), **crowd("ann", anonymous=2))],
            [slot(1, 1, at(1)), slot(2, 2, at(9))],
        )

        # The three-entrant race and the late race's one anonymous entrant.
        self.assertEqual(row["entrant_total"], 4)
        self.assertEqual(row["racer_count"], 1)

    def test_a_real_field_needs_four_entrants_and_a_started_slot(self):
        row = season_row(
            [
                race("r1", started_at=at(1), entrants_count=3, info=seeded(1)),
                race("r2", started_at=at(8), entrants_count=4, info=seeded(2)),
                race("r5", started_at=at(29), entrants_count=5, info=seeded(5)),
            ],
            [
                slot(1, 1, at(1)),
                slot(2, 2, at(8)),
                slot(3, None, at(15)),  # pulled
                slot(4, 4, at(22)),  # never started
                slot(5, 5, at(29)),
            ],
        )

        self.assertEqual(row["scheduled_count"], 4)
        self.assertEqual(row["started_count"], 3)
        self.assertEqual(row["real_field_count"], 2)

    def test_the_real_field_minimum_is_the_smallest_silver_field(self):
        self.assertEqual(
            build_stats.REAL_FIELD_MIN,
            min(field for field, medals in highlights.MEDAL_TIERS if "silver" in medals),
        )


def record(day, *ids, hour=17):
    """An internal race record on a day of 2026-06 (or a date), by identified racers."""
    started_at = datetime(2026, day.month, day.day, hour, tzinfo=UTC)
    return {
        "started_at": started_at,
        "local_started_at": started_at.astimezone(ZoneInfo("America/New_York")),
        "entrants_count": len(ids),
        "racer_ids": frozenset(ids),
    }


def eastern(year, month, day, hour, minute=0):
    """An aware Eastern Time moment."""
    return datetime(year, month, day, hour, minute, tzinfo=ZoneInfo("America/New_York"))


def eastern_race(started_at, *ids):
    """An internal race record starting at an Eastern Time moment, by identified racers."""
    return {
        "started_at": started_at.astimezone(UTC),
        "local_started_at": started_at,
        "entrants_count": len(ids),
        "racer_ids": frozenset(ids),
    }


def season_span(first_slot, last_slot):
    """Season 1's span, from its first to its last slot."""
    return schedule_archive.SeasonSpan(1, first_slot.astimezone(UTC), last_slot.astimezone(UTC))


class SeasonHelperTests(unittest.TestCase):
    def test_the_last_whole_day_is_the_eastern_date_before_counted_through(self):
        self.assertIsNone(build_stats._last_whole_day(None))
        # 03:00 UTC on Jun 2 is still Jun 1 in Eastern Time.
        self.assertEqual(
            build_stats._last_whole_day(datetime(2026, 6, 2, 3, tzinfo=UTC)),
            date(2026, 5, 31),
        )

    def test_week_one_is_full_seven_season_days_after_the_span_starts(self):
        # The first slot is 09:00 ET on Jun 1, so the span and its season days start at 08:55.
        span = season_span(eastern(2026, 6, 1, 9), eastern(2026, 6, 30, 21))

        for cutoff, days in ((eastern(2026, 6, 8, 8, 54), 6), (eastern(2026, 6, 8, 8, 55), 7)):
            with self.subTest(cutoff=cutoff):
                summary = build_stats._season_weeks([], span, cutoff)
                self.assertEqual(summary["season_day_count"], days)
                self.assertEqual(summary["full_week_count"], days // 7)

    def test_a_race_just_before_the_first_slot_counts_in_week_one(self):
        span = season_span(eastern(2026, 6, 1, 9), eastern(2026, 6, 30, 21))
        early = eastern_race(eastern(2026, 6, 1, 8, 57), "ann")

        self.assertEqual(
            build_stats._season_weeks([early], span, eastern(2026, 6, 8, 9)),
            {
                "season_day_count": 7,
                "racer_week_total": 1,
                "full_week_count": 1,
                "weekly_racers_min": 1,
                "weekly_racers_max": 1,
            },
        )

    def test_season_days_turn_at_the_seasons_start_time(self):
        span = season_span(eastern(2026, 6, 1, 9), eastern(2026, 6, 30, 21))
        # 08:00 on Jun 8 is still week one; 10:00 is week two.
        races = [
            eastern_race(eastern(2026, 6, 8, 8), "ann"),
            eastern_race(eastern(2026, 6, 8, 10), "bob"),
        ]

        self.assertEqual(
            build_stats._season_weeks(races, span, eastern(2026, 6, 15, 9)),
            {
                "season_day_count": 14,
                "racer_week_total": 2,
                "full_week_count": 2,
                "weekly_racers_min": 1,
                "weekly_racers_max": 1,
            },
        )

    def test_season_days_keep_their_eastern_start_time_across_daylight_saving(self):
        # Eastern Time falls back on Nov 1, 2026, so week one is 169 hours long.
        span = season_span(eastern(2026, 10, 26, 9), eastern(2026, 12, 20, 21))

        for cutoff, days in ((eastern(2026, 11, 2, 8, 54), 6), (eastern(2026, 11, 2, 8, 55), 7)):
            with self.subTest(cutoff=cutoff):
                summary = build_stats._season_weeks([], span, cutoff)
                self.assertEqual(summary["season_day_count"], days)

    def test_a_season_ends_with_the_season_day_that_holds_its_span_end(self):
        # The span ends at 23:30 on Jun 10, in its tenth season day.
        span = season_span(eastern(2026, 6, 1, 9), eastern(2026, 6, 10, 23))
        late = eastern_race(eastern(2026, 6, 12, 12), "ann")

        self.assertEqual(
            build_stats._season_weeks([late], span, eastern(2026, 7, 1, 9)),
            {
                "season_day_count": 10,
                "racer_week_total": 0,
                "full_week_count": 1,
                "weekly_racers_min": 0,
                "weekly_racers_max": 0,
            },
        )

    def test_a_season_counts_no_day_before_its_first_season_day_ends(self):
        span = season_span(eastern(2026, 6, 1, 9), eastern(2026, 6, 30, 21))
        races = [eastern_race(eastern(2026, 6, 1, 9), "ann")]

        for cutoff in (eastern(2026, 5, 20, 9), eastern(2026, 6, 2, 8, 54), None):
            with self.subTest(cutoff=cutoff):
                self.assertEqual(
                    build_stats._season_weeks(races, span, cutoff),
                    {
                        "season_day_count": 0,
                        "racer_week_total": 0,
                        "full_week_count": 0,
                        "weekly_racers_min": None,
                        "weekly_racers_max": None,
                    },
                )

    def test_newcomers_mature_at_28_days_and_are_retained_by_a_later_date(self):
        def day(month, number):
            return date(2026, month, number)

        spans = [
            schedule_archive.SeasonSpan(
                1, datetime(2026, 6, 1, 17, tzinfo=UTC), datetime(2026, 6, 19, 17, tzinfo=UTC)
            ),
            schedule_archive.SeasonSpan(
                2, datetime(2026, 6, 20, 17, tzinfo=UTC), datetime(2026, 7, 31, 17, tzinfo=UTC)
            ),
        ]
        records = [
            record(day(5, 20), "pre"),  # first race before season 1: no newcomer
            record(day(6, 5), "pre"),
            record(day(6, 1), "a", "b", "c"),
            record(day(6, 1), "c", hour=21),  # same day again: no retention
            record(day(6, 29), "a"),  # +28 days: retained
            record(day(6, 30), "b"),  # +29 days: not retained
            record(day(6, 12), "d"),  # +28 days is the last whole day: matured
            record(day(6, 13), "e"),  # +28 days is after it: not matured
            record(day(7, 1), "e"),
            record(day(6, 5), "g"),
            record(day(7, 2), "g"),  # retained by a race in season 2
            record(day(6, 22), "h"),  # a season 2 newcomer, not yet matured
        ]

        counts = build_stats._newcomers(records, spans, day(7, 10))

        self.assertEqual(
            dict(counts[1]),
            {"newcomer_count": 6, "newcomer_matured_count": 5, "newcomer_retained_count": 2},
        )
        self.assertEqual(dict(counts[2]), {"newcomer_count": 1})

    def test_no_newcomer_matures_without_a_last_whole_day(self):
        start = datetime(2026, 6, 1, 17, tzinfo=UTC)
        spans = [schedule_archive.SeasonSpan(1, start, start)]

        counts = build_stats._newcomers([record(date(2026, 6, 1), "a")], spans, None)

        self.assertEqual(dict(counts[1]), {"newcomer_count": 1})


class ExtractPresetTests(unittest.TestCase):
    def test_extracts_and_normalizes_presets(self):
        cases = {
            "Step Ladder Series - [entrance] - Crosskeys 2024\nladder/crosskeys2024": "Crosskeys 2024",
            "Step Ladder Series - [keys] - HMG [DR]": "HMG (DR)",
            "Step Ladder Series - [keys] - HMG (DR)": "HMG (DR)",
            "Step Ladder Series - [keys] -   HMG   [VT]  ": "HMG (VT)",
            "Step Ladder Series - [simple] - Grab Bag (Open 7/7 Enemizer (Starting Maps & Compasses))": "Grab Bag",
            "Step Ladder Series - [simple] - Grab Bag (Open 7/7) https://alttpr.com/h/abc": "Grab Bag",
            "Step Ladder Series - [simple] - Open https://alttpr.com/h/abc": "Open",
            "Step Ladder Series - [entrance] - Crosskeys - https://avianart.games/perm/qsX (Pendant/Cape)": "Crosskeys",
            "Step Ladder Series - [entrance] - XD Hunt  jem041/xkeydrophunt - https://avianart.games/perm/q - (Rod / Lamp)": "XD Hunt",
            "Step Ladder Series - [fun] - Open 7/7 Swordless": "Open 7/7 Swordless",
            "Step Ladder Series - [simple] - Open 7/7 - https://alttpr.com/h/abc - (Bow/Lamp)": "Open 7/7",
        }
        for info, expected in cases.items():
            with self.subTest(info=info):
                self.assertEqual(build_stats.extract_preset(info), expected)

    def test_returns_none_without_a_preset(self):
        for info in (
            "Casual race with friends",
            "Step Ladder Series - [simple]",
            "Step Ladder Series - [simple] -   \nnext line",
            "Step Ladder Series - [simple] - https://alttpr.com/h/abc",
            "",
        ):
            with self.subTest(info=info):
                self.assertIsNone(build_stats.extract_preset(info))

    def test_classify_race_includes_the_preset(self):
        context, _ = build_stats.classify_race(
            race("preset", info="Step Ladder Series - [keys] - HMG [DR]"), []
        )
        self.assertEqual(context["preset"], "HMG (DR)")


class SeasonBreakTests(unittest.TestCase):
    """A race after season 1's span opens but in no season's span is left out entirely."""

    SCHEDULE = [
        slot(1, 1, "2026-06-01T17:00:00Z"),
        slot(2, 2, "2026-06-08T17:00:00Z"),
        slot(3, 3, "2026-06-22T17:00:00Z", season=2),
        slot(4, 4, "2026-06-29T17:00:00Z", season=2),
    ]

    def test_classify_race_gives_the_season_break_reason(self):
        spans = schedule_archive.season_spans(self.SCHEDULE)
        cases = {
            "2026-05-20T17:00:00Z": None,  # before season 1: included, with no season
            "2026-06-08T17:30:00Z": None,  # 30 minutes after season 1's last slot
            "2026-06-08T17:31:00Z": ("season_break", "season_break"),
            "2026-06-22T16:54:00Z": ("season_break", "season_break"),
            "2026-06-22T16:55:00Z": None,  # 5 minutes before season 2's first slot
        }
        for started_at, reason in cases.items():
            with self.subTest(started_at=started_at):
                context, why = build_stats.classify_race(race("r", started_at=started_at), spans)
                self.assertEqual(why, reason)
                self.assertEqual(context is None, reason is not None)

    def test_a_break_race_is_left_out_of_every_count(self):
        races = [
            race("a", started_at="2026-06-01T17:00:00Z", **crowd("ann", "bob")),
            race("b", started_at="2026-06-08T17:00:00Z", **crowd("bob")),
            race("break", started_at="2026-06-15T17:00:00Z", **crowd("ann", "cy")),
            race("c", started_at="2026-06-29T17:00:00Z", **crowd("cy")),
        ]
        stats = aggregate(races, self.SCHEDULE, ahead=False)
        without = aggregate(
            [item for item in races if item["name"] != "break"],
            self.SCHEDULE,
            ahead=False,
        )

        self.assertEqual(stats["diagnostics"]["excluded_in_season_breaks"], 1)
        self.assertEqual(stats["source"]["archived_race_count"], 4)
        self.assertEqual(stats["source"]["excluded_archived_race_count"], 1)
        self.assertEqual(stats["source"]["included_race_count"], 3)
        # Apart from the archived race counts, the break race changes nothing.
        for key in ("seasons", "periods", "monthly", "weekday_hourly"):
            self.assertEqual(stats[key], without[key], key)
        self.assertEqual(stats["seasons"][0]["racer_count"], 2)
        self.assertEqual(stats["diagnostics"]["seasons"]["races_without_season"], 0)


class BuildTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.archive_dir = self.directory / "archive"
        self.output_paths = (
            self.directory / "race-stats.json",
            self.directory / "participants.json",
            self.directory / "comments.json",
        )
        # The fixture racers aren't the real ones, so the committed overrides can't apply.
        self.overrides_path = self.directory / "badge-overrides.json"
        self.overrides_path.write_text(json.dumps({"schema_version": 1, "overrides": []}))
        self.race_overrides_path = self.directory / "race-overrides.json"
        self.disqualify()

    def disqualify(self, *disqualifications):
        """Write the race overrides file with these (racer, season) pairs."""
        self.race_overrides_path.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "disqualifications": [
                        {"racer": racer, "season": season} for racer, season in disqualifications
                    ],
                }
            )
        )

    def build(self):
        return build_stats.build(
            self.archive_dir,
            *self.output_paths,
            badge_overrides_path=self.overrides_path,
            race_overrides_path=self.race_overrides_path,
        )

    def archive(self, race_record):
        race_archive.write_json_atomic(
            {
                "schema_version": 1,
                "fetched_at": "2026-09-18T00:00:00Z",
                "race": race_record,
            },
            race_archive.race_path(self.archive_dir, race_record["name"]),
        )

    def schedule(self, rows, modes=MODES):
        directory = self.archive_dir / schedule_archive.SCHEDULE_DIRECTORY
        race_archive.write_json_atomic(
            {"schema_version": 1, "fetched_at": "2026-09-18T00:00:00Z", "modes": modes},
            directory / schedule_archive.MODES_FILE,
        )
        race_archive.write_json_atomic(
            {"schema_version": 1, "fetched_at": "2026-09-18T00:00:00Z", "schedule": rows},
            directory / "season-1.json",
        )

    def test_builds_all_datasets_from_the_archive(self):
        entrants = [
            {"user": {"id": "player-a", "name": "A"}, "comment": "  gg  "},
            {"user": {"id": "player-b", "name": "B"}, "comment": "   "},
        ]
        self.archive(
            race(
                "alttpr-ladder/kept-race-0001",
                entrants_count=2,
                entrants=entrants,
                info=seeded(1),
            )
        )
        self.archive(
            race(
                "alttpr-ladder/test-race-0002",
                info="Step Ladder Series - [ladder_test]",
            )
        )
        self.archive(race("alttpr-ladder/newest-race-0003", started_at="2026-09-20T20:00:00Z"))
        self.schedule(
            published_ahead(
                [slot(1, 1, "2026-09-17T20:00:00Z"), slot(2, 2, "2026-09-18T20:00:00Z")]
            )
        )
        race_archive.write_json_atomic(
            {"player-a": "Renamed"},
            self.archive_dir / race_archive.RACER_NAMES_FILE,
        )

        stats, participants, comments = self.build()

        source = stats["source"]
        self.assertEqual(source["archived_race_count"], 3)
        self.assertEqual(source["included_race_count"], 2)
        self.assertEqual(source["excluded_archived_race_count"], 1)
        self.assertEqual(stats["diagnostics"]["excluded_by_mode"], {"ladder_test": 1})
        self.assertEqual(
            (stats["diagnostics"]["schedule"]["scheduled_count"], stats["diagnostics"]["schedule"]["started_count"]),
            (2, 1),
        )
        self.assertEqual(
            comments["races"], {"alttpr-ladder/kept-race-0001": [["player-a", "gg", None]]}
        )
        self.assertEqual(
            json.loads(self.output_paths[2].read_text(encoding="utf-8")), comments
        )
        self.assertEqual(
            json.loads(self.output_paths[0].read_text(encoding="utf-8")), stats
        )
        self.assertEqual(
            json.loads(self.output_paths[1].read_text(encoding="utf-8")), participants
        )
        self.assertEqual(
            sorted(player["name"] for player in participants["players"]),
            ["B", "Player 0", "Player 1", "Player 2", "Player 3", "Renamed"],
        )

    def test_empty_archive_fails_with_instructions(self):
        with self.assertRaisesRegex(
            build_stats.DataError, "run scripts/race_archive.py first"
        ):
            self.build()
        self.assertFalse(self.output_paths[0].exists())

    def test_refuses_an_archive_without_a_schedule_mirror(self):
        self.archive(race("alttpr-ladder/kept-race-0001"))
        with self.assertRaisesRegex(
            build_stats.DataError, "run scripts/schedule_archive.py first"
        ):
            self.build()
        self.assertFalse(self.output_paths[0].exists())

    def test_every_dataset_reads_the_races_with_the_disqualifications_applied(self):
        entrants = [
            {
                "user": {"id": user_id, "name": user_id},
                "status": {"value": "done"},
                "place": place,
                "finish_time": finish_time,
                "comment": "CR 128",
            }
            for place, (user_id, finish_time) in enumerate(
                [("banned", "PT1H16M"), ("honest", "PT1H20M")], start=1
            )
        ]
        self.archive(race("alttpr-ladder/kept-race-0001", entrants_count=2, entrants=entrants))
        self.schedule(published_ahead([slot(1, 1, "2026-09-17T20:00:00Z")]))
        self.disqualify(("banned", 1))

        _stats, participants, comments = self.build()

        user_ids = [player["id"] for player in participants["players"]]
        results = {
            user_ids[entry[0]]: entry[1:3] for entry in participants["races"][0]["e"]
        }
        self.assertEqual(
            results,
            {
                "honest": [1, participant_stats.DONE_STATUS_CODE],
                "banned": [None, participant_stats.DQ_STATUS_CODE],
            },
        )
        chest_counts = {
            user_id: count for user_id, _text, count in comments["races"]["alttpr-ladder/kept-race-0001"]
        }
        self.assertEqual(chest_counts, {"honest": 128, "banned": None})


class CommittedDatasetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data_path = (
            Path(__file__).resolve().parents[1]
            / "site"
            / "data"
            / "race-stats.json"
        )
        cls.serialized = cls.data_path.read_text(encoding="utf-8")
        cls.data = json.loads(cls.serialized)

    def test_generated_schema_reconciles(self):
        data = self.data
        source = data["source"]
        self.assertEqual(data["schema_version"], build_stats.SCHEMA_VERSION)
        self.assertRegex(source["data_start_local"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertEqual(
            source["archived_race_count"],
            source["included_race_count"] + source["excluded_archived_race_count"],
        )
        self.assertTrue(
            all(period["end"] >= source["data_start_local"] for period in data["periods"])
        )
        self.assertEqual(
            sum(month["race_count"] for month in data["monthly"]),
            source["included_race_count"],
        )
        self.assertEqual(
            sum(month["entrant_total"] for month in data["monthly"]),
            source["included_entrant_count"],
        )
        month_numbers = [
            int(month["id"][:4]) * 12 + int(month["id"][5:]) - 1
            for month in data["monthly"]
        ]
        self.assertEqual(
            month_numbers, list(range(month_numbers[0], month_numbers[-1] + 1))
        )

        schedule = data["diagnostics"]["schedule"]
        self.assertNotIn("hourly", data)
        for selection in [data, *data["periods"]]:
            cells = selection["weekday_hourly"]
            self.assertNotIn("hourly", selection)
            self.assertEqual(len(cells), 168)
            self.assertTrue(
                all(item["started_count"] <= item["scheduled_count"] for item in cells)
            )
            self.assertTrue(
                {item["band"] for item in cells} <= {"prime", "normal", "quiet", None}
            )
        for key in ("scheduled_count", "started_count"):
            self.assertEqual(
                sum(item[key] for item in data["weekday_hourly"]), schedule[key]
            )
            self.assertEqual(
                sum(
                    item[key]
                    for period in data["periods"]
                    for item in period["weekday_hourly"]
                ),
                schedule[key],
            )
        seasons = data["seasons"]
        missing = data["diagnostics"]["seasons"]
        self.assertEqual(
            sum(row["race_count"] for row in seasons) + missing["races_without_season"],
            source["included_race_count"],
        )
        self.assertLessEqual(
            sum(row["entrant_total"] for row in seasons), source["included_entrant_count"]
        )
        self.assertEqual(
            sum(row["scheduled_count"] for row in seasons) + missing["slots_without_season"],
            schedule["scheduled_count"],
        )
        self.assertTrue(all(row["started_count"] <= row["scheduled_count"] for row in seasons))
        for row in seasons:
            for key in (
                "real_field_count",
                "racer_count",
                "season_day_count",
                "racer_week_total",
                "full_week_count",
            ):
                self.assertIsInstance(row[key], int)
            self.assertTrue(0 <= row["real_field_count"] <= row["started_count"])
            self.assertGreaterEqual(row["racer_count"], 0)
            days, total = row["season_day_count"], row["racer_week_total"]
            self.assertGreaterEqual(days, 0)
            self.assertEqual(row["full_week_count"], days // build_stats.SEASON_WEEK_DAYS)
            week_count = -(-days // build_stats.SEASON_WEEK_DAYS)
            self.assertTrue(0 <= total <= row["racer_count"] * week_count)
            low, high = row["weekly_racers_min"], row["weekly_racers_max"]
            if row["full_week_count"] == 0:
                self.assertEqual((low, high), (None, None))
            else:
                self.assertTrue(0 <= low <= high <= row["racer_count"])
                self.assertLessEqual(low * row["full_week_count"], total)
            previous, returning = row["previous_racer_count"], row["returning_count"]
            if previous is None or returning is None:
                self.assertEqual((previous, returning), (None, None))
            else:
                self.assertGreater(previous, 0)
                self.assertTrue(0 <= returning <= min(previous, row["racer_count"]))
            self.assertTrue(
                0
                <= row["newcomer_retained_count"]
                <= row["newcomer_matured_count"]
                <= row["newcomer_count"]
                <= row["racer_count"]
            )
        self.assertIsNone(seasons[0]["returning_count"])
        numbers = [row["season"] for row in seasons]
        self.assertEqual(numbers, sorted(set(numbers)))
        self.assertTrue(all(row["is_complete"] for row in seasons[:-1]))
        for month in data["monthly"]:
            self.assertLessEqual(
                month["scheduled_day_entrant_total"], month["entrant_total"]
            )
            self.assertLessEqual(month["fired_race_count"], month["race_count"])
            self.assertEqual(
                month["fired_per_day"] is None, month["scheduled_day_count"] == 0
            )
            if month["scheduled_day_count"] == 0:
                self.assertIsNone(month["entries_per_day"])

    def test_generated_schema_contains_no_participant_details(self):
        data = self.data
        self.assertEqual(
            set(data),
            {
                "schema_version",
                "generated_at",
                "source_url",
                "timezone",
                "source",
                "weekday_hourly",
                "seasons",
                "periods",
                "monthly",
                "diagnostics",
            },
        )
        self.assertEqual(set(data["timezone"]), {"label", "name"})
        self.assertEqual(
            set(data["source"]),
            {
                "data_start_local",
                "archived_race_count",
                "included_race_count",
                "included_entrant_count",
                "excluded_archived_race_count",
                "included_date_range",
                "schedule_counted_through",
            },
        )
        cell_keys = {
            "weekday",
            "weekday_label",
            "hour",
            "scheduled_count",
            "started_count",
            "average_racers",
            "band",
        }
        entry_summary_keys = {
            "race_count",
            "entrant_total",
            "average_racers",
            "median_racers",
            "ci95_low",
            "ci95_high",
        }
        for selection in [data, *data["periods"]]:
            for cell in selection["weekday_hourly"]:
                self.assertEqual(set(cell), cell_keys)
        period_keys = {
            "id",
            "label",
            "start",
            "end",
            "is_complete",
            "observed_local_date_range",
            "weekday_hourly",
        }
        for period in data["periods"]:
            self.assertEqual(set(period), period_keys)
        month_keys = entry_summary_keys | {
            "id",
            "label",
            "start",
            "end",
            "quarter_id",
            "is_complete",
            "scheduled_day_count",
            "fired_race_count",
            "scheduled_day_entrant_total",
            "fired_per_day",
            "entries_per_day",
        }
        for month in data["monthly"]:
            self.assertEqual(set(month), month_keys)
        season_keys = {
            "season",
            "is_complete",
            "scheduled_count",
            "started_count",
            "real_field_count",
            "race_count",
            "entrant_total",
            "scheduled_day_count",
            "scheduled_day_entrant_total",
            "fired_race_count",
            "fired_entrant_total",
            "racer_count",
            "season_day_count",
            "racer_week_total",
            "full_week_count",
            "weekly_racers_min",
            "weekly_racers_max",
            "previous_racer_count",
            "returning_count",
            "newcomer_count",
            "newcomer_matured_count",
            "newcomer_retained_count",
        }
        for row in data["seasons"]:
            self.assertEqual(set(row), season_keys)
        self.assertEqual(
            set(data["diagnostics"]),
            {
                "excluded_by_status",
                "excluded_by_mode",
                "excluded_in_season_breaks",
                "invalid_records",
                "unknown_mode_count",
                "schedule",
                "seasons",
            },
        )

    def test_mirrored_app_constants(self):
        site_dir = self.data_path.parent.parent
        app_js = (site_dir / "app.js").read_text(encoding="utf-8")
        index_html = (site_dir / "index.html").read_text(encoding="utf-8")
        schema = re.search(r"\bdata\.schema_version !== (\d+)\b", app_js)
        self.assertIsNotNone(schema)
        self.assertEqual(int(schema.group(1)), build_stats.SCHEMA_VERSION)
        for name, expected in (
            ("BAND_MIN_SCHEDULED", build_stats.BAND_MIN_SCHEDULED),
            ("REAL_FIELD_MIN", build_stats.REAL_FIELD_MIN),
            ("NEWCOMER_WINDOW_DAYS", build_stats.NEWCOMER_WINDOW_DAYS),
            ("SEASON_WEEK_DAYS", build_stats.SEASON_WEEK_DAYS),
        ):
            with self.subTest(constant=name):
                match = re.search(rf"^const {name} = (\d+);", app_js, re.MULTILINE)
                self.assertIsNotNone(match)
                self.assertEqual(int(match.group(1)), expected)
        legend = re.search(r"Fewer than (\d+) scheduled races", index_html)
        self.assertIsNotNone(legend)
        self.assertEqual(int(legend.group(1)), build_stats.BAND_MIN_SCHEDULED)
        real_field = re.search(r"<h4>Races with (\d+)\+ racers</h4>", index_html)
        self.assertIsNotNone(real_field)
        self.assertEqual(int(real_field.group(1)), build_stats.REAL_FIELD_MIN)

    def test_matches_a_rebuild_from_the_archive(self):
        committed_paths = (
            build_stats.OUTPUT_PATH,
            build_stats.PARTICIPANTS_OUTPUT_PATH,
            build_stats.COMMENTS_OUTPUT_PATH,
        )
        with tempfile.TemporaryDirectory() as directory:
            rebuilt_paths = tuple(Path(directory) / path.name for path in committed_paths)
            build_stats.build(race_archive.ARCHIVE_DIR, *rebuilt_paths)
            for committed_path, rebuilt_path in zip(committed_paths, rebuilt_paths):
                committed = json.loads(committed_path.read_text(encoding="utf-8"))
                rebuilt = json.loads(rebuilt_path.read_text(encoding="utf-8"))
                committed.pop("generated_at")
                rebuilt.pop("generated_at")
                with self.subTest(dataset=committed_path.name):
                    self.assertTrue(
                        rebuilt == committed,
                        f"{committed_path} is stale; run python3 scripts/build_stats.py",
                    )


if __name__ == "__main__":
    unittest.main()