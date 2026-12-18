import csv
import json
import tempfile
import unittest
from unittest import mock
from datetime import datetime
from pathlib import Path

import schedule_fixtures as fx
from scripts import schedule_planner as sp


class OutputTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = fx.main_result()

    def test_csv_and_json_agree_for_every_set(self):
        with tempfile.TemporaryDirectory() as folder:
            written = sp.write_outputs(self.result, Path(folder))
            names = {path.name for path in written}
            expected = {f"schedule-{s.name}.{ext}" for s in sp.SETS for ext in ("csv", "json")}
            self.assertEqual(names, expected | {"success-rates.csv"})
            self.assertEqual(len(sp.SETS), 4)
            for path in written:
                self.assertEqual(path.parent, Path(folder))
                self.assertTrue(path.exists())
            for proposal in self.result["proposals"]:
                stem = Path(folder) / f"schedule-{proposal['set']}"
                with stem.with_suffix(".csv").open(encoding="utf-8", newline="") as handle:
                    rows = list(csv.reader(handle))
                self.assertEqual(tuple(rows[0]), sp.CSV_COLUMNS)
                self.assertEqual(len(rows) - 1, proposal["races"])
                api = json.loads(stem.with_suffix(".json").read_text(encoding="utf-8"))
                self.assertEqual(len(api), len(rows) - 1)
                for row, entry, race in zip(rows[1:], api, proposal["schedule"]):
                    at = datetime.fromisoformat(row[5].replace("Z", "+00:00"))
                    self.assertEqual(entry, {"time": str(int(at.timestamp())), "mode": int(row[4])})
                    local = at.astimezone(fx.EASTERN)
                    self.assertEqual((row[0], row[1]), (local.date().isoformat(), local.strftime("%H:00")))
                    self.assertEqual(
                        (row[2], row[3], int(row[4])),
                        (race["category"], race["mode"], race["mode_id"]),
                    )

    def test_success_rates_csv_has_the_spec_columns_and_formatting(self):
        with tempfile.TemporaryDirectory() as folder:
            sp.write_outputs(self.result, Path(folder))
            with (Path(folder) / "success-rates.csv").open(encoding="utf-8", newline="") as handle:
                rows = list(csv.reader(handle))
        self.assertEqual(tuple(rows[0]), sp.RATE_COLUMNS)
        self.assertEqual(len(rows) - 1, len(self.result["success_rates"]))
        for row, source in zip(rows[1:], self.result["success_rates"]):
            self.assertEqual(row[:4], [
                source["category"], sp.WEEKDAY_SHORT[source["weekday"]],
                str(source["hour"]), source["band"],
            ])
            self.assertEqual(row[4:6], [str(source["scheduled"]), str(source["fired"])])
            self.assertEqual(row[6], "" if source["rate"] is None else f"{source['rate']:.3f}")
            self.assertEqual(row[7:], [str(source["low"]).lower(), str(source["closed"]).lower()])

    def test_every_mode_has_an_id_so_the_json_is_always_written(self):
        for result in (fx.main_result(), fx.mixed_result(), fx.limit_result()):
            for proposal in result["proposals"]:
                self.assertTrue(all(isinstance(r["mode_id"], int) for r in proposal["schedule"]))

    def test_the_directory_is_created_and_files_are_overwritten(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "nested" / "out"
            sp.write_outputs(self.result, target)
            first = (target / "schedule-light.csv").read_text(encoding="utf-8")
            sp.write_outputs(self.result, target)
            self.assertEqual((target / "schedule-light.csv").read_text(encoding="utf-8"), first)

    def test_the_mixed_categorys_csv_rows_name_the_mode_that_ran(self):
        with tempfile.TemporaryDirectory() as folder:
            sp.write_outputs(fx.mixed_result(), Path(folder))
            with (Path(folder) / "schedule-full.csv").open(encoding="utf-8", newline="") as handle:
                rows = list(csv.reader(handle))[1:]
        throwback = {(row[3], row[4]) for row in rows if row[2] == "throwback"}
        self.assertEqual(throwback, {("Keys A", "41"), ("Myst A", "71")})



class ReportTests(unittest.TestCase):
    def test_the_sets_are_ranked_by_expected_entrants_per_race_and_the_best_marked(self):
        result = fx.main_result()
        lines = sp.format_report(result).splitlines()
        start = lines.index("Ranked by expected entrants per race:")
        rows = lines[start + 2 : start + 2 + len(result["proposals"])]
        self.assertEqual(len(rows), 4)
        per_race = {p["set"]: p["expected_entrants"] / p["races"] for p in result["proposals"]}
        ranked = sorted(per_race, key=lambda name: -per_race[name])
        self.assertEqual([row.split()[0] for row in rows], ranked)
        self.assertTrue(rows[0].endswith("best"))
        self.assertFalse(any(row.endswith("best") for row in rows[1:]))
        for row in rows:
            proposal = fx.proposal(result, row.split()[0])
            a_day = "/".join(str(proposal["per_day"][g]) for g in sp.DAY_GROUPS)
            self.assertIn(a_day, row.split())
            self.assertIn(str(proposal["weekly_races"]), row.split())

    def test_the_report_lists_the_composition_and_what_was_left_out(self):
        text = sp.format_report(fx.limit_result())
        self.assertIn("Composition, the same in all 4 sets:", text)
        self.assertIn("keys [at most 5 a week]", text)
        self.assertIn("simple [at most 3 a day]", text)
        self.assertIn("favourite Ent B", text)
        self.assertIn("open in prime, normal, quiet", text)
        self.assertIn("weights prime", text)
        self.assertIn("Left out, with no modes listed: <b>fun</b>.", text)
        mixed = sp.format_report(fx.mixed_result())
        self.assertIn("its modes take turns", mixed)
        self.assertNotIn("Left out", mixed)

    def test_the_report_describes_each_set_featured_races_and_categories(self):
        text = sp.format_report(fx.main_result())
        for race_set in sp.SETS:
            self.assertIn(f"{race_set.name.capitalize()}: {race_set.description}", text)
        self.assertIn("Featured: ", text)
        self.assertIn("a week", text)
        self.assertIn("featured  between", text)
        self.assertIn("main races a week", text)
        self.assertIn("short gaps", text)
        self.assertIn("Bands by day group, set by hand in the plan file", text)
        self.assertIn("Work (Monday to Wednesday): prime 18:00 to 23:00 (6 hours)", text)
        self.assertNotIn("Full schedule", text)

    def test_the_report_lists_between_categories_and_their_pair_scores(self):
        text = sp.format_report(fx.between_result())
        self.assertIn("Between categories, whose races start only between two main races", text)
        self.assertIn("mystery + simple: 0.24", text)
        self.assertIn("mystery + entrance: 0.20 (weak evidence)", text)
        self.assertIn("charged to the smaller race", text)
        self.assertIn("[between category]", text)
        for each in fx.between_result()["proposals"]:
            entry = next(e for e in each["featured"] if e["between"])
            self.assertEqual(entry["category"], "mystery")
            self.assertIn(sp._featured_text(entry), text)
            self.assertRegex(sp._featured_text(entry), r"^mystery \w{3} \d\d:00/\d\d:00 .*between race")
        proposal = fx.proposal(fx.between_result(), "light")
        # The between races are counted among the races, not among the cancelled rooms.
        week = proposal["between"] / proposal["days"] * 7
        self.assertIn(
            f"{proposal['races']} races, {proposal['between']} of them between races "
            f"({week:.1f} a week; {proposal['weekly_races']} main races a week",
            text,
        )
        self.assertNotIn("cancelled rooms, " + str(proposal["between"]) + " of them", text)
        self.assertIn(f"{proposal['short_gaps']} short gaps", text)

    def test_the_report_counts_the_races_moved_an_hour_in_alternate_weeks(self):
        for result in (fx.main_result(), fx.between_result()):
            text = sp.format_report(result)
            for proposal in result["proposals"]:
                with self.subTest(set=proposal["set"]):
                    self.assertGreater(proposal["moved"], 0)
                    self.assertIn(
                        f"{proposal['event_conflicts']} event conflicts, "
                        f"{proposal['moved']} races moved an hour in alternate weeks.\n", text + "\n")
        text = sp.format_report(fx.main_result())
        self.assertEqual(text.count("races moved an hour in alternate weeks."), len(sp.SETS))

    def test_a_featured_entry_names_both_hours_and_no_moved_clause(self):
        item = {"category": "simple", "weekday": 1, "hours": [13, 14], "mode": "Simple Old",
                "rotates": [], "races": 5, "between": False, "skipped": []}
        self.assertEqual(sp._featured_text(item), "simple Tue 13:00/14:00 Simple Old (5 races)")
        self.assertEqual(
            sp._featured_text(dict(item, between=True)),
            "simple Tue 13:00/14:00 Simple Old (5 races, between race)")
        self.assertEqual(
            sp._featured_text(dict(item, skipped=["2026-09-14"])),
            "simple Tue 13:00/14:00 Simple Old (5 races, skipped 2026-09-14)")
        both = dict(item, between=True, skipped=["2026-09-08"])
        self.assertEqual(
            sp._featured_text(both),
            "simple Tue 13:00/14:00 Simple Old (5 races, between race, skipped 2026-09-08)")
        for proposal in fx.main_result()["proposals"]:
            for entry in proposal["featured"]:
                self.assertNotIn("moved", entry)
                text = sp._featured_text(entry)
                self.assertIn(f"{entry['hours'][0]:02d}:00/{entry['hours'][1]:02d}:00", text)
                self.assertNotIn("moved", text)

    def test_the_report_names_the_events_and_the_holidays(self):
        text = sp.format_report(fx.main_result())
        self.assertIn("Event Weekly Entrance: avoid entrance, weekly, 4 in the period.", text)
        self.assertIn("Event Tournament: block, dated, 1 in the period.", text)
        self.assertIn("2026-09-07", text)

    def test_the_helpers(self):
        self.assertEqual(sp._hour_ranges([5, 0, 1, 2, 23]), "00:00 to 02:00, 05:00, 23:00")
        many = [f"2026-09-{day:02d}" for day in range(1, 13)]
        self.assertEqual(sp._dates(many).count(","), sp._LISTED_DATES - 1)
        self.assertTrue(sp._dates(many).endswith("and 4 more"))



class EveryHourReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.marked = fx.every_hour_result()
        cls.plain = fx.main_result()

    def test_limits_name_a_category_marked_every_hour_only(self):
        for category in self.marked["proposals"][0]["composition"]:
            self.assertEqual(
                "every hour" in sp._limits(category),
                category["category"] in ("simple", "entrance"), category["category"])
        for category in self.plain["proposals"][0]["composition"]:
            self.assertFalse(category["every_hour"])
            self.assertNotIn("every hour", sp._limits(category))
        self.assertEqual(sp._limits(
            {"daily_max": 2, "weekly_max": None, "only_prime": True, "every_hour": True}),
            ["at most 2 a day", "prime time only", "every hour"])

    def test_the_text_report_has_the_seed_line_and_the_every_hour_limit(self):
        result = {**self.marked, "parameters": {**self.marked["parameters"], "seed": 7}}
        lines = sp.format_report(result).splitlines()
        self.assertIn("Hours drawn with seed 7; --seed draws another season.", lines)
        learned = next(i for i, line in enumerate(lines) if line.startswith("Learned from"))
        self.assertTrue(lines[learned + 1].startswith("Hours drawn with seed"))
        for name in ("simple", "entrance"):
            line = next(l for l in lines if l.startswith(f"  {name}"))
            self.assertIn("every hour", line.split(";")[0])
        keys = next(l for l in lines if l.startswith("  keys"))
        self.assertNotIn("every hour", keys)


class ArgumentTests(unittest.TestCase):
    def parse(self, *argv):
        with mock.patch("sys.argv", ["schedule_planner.py", *argv]):
            return sp.parse_args()

    def test_the_options(self):
        args = self.parse("--weeks", "3", "--start", "2026-09-01", "--out", "x")
        self.assertEqual((args.weeks, args.start.isoformat(), args.out), (3, "2026-09-01", Path("x")))
        self.assertEqual((self.parse().weeks, self.parse().start), (None, None))
        with self.assertRaises(SystemExit), mock.patch("sys.stderr"):
            self.parse("--weeks", "0")


if __name__ == "__main__":
    unittest.main()
