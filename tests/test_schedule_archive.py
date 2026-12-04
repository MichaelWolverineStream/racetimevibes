import io
import json
import tempfile
import unittest
import urllib.error
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from scripts import race_archive, schedule_archive


NOW = datetime(2026, 11, 3, 12, 0, tzinfo=UTC)
LATER = datetime(2026, 11, 4, 12, 0, tzinfo=UTC)
MODES = [
    {"id": 1, "archetype": 2, "name": "Open", "slug": "open", "active": True, "extra": "kept"},
]


def slot(slot_id, season, mode=1, race_id=None, time="1700000000"):
    return {"id": slot_id, "raceId": race_id, "season": season, "time": time, "mode": mode}


def make_fetcher(seasons, requested=None):
    def fetch(season):
        if requested is not None:
            requested.append(season)
        return seasons.get(season)

    return fetch


def no_sleep(_seconds):
    return None


class ScheduleTestCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.archive = Path(temp.name)
        self.directory = self.archive / schedule_archive.SCHEDULE_DIRECTORY

    def sync(self, seasons, modes=MODES, clock=NOW, requested=None):
        return schedule_archive.sync(
            self.archive,
            fetch_modes=lambda: modes,
            fetch_season=make_fetcher(seasons, requested),
            clock=lambda: clock,
            sleep=no_sleep,
        )

    def read(self, name):
        return json.loads((self.directory / name).read_text(encoding="utf-8"))

    def write_season(self, season, rows):
        race_archive.write_json_atomic(
            {"schema_version": 1, "fetched_at": "2026-11-03T12:00:00Z", "schedule": rows},
            self.directory / f"season-{season}.json",
        )

    def files(self):
        return sorted(path.name for path in self.directory.glob("*")) if self.directory.exists() else []


class SyncTests(ScheduleTestCase):
    def test_stops_at_first_404_and_never_requests_season_zero(self):
        requested = []
        result = self.sync({1: [slot(1, 1)], 2: [slot(2, 2), slot(3, 2)]}, requested=requested)
        self.assertEqual(requested, [1, 2, 3])
        self.assertEqual(result, schedule_archive.SyncResult(2, 3, 3))
        self.assertEqual(self.files(), ["modes.json", "season-1.json", "season-2.json"])

    def test_writes_envelopes_with_verbatim_bodies(self):
        rows = [dict(slot(1, 1, race_id=5), note="extra")]
        self.sync({1: rows})
        self.assertEqual(
            self.read("modes.json"),
            {"schema_version": 1, "fetched_at": "2026-11-03T12:00:00Z", "modes": MODES},
        )
        self.assertEqual(
            self.read("season-1.json"),
            {"schema_version": 1, "fetched_at": "2026-11-03T12:00:00Z", "schedule": rows},
        )
        text = (self.directory / "season-1.json").read_text(encoding="utf-8")
        self.assertTrue(text.endswith("}\n"))
        self.assertNotIn(" ", text.replace("2026-11-03T12:00:00Z", ""))

    def test_unchanged_data_touches_nothing(self):
        seasons = {1: [slot(1, 1)]}
        self.sync(seasons)
        result = self.sync(seasons, clock=LATER)
        self.assertEqual(result.files_changed, 0)
        self.assertEqual(self.read("season-1.json")["fetched_at"], "2026-11-03T12:00:00Z")
        self.assertEqual(self.read("modes.json")["fetched_at"], "2026-11-03T12:00:00Z")

    def test_changed_season_rewrites_only_that_file(self):
        self.sync({1: [slot(1, 1)], 2: [slot(2, 2)]})
        result = self.sync({1: [slot(1, 1)], 2: [slot(2, 2, race_id=9)]}, clock=LATER)
        self.assertEqual(result.files_changed, 1)
        self.assertEqual(self.read("season-1.json")["fetched_at"], "2026-11-03T12:00:00Z")
        self.assertEqual(self.read("season-2.json")["fetched_at"], "2026-11-04T12:00:00Z")
        self.assertEqual(self.read("season-2.json")["schedule"][0]["raceId"], 9)

    def test_never_deletes_files(self):
        self.sync({1: [slot(1, 1)], 2: [slot(2, 2)]})
        self.sync({1: [slot(1, 1)]})
        self.assertIn("season-2.json", self.files())

    def test_invalid_responses_raise_and_write_nothing(self):
        bad_rows = {
            "bool mode": [slot(2, 2, mode=True)],
            "non-digit time": [slot(2, 2, time="12ab")],
            "empty time": [slot(2, 2, time="")],
            "wrong season": [slot(2, 3)],
            "bad race id": [dict(slot(2, 2), raceId="7")],
            "not an object": ["row"],
            "non-list body": {"id": 2},
        }
        for label, body in bad_rows.items():
            with self.subTest(label), self.assertRaises(race_archive.ArchiveError):
                self.sync({1: [slot(1, 1)], 2: body})
            self.assertEqual(self.files(), [], label)

    def test_invalid_modes_raise_and_write_nothing(self):
        for modes in ({"id": 1}, [{"id": 1, "archetype": 1, "name": "x", "active": 1}]):
            with self.subTest(modes), self.assertRaises(race_archive.ArchiveError):
                self.sync({1: [slot(1, 1)]}, modes=modes)
            self.assertEqual(self.files(), [])

    def test_invalid_json_raises_and_writes_nothing(self):
        def get_bytes(url, label, accept, limit=None):
            return b"<html>not json</html>"

        with patch.object(race_archive, "_get_bytes", get_bytes):
            with self.assertRaises(race_archive.ArchiveError):
                schedule_archive.fetch_season(1)
            with self.assertRaises(race_archive.ArchiveError):
                schedule_archive.sync(self.archive, fetch_modes=lambda: MODES, sleep=no_sleep)
        self.assertEqual(self.files(), [])


