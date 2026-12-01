import copy
import json
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

from scripts import race_overrides, schedule_archive, season_ratings


SPANS = [
    schedule_archive.SeasonSpan(1, datetime(2026, 9, 1, 20, tzinfo=UTC), datetime(2026, 9, 14, 20, tzinfo=UTC)),
    schedule_archive.SeasonSpan(2, datetime(2026, 9, 15, 20, tzinfo=UTC), datetime(2026, 9, 28, 20, tzinfo=UTC)),
]


def entry(**fields):
    return {"racer": "aaa", "season": 11} | fields


def valid(*entries):
    return {"schema_version": 1, "disqualifications": list(entries) or [entry()]}


def entrant(user_id, status="done", place=None):
    return {
        "user": {"id": user_id, "name": user_id.title()},
        "status": {"value": status},
        "place": place,
        "finish_time": None if status == "dnf" else "PT1H30M",
        "comment": f"{user_id} says gg",
    }


def envelope(name, day, entrants):
    """An archived race started on `day` of September 2026, 20:00 UTC."""
    return {
        "schema_version": 1,
        "fetched_at": "2026-09-30T00:00:00Z",
        "race": {
            "name": f"alttpr-ladder/{name}",
            "started_at": f"2026-09-{day:02d}T20:00:00Z",
            "entrants_count": len(entrants),
            "entrants": entrants,
        },
    }


def ledger(season, disqualified=(), race="alttpr-ladder/locked"):
    payload = {
        "schema_version": 1,
        "season": season,
        "start": "2026-09-01T20:00:00Z",
        "end": "2026-09-15T20:00:00Z",
        "rating": {"model": "bradley-terry"},
        "races": [{"r": race, "mode": "simple", "e": [["ana", 1000, 1000]]}],
    }
    if disqualified:
        payload["disqualified"] = sorted(disqualified)
    return season_ratings.parse_ledger(payload, "test ledger")


def results(envelope_):
    """Each entrant as (user ID, status, place), in listed order."""
    return [
        (item["user"]["id"], item["status"]["value"], item["place"])
        for item in envelope_["race"]["entrants"]
    ]


class LoadTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "race-overrides.json"

    def write(self, body):
        self.path.write_text(body if isinstance(body, str) else json.dumps(body), encoding="utf-8")
        return self.path

    def test_a_valid_file_loads_in_file_order(self):
        body = valid(entry(racer="bbb"), entry(), entry(season=10))
        self.assertEqual(
            race_overrides.load(self.write(body)),
            [
                race_overrides.Disqualification("bbb", 11),
                race_overrides.Disqualification("aaa", 11),
                race_overrides.Disqualification("aaa", 10),
            ],
        )

    def test_no_disqualifications_is_valid(self):
        self.assertEqual(race_overrides.load(self.write(valid() | {"disqualifications": []})), [])

    def test_the_committed_file_loads(self):
        self.assertIsInstance(race_overrides.load(), list)

    def test_a_missing_file_is_rejected(self):
        with self.assertRaisesRegex(race_overrides.RaceOverridesError, "race-overrides.json.*missing"):
            race_overrides.load(self.path)

    def test_a_file_breaking_a_rule_is_rejected_naming_the_problem(self):
        cases = [
            ("{nope", "not valid JSON"),
            ([], "JSON object"),
            (valid() | {"extra": 1}, "exactly the keys schema_version and disqualifications"),
            ({"schema_version": 1}, "exactly the keys schema_version and disqualifications"),
            (valid() | {"schema_version": 2}, "schema_version must be 1"),
            (valid() | {"schema_version": True}, "schema_version must be 1"),
            (valid() | {"disqualifications": {}}, "disqualifications must be a list"),
            (valid(entry(), "aaa"), "disqualification 2 must be an object"),
            (valid({"racer": "aaa"}), "exactly the keys racer and season"),
            (valid(entry(note="cheated")), "exactly the keys racer and season"),
            (valid(entry(racer="")), "racer must be a user ID"),
            (valid(entry(racer=" aaa")), "racer must be a user ID"),
            (valid(entry(racer=7)), "racer must be a user ID"),
            (valid(entry(season=0)), "season must be a season number"),
            (valid(entry(season=True)), "season must be a season number"),
            (valid(entry(season="11")), "season must be a season number"),
            (valid(entry(), entry()), "disqualifications 1 and 2 both name aaa in season 11"),
        ]
        for body, pattern in cases:
            with self.subTest(pattern=pattern, body=body):
                with self.assertRaisesRegex(race_overrides.RaceOverridesError, f"race-overrides.json.*{pattern}"):
                    race_overrides.load(self.write(body))