class FetchSeasonTests(unittest.TestCase):
    def http_error(self, code):
        error = urllib.error.HTTPError("https://x", code, "err", {}, io.BytesIO())
        self.addCleanup(error.close)
        return error

    def failing_get(self, code):
        def get_bytes(url, label, accept, limit=None):
            raise race_archive.ArchiveError(f"{label} failed") from self.http_error(code)

        return get_bytes

    def test_404_maps_to_none(self):
        with patch.object(race_archive, "_get_bytes", self.failing_get(404)):
            self.assertIsNone(schedule_archive.fetch_season(11))

    def test_other_errors_are_raised(self):
        with patch.object(race_archive, "_get_bytes", self.failing_get(500)):
            with self.assertRaises(race_archive.ArchiveError):
                schedule_archive.fetch_season(1)

    def test_parses_body_and_uses_season_url(self):
        urls = []

        def get_bytes(url, label, accept, limit=None):
            urls.append(url)
            return json.dumps([slot(1, 1)]).encode()

        with patch.object(race_archive, "_get_bytes", get_bytes):
            self.assertEqual(schedule_archive.fetch_season(1), [slot(1, 1)])
        self.assertEqual(urls, ["https://alttpr.racing/api/v1/schedule/1"])


class LoaderTests(ScheduleTestCase):
    def test_missing_directory_gives_empty_lists(self):
        self.assertEqual(schedule_archive.load_schedule(self.archive), [])
        self.assertEqual(schedule_archive.load_modes(self.archive), [])

    def test_modes_round_trip(self):
        self.sync({1: [slot(1, 1)]})
        self.assertEqual(schedule_archive.load_modes(self.archive), MODES)

    def test_schedule_round_trip_in_numeric_season_order(self):
        seasons = {n: [slot(n * 10, n), slot(n * 10 + 1, n)] for n in range(1, 11)}
        self.sync(seasons)
        loaded = schedule_archive.load_schedule(self.archive)
        self.assertEqual([row["season"] for row in loaded], [n for n in range(1, 11) for _ in (0, 1)])
        self.assertEqual(loaded[2:4], seasons[2])
        ids = [row["id"] for row in loaded if row["season"] in (2, 10)]
        self.assertEqual(ids, [20, 21, 100, 101])

    def test_identical_duplicate_ids_are_kept_once(self):
        self.write_season(1, [slot(1, 1), slot(1, 1)])
        self.assertEqual(schedule_archive.load_schedule(self.archive), [slot(1, 1)])

    def test_same_time_different_ids_are_both_kept(self):
        self.write_season(1, [slot(1, 1), slot(2, 1)])
        self.assertEqual(len(schedule_archive.load_schedule(self.archive)), 2)

    def test_conflicting_duplicate_ids_raise(self):
        self.write_season(1, [slot(1, 1, mode=1), slot(1, 1, mode=2)])
        with self.assertRaises(race_archive.ArchiveError):
            schedule_archive.load_schedule(self.archive)

    def test_malformed_files_raise(self):
        self.directory.mkdir(parents=True)
        path = self.directory / "season-1.json"
        for text in ("not json", "[]", '{"schema_version":2,"fetched_at":"2026-11-03T12:00:00Z","schedule":[]}',
                     '{"schema_version":1,"fetched_at":"bad","schedule":[]}'):
            path.write_text(text, encoding="utf-8")
            with self.subTest(text), self.assertRaises(race_archive.ArchiveError):
                schedule_archive.load_schedule(self.archive)
        (self.directory / schedule_archive.MODES_FILE).write_text("[]", encoding="utf-8")
        with self.assertRaises(race_archive.ArchiveError):
            schedule_archive.load_modes(self.archive)


UNMAPPED_ARCHETYPE = max(schedule_archive.ARCHETYPE_CATEGORIES) + 1
JOIN_AT = datetime(2026, 6, 1, 18, 0, tzinfo=UTC)
JOIN_MODES = [
    {"id": 11, "archetype": 1, "name": "Simple", "active": True},
    {"id": 41, "archetype": 4, "name": "Keys", "active": True},
    {"id": 80, "archetype": UNMAPPED_ARCHETYPE, "name": "Odd", "active": True},
]


def timed_slot(slot_id, race_id, started_at, mode=11):
    return {
        "id": slot_id,
        "raceId": race_id,
        "season": 1,
        "time": str(int(started_at.timestamp())),
        "mode": mode,
    }


def context(name, mode, started_at, seed=None):
    info = f"Step Ladder Series - [{mode}] - Open"
    if seed is not None:
        info += f"\nopen - https://alttpr.racing/getseed.php?race={seed} - (x)"
    return {
        "race": {"name": name, "info": info},
        "started_at": started_at,
        "mode": mode,
        "entrants_count": 5,
    }


class JoinTests(unittest.TestCase):
    def join(self, rows, contexts, excluded=frozenset()):
        return schedule_archive.join_races(rows, JOIN_MODES, contexts, set(excluded))

    def test_reads_the_seed_number_from_a_race_info(self):
        self.assertEqual(schedule_archive.seed_race_id(context("a", "keys", JOIN_AT, 42)["race"]["info"]), 42)
        self.assertIsNone(schedule_archive.seed_race_id("Step Ladder Series - [keys] - Open"))
        self.assertIsNone(schedule_archive.seed_race_id(None))

    def test_seed_join_ignores_category_and_time(self):
        race = context("seeded", "entrance", JOIN_AT + timedelta(hours=3), seed=42)
        (joined,) = self.join([timed_slot(1, 42, JOIN_AT)], [race])
        self.assertIs(joined.race, race)
        self.assertEqual((joined.category, joined.pulled), ("simple", False))
        self.assertEqual(joined.started_at, JOIN_AT)

    def test_time_fallback_is_five_minutes_early_to_thirty_late(self):
        for minutes, joins in ((-5, True), (-6, False), (30, True), (31, False)):
            with self.subTest(minutes=minutes):
                race = context("loose", "simple", JOIN_AT + timedelta(minutes=minutes))
                (joined,) = self.join([timed_slot(1, 500, JOIN_AT)], [race])
                self.assertEqual(joined.race is race, joins)

    def test_time_fallback_needs_the_slot_category_and_no_seed(self):
        other_category = context("entrance", "entrance", JOIN_AT)
        seeded = context("seeded", "simple", JOIN_AT, seed=7)
        (joined,) = self.join([timed_slot(1, 500, JOIN_AT)], [other_category, seeded])
        self.assertIsNone(joined.race)

    def test_a_race_without_a_seed_joins_only_one_slot(self):
        race = context("loose", "simple", JOIN_AT + timedelta(minutes=5))
        joined = self.join(
            [timed_slot(2, 502, JOIN_AT + timedelta(minutes=10)), timed_slot(1, 501, JOIN_AT)],
            [race],
        )
        self.assertEqual([slot.row["id"] for slot in joined], [1, 2])
        self.assertEqual([slot.race is race for slot in joined], [True, False])

    def test_orders_by_time_then_id(self):
        rows = [
            timed_slot(3, 503, JOIN_AT + timedelta(hours=1)),
            timed_slot(2, 502, JOIN_AT),
            timed_slot(1, 501, JOIN_AT),
        ]
        self.assertEqual([slot.row["id"] for slot in self.join(rows, [])], [1, 2, 3])

    def test_drops_slots_of_excluded_races(self):
        joined = self.join(
            [timed_slot(1, 77, JOIN_AT), timed_slot(2, 78, JOIN_AT)], [], excluded={77}
        )
        self.assertEqual([slot.row["id"] for slot in joined], [2])

    def test_a_slot_without_race_id_or_race_is_pulled(self):
        (pulled,) = self.join([timed_slot(1, None, JOIN_AT)], [])
        self.assertTrue(pulled.pulled)
        race = context("loose", "simple", JOIN_AT)
        (fired,) = self.join([timed_slot(1, None, JOIN_AT)], [race])
        self.assertIs(fired.race, race)
        self.assertFalse(fired.pulled)
        (never_started,) = self.join([timed_slot(1, 999, JOIN_AT)], [])
        self.assertFalse(never_started.pulled)
        self.assertIsNone(never_started.race)

    def test_unlisted_mode_and_unmapped_archetype_have_no_category(self):
        seeded = context("odd", "fun", JOIN_AT, seed=42)
        unlisted, odd = self.join(
            [timed_slot(1, 500, JOIN_AT, mode=12345), timed_slot(2, 42, JOIN_AT, mode=80)],
            [seeded],
        )
        self.assertIsNone(unlisted.mode)
        self.assertIsNone(unlisted.category)
        self.assertEqual(odd.mode["archetype"], UNMAPPED_ARCHETYPE)
        self.assertIsNone(odd.category)
        self.assertIs(odd.race, seeded)