class ApplyTests(unittest.TestCase):
    def apply(self, envelopes, *pairs, ledgers=None):
        disqualifications = [race_overrides.Disqualification(racer, season) for racer, season in pairs]
        return race_overrides.apply(envelopes, disqualifications, SPANS, ledgers or {})

    def test_a_disqualified_racer_is_treated_as_racetime_gg_disqualifies(self):
        race = envelope(
            "kept-race-1001",
            3,
            [
                entrant("ana", place=1),
                entrant("ben", place=2),
                entrant("cid", place=3),
                entrant("dan", place=3),
                entrant("eve", "dnf"),
            ],
        )

        [changed] = self.apply([race], ("ben", 1))

        # The finishers behind move up, shared places stay shared, and ben is listed last.
        self.assertEqual(
            results(changed),
            [("ana", "done", 1), ("cid", "done", 2), ("dan", "done", 2), ("eve", "dnf", None), ("ben", "dq", None)],
        )
        banned = changed["race"]["entrants"][-1]
        self.assertEqual(banned["status"], race_overrides.DQ_STATUS)
        # Everything else about the entry stays, finish time included, as on racetime.gg.
        original = race["race"]["entrants"][1]
        self.assertEqual(banned | {"status": original["status"], "place": original["place"]}, original)
        self.assertEqual(changed["race"]["entrants_count"], race["race"]["entrants_count"])

    def test_a_racer_who_did_not_finish_is_disqualified_too(self):
        for status in ("dnf", "dq"):
            with self.subTest(status=status):
                race = envelope("kept-race-1001", 3, [entrant("ben", status), entrant("ana", place=1)])
                [changed] = self.apply([race], ("ben", 1))
                self.assertEqual(results(changed), [("ana", "done", 1), ("ben", "dq", None)])

    def test_only_the_named_seasons_races_change_and_the_input_is_never_mutated(self):
        envelopes = [
            envelope("season-one-1001", 3, [entrant("ben", place=1), entrant("ana", place=2)]),
            envelope("season-two-2001", 16, [entrant("ben", place=1), entrant("ana", place=2)]),
            envelope("season-one-1002", 4, [entrant("ana", place=1), entrant("cid", place=2)]),
        ]
        before = copy.deepcopy(envelopes)

        result = self.apply(envelopes, ("ben", 1))

        self.assertEqual(envelopes, before)
        self.assertEqual(results(result[0]), [("ana", "done", 1), ("ben", "dq", None)])
        self.assertIs(result[1], envelopes[1])
        self.assertIs(result[2], envelopes[2])

    def test_a_season_without_a_schedule_is_refused(self):
        race = envelope("kept-race-1001", 3, [entrant("ben", place=1)])
        with self.assertRaisesRegex(race_overrides.RaceOverridesError, "ben in season 3: the season has no schedule"):
            self.apply([race], ("ben", 3))

    def test_a_racer_no_race_of_the_season_has_is_refused(self):
        race = envelope("kept-race-1001", 3, [entrant("ben", place=1)])
        with self.assertRaisesRegex(race_overrides.RaceOverridesError, "ben in season 2: no race of the season has"):
            self.apply([race], ("ben", 2))

    def test_a_locked_season_keeps_the_disqualifications_it_was_locked_with(self):
        race = envelope("kept-race-1001", 3, [entrant("ben", place=1), entrant("ana", place=2)])
        refused = [
            ("added after the lock", ledger(1), [("ben", 1)]),
            ("removed after the lock", ledger(1, ["ben"]), []),
            ("another racer", ledger(1, ["ana"]), [("ben", 1)]),
        ]
        for label, locked, pairs in refused:
            with self.subTest(label):
                with self.assertRaisesRegex(
                    race_overrides.RaceOverridesError, "season 1 is locked.*season-ratings/season-1.json"
                ):
                    self.apply([race], *pairs, ledgers={1: locked})
        [changed] = self.apply([race], ("ben", 1), ledgers={1: ledger(1, ["ben"])})
        self.assertEqual(results(changed), [("ana", "done", 1), ("ben", "dq", None)])

    def test_a_race_a_ledger_holds_is_in_the_ledgers_season_whatever_the_spans_say(self):
        # Started on season 2's first day, but locked into season 1's ledger.
        race = envelope("locked-race-1001", 16, [entrant("ben", place=1), entrant("ana", place=2)])
        locked = {1: ledger(1, ["ben"], race="alttpr-ladder/locked-race-1001")}
        [changed] = self.apply([race], ("ben", 1), ledgers=locked)
        self.assertEqual(results(changed), [("ana", "done", 1), ("ben", "dq", None)])


if __name__ == "__main__":
    unittest.main()