DAY = 86400
SEASON_ONE = 1_750_000_000  # the first slot of the fixture's season 1


def season_slots(season, first, days, start_id):
    """One slot a day for `days` days from unix time `first`, all in `season`."""
    return [
        slot(start_id + day, season, time=str(first + day * DAY)) for day in range(days)
    ]


def at(seconds):
    return datetime.fromtimestamp(seconds, UTC)


class SeasonTests(unittest.TestCase):
    def three_seasons(self):
        """Seasons of 30 days each, back to back, starting at SEASON_ONE."""
        return (
            season_slots(1, SEASON_ONE, 30, 1)
            + season_slots(2, SEASON_ONE + 30 * DAY, 30, 100)
            + season_slots(3, SEASON_ONE + 60 * DAY, 30, 200)
        )

    def test_each_season_starts_at_its_first_slot(self):
        starts = schedule_archive.season_starts(self.three_seasons())
        self.assertEqual(
            starts,
            [(1, at(SEASON_ONE)), (2, at(SEASON_ONE + 30 * DAY)), (3, at(SEASON_ONE + 60 * DAY))],
        )

    def test_misfiled_slots_move_no_boundary(self):
        rows = self.three_seasons() + [
            # A season-2 slot before season 1 began, like season 2's 2025-05-15 slot.
            slot(900, 2, time=str(SEASON_ONE - 3 * DAY)),
            # A season-3 slot early in season 2, like season 6's slot inside season 5.
            slot(901, 3, time=str(SEASON_ONE + 31 * DAY)),
            # Season-1 slots in season 3, like season 1's slots in September 2026.
            slot(902, 1, time=str(SEASON_ONE + 70 * DAY)),
            slot(903, 1, time=str(SEASON_ONE + 71 * DAY)),
        ]
        spans = schedule_archive.season_spans(rows)
        self.assertEqual(
            schedule_archive.season_starts(rows),
            schedule_archive.season_starts(self.three_seasons()),
        )
        # Season 1's own slots after season 2's start do not move season 1's end either.
        self.assertEqual(spans, schedule_archive.season_spans(self.three_seasons()))
        self.assertEqual(schedule_archive.stray_slots(rows, spans), 4)
        self.assertEqual(schedule_archive.stray_slots(self.three_seasons(), spans), 0)

    def test_the_first_season_starts_at_its_first_slot_even_if_misfiled_later(self):
        rows = season_slots(1, SEASON_ONE, 30, 1) + [slot(900, 1, time=str(SEASON_ONE + 400 * DAY))]
        self.assertEqual(schedule_archive.season_starts(rows), [(1, at(SEASON_ONE))])

    def test_a_season_with_no_slot_after_the_middle_of_the_last_has_no_start(self):
        rows = season_slots(1, SEASON_ONE, 30, 1) + [slot(900, 2, time=str(SEASON_ONE + 5 * DAY))]
        self.assertEqual(schedule_archive.season_starts(rows), [(1, at(SEASON_ONE))])
        spans = schedule_archive.season_spans(rows)
        self.assertEqual([span.season for span in spans], [1])
        self.assertEqual(schedule_archive.stray_slots(rows, spans), 1)

    def test_a_new_season_with_one_slot_starts_at_it(self):
        rows = season_slots(1, SEASON_ONE, 30, 1) + [slot(900, 2, time=str(SEASON_ONE + 31 * DAY))]
        self.assertEqual(
            schedule_archive.season_starts(rows)[-1], (2, at(SEASON_ONE + 31 * DAY))
        )

    def test_no_schedule_has_no_seasons_and_no_breaks(self):
        self.assertEqual(schedule_archive.season_starts([]), [])
        self.assertEqual(schedule_archive.season_spans([]), [])
        self.assertIsNone(schedule_archive.season_of(at(SEASON_ONE), []))
        self.assertFalse(schedule_archive.in_season_break(at(SEASON_ONE), []))

    def test_a_span_runs_from_the_first_slot_to_the_last(self):
        self.assertEqual(
            schedule_archive.season_spans(self.three_seasons()),
            [
                schedule_archive.SeasonSpan(1, at(SEASON_ONE), at(SEASON_ONE + 29 * DAY)),
                schedule_archive.SeasonSpan(
                    2, at(SEASON_ONE + 30 * DAY), at(SEASON_ONE + 59 * DAY)
                ),
                schedule_archive.SeasonSpan(
                    3, at(SEASON_ONE + 60 * DAY), at(SEASON_ONE + 89 * DAY)
                ),
            ],
        )

    def test_a_race_belongs_to_the_season_whose_span_holds_its_start(self):
        spans = schedule_archive.season_spans(self.three_seasons())
        early, late, second = schedule_archive.JOIN_EARLY, schedule_archive.JOIN_LATE, timedelta(seconds=1)
        first_end = at(SEASON_ONE + 29 * DAY) + late
        second_start = at(SEASON_ONE + 30 * DAY) - early
        newest_end = at(SEASON_ONE + 89 * DAY) + late
        cases = [
            (at(SEASON_ONE) - early - second, None, False),
            (at(SEASON_ONE) - early, 1, False),
            (first_end, 1, False),
            (first_end + second, None, True),
            (second_start - second, None, True),
            (second_start, 2, False),
            (second_start + timedelta(hours=1), 2, False),
            (newest_end, 3, False),
            # The newest season ends at its latest published slot too.
            (newest_end + second, None, True),
        ]
        for started_at, season, in_break in cases:
            with self.subTest(started_at=started_at):
                self.assertEqual(schedule_archive.season_of(started_at, spans), season)
                self.assertEqual(schedule_archive.in_season_break(started_at, spans), in_break)

    def test_a_race_in_a_break_has_no_season(self):
        rows = season_slots(1, SEASON_ONE, 30, 1) + season_slots(2, SEASON_ONE + 33 * DAY, 30, 100)
        spans = schedule_archive.season_spans(rows)
        self.assertIsNone(schedule_archive.season_of(at(SEASON_ONE + 31 * DAY), spans))
        self.assertTrue(schedule_archive.in_season_break(at(SEASON_ONE + 31 * DAY), spans))

    def test_an_older_seasons_stray_slot_in_a_break_moves_no_end(self):
        # Seasons 2 and 3 have a break between them; a season-1 slot sits in it.
        clean = (
            season_slots(1, SEASON_ONE, 30, 1)
            + season_slots(2, SEASON_ONE + 30 * DAY, 30, 100)
            + season_slots(3, SEASON_ONE + 63 * DAY, 30, 200)
        )
        stray = at(SEASON_ONE + 61 * DAY)
        rows = clean + [slot(900, 1, time=str(SEASON_ONE + 61 * DAY))]
        spans = schedule_archive.season_spans(rows)
        self.assertEqual(spans, schedule_archive.season_spans(clean))
        self.assertTrue(schedule_archive.in_season_break(stray, spans))
        self.assertEqual(schedule_archive.stray_slots(rows, spans), 1)

    def test_where_two_spans_overlap_the_later_season_wins(self):
        last_of_one = SEASON_ONE + 29 * DAY
        rows = season_slots(1, SEASON_ONE, 30, 1) + season_slots(2, last_of_one + 600, 30, 100)
        spans = schedule_archive.season_spans(rows)
        self.assertEqual(spans[1].first_slot, at(last_of_one + 600))
        cases = [
            (at(last_of_one + 4 * 60), 1),  # before season 2's span opens at +5 minutes
            (at(last_of_one + 5 * 60), 2),  # both spans hold it
            (at(last_of_one + 20 * 60), 2),
        ]
        for started_at, season in cases:
            with self.subTest(started_at=started_at):
                self.assertEqual(schedule_archive.season_of(started_at, spans), season)


class UpcomingSlotsTests(unittest.TestCase):
    def rows(self):
        return [
            slot(5, 1, time="300"),
            slot(2, 1, time="200"),
            slot(9, 1, time="1000"),
            slot(1, 1, time="200"),
            slot(3, 1, time="100"),
        ]

    def after(self, seconds):
        return datetime.fromtimestamp(seconds, UTC)

    def test_only_slots_strictly_after_in_time_then_id_order(self):
        result = schedule_archive.upcoming_slots(self.rows(), self.after(100), 10)
        self.assertEqual([row["id"] for row in result], [1, 2, 5, 9])

    def test_time_is_compared_as_a_number(self):
        rows = [slot(1, 1, time="1000"), slot(2, 1, time="999")]
        result = schedule_archive.upcoming_slots(rows, self.after(0), 10)
        self.assertEqual([row["id"] for row in result], [2, 1])

    def test_capped_at_the_limit(self):
        result = schedule_archive.upcoming_slots(self.rows(), self.after(0), 2)
        self.assertEqual([row["id"] for row in result], [3, 1])

    def test_latest_started_is_the_last_slot_at_or_before_in_time_then_id_order(self):
        cases = [
            ("between slots", 250, 2),
            ("exactly at a slot", 300, 5),
            ("a tie in time goes to the higher id", 200, 2),
            ("after every slot", 5000, 9),
            ("before every slot", 99, None),
        ]
        for name, seconds, expected in cases:
            with self.subTest(name):
                latest = schedule_archive.latest_started_slot(self.rows(), self.after(seconds))
                self.assertEqual(None if latest is None else latest["id"], expected)


if __name__ == "__main__":
    unittest.main()
