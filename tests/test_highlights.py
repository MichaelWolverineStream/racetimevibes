import math
import unittest
from datetime import date, datetime, time, timedelta
from unittest import mock
from zoneinfo import ZoneInfo

from scripts import highlights


DAY_ONE = date(2026, 3, 1)
EASTERN = ZoneInfo("America/New_York")


def done(player, place, seconds=None):
    return (player, place, 0, seconds)


def dnf(player):
    return (player, None, 1, None)


def dq(player):
    return (player, None, 2, None)


def record(
    entries, *, mode=0, day=0, hour=12, minute=0, n=None, preset=None, commenters=(), names=None
):
    local_day = DAY_ONE + timedelta(days=day)
    return {
        "r": "alttpr-ladder/test-race",
        "m": mode,
        "mode": f"mode{mode}",
        "d": local_day.isoformat(),
        "h": hour,
        "started_at": datetime.combine(local_day, time(hour, minute), tzinfo=EASTERN),
        "n": len(entries) if n is None else n,
        "p": preset,
        "e": list(entries),
        "c": set(commenters),
        "names": {e[0]: f"P{e[0]}" for e in entries} if names is None else names,
    }


def duel(first, second, *, first_seconds=3600.0, margin=60.0, **kwargs):
    return record(
        [done(first, 1, first_seconds), done(second, 2, first_seconds + margin)],
        **kwargs,
    )


class FakeRatings:
    """Constant per-player means before and after every race."""

    def __init__(self, records, means=None):
        means = means or {}
        self.pre = [[(means.get(e[0], 0.0), 1.0) for e in r["e"]] for r in records]
        self.post = self.pre

    def win_chance(self, a, b):
        return 1 / (1 + math.exp(b[0] - a[0]))


def run(
    records, *, means=None, mode_count=2, modes=None, presets=(), names=None, seasons=None, granted=None
):
    names = names or {}
    return highlights.compute(
        records,
        players=[{"id": str(i), "name": names.get(i, f"P{i}")} for i in range(40)],
        modes=modes or [f"mode{i}" for i in range(mode_count)],
        presets=list(presets),
        ratings=FakeRatings(records, means),
        seasons=seasons,
        granted=granted,
    )


def tags_of(result, race_index, kind):
    return [tag for tag in result["race_tags"][race_index] if tag[0] == kind]


GLITCHED_MODES = ["mode0", highlights.GLITCHED_MODE]
ENTRANCE_MODES = ["mode0", highlights.ENTRANCE_MODE]
MYSTERY_MODES = ["mode0", highlights.MYSTERY_MODE]
SPOILER_MODES = ["mode0", highlights.SPOILER_MODE]
INVERTED_MODES = ["mode0", highlights.INVERTED_MODE]
KEYS_MODES = ["mode0", highlights.KEYS_MODE]
SIMPLE_MODES = ["mode0", highlights.SIMPLE_MODE]
FUN_MODES = ["mode0", highlights.FUN_MODE]
CASUAL_BOOTS = ({"m": 0, "n": highlights.CASUAL_BOOTS_PRESET}, {"m": 0, "n": "Open"})


def warmup(players, count, **kwargs):
    """Races in which the players finish in the order given."""
    return [
        record(
            [done(p, place + 1, 3000.0 + 100 * place) for place, p in enumerate(players)],
            day=day,
            **kwargs,
        )
        for day in range(count)
    ]


def pb_counts(records, **kwargs):
    """The `pbs` claim statistic: each racer's count of improvements over their own best."""
    with mock.patch.object(highlights, "_racer_stats", wraps=highlights._racer_stats) as spy:
        run(records, **kwargs)
    return highlights._racer_stats(*spy.call_args.args)["pbs"]


class PersonalBestTests(unittest.TestCase):
    def test_first_timed_finish_is_baseline_and_untagged(self):
        result = run([duel(0, 1)])
        self.assertEqual(tags_of(result, 0, "pb"), [])
        self.assertEqual(pb_counts([duel(0, 1)])[0], 0)

    def test_strict_improvement_is_tagged_with_previous_best(self):
        records = [duel(0, 1, first_seconds=3600.0), duel(0, 1, first_seconds=3500.4)]
        result = run(records)
        self.assertEqual(tags_of(result, 1, "pb"), [["pb", 0, 3500, 3600], ["pb", 1, 3560, 3660]])
        self.assertEqual(tags_of(result, 0, "pb"), [])
        self.assertEqual(pb_counts(records)[0], 1)

    def test_equal_or_slower_time_is_not_a_pb(self):
        for second_seconds in (3600.0, 3700.0):
            records = [duel(0, 1, first_seconds=3600.0), duel(0, 1, first_seconds=second_seconds)]
            with self.subTest(second_seconds=second_seconds):
                self.assertEqual(tags_of(run(records), 1, "pb"), [])

    def test_sub_second_improvement_is_not_a_pb(self):
        records = [duel(0, 1, first_seconds=3600.4), duel(0, 1, first_seconds=3600.1)]
        result = run(records)
        self.assertEqual(tags_of(result, 1, "pb"), [])
        self.assertEqual(tags_of(result, 1, "record"), [])

    def test_baseline_is_per_mode(self):
        records = [duel(0, 1, first_seconds=3600.0), duel(0, 1, first_seconds=4000.0, mode=1)]
        result = run(records, mode_count=2)
        self.assertEqual(tags_of(result, 1, "pb"), [])
        self.assertEqual(tags_of(result, 0, "pb"), [])
        self.assertEqual(pb_counts(records, mode_count=2)[0], 0)

    def test_dnf_and_dq_have_no_pb(self):
        result = run([record([dnf(0), dq(1), done(2, 1, 3000.0)])])
        self.assertEqual(tags_of(result, 0, "pb"), [])
        counts = pb_counts([record([dnf(0), dq(1), done(2, 1, 3000.0)])])
        self.assertEqual((counts[0], counts[1]), (0, 0))


class PresetRecordTests(unittest.TestCase):
    presets = ({"m": 0, "n": "Easy"}, {"m": 0, "n": "Hard"})

    def test_first_race_in_a_preset_is_the_baseline_and_untagged(self):
        result = run([duel(0, 1, preset=0)], presets=self.presets)
        self.assertEqual(tags_of(result, 0, "preset_record"), [])

    def test_improvement_is_tagged_with_the_previous_record(self):
        # Preset 1 holds the mode record, so preset 0's race is not a mode record.
        records = [
            duel(0, 1, first_seconds=3000.0, preset=1),
            duel(0, 1, first_seconds=3600.0, preset=0),
            duel(2, 1, first_seconds=3500.0, preset=0, day=1),
        ]
        result = run(records, presets=self.presets)
        self.assertEqual(tags_of(result, 2, "preset_record"), [["preset_record", 2, 3500, 3600]])
        self.assertEqual(tags_of(result, 2, "record"), [])

    def test_equal_or_sub_second_improvements_are_not_tagged(self):
        for second in (3600.0, 3599.6, 3600.4):
            with self.subTest(second=second):
                records = [
                    duel(0, 1, first_seconds=3000.0, preset=1),
                    duel(0, 1, first_seconds=3600.0, preset=0),
                    duel(0, 1, first_seconds=second, preset=0, day=1),
                ]
                result = run(records, presets=self.presets)
                self.assertEqual(tags_of(result, 2, "preset_record"), [])

    def test_a_mode_record_is_not_also_a_preset_record(self):
        records = [
            duel(0, 1, first_seconds=3600.0, preset=0),
            duel(2, 1, first_seconds=3500.0, preset=0, day=1),
        ]
        result = run(records, presets=self.presets)
        self.assertEqual(len(tags_of(result, 1, "record")), 1)
        self.assertEqual(tags_of(result, 1, "preset_record"), [])

    def test_each_preset_keeps_its_own_record(self):
        records = [
            duel(0, 1, first_seconds=3000.0, preset=0),
            duel(0, 1, first_seconds=3500.0, preset=1, day=1),
            duel(0, 1, first_seconds=3400.0, preset=1, day=2),
        ]
        result = run(records, presets=self.presets)
        # B's first race is its own baseline, not a record against A's faster time.
        self.assertEqual(tags_of(result, 1, "preset_record"), [])
        self.assertEqual(tags_of(result, 2, "preset_record"), [["preset_record", 0, 3400, 3500]])

    def test_races_without_a_preset_or_times_do_not_tag(self):
        records = [
            duel(0, 1, first_seconds=3000.0, preset=0),
            duel(0, 1, first_seconds=2000.0, day=1),
            record([dnf(0), dq(1)], preset=0, day=2),
        ]
        result = run(records, presets=self.presets)
        for index in range(3):
            self.assertEqual(tags_of(result, index, "preset_record"), [])


class SeasonRecordTests(unittest.TestCase):
    presets = PresetRecordTests.presets
    # Season 1 holds the mode and preset records, so season 2's slower races set neither.
    opening = (
        duel(0, 1, first_seconds=3000.0, preset=0),
        duel(0, 1, first_seconds=3600.0, preset=0, day=1),
    )

    def test_the_first_race_on_a_preset_in_a_season_is_the_baseline_and_untagged(self):
        result = run(list(self.opening), presets=self.presets, seasons=[1, 2])
        self.assertEqual(tags_of(result, 0, "season_record"), [])
        self.assertEqual(tags_of(result, 1, "season_record"), [])

    def test_an_improvement_on_the_seasons_own_best_is_tagged_with_it(self):
        # 3500 is slower than season 1's 3000, so only season 2's best can be beaten.
        records = [*self.opening, duel(2, 1, first_seconds=3500.4, preset=0, day=2)]
        result = run(records, presets=self.presets, seasons=[1, 2, 2])
        self.assertEqual(tags_of(result, 2, "season_record"), [["season_record", 2, 3500, 3600]])
        self.assertEqual(tags_of(result, 2, "record") + tags_of(result, 2, "preset_record"), [])

    def test_equal_slower_or_sub_second_improvements_are_not_tagged(self):
        for seconds in (3600.0, 3599.6, 3600.4, 3700.0):
            with self.subTest(seconds=seconds):
                records = [*self.opening, duel(0, 1, first_seconds=seconds, preset=0, day=2)]
                result = run(records, presets=self.presets, seasons=[1, 2, 2])
                self.assertEqual(tags_of(result, 2, "season_record"), [])

    def test_a_wider_record_is_not_also_a_season_record_but_still_sets_the_seasons_best(self):
        openings = {
            "record": [duel(0, 1, first_seconds=3600.0, preset=0)],
            # Preset 1 holds the mode record, so preset 0's 3500 is a preset record alone.
            "preset_record": [
                duel(0, 1, first_seconds=3000.0, preset=1),
                duel(0, 1, first_seconds=3600.0, preset=0),
            ],
        }
        for wider, opening in openings.items():
            records = [
                *opening,
                duel(2, 1, first_seconds=3500.0, preset=0, day=1),
                # Faster than 3600 but not than the wider record's 3500.
                duel(3, 1, first_seconds=3550.0, preset=0, day=2),
            ]
            with self.subTest(wider=wider):
                result = run(records, presets=self.presets, seasons=[1] * len(records))
                record_race = len(opening)
                self.assertEqual(len(tags_of(result, record_race, wider)), 1)
                self.assertEqual(tags_of(result, record_race, "season_record"), [])
                self.assertEqual(tags_of(result, record_race + 1, "season_record"), [])

    def test_each_preset_keeps_its_own_season_best(self):
        records = [
            duel(0, 1, first_seconds=3000.0, preset=0),
            duel(0, 1, first_seconds=3100.0, preset=1),
            duel(0, 1, first_seconds=3600.0, preset=0, day=1),
            duel(0, 1, first_seconds=3500.0, preset=1, day=2),
            duel(0, 1, first_seconds=3400.0, preset=1, day=3),
        ]
        result = run(records, presets=self.presets, seasons=[1, 1, 2, 2, 2])
        # Preset 1's first season-2 race is its own baseline, not a record against preset 0's 3600.
        self.assertEqual(tags_of(result, 3, "season_record"), [])
        self.assertEqual(tags_of(result, 4, "season_record"), [["season_record", 0, 3400, 3500]])

    def test_races_without_a_preset_times_or_season_do_not_tag(self):
        improved = duel(0, 1, first_seconds=3500.0, preset=0, day=2)
        cases = {
            "no preset": (duel(0, 1, first_seconds=3500.0, day=2), [1, 2, 2]),
            "no times": (record([dnf(0), dq(1)], preset=0, day=2), [1, 2, 2]),
            "no season": (improved, [1, 2, None]),
            "no seasons given": (improved, None),
        }
        for name, (last, seasons) in cases.items():
            with self.subTest(name):
                result = run([*self.opening, last], presets=self.presets, seasons=seasons)
                self.assertEqual(tags_of(result, 2, "season_record"), [])


class PresetPersonalBestTests(unittest.TestCase):
    presets = ({"m": 0, "n": "Easy"}, {"m": 0, "n": "Hard"})

    def test_first_finish_on_a_preset_is_the_baseline_and_untagged(self):
        # The Hard race sets both racers' mode bests, so the Easy race is not a mode PB.
        records = [duel(0, 1, first_seconds=3000.0, preset=1), duel(0, 1, first_seconds=3600.0, preset=0, day=1)]
        result = run(records, presets=self.presets)
        for index in range(2):
            self.assertEqual(tags_of(result, index, "preset_pb"), [])
            self.assertEqual(tags_of(result, index, "pb"), [])

    def test_improvement_is_tagged_with_the_previous_preset_best(self):
        records = [
            duel(0, 1, first_seconds=3000.0, preset=1),
            duel(0, 1, first_seconds=3600.0, preset=0, day=1),
            duel(0, 1, first_seconds=3500.4, preset=0, day=2),
        ]
        result = run(records, presets=self.presets)
        self.assertEqual(
            tags_of(result, 2, "preset_pb"),
            [["preset_pb", 0, 3500, 3600], ["preset_pb", 1, 3560, 3660]],
        )
        self.assertEqual(tags_of(result, 2, "pb"), [])
        # The personal-best claim counts mode PBs only.
        self.assertEqual(pb_counts(records, presets=self.presets)[0], 0)

    def test_a_mode_pb_is_not_also_a_preset_pb(self):
        records = [duel(0, 1, first_seconds=3600.0, preset=0), duel(0, 1, first_seconds=3500.0, preset=0, day=1)]
        result = run(records, presets=self.presets)
        self.assertEqual(tags_of(result, 1, "pb"), [["pb", 0, 3500, 3600], ["pb", 1, 3560, 3660]])
        self.assertEqual(tags_of(result, 1, "preset_pb"), [])

    def test_a_mode_pb_also_moves_the_preset_best(self):
        records = [
            duel(0, 1, first_seconds=3600.0, preset=0),
            duel(0, 1, first_seconds=3000.0, preset=0, day=1),
            duel(0, 1, first_seconds=3200.0, preset=0, day=2),
        ]
        result = run(records, presets=self.presets)
        self.assertEqual(len(tags_of(result, 1, "pb")), 2)
        # 3200 beats the 3600 baseline but not the 3000 mode PB set on the same preset.
        self.assertEqual(tags_of(result, 2, "preset_pb"), [])
        self.assertEqual(tags_of(result, 2, "pb"), [])

    def test_one_race_can_hold_a_mode_pb_and_a_preset_pb_for_different_racers(self):
        records = [
            record([done(1, 1, 3000.0)], preset=1),
            duel(0, 1, first_seconds=3600.0, preset=0, day=1),
            duel(0, 1, first_seconds=3500.0, preset=0, day=2),
        ]
        result = run(records, presets=self.presets)
        self.assertEqual(tags_of(result, 2, "pb"), [["pb", 0, 3500, 3600]])
        self.assertEqual(tags_of(result, 2, "preset_pb"), [["preset_pb", 1, 3560, 3660]])
        kinds = [tag[0] for tag in result["race_tags"][2] if tag[0] in ("pb", "preset_pb")]
        self.assertEqual(kinds, ["pb", "preset_pb"])

    def test_equal_or_sub_second_improvements_are_not_tagged(self):
        for second in (3600.0, 3599.6, 3600.4):
            with self.subTest(second=second):
                records = [
                    duel(0, 1, first_seconds=3000.0, preset=1),
                    duel(0, 1, first_seconds=3600.0, preset=0, day=1),
                    duel(0, 1, first_seconds=second, preset=0, day=2),
                ]
                result = run(records, presets=self.presets)
                self.assertEqual(tags_of(result, 2, "preset_pb"), [])

    def test_each_preset_keeps_its_own_best(self):
        records = [
            duel(0, 1, first_seconds=3000.0, preset=0),
            duel(0, 1, first_seconds=3500.0, preset=1, day=1),
            duel(0, 1, first_seconds=3400.0, preset=1, day=2),
        ]
        result = run(records, presets=self.presets)
        # Hard's first race is its own baseline, not a PB against Easy's faster time.
        self.assertEqual(tags_of(result, 1, "preset_pb"), [])
        self.assertEqual(
            tags_of(result, 2, "preset_pb"),
            [["preset_pb", 0, 3400, 3500], ["preset_pb", 1, 3460, 3560]],
        )

    def test_races_without_a_preset_or_a_time_neither_tag_nor_count(self):
        records = [
            duel(0, 1, first_seconds=3000.0, preset=1),
            duel(0, 1, first_seconds=3600.0, preset=0, day=1),
            duel(0, 1, first_seconds=3300.0, day=2),
            record([dnf(0), dq(1)], preset=0, day=3),
            duel(0, 1, first_seconds=3400.0, preset=0, day=4),
        ]
        result = run(records, presets=self.presets)
        for index in range(4):
            self.assertEqual(tags_of(result, index, "preset_pb"), [])
        # The 3300 race had no preset, so Easy's best is still 3600.
        self.assertEqual(
            tags_of(result, 4, "preset_pb"),
            [["preset_pb", 0, 3400, 3600], ["preset_pb", 1, 3460, 3660]],
        )


class PresetStepTests(unittest.TestCase):
    presets = PresetRecordTests.presets

    def steps(self, records, preset):
        result = run(records, presets=self.presets)
        return result["records"]["presets"][preset]

    def test_one_entry_per_preset_in_preset_order(self):
        presets = run([duel(0, 1, preset=1)], presets=self.presets)["records"]["presets"]
        self.assertEqual([row["p"] for row in presets], [0, 1])
        self.assertEqual(presets[0]["steps"], [])
        self.assertEqual(presets[1]["steps"], [[0, 0, 3600]])

    def test_each_improving_race_adds_one_step_and_the_last_is_the_best(self):
        records = [
            duel(0, 1, first_seconds=3600.0, preset=0),
            duel(2, 1, first_seconds=3500.0, preset=0, day=1),
            duel(3, 1, first_seconds=3550.0, preset=0, day=2),
            duel(4, 1, first_seconds=3400.0, preset=0, day=3),
        ]
        result = run(records, presets=self.presets)
        entry = result["records"]["presets"][0]
        self.assertEqual(entry["steps"], [[0, 0, 3600], [1, 2, 3500], [3, 4, 3400]])
        best = result["preset_stats"][0]["best"]
        self.assertEqual(entry["steps"][-1], [best[2], best[0], best[1]])

    def test_a_race_that_also_set_the_mode_record_still_adds_a_step(self):
        records = [
            duel(0, 1, first_seconds=3600.0, preset=0),
            duel(2, 1, first_seconds=3500.0, preset=0, day=1),
        ]
        result = run(records, presets=self.presets)
        self.assertEqual(len(tags_of(result, 1, "record")), 1)
        self.assertEqual(tags_of(result, 1, "preset_record"), [])
        self.assertEqual(result["records"]["presets"][0]["steps"], [[0, 0, 3600], [1, 2, 3500]])

    def test_a_slower_race_adds_no_step(self):
        records = [
            duel(0, 1, first_seconds=3600.0, preset=0),
            duel(2, 1, first_seconds=3700.0, preset=0, day=1),
        ]
        self.assertEqual(self.steps(records, 0)["steps"], [[0, 0, 3600]])

    def test_an_equal_whole_second_adds_no_step(self):
        for second in (3600.0, 3599.6, 3600.4):
            with self.subTest(second=second):
                records = [
                    duel(0, 1, first_seconds=3600.0, preset=0),
                    duel(2, 1, first_seconds=second, preset=0, day=1),
                ]
                self.assertEqual(self.steps(records, 0)["steps"], [[0, 0, 3600]])

    def test_a_race_adds_at_most_one_step(self):
        race = record(
            [done(0, 1, 3000.0), done(1, 2, 2900.0), done(2, 3, 2800.0)], preset=0
        )
        self.assertEqual(self.steps([race], 0)["steps"], [[0, 2, 2800]])


class ModeRecordTests(unittest.TestCase):
    def test_first_race_sets_baseline_without_tag(self):
        result = run([duel(0, 1)])
        self.assertEqual(tags_of(result, 0, "record"), [])
        self.assertEqual(result["records"]["modes"][0]["steps"], [[0, 0, 3600]])

    def test_improvement_is_tagged_and_recorded_as_a_step(self):
        records = [duel(0, 1, first_seconds=3600.0), duel(2, 1, first_seconds=3500.0)]
        result = run(records)
        self.assertEqual(tags_of(result, 1, "record"), [["record", 2, 3500, 3600]])
        self.assertEqual(result["records"]["modes"][0]["steps"], [[0, 0, 3600], [1, 2, 3500]])

    def test_slower_or_equal_race_adds_no_step(self):
        records = [duel(0, 1, first_seconds=3600.0), duel(2, 1, first_seconds=3600.0)]
        result = run(records)
        self.assertEqual(tags_of(result, 1, "record"), [])
        self.assertEqual(len(result["records"]["modes"][0]["steps"]), 1)

    def test_race_without_times_does_not_set_baseline(self):
        records = [record([dnf(0), dnf(1)]), duel(0, 1)]
        result = run(records)
        self.assertEqual(result["records"]["modes"][0]["steps"], [[1, 0, 3600]])

    def test_modes_are_independent(self):
        records = [duel(0, 1, first_seconds=3000.0), duel(0, 1, first_seconds=4000.0, mode=1)]
        result = run(records, mode_count=2)
        self.assertEqual(tags_of(result, 1, "record"), [])
        self.assertEqual(len(result["records"]["modes"]), 2)


class PhotoFinishTests(unittest.TestCase):
    def test_margin_under_five_seconds_is_a_photo(self):
        result = run([duel(0, 1, margin=1.234)])
        self.assertEqual(tags_of(result, 0, "photo"), [["photo", 0, 1, 1.23]])

    def test_margin_of_exactly_five_seconds_is_not_a_photo(self):
        self.assertEqual(tags_of(run([duel(0, 1, margin=5.0)]), 0, "photo"), [])

    def test_margin_uses_exact_seconds(self):
        result = run([duel(0, 1, first_seconds=3600.4, margin=4.9)])
        self.assertEqual(len(tags_of(result, 0, "photo")), 1)

    def test_runner_up_must_be_timed_and_identified(self):
        untimed = record([done(0, 1, 3600.0), done(1, 2, None)])
        anonymous_second = record([done(0, 1, 3600.0), done(1, 3, 3601.0)], n=3)
        result = run([untimed, anonymous_second])
        self.assertEqual(tags_of(result, 0, "photo"), [])
        self.assertEqual(tags_of(result, 1, "photo"), [])

    def test_photo_unlocks_sniper_for_first_and_sniped_for_second(self):
        result = run([duel(0, 1, margin=2.0), duel(2, 3, margin=30.0)])
        self.assertEqual(result["players"][0]["badges"]["sniper"], 0)
        self.assertEqual(result["players"][1]["badges"]["sniped"], 0)
        self.assertNotIn("sniped", result["players"][0]["badges"])
        self.assertNotIn("sniper", result["players"][1]["badges"])
        self.assertNotIn("sniper", result["players"][2]["badges"])
        self.assertEqual(tags_of(result, 0, "badge"), [["badge", 0, "sniper"], ["badge", 1, "sniped"]])


class WinnerTests(unittest.TestCase):
    def test_first_win_is_tagged_once_across_modes(self):
        records = [duel(0, 1), duel(0, 1, mode=1), duel(1, 0)]
        result = run(records, mode_count=2)
        self.assertEqual(tags_of(result, 0, "first_win"), [["first_win", 0]])
        self.assertEqual(tags_of(result, 1, "first_win"), [])
        self.assertEqual(tags_of(result, 2, "first_win"), [["first_win", 1]])

    def test_first_blood_badge_has_no_badge_tag(self):
        result = run([duel(0, 1)])
        self.assertEqual(result["players"][0]["badges"]["first_blood"], 0)
        self.assertEqual(tags_of(result, 0, "badge"), [])

    def test_tied_first_place_uses_first_entry_as_winner(self):
        tied = record([done(3, 1, 3000.0), done(2, 1, 3000.0), done(1, 3, 3100.0)])
        result = run([tied])
        self.assertEqual(result["records"]["blowouts"], [])
        self.assertEqual(result["records"]["modes"][0]["steps"], [[0, 3, 3000]])
        self.assertEqual(
            tags_of(result, 0, "first_win"), [["first_win", 3], ["first_win", 2]]
        )

    def test_anonymous_winner_skips_winner_tags(self):
        race = record([done(0, 2, 3000.0), done(1, 3, 3001.0), done(2, 4, 3002.0)], n=5)
        result = run([race], means={0: 5.0})
        for kind in ("photo", "first_win", "upset"):
            self.assertEqual(tags_of(result, 0, kind), [])
        self.assertEqual(result["records"]["photo"], [])
        self.assertEqual(result["records"]["big_field"], [])
        self.assertEqual(result["players"][0]["badges"], {})

    def test_dq_has_no_place_and_is_not_a_finish(self):
        result = run([record([dq(0), done(1, 1, 3000.0)])])
        self.assertIsNone(best_run(result, "finish", 0))
        self.assertEqual(best_run(result, "win", 1), [1, 0, 0])


class MilestoneTests(unittest.TestCase):
    def test_entry_count_milestone_counts_any_status(self):
        records = [record([dnf(0), done(1, 1, 3000.0)], day=i) for i in range(25)]
        result = run(records)
        self.assertEqual(tags_of(result, 24, "milestone"), [["milestone", 0, 25], ["milestone", 1, 25]])
        self.assertEqual(sum(len(tags_of(result, i, "milestone")) for i in range(24)), 0)


class MedalTests(unittest.TestCase):
    def test_medal_by_field_size_and_place(self):
        none = None
        expected = {
            1: [none] * 5,
            2: ["gold", none, none, none, none],
            3: ["gold", none, none, none, none],
            4: ["gold", "silver", none, none, none],
            5: ["gold", "silver", none, none, none],
            6: ["gold", "silver", "bronze", none, none],
            9: ["gold", "silver", "bronze", none, none],
            10: ["diamond", "gold", "silver", "bronze", none],
        }
        for field, medals in expected.items():
            for place, medal in enumerate(medals, start=1):
                with self.subTest(field=field, place=place):
                    self.assertEqual(highlights.medal(place, field), medal)


def best_run(result, kind, player):
    """A racer's best run of a streak kind as [length, start, end], read off the records board."""
    for index, *run_ in result["records"]["streaks"][kind]["best"]:
        if index == player:
            return run_
    return None


class StreakTests(unittest.TestCase):
    def test_win_streak_best_and_current(self):
        records = [duel(0, 1), duel(0, 1), duel(1, 0), duel(0, 1), duel(0, 1), duel(0, 1)]
        result = run(records)
        self.assertEqual(best_run(result, "win", 0), [3, 3, 5])
        self.assertEqual(result["players"][0]["streaks"]["win"], {"current": [3, 3, 5]})

    def test_best_streak_tie_keeps_earliest_end(self):
        records = [duel(0, 1), duel(0, 1), duel(1, 0), duel(0, 1), duel(0, 1)]
        result = run(records)
        self.assertEqual(best_run(result, "win", 0), [2, 0, 1])
        self.assertEqual(result["players"][0]["streaks"]["win"]["current"], [2, 3, 4])

    def test_current_is_none_when_latest_race_broke_the_streak(self):
        records = [duel(0, 1), duel(0, 1), duel(1, 0)]
        result = run(records)
        self.assertEqual(best_run(result, "win", 0), [2, 0, 1])
        self.assertIsNone(result["players"][0]["streaks"]["win"]["current"])

    def test_racer_without_wins_has_no_win_streak(self):
        result = run([duel(0, 1)])
        self.assertIsNone(best_run(result, "win", 1))
        self.assertEqual(result["players"][1]["streaks"]["win"], {"current": None})

    def test_podium_streak_depends_on_the_field_size(self):
        win = duel(0, 1)
        # 2nd of 3 and 3rd of 5 earn no medal; 4th of 10 does.
        for field, place, held in ((3, 2, False), (5, 3, False), (10, 4, True), (6, 3, True)):
            with self.subTest(field=field, place=place):
                race = record([done(1, 1, 3000.0), done(0, place, 3100.0)], n=field)
                best = best_run(run([win, race, win]), "podium", 0)
                self.assertEqual(best[0], 3 if held else 1)

    def test_dnf_breaks_finish_streak_but_not_daily_streak(self):
        records = [
            duel(0, 1, day=0),
            record([dnf(0), done(1, 1, 3000.0), done(2, 2, 3100.0)], day=1),
            duel(0, 1, day=2),
        ]
        result = run(records)
        streaks = result["players"][0]["streaks"]
        self.assertEqual(best_run(result, "finish", 0), [1, 0, 0])
        self.assertEqual(streaks["finish"]["current"], [1, 2, 2])
        self.assertEqual(best_run(result, "daily", 0), [3, "2026-03-01", "2026-03-03"])
        self.assertEqual(streaks["daily"]["current"], [3, "2026-03-01", "2026-03-03"])

    def test_dq_breaks_finish_streak_even_in_a_field_of_two(self):
        records = [duel(0, 1), record([dq(0), done(1, 1, 3000.0)]), duel(0, 1)]
        self.assertEqual(best_run(run(records), "finish", 0), [1, 0, 0])

    def test_dnf_against_a_finisher_in_a_field_of_two_is_skipped(self):
        records = [duel(0, 1), record([dnf(0), done(1, 1, 3000.0)]), duel(0, 1)]
        result = run(records)
        self.assertEqual(best_run(result, "finish", 0), [2, 0, 2])
        self.assertEqual(result["players"][0]["streaks"]["finish"]["current"], [2, 0, 2])

    def test_dnf_in_a_field_of_two_without_a_finisher_breaks_finish_streak(self):
        for middle in ([dnf(0), dnf(1)], [dnf(0), dq(1)]):
            records = [duel(0, 1), record(middle), duel(0, 1)]
            with self.subTest(middle=middle):
                result = run(records)
                self.assertEqual(best_run(result, "finish", 0), [1, 0, 0])
                self.assertEqual(result["players"][0]["streaks"]["finish"]["current"], [1, 2, 2])

    def test_gap_breaks_daily_streak_and_current_is_last_run(self):
        records = [duel(0, 1, day=day) for day in (0, 1, 2, 4, 5)]
        result = run(records)
        self.assertEqual(best_run(result, "daily", 0), [3, "2026-03-01", "2026-03-03"])
        self.assertEqual(
            result["players"][0]["streaks"]["daily"]["current"], [2, "2026-03-05", "2026-03-06"]
        )

    def test_several_races_on_one_day_count_once(self):
        records = [duel(0, 1, day=0), duel(0, 1, day=0), duel(0, 1, day=1)]
        self.assertEqual(best_run(run(records), "daily", 0)[0], 2)

    def test_streak_boards_rank_by_length_then_earliest_end(self):
        records = [duel(0, 1), duel(0, 1), duel(2, 3), duel(2, 3)]
        boards = run(records)["records"]["streaks"]["win"]
        self.assertEqual(boards, {"best": [[0, 2, 0, 1], [2, 2, 2, 3]]})
        self.assertEqual(run(records)["records"]["streaks"]["daily"]["best"][0][1], 1)


def solo_finishes(count, **kwargs):
    """Races in which racer 0 finishes alone, one per day."""
    return [record([done(0, 1, 3000.0)], day=day, **kwargs) for day in range(count)]


def non_wins(count):
    return [duel(1, 0, day=day) for day in range(count)]


class BadgeTests(unittest.TestCase):
    def badges(self, records, player=0, **kwargs):
        return run(records, **kwargs)["players"][player]["badges"]

    def test_hat_trick(self):
        result = run([duel(0, 1), duel(0, 1), duel(0, 1)])
        self.assertEqual(result["players"][0]["badges"]["hat_trick"], 2)
        self.assertEqual(
            tags_of(result, 2, "badge"), [["badge", 0, "hat_trick"], ["badge", 1, "bridesmaid"]]
        )

    def test_a_repeat_of_a_counter_badge_is_listed_on_its_race(self):
        result = run([duel(0, 1)] * 6)
        repeats = result["race_repeats"]
        self.assertEqual(len(repeats), 6)
        self.assertEqual([r for r in repeats[5] if r[1] == "hat_trick"], [[0, "hat_trick", 2]])
        self.assertEqual([r for race in repeats[:5] for r in race if r[1] == "hat_trick"], [])
        self.assertEqual(result["players"][0]["badge_counts"]["hat_trick"], 2)

    def test_a_repeat_of_a_one_race_badge_is_listed_once(self):
        result = run([duel(0, 1, margin=1.0), duel(0, 1, margin=1.0)])
        self.assertEqual(result["race_repeats"][0], [])
        self.assertEqual([r for r in result["race_repeats"][1] if r[1] == "sniper"], [[0, "sniper", 2]])
        self.assertEqual([r for r in result["race_repeats"][0] if r[1] == "sniper"], [])

    def test_a_first_unlock_is_not_a_repeat(self):
        result = run([duel(0, 1)] * 3)
        hat_tricks = [r for race in result["race_repeats"] for r in race if r[1] == "hat_trick"]
        self.assertEqual(hat_tricks, [])

    def test_hat_trick_needs_consecutive_wins(self):
        result = run([duel(0, 1), duel(0, 1), duel(1, 0), duel(0, 1)])
        self.assertNotIn("hat_trick", result["players"][0]["badges"])
        self.assertEqual(result["players"][0]["progress"]["hat_trick"], 1)

    def test_ok_dude_lucksack_needs_nine_wins_in_a_row(self):
        self.assertNotIn("ok_dude_lucksack", self.badges([duel(0, 1)] * 8))
        self.assertEqual(self.badges([duel(0, 1)] * 9)["ok_dude_lucksack"], 8)

    def test_hummers_needs_six_wins_in_a_row(self):
        self.assertNotIn("hummers", self.badges([duel(0, 1)] * 5))
        self.assertEqual(self.badges([duel(0, 1)] * 6)["hummers"], 5)

    def test_no_dodge_tiers_need_consecutive_finishes(self):
        self.assertNotIn("no_dodge", self.badges(solo_finishes(9)))
        self.assertEqual(self.badges(solo_finishes(10))["no_dodge"], 9)
        self.assertNotIn("more_no_dodge", self.badges(solo_finishes(39)))
        self.assertEqual(self.badges(solo_finishes(40))["more_no_dodge"], 39)
        self.assertNotIn("nice", self.badges(solo_finishes(68)))
        self.assertEqual(self.badges(solo_finishes(69))["nice"], 68)

    def test_a_dnf_breaks_the_no_dodge_run(self):
        field_of_three = record([dnf(0), done(1, 1, 3000.0), done(2, 2, 3100.0)])
        records = solo_finishes(9) + [field_of_three] + solo_finishes(9)
        result = run(records)
        self.assertNotIn("no_dodge", result["players"][0]["badges"])
        self.assertEqual(result["players"][0]["progress"]["no_dodge"], 9)
        self.assertEqual(
            run(records + solo_finishes(1))["players"][0]["badges"]["no_dodge"], 19
        )

    def test_a_dnf_against_a_finisher_in_a_field_of_two_neither_counts_nor_breaks_no_dodge(self):
        records = solo_finishes(9) + [record([dnf(0), done(1, 1, 3000.0)])]
        result = run(records)
        self.assertNotIn("no_dodge", result["players"][0]["badges"])
        self.assertEqual(result["players"][0]["progress"]["no_dodge"], 9)
        self.assertEqual(
            run(records + solo_finishes(1))["players"][0]["badges"]["no_dodge"], 10
        )

    def test_centurian_v_counts_finishes_but_not_dnfs(self):
        dnfs = [record([dnf(0), done(1, 1, 3000.0)]) for _ in range(5)]
        self.assertNotIn("centurian_v", self.badges(solo_finishes(104) + dnfs))
        result = run(solo_finishes(104) + dnfs + solo_finishes(1))
        self.assertEqual(result["players"][0]["badges"]["centurian_v"], 109)

    def test_centurian_v_progress_while_locked(self):
        self.assertEqual(run(solo_finishes(7))["players"][0]["progress"]["centurian_v"], 7)

    def test_blaze_it_needs_420_finishes(self):
        self.assertNotIn("blaze_it", self.badges(solo_finishes(419)))
        self.assertEqual(self.badges(solo_finishes(420))["blaze_it"], 419)

    def test_over_174_counts_every_race_not_won_dnfs_included(self):
        records = non_wins(173) + [record([dnf(0), done(1, 1, 3000.0)])]
        result = run(records)
        self.assertNotIn("over_174", result["players"][0]["badges"])
        self.assertEqual(result["players"][0]["progress"]["over_174"], 174)
        self.assertEqual(self.badges(records + non_wins(1))["over_174"], 174)

    def test_over_174_does_not_count_wins(self):
        records = non_wins(173) + [duel(0, 1)] + non_wins(1)
        self.assertNotIn("over_174", self.badges(records))

    def test_omnivore_needs_a_finish_in_seven_modes(self):
        modes = [f"mode{i}" for i in range(8)]
        records = [record([done(0, 1, 3000.0)], mode=i) for i in range(7)]
        records.insert(3, record([dnf(0), done(1, 1, 3000.0)], mode=7))
        result = run(records[:7], modes=modes)
        self.assertNotIn("omnivore", result["players"][0]["badges"])
        self.assertEqual(result["players"][0]["progress"]["omnivore"], 6)
        self.assertEqual(self.badges(records, modes=modes)["omnivore"], 7)

    def test_omnivore_target_is_capped_by_the_mode_count(self):
        records = [duel(0, 1, mode=0), record([dnf(0), done(1, 1, 3000.0)], mode=1)]
        result = run(records, mode_count=2)
        definition = next(b for b in result["badges"] if b["id"] == "omnivore")
        self.assertEqual(definition["target"], 2)
        self.assertNotIn("omnivore", result["players"][0]["badges"])
        self.assertEqual(result["players"][0]["progress"]["omnivore"], 1)
        self.assertEqual(result["players"][1]["badges"]["omnivore"], 1)

    def test_apex_predator_needs_a_win_in_seven_modes(self):
        modes = [f"mode{i}" for i in range(8)]
        records = [duel(0, 1, mode=i) for i in range(7)]
        records.insert(3, duel(1, 0, mode=7))
        result = run(records[:7], modes=modes)
        self.assertNotIn("apex_predator", result["players"][0]["badges"])
        self.assertEqual(result["players"][0]["progress"]["apex_predator"], 6)
        self.assertEqual(self.badges(records, modes=modes)["apex_predator"], 7)

    def test_apex_predator_target_is_capped_by_the_mode_count(self):
        records = [duel(0, 1, mode=0), duel(1, 0, mode=1), duel(0, 1, mode=1)]
        result = run(records, mode_count=2)
        definition = next(b for b in result["badges"] if b["id"] == "apex_predator")
        self.assertEqual(definition["target"], 2)
        self.assertEqual(result["players"][0]["badges"]["apex_predator"], 2)
        self.assertNotIn("apex_predator", result["players"][1]["badges"])
        self.assertEqual(result["players"][1]["progress"]["apex_predator"], 1)

    def test_sniper_wins_by_under_five_seconds(self):
        self.assertEqual(self.badges([duel(0, 1, margin=4.99)])["sniper"], 0)
        self.assertNotIn("sniper", self.badges([duel(0, 1, margin=5.0)]))

    def test_sniped_is_second_place_under_five_seconds_behind(self):
        self.assertEqual(self.badges([duel(0, 1, margin=4.99)], player=1)["sniped"], 0)
        self.assertNotIn("sniped", self.badges([duel(0, 1, margin=5.0)], player=1))

    def test_retime_needs_a_finish_under_a_second_from_another(self):
        race = record([done(0, 1, 3600.0), done(1, 2, 3600.99), done(2, 3, 3700.0)])
        self.assertEqual(self.badges([race], player=0)["retime"], 0)
        self.assertEqual(self.badges([race], player=1)["retime"], 0)
        self.assertNotIn("retime", self.badges([race], player=2))

    def test_retime_gap_of_exactly_one_second_is_not_enough(self):
        race = record([done(0, 1, 3600.0), done(1, 2, 3601.0)])
        self.assertNotIn("retime", self.badges([race], player=0))
        self.assertNotIn("retime", self.badges([race], player=1))

    def test_retime_ignores_a_dnf_neighbour(self):
        race = record([done(0, 1, 3600.0), dnf(1)])
        self.assertNotIn("retime", self.badges([race], player=0))
        self.assertNotIn("retime", self.badges([race], player=1))

    def test_retime_chains_through_the_middle_finisher(self):
        race = record([done(0, 1, 3600.0), done(1, 2, 3600.6), done(2, 3, 3601.2)])
        for player in range(3):
            self.assertEqual(self.badges([race], player=player)["retime"], 0)

    def test_palindrome_times(self):
        self.assertTrue(highlights.is_palindrome_time(5001))  # 1:23:21
        self.assertFalse(highlights.is_palindrome_time(741))  # 0:12:21 -> "01221"
        self.assertTrue(highlights.is_palindrome_time(5000.6))
        self.assertFalse(highlights.is_palindrome_time(5000.4))

    def test_palindrome_badge_uses_finish_time(self):
        records = [duel(0, 1, first_seconds=741.0, margin=100.0), duel(2, 3, first_seconds=5001.0, margin=100.0)]
        result = run(records)
        self.assertNotIn("palindrome", result["players"][0]["badges"])
        self.assertEqual(result["players"][2]["badges"]["palindrome"], 1)
        self.assertEqual(tags_of(result, 1, "badge"), [["badge", 2, "palindrome"]])

    def test_big_game_hunter_wins_a_field_of_sixteen(self):
        entries = [done(0, 1, 3000.0)] + [done(i, i + 1, 3000.0 + i) for i in range(1, 16)]
        result = run([record(entries), record(entries[:15])])
        self.assertEqual(result["players"][0]["badges"]["big_game_hunter"], 0)
        self.assertNotIn("big_game_hunter", result["players"][1]["badges"])
        self.assertEqual(result["records"]["big_field"], [[0, 0, 16]])

    def test_big_game_hunter_counts_anonymous_entrants(self):
        race = record([done(0, 1, 3000.0), done(1, 2, 3100.0)], n=16)
        self.assertEqual(run([race])["players"][0]["badges"]["big_game_hunter"], 0)

    @staticmethod
    def margin_race(*, winner=1, margin=601.0, field=7, day=5, absent=()):
        """Racers 0 to field - 1, minus any absent; winner leads second by margin seconds."""
        others = [p for p in range(field) if p not in (winner, *absent)]
        entries = [done(winner, 1, 3000.0)] + [
            done(p, place, 3000.0 + margin + place - 2) for place, p in enumerate(others, start=2)
        ]
        return record(entries, day=day, n=field)

    def test_god_route_wins_by_more_than_ten_minutes_in_a_field_of_seven(self):
        records = warmup([0, 2], 5) + [self.margin_race()]
        result = run(records, means={0: 3.0})
        self.assertEqual(result["players"][1]["badges"]["god_route"], 5)
        god_route_tags = [tag for tag in tags_of(result, 5, "badge") if tag[2] == "god_route"]
        self.assertEqual(god_route_tags, [["badge", 1, "god_route"]])

    def test_god_route_needs_more_than_ten_minutes(self):
        records = warmup([0, 2], 5) + [self.margin_race(margin=600.0)]
        self.assertNotIn("god_route", self.badges(records, player=1, means={0: 3.0}))

    def test_god_route_needs_a_field_of_seven(self):
        records = warmup([0, 2], 5) + [self.margin_race(field=6)]
        self.assertNotIn("god_route", self.badges(records, player=1, means={0: 3.0}))

    def test_god_route_counts_anonymous_entrants(self):
        race = record(
            [done(1, 1, 3000.0), done(0, 2, 3601.0), done(2, 3, 3700.0)], day=5, n=7
        )
        records = warmup([0, 2], 5) + [race]
        self.assertEqual(self.badges(records, player=1, means={0: 3.0})["god_route"], 5)

    def test_god_route_not_awarded_to_the_fields_top_rated(self):
        overall = warmup([0, 2], 5) + [self.margin_race(winner=0)]
        self.assertNotIn("god_route", self.badges(overall, player=0, means={0: 3.0, 2: 2.0}))
        # Racer 0 is not in this race, so racer 2 is the field's top-rated.
        in_field = warmup([0, 2], 5) + [self.margin_race(winner=2, absent=(0,))]
        self.assertNotIn("god_route", self.badges(in_field, player=2, means={0: 3.0, 2: 2.0}))

    def test_god_route_awarded_when_no_entrant_is_ranked(self):
        provisional = warmup([0, 2], 4) + [self.margin_race(winner=0, day=4)]
        self.assertEqual(self.badges(provisional, player=0, means={0: 3.0})["god_route"], 4)

    def test_god_route_ignores_an_inactive_top_rated(self):
        late = 4 + highlights.RANKING_WINDOW_DAYS
        active = warmup([0, 2], 5) + [self.margin_race(winner=0, day=late)]
        inactive = warmup([0, 2], 5) + [self.margin_race(winner=0, day=late + 1)]
        self.assertNotIn("god_route", self.badges(active, means={0: 3.0, 2: 2.0}))
        self.assertIn("god_route", self.badges(inactive, means={0: 3.0, 2: 2.0}))

    def test_god_route_needs_a_timed_runner_up(self):
        race = record([done(1, 1, 3000.0)] + [dnf(p) for p in (0, 2, 3, 4, 5, 6)], day=5)
        records = warmup([0, 2], 5) + [race]
        self.assertNotIn("god_route", self.badges(records, player=1, means={0: 3.0}))

    def test_big_routing_top_rated_wins_by_more_than_ten_minutes_in_a_field_of_seven(self):
        records = warmup([0, 2], 5) + [self.margin_race(winner=0)]
        result = run(records, means={0: 3.0})
        self.assertEqual(result["players"][0]["badges"]["big_routing"], 5)
        big_routing_tags = [tag for tag in tags_of(result, 5, "badge") if tag[2] == "big_routing"]
        self.assertEqual(big_routing_tags, [["badge", 0, "big_routing"]])

    def test_big_routing_needs_more_than_ten_minutes(self):
        records = warmup([0, 2], 5) + [self.margin_race(winner=0, margin=600.0)]
        self.assertNotIn("big_routing", self.badges(records, means={0: 3.0}))

    def test_big_routing_needs_a_field_of_seven(self):
        records = warmup([0, 2], 5) + [self.margin_race(winner=0, field=6)]
        self.assertNotIn("big_routing", self.badges(records, means={0: 3.0}))

    def test_big_routing_not_awarded_to_a_winner_who_is_not_top_rated(self):
        records = warmup([0, 2], 5) + [self.margin_race(winner=1)]
        badges = self.badges(records, player=1, means={0: 3.0})
        self.assertNotIn("big_routing", badges)
        self.assertIn("god_route", badges)

    def test_big_routing_goes_to_the_top_rated_in_the_field(self):
        # Racer 0 is not in this race, so racer 2 is the field's top-rated.
        records = warmup([0, 2], 5) + [self.margin_race(winner=2, absent=(0,))]
        self.assertEqual(
            self.badges(records, player=2, means={0: 3.0, 2: 2.0})["big_routing"], 5
        )

    def test_big_routing_not_awarded_when_no_entrant_is_ranked(self):
        provisional = warmup([0, 2], 4) + [self.margin_race(winner=0, day=4)]
        self.assertNotIn("big_routing", self.badges(provisional, means={0: 3.0}))

    def test_upsetti_top_rated_finishes_second_ten_minutes_behind(self):
        records = warmup([0, 2], 5) + [self.margin_race(margin=600.0)]
        result = run(records, means={0: 3.0})
        self.assertEqual(result["players"][0]["badges"]["upsetti"], 5)
        upsetti_tags = [tag for tag in tags_of(result, 5, "badge") if tag[2] == "upsetti"]
        self.assertEqual(upsetti_tags, [["badge", 0, "upsetti"]])

    def test_upsetti_needs_ten_minutes(self):
        records = warmup([0, 2], 5) + [self.margin_race(margin=599.0)]
        self.assertNotIn("upsetti", self.badges(records, means={0: 3.0}))

    def test_upsetti_needs_a_field_of_seven(self):
        records = warmup([0, 2], 5) + [self.margin_race(margin=600.0, field=6)]
        self.assertNotIn("upsetti", self.badges(records, means={0: 3.0}))

    def test_upsetti_needs_the_top_rated_in_second_place(self):
        race = record(
            [done(1, 1, 3000.0), done(2, 2, 3700.0), done(0, 3, 3800.0)]
            + [done(p, p + 1, 3900.0 + p) for p in range(3, 7)],
            day=5,
        )
        records = warmup([0, 2], 5) + [race]
        self.assertNotIn("upsetti", self.badges(records, player=0, means={0: 3.0}))
        self.assertNotIn("upsetti", self.badges(records, player=2, means={0: 3.0}))

    def test_upsetti_not_awarded_for_a_top_rated_dnf(self):
        race = record(
            [done(1, 1, 3000.0), dnf(0)] + [done(p, p, 3700.0 + p) for p in range(2, 7)],
            day=5,
        )
        records = warmup([0, 2], 5) + [race]
        for player in range(7):
            self.assertNotIn("upsetti", self.badges(records, player=player, means={0: 3.0}))

    def test_upsetti_goes_to_the_top_rated_in_the_field(self):
        # Racer 0 is not in this race, so racer 2 is the field's top-rated.
        records = warmup([0, 2], 5) + [self.margin_race(margin=600.0, absent=(0,))]
        self.assertEqual(self.badges(records, player=2, means={0: 3.0, 2: 2.0})["upsetti"], 5)

    def test_big_brain_wins_by_fifteen_minutes_in_a_field_of_nine(self):
        self.assertEqual(
            self.badges([self.margin_race(margin=900.0, field=9, day=0)], player=1)["big_brain"], 0
        )
        self.assertNotIn(
            "big_brain", self.badges([self.margin_race(margin=899.0, field=9, day=0)], player=1)
        )

    def test_big_brain_needs_a_field_of_nine(self):
        self.assertNotIn(
            "big_brain", self.badges([self.margin_race(margin=900.0, field=8, day=0)], player=1)
        )

    def test_glitched_tiers_count_finishes_in_the_glitched_mode(self):
        glitched = [record([done(0, 1, 3000.0)], mode=1, day=day) for day in range(100)]
        records = [record([dnf(0), done(1, 1, 3000.0)], mode=1)] + solo_finishes(5) + glitched
        badges = self.badges(records, modes=GLITCHED_MODES)
        self.assertEqual(
            {id: ri for id, ri in badges.items() if id.startswith("glitched")},
            {"glitched": 6, "glitched_10": 15, "glitched_30": 35, "glitched_100": 105},
        )

    def test_glitched_ignores_other_modes(self):
        self.assertNotIn("glitched", self.badges(solo_finishes(3), modes=GLITCHED_MODES))

    def test_inverted_tiers_count_finishes_in_the_inverted_mode(self):
        inverted = [record([done(0, 1, 3000.0)], mode=1, day=day) for day in range(30)]
        records = [record([dnf(0), done(1, 1, 3000.0)], mode=1)] + solo_finishes(5) + inverted
        badges = self.badges(records, modes=INVERTED_MODES)
        self.assertEqual(badges["the_upside_down"], 6)
        self.assertEqual(badges["mirror_universe"], 35)
        short = run(records[:-1], modes=INVERTED_MODES)["players"][0]
        self.assertNotIn("mirror_universe", short["badges"])
        self.assertEqual(short["progress"]["mirror_universe"], 29)

    def test_mystery_tiers_count_finishes_in_the_mystery_mode(self):
        mystery = [record([done(0, 1, 3000.0)], mode=1, day=day) for day in range(30)]
        records = [record([dnf(0), done(1, 1, 3000.0)], mode=1)] + solo_finishes(5) + mystery
        badges = self.badges(records, modes=MYSTERY_MODES)
        self.assertEqual(badges["i_like_it_here"], 15)
        self.assertEqual(badges["bustin"], 35)
        short = run(records[:15], modes=MYSTERY_MODES)["players"][0]
        self.assertNotIn("i_like_it_here", short["badges"])
        self.assertEqual(short["progress"]["i_like_it_here"], 9)

    def test_what_counts_any_mystery_entry(self):
        records = [record([done(0, 1, 3000.0)]), record([dnf(0), done(1, 1, 3000.0)], mode=1)]
        self.assertEqual(self.badges(records, modes=MYSTERY_MODES)["what"], 1)
        self.assertNotIn("what", self.badges(records[:1], modes=MYSTERY_MODES))

    def test_driving_lesson_needs_a_spoiler_finish(self):
        records = [
            record([dnf(0), done(1, 1, 3000.0)], mode=1),
            duel(1, 0, mode=0),
            duel(1, 0, mode=1),
        ]
        self.assertEqual(self.badges(records, modes=SPOILER_MODES)["driving_lesson"], 2)
        self.assertNotIn("driving_lesson", self.badges(records[:2], modes=SPOILER_MODES))

    def test_cruisin_needs_a_spoiler_win(self):
        records = [duel(1, 0, mode=1), duel(0, 1, mode=0), duel(0, 1, mode=1)]
        self.assertEqual(self.badges(records, modes=SPOILER_MODES)["cruisin"], 2)
        self.assertNotIn("cruisin", self.badges(records[:2], modes=SPOILER_MODES))

    def test_pandamonium_needs_a_season_11_finish(self):
        season = highlights.PANDAMONIUM_SEASON
        records = [
            duel(0, 1),
            record([dnf(0), done(1, 1, 3000.0)], day=1),
            duel(1, 0, day=2),
        ]
        # A win in the season before, a DNF in the season, then a 2nd-place finish in it.
        seasons = [season - 1, season, season]
        self.assertEqual(self.badges(records, seasons=seasons)["pandamonium"], 2)
        self.assertNotIn("pandamonium", self.badges(records[:2], seasons=seasons[:2]))
        self.assertNotIn("pandamonium", self.badges([duel(0, 1)], seasons=[season + 1]))

    def test_jet_seed_needs_a_casual_boots_finish_under_4200_seconds(self):
        def jet_seed(seconds, preset=0):
            records = [duel(0, 1, first_seconds=seconds, margin=100.0, preset=preset)]
            return "jet_seed" in self.badges(records, presets=CASUAL_BOOTS)

        self.assertTrue(jet_seed(4199.0))
        self.assertFalse(jet_seed(4200.0))
        self.assertFalse(jet_seed(4199.0, preset=1))
        self.assertFalse(jet_seed(4199.0, preset=None))

    def test_jet_lag_needs_a_slow_casual_boots_win(self):
        def jet_lag(seconds, player=0, preset=0):
            records = [duel(0, 1, first_seconds=seconds, margin=1000.0, preset=preset)]
            return "jet_lag" in self.badges(records, player=player, presets=CASUAL_BOOTS)

        self.assertTrue(jet_lag(6000.0))
        self.assertFalse(jet_lag(5999.0))
        self.assertFalse(jet_lag(6000.0, player=1))
        self.assertFalse(jet_lag(6000.0, preset=1))

    def test_entrance_needs_an_entrance_finish(self):
        records = [
            record([dnf(0), done(1, 1, 3000.0)], mode=1),
            duel(1, 0, mode=0),
            duel(1, 0, mode=1),
        ]
        self.assertEqual(self.badges(records, modes=ENTRANCE_MODES)["entrance"], 2)
        self.assertNotIn("entrance", self.badges(records[:2], modes=ENTRANCE_MODES))

    def test_entranced_counts_days_in_a_row_with_a_gap_resetting_the_run(self):
        def entranced(days):
            records = [record([done(0, 1, 3000.0)], mode=1, day=day) for day in days]
            return run(records, modes=ENTRANCE_MODES)["players"][0]

        player = entranced([0, 1, 2, 3, 5, 6])
        self.assertNotIn("entranced", player["badges"])
        self.assertEqual(player["progress"]["entranced"], 2)
        self.assertEqual(entranced([0, 1, 2, 3, 4])["badges"]["entranced"], 4)

    def test_entranced_counts_a_day_once_and_counts_a_dnf(self):
        records = [
            record([done(0, 1, 3000.0)], mode=1, day=0),
            record([done(0, 1, 3000.0)], mode=1, day=0),
            record([dnf(0), done(1, 1, 3000.0)], mode=1, day=1),
            record([done(0, 1, 3000.0)], mode=1, day=2),
            record([done(0, 1, 3000.0)], mode=1, day=3),
        ]
        result = run(records, modes=ENTRANCE_MODES)
        self.assertEqual(result["players"][0]["progress"]["entranced"], 4)
        records.append(record([dnf(0), done(1, 1, 3000.0)], mode=1, day=4))
        self.assertEqual(self.badges(records, modes=ENTRANCE_MODES)["entranced"], 5)

    def test_entranced_ignores_other_modes(self):
        self.assertNotIn("entranced", self.badges(solo_finishes(5), modes=ENTRANCE_MODES))

    def test_entranced_weeks_run_across_the_sunday_to_monday_boundary(self):
        def weeks(days):
            records = [record([done(0, 1, 3000.0)], mode=1, day=day) for day in days]
            return run(records, modes=ENTRANCE_MODES)["players"][0]["progress"]["entranced_weeks"]

        # DAY_ONE is a Sunday, so day 1 is the Monday that starts the next week.
        self.assertEqual(weeks([0, 1]), 2)
        self.assertEqual(weeks([1, 7]), 1)
        self.assertEqual(weeks([1, 8]), 2)
        self.assertEqual(weeks([1, 15]), 1)

    def test_entranced_progress_lapses_after_a_missed_day_or_week(self):
        def progress(entrance_days, newest_day):
            records = [record([done(0, 1, 3000.0)], mode=1, day=day) for day in entrance_days]
            # The newest race is someone else's, in another mode: only the date moves on.
            records.append(record([done(1, 1, 3000.0)], day=newest_day))
            return run(records, modes=ENTRANCE_MODES)["players"][0]["progress"]

        self.assertEqual(progress([0, 1, 2], 3)["entranced"], 3)
        self.assertEqual(progress([0, 1, 2], 4)["entranced"], 0)
        # Days 1, 8 and 15 are Mondays; day 21 is the Sunday that ends day 15's week.
        self.assertEqual(progress([1, 8], 21)["entranced_weeks"], 2)
        self.assertEqual(progress([1, 8], 22)["entranced_weeks"], 0)

    def test_entranced_weeks_needs_twenty_weeks_in_a_row(self):
        def badges(count):
            records = [
                record([done(0, 1, 3000.0)], mode=1, day=1 + 7 * week) for week in range(count)
            ]
            return self.badges(records, modes=ENTRANCE_MODES)

        self.assertNotIn("entranced_weeks", badges(19))
        self.assertEqual(badges(20)["entranced_weeks"], 19)

    def test_both_ends_unlocks_on_the_race_that_completes_the_pair(self):
        for first, second in ((1799.0, 7801.0), (7801.0, 1799.0)):
            records = [
                record([done(0, 1, first)], mode=1, day=0),
                record([done(0, 1, second)], mode=1, day=1),
            ]
            with self.subTest(first=first):
                self.assertEqual(self.badges(records, modes=MYSTERY_MODES)["both_ends"], 1)
                self.assertNotIn("both_ends", self.badges(records[:1], modes=MYSTERY_MODES))

    def test_both_ends_needs_times_beyond_the_limits(self):
        for fast, slow in ((1800.0, 7801.0), (1799.0, 7800.0)):
            records = [
                record([done(0, 1, fast)], mode=1, day=0),
                record([done(0, 1, slow)], mode=1, day=1),
            ]
            with self.subTest(fast=fast, slow=slow):
                self.assertNotIn("both_ends", self.badges(records, modes=MYSTERY_MODES))

    def test_both_ends_ignores_other_modes(self):
        records = [record([done(0, 1, 1799.0)], mode=1), record([done(0, 1, 7801.0)], mode=0)]
        self.assertNotIn("both_ends", self.badges(records, modes=MYSTERY_MODES))

    def test_grocery_stick_is_the_exact_middle_of_an_odd_field(self):
        five = record([done(p, p + 1, 3000.0 + p) for p in range(5)])
        result = run([five])
        self.assertEqual(result["players"][2]["badges"]["grocery_stick"], 0)
        for player in (0, 1, 3, 4):
            self.assertNotIn("grocery_stick", result["players"][player]["badges"])

    def test_grocery_stick_needs_an_odd_field_of_five_or_more(self):
        six = record([done(p, p + 1, 3000.0 + p) for p in range(6)])
        three = record([done(p, p + 1, 3000.0 + p) for p in range(3)])
        for race in (six, three):
            result = run([race])
            for player in range(6):
                self.assertNotIn("grocery_stick", result["players"][player]["badges"])

    def test_grocery_stick_counts_a_dnf_in_the_field(self):
        race = record([done(p, p + 1, 3000.0 + p) for p in range(4)] + [dnf(4)])
        self.assertEqual(run([race])["players"][2]["badges"]["grocery_stick"], 0)

    def test_grocery_stick_counts_anonymous_entrants(self):
        race = record([done(0, 1, 3000.0), done(1, 4, 3100.0)], n=7)
        self.assertEqual(run([race])["players"][1]["badges"]["grocery_stick"], 0)

    def test_rando_sicko_counts_five_finishes_across_midnight(self):
        starts = [(0, 20), (0, 22), (1, 0), (1, 2), (1, 4)]

        def races(finishes):
            return [
                record([done(0, 1, 3000.0)], day=day, hour=hour)
                for day, hour in starts[:finishes]
            ]

        self.assertNotIn("rando_sicko", self.badges(races(4)))
        self.assertEqual(run(races(4))["players"][0]["progress"]["rando_sicko"], 4)
        self.assertEqual(self.badges(races(5))["rando_sicko"], 4)

    def test_rando_sicko_window_is_under_24_hours(self):
        def races(last_hour, last_minute):
            first = [record([done(0, 1, 3000.0)], hour=h) for h in range(12, 16)]
            last = record([done(0, 1, 3000.0)], day=1, hour=last_hour, minute=last_minute)
            return first + [last]

        result = run(races(12, 0))
        self.assertNotIn("rando_sicko", result["players"][0]["badges"])
        self.assertEqual(result["players"][0]["progress"]["rando_sicko"], 4)
        self.assertEqual(self.badges(races(11, 59))["rando_sicko"], 4)

    def test_rando_sicko_window_counts_elapsed_hours_across_daylight_saving(self):
        # Clocks spring forward at 02:00 on 2026-03-08 (day 7): Sunday 03:00 is 23 hours
        # after Saturday 03:00.
        records = [record([done(0, 1, 3000.0)], day=6, hour=h) for h in (3, 4, 5, 6)]
        records.append(record([done(0, 1, 3000.0)], day=7, hour=3))
        self.assertEqual(self.badges(records)["rando_sicko"], 4)

    def test_rando_sicko_does_not_count_a_dnf(self):
        records = [record([done(0, 1, 3000.0)], hour=h) for h in range(4)]
        records.append(record([dnf(0), done(1, 1, 3000.0)], hour=4))
        result = run(records)
        self.assertNotIn("rando_sicko", result["players"][0]["badges"])
        self.assertEqual(result["players"][0]["progress"]["rando_sicko"], 4)

    def test_touched_grass_needs_thirty_days_away_from_the_cutoff_on(self):
        cutoff = (highlights.TOUCHED_GRASS_FROM - DAY_ONE).days
        days = highlights.TOUCHED_GRASS_DAYS

        def comeback(last_day, return_day):
            records = [
                record([done(0, 1, 3000.0)], day=last_day),
                record([dnf(0), done(1, 1, 3000.0)], day=return_day),
            ]
            return self.badges(records).get("touched_grass")

        self.assertEqual(comeback(cutoff, cutoff + days), 1)
        self.assertIsNone(comeback(cutoff, cutoff + days - 1))
        # Days before the cutoff don't count as away.
        self.assertEqual(comeback(0, cutoff + days), 1)
        self.assertIsNone(comeback(0, cutoff + days - 1))

    def test_touched_grass_needs_an_earlier_race(self):
        cutoff = (highlights.TOUCHED_GRASS_FROM - DAY_ONE).days
        records = [record([done(0, 1, 3000.0)], day=cutoff + 60)]
        self.assertNotIn("touched_grass", self.badges(records))

    def test_yap_needs_eleven_commented_races_in_a_row(self):
        def races(count):
            return [record([done(0, 1, 3000.0)], day=day, commenters={0}) for day in range(count)]

        self.assertNotIn("yap", self.badges(races(10)))
        self.assertEqual(self.badges(races(11))["yap"], 10)

    def test_yap_counts_a_dnf_and_resets_on_a_race_without_a_comment(self):
        commented = [True] * 5 + [False] + [True] * 10
        records = [
            record([dnf(0), done(1, 1, 3000.0)], day=day, commenters={0} if said else ())
            for day, said in enumerate(commented)
        ]
        result = run(records)
        self.assertNotIn("yap", result["players"][0]["badges"])
        self.assertEqual(result["players"][0]["progress"]["yap"], 10)
        records.append(record([dnf(0), done(1, 1, 3000.0)], day=16, commenters={0}))
        self.assertEqual(self.badges(records)["yap"], 16)

    def test_step_letter_is_alphabetical_in_place_order_ignoring_case(self):
        names = {0: "alice", 1: "Bob", 2: "carol", 3: "Dave", 4: "eve"}
        finishes = [done(p, p + 1, 3000.0 + p) for p in range(5)]
        result = run([record(finishes, names=names)])
        for player in range(5):
            self.assertEqual(result["players"][player]["badges"]["step_letter"], 0)
        shuffled = run([record(finishes, names={**names, 0: "zed"})])
        self.assertNotIn("step_letter", shuffled["players"][0]["badges"])

    def test_step_letter_needs_every_entrant_identified(self):
        names = {p: "abcde"[p] for p in range(5)}
        anonymous = record([done(p, p + 1, 3000.0 + p) for p in range(5)], n=6, names=names)
        result = run([anonymous])
        for player in range(5):
            self.assertNotIn("step_letter", result["players"][player]["badges"])

    def test_step_letter_needs_a_field_of_five(self):
        names = {p: "abcde"[p] for p in range(4)}
        race = record([done(p, p + 1, 3000.0 + p) for p in range(4)], names=names)
        self.assertNotIn("step_letter", run([race])["players"][0]["badges"])

    def test_rettel_pets_is_reverse_alphabetical_in_place_order_ignoring_case(self):
        names = {0: "eve", 1: "Dave", 2: "carol", 3: "Bob", 4: "alice"}
        finishes = [done(p, p + 1, 3000.0 + p) for p in range(5)]
        result = run([record(finishes, names=names)])
        for player in range(5):
            self.assertEqual(result["players"][player]["badges"]["rettel_pets"], 0)
            self.assertNotIn("step_letter", result["players"][player]["badges"])
        alphabetical = run([record(finishes, names={p: "abcde"[p] for p in range(5)})])
        self.assertNotIn("rettel_pets", alphabetical["players"][0]["badges"])

    def test_rettel_pets_needs_a_full_field_of_five(self):
        names = {p: "edcba"[p] for p in range(5)}
        four = record([done(p, p + 1, 3000.0 + p) for p in range(4)], names=names)
        anonymous = record([done(p, p + 1, 3000.0 + p) for p in range(5)], n=6, names=names)
        for race in (four, anonymous):
            result = run([race])
            for player in range(5):
                self.assertNotIn("rettel_pets", result["players"][player]["badges"])

    def test_alphabetical_badges_put_non_finishers_last_in_any_order(self):
        # Players 3 (DNF) and 4 (DQ) are listed against the earned order in both earning rows.
        entries = [done(0, 1, 3000.0), done(1, 2, 3001.0), done(2, 3, 3002.0), dnf(3), dq(4)]
        rows = (("abced", "step_letter"), ("edcab", "rettel_pets"), ("abdce", None))
        for letters, earned in rows:
            with self.subTest(letters=letters):
                result = run([record(entries, names=dict(enumerate(letters)))])
                for player in range(5):
                    badges = result["players"][player]["badges"]
                    for badge in ("step_letter", "rettel_pets"):
                        if badge == earned:
                            self.assertEqual(badges[badge], 0)
                        else:
                            self.assertNotIn(badge, badges)

    def test_alphabetical_badges_need_a_finisher(self):
        result = run([record([dnf(p) for p in range(5)], names=dict(enumerate("abcde")))])
        for player in range(5):
            self.assertNotIn("step_letter", result["players"][player]["badges"])
            self.assertNotIn("rettel_pets", result["players"][player]["badges"])

    def test_alphabetical_badges_read_race_time_names_not_current_names(self):
        finishes = [done(p, p + 1, 3000.0 + p) for p in range(5)]
        alphabetical = {p: "abcde"[p] for p in range(5)}
        reverse = {p: "edcba"[p] for p in range(5)}
        renamed = run([record(finishes, names=alphabetical)], names=reverse)["players"][0]
        self.assertEqual(renamed["badges"]["step_letter"], 0)
        self.assertNotIn("rettel_pets", renamed["badges"])
        renamed = run([record(finishes, names=reverse)], names=alphabetical)["players"][0]
        self.assertEqual(renamed["badges"]["rettel_pets"], 0)
        self.assertNotIn("step_letter", renamed["badges"])

    def test_badger_counts_badges_including_those_won_in_the_same_race(self):
        # Target 3 instead of BADGER_BADGES, so the test needs only a few other badges.
        table = tuple(
            badge._replace(target=3) if badge.id == "badger" else badge
            for badge in highlights.BADGES
        )
        with mock.patch.object(highlights, "BADGES", table):
            result = run([duel(0, 1)] * 3)
        # Racer 0: First Blood, Déjà Vu, then Hat Trick and Badger in race 2.
        self.assertEqual(result["players"][0]["badges"]["hat_trick"], 2)
        self.assertEqual(result["players"][0]["badges"]["badger"], 2)
        self.assertIn(["badge", 0, "badger"], tags_of(result, 2, "badge"))
        # Racer 1: Déjà Vu and Bridesmaid, one short.
        self.assertNotIn("badger", result["players"][1]["badges"])
        self.assertEqual(result["players"][1]["progress"]["badger"], 2)

    def test_badger_target_is_reachable(self):
        self.assertLess(highlights.BADGER_BADGES, len(highlights.BADGES))

    def test_a_badge_given_by_hand_unlocks_in_its_race_with_a_tag(self):
        result = run([duel(0, 1)] * 3, granted={(1, "hummers"): 1})
        racer = result["players"][1]
        self.assertEqual(racer["badges"]["hummers"], 1)
        self.assertIn(["badge", 1, "hummers"], tags_of(result, 1, "badge"))
        self.assertNotIn(["badge", 1, "hummers"], tags_of(result, 0, "badge") + tags_of(result, 2, "badge"))
        # An unlocked counter badge publishes no progress.
        self.assertNotIn("hummers", racer["progress"])
        self.assertEqual(result["diagnostics"]["badge_holders"]["hummers"], 1)

    def test_a_badge_given_by_hand_unlocks_on_its_date_not_its_rule(self):
        # The rule unlocks Hat Trick in race 2; a hand-given date before or after wins.
        for race in (0, 4):
            with self.subTest(race=race):
                result = run([duel(0, 1)] * 5, granted={(0, "hat_trick"): race})
                self.assertEqual(result["players"][0]["badges"]["hat_trick"], race)
                hat_tricks = [
                    index
                    for index in range(5)
                    if ["badge", 0, "hat_trick"] in tags_of(result, index, "badge")
                ]
                self.assertEqual(hat_tricks, [race])

    def test_a_badge_given_by_hand_leaves_other_racers_to_the_rule(self):
        result = run([duel(0, 1)] * 3 + [duel(1, 0)] * 3, granted={(0, "hat_trick"): 4})
        self.assertEqual(result["players"][0]["badges"]["hat_trick"], 4)
        self.assertEqual(result["players"][1]["badges"]["hat_trick"], 5)

    def test_badger_counts_a_badge_given_by_hand_in_the_same_race(self):
        table = tuple(
            badge._replace(target=3) if badge.id == "badger" else badge
            for badge in highlights.BADGES
        )
        with mock.patch.object(highlights, "BADGES", table):
            result = run([duel(0, 1)] * 3, granted={(1, "sniper"): 2})
        # Racer 1: Déjà Vu and Bridesmaid by rule, plus Sniper by hand, all by race 2.
        self.assertEqual(result["players"][1]["badges"]["badger"], 2)
        self.assertIn(["badge", 1, "badger"], tags_of(result, 2, "badge"))

    def counts(self, records, player=0, **kwargs):
        return run(records, **kwargs)["players"][player]["badge_counts"]

    def test_a_one_race_badge_repeats_with_its_unlock_in_the_first_race(self):
        result = run([duel(0, 1, margin=1.0), duel(1, 0), duel(0, 1, margin=1.0)])
        self.assertEqual(result["players"][0]["badges"]["sniper"], 0)
        self.assertEqual(result["players"][0]["badge_counts"]["sniper"], 2)
        self.assertEqual(
            [index for index in range(3) if ["badge", 0, "sniper"] in tags_of(result, index, "badge")],
            [0],
        )

    def test_a_run_of_six_wins_repeats_hat_trick_and_earns_hummers_once(self):
        counts = self.counts([duel(0, 1)] * 6)
        self.assertEqual(counts["hat_trick"], 2)
        self.assertEqual(counts["hummers"], 1)

    def test_a_repeating_counter_badge_unlocks_where_its_target_is_first_reached(self):
        result = run([duel(0, 1)] * 6)
        self.assertEqual(result["players"][0]["badges"]["hat_trick"], highlights.HAT_TRICK_WINS - 1)
        self.assertEqual(result["players"][0]["badges"]["hummers"], highlights.HUMMERS_WINS - 1)
        self.assertEqual(
            [index for index in range(6) if ["badge", 0, "hat_trick"] in tags_of(result, index, "badge")],
            [highlights.HAT_TRICK_WINS - 1],
        )

    def test_a_counter_badge_repeats_after_a_broken_run_and_not_on_a_partial_one(self):
        self.assertEqual(
            self.counts([duel(0, 1)] * 3 + [duel(1, 0)] + [duel(0, 1)] * 3)["hat_trick"], 2
        )
        self.assertEqual(self.counts([duel(0, 1)] * 5)["hat_trick"], 1)

    def test_an_excused_dnf_in_a_field_of_two_never_repeats_no_dodge(self):
        excused = record([dnf(0), done(1, 1, 3000.0)])
        self.assertEqual(self.counts(solo_finishes(10) + [excused])["no_dodge"], 1)
        self.assertEqual(self.counts(solo_finishes(10) + [excused] + solo_finishes(10))["no_dodge"], 2)

    def test_a_second_entrance_race_on_one_day_counts_once_toward_entranced(self):
        records = [record([done(0, 1, 3000.0)], mode=1, day=day) for day in range(5)]
        records.append(record([done(0, 1, 3000.0)], mode=1, day=4))
        self.assertEqual(self.counts(records, modes=ENTRANCE_MODES)["entranced"], 1)

    def test_three_equal_finish_times_give_deja_vu_twice(self):
        self.assertEqual(self.counts(solo_finishes(3))["dejavu"], 2)

    def test_a_badge_that_is_not_repeatable_has_no_count(self):
        result = run([duel(0, 1)] * 20)["players"][0]
        self.assertIn("doubled", result["badges"])
        self.assertNotIn("doubled", result["badge_counts"])
        self.assertIn("hat_trick", result["badge_counts"])

    def test_a_repeatable_badge_given_by_hand_counts_once(self):
        records = [duel(0, 1, margin=1.0)] * 3
        result = run(records, granted={(0, "sniper"): 0})
        self.assertEqual(result["players"][0]["badges"]["sniper"], 0)
        self.assertEqual(result["players"][0]["badge_counts"]["sniper"], 1)

    def test_badger_and_holders_count_a_repeated_badge_once(self):
        records = [duel(0, 1, margin=1.0)] * 3
        result = run(records)
        distinct = len(result["players"][0]["badges"])
        self.assertGreater(result["players"][0]["badge_counts"]["sniper"], 1)
        self.assertEqual(result["diagnostics"]["badge_holders"]["sniper"], 1)
        for target, expected in ((distinct, True), (distinct + 1, False)):
            with self.subTest(target=target):
                table = tuple(
                    badge._replace(target=target) if badge.id == "badger" else badge
                    for badge in highlights.BADGES
                )
                with mock.patch.object(highlights, "BADGES", table):
                    badges = run(records)["players"][0]["badges"]
                self.assertEqual("badger" in badges, expected)

    def test_repeatable_badges(self):
        self.assertEqual(
            {badge.id for badge in highlights.BADGES if badge.repeatable},
            {
                "sniper",
                "sniped",
                "retime",
                "palindrome",
                "dejavu",
                "god_route",
                "big_routing",
                "upsetti",
                "big_brain",
                "big_game_hunter",
                "jet_seed",
                "jet_lag",
                "grocery_stick",
                "lanterne_rouge",
                "touched_grass",
                "step_letter",
                "rettel_pets",
                "hat_trick",
                "hummers",
                "ok_dude_lucksack",
                "on_the_ped",
                "ped_regular",
                "bridesmaid",
                "no_dodge",
                "more_no_dodge",
                "nice",
                "entranced",
                "entranced_weeks",
                "yap",
            },
        )

    def test_badge_table_order(self):
        ids = [badge["id"] for badge in run([])["badges"]]
        self.assertEqual(
            ids,
            [
                "first_blood",
                "hat_trick",
                "hummers",
                "ok_dude_lucksack",
                "doubled",
                "quarter_pounder",
                "full_pounder",
                "on_the_ped",
                "ped_regular",
                "bridesmaid",
                "no_dodge",
                "more_no_dodge",
                "nice",
                "centurian_v",
                "blaze_it",
                "over_174",
                "omnivore",
                "apex_predator",
                "connoisseur",
                "rival",
                "sniper",
                "sniped",
                "retime",
                "palindrome",
                "dejavu",
                "god_route",
                "big_routing",
                "upsetti",
                "big_brain",
                "big_game_hunter",
                "glitched",
                "glitched_10",
                "glitched_30",
                "glitched_100",
                "the_upside_down",
                "mirror_universe",
                "keys",
                "locksmith",
                "simpler_times",
                "simpler_life",
                "had_fun",
                "kept_having_fun",
                "jet_seed",
                "jet_lag",
                "driving_lesson",
                "cruisin",
                "entrance",
                "entranced",
                "entranced_weeks",
                "what",
                "i_like_it_here",
                "bustin",
                "both_ends",
                "grocery_stick",
                "lanterne_rouge",
                "rando_sicko",
                "touched_grass",
                "yap",
                "step_letter",
                "rettel_pets",
                "pandamonium",
                "badger",
            ],
        )

    def test_badge_ids_are_unique_snake_case(self):
        ids = [badge.id for badge in highlights.BADGES]
        self.assertEqual(len(ids), len(set(ids)))
        for badge_id in ids:
            self.assertRegex(badge_id, r"^[a-z][a-z0-9]*(_[a-z0-9]+)*$")

    def test_each_badge_has_exactly_one_rule(self):
        for badge in highlights.BADGES:
            with self.subTest(badge=badge.id):
                self.assertNotEqual(badge.progress is None, badge.earned is None)

    def test_badge_definitions_carry_image_paths(self):
        definition = next(d for d in run([])["badges"] if d["id"] == "hat_trick")
        self.assertEqual(definition["image"], "assets/badges/hat_trick.webp")
        self.assertEqual(definition["still"], "assets/badges/hat_trick-still.webp")

    def test_badge_unlocked_once(self):
        # A different time in the second race keeps Déjà Vu out of it.
        result = run([duel(0, 1, margin=1.0), duel(0, 1, first_seconds=3100.0, margin=1.0)])
        self.assertEqual(result["players"][0]["badges"]["sniper"], 0)
        self.assertEqual(tags_of(result, 1, "badge"), [])

    def test_win_totals_count_wins_not_streaks(self):
        # Every win is followed by a loss, so no win streak ever passes 1.
        records = [race for _ in range(50) for race in (duel(0, 1), duel(1, 0))]
        badges = self.badges(records)
        self.assertEqual(badges["doubled"], 18)
        self.assertEqual(badges["quarter_pounder"], 48)
        self.assertEqual(badges["full_pounder"], 98)
        self.assertNotIn("hat_trick", badges)
        short = run(records[:-2])["players"][0]
        self.assertNotIn("full_pounder", short["badges"])
        self.assertEqual(short["progress"]["full_pounder"], 49)

    def test_doubled_needs_ten_wins(self):
        self.assertNotIn("doubled", self.badges([duel(0, 1)] * 9))
        self.assertEqual(self.badges([duel(0, 1)] * 10)["doubled"], 9)

    def bronze_race(self, place=3):
        """A field of six where player 0 finishes at `place`: 3rd is bronze, 4th is not."""
        return record([done(1, 1, 3000.0), done(0, place, 3200.0)], n=6)

    def test_podium_streak_badges(self):
        third = self.bronze_race()
        self.assertNotIn("on_the_ped", self.badges([third] * 4))
        self.assertEqual(self.badges([third] * 5)["on_the_ped"], 4)
        self.assertNotIn("ped_regular", self.badges([third] * 9))
        self.assertEqual(self.badges([third] * 10)["ped_regular"], 9)

    def test_podium_streak_badges_end_on_a_fourth_place(self):
        third = self.bronze_race()
        fourth = self.bronze_race(place=4)
        result = run([third] * 4 + [fourth] + [third])["players"][0]
        self.assertNotIn("on_the_ped", result["badges"])
        self.assertEqual(result["progress"]["on_the_ped"], 1)

    def test_streak_badge_progress_is_the_current_run(self):
        third = self.bronze_race()
        fourth = self.bronze_race(place=4)
        progress = run([third] * 4 + [fourth] + [third] * 2)["players"][0]["progress"]
        self.assertEqual((progress["on_the_ped"], progress["ped_regular"]), (2, 2))
        broken = run([third] * 4 + [fourth])["players"][0]["progress"]
        self.assertEqual((broken["on_the_ped"], broken["ped_regular"]), (0, 0))

    def test_bridesmaid_needs_three_second_places_in_a_row(self):
        self.assertNotIn("bridesmaid", self.badges([duel(1, 0)] * 2))
        self.assertEqual(self.badges([duel(1, 0)] * 3)["bridesmaid"], 2)

    def test_bridesmaid_run_ends_on_a_dnf_even_in_a_field_of_two(self):
        lost = record([done(1, 1, 3000.0), dnf(0)])
        result = run([duel(1, 0), duel(1, 0), lost, duel(1, 0)])["players"][0]
        self.assertNotIn("bridesmaid", result["badges"])
        self.assertEqual(result["progress"]["bridesmaid"], 1)

    def test_connoisseur_counts_distinct_presets_finished(self):
        presets = [{"m": 0, "n": f"Preset {i}"} for i in range(20)]
        records = [record([done(0, 1, 3000.0 + i)], day=i, preset=i) for i in range(20)]
        self.assertEqual(self.badges(records, presets=presets)["connoisseur"], 19)
        repeat = records[:19] + [record([done(0, 1, 2000.0)], day=19, preset=0)]
        short = run(repeat, presets=presets)["players"][0]
        self.assertNotIn("connoisseur", short["badges"])
        self.assertEqual(short["progress"]["connoisseur"], 19)

    def test_connoisseur_ignores_a_dnf(self):
        presets = [{"m": 0, "n": f"Preset {i}"} for i in range(20)]
        records = [record([done(0, 1, 3000.0 + i)], day=i, preset=i) for i in range(19)]
        records.append(record([dnf(0), done(1, 1, 3000.0)], day=19, preset=19))
        self.assertNotIn("connoisseur", self.badges(records, presets=presets))

    def test_mode_and_preset_badges_publish_what_they_count(self):
        presets = [{"m": 0, "n": "Preset 0"}, {"m": 1, "n": "Preset 1"}, {"m": 2, "n": "Preset 2"}]
        records = [
            duel(0, 1, mode=0, preset=0),
            duel(1, 0, mode=1, preset=1, day=1),
            record([dnf(0), done(1, 1, 3000.0)], mode=2, preset=2, day=2),
        ]
        result = run(records, mode_count=3, presets=presets)
        kinds = {b["id"]: b["item_kind"] for b in result["badges"] if b["item_kind"] is not None}
        self.assertEqual(kinds, {"omnivore": "mode", "apex_predator": "mode", "connoisseur": "preset"})
        self.assertEqual(
            result["players"][0]["badge_items"],
            {"omnivore": [0, 1], "apex_predator": [0], "connoisseur": [0, 1]},
        )

    def test_rival_needs_twenty_wins_over_one_opponent(self):
        self.assertNotIn("rival", self.badges([duel(0, 1)] * 19))
        self.assertEqual(self.badges([duel(0, 1)] * 20)["rival"], 19)

    def test_rival_counts_a_finish_over_a_dnf(self):
        beat_dnf = record([done(0, 1, 3000.0), dnf(1)])
        self.assertEqual(self.badges([beat_dnf] * 20)["rival"], 19)

    def test_rival_does_not_add_up_different_opponents(self):
        records = [duel(0, 1)] * 10 + [duel(0, 2)] * 10
        result = run(records)["players"][0]
        self.assertNotIn("rival", result["badges"])
        self.assertEqual(result["progress"]["rival"], 10)

    def test_dejavu_needs_the_same_whole_second_twice(self):
        same = [record([done(0, 1, 3000.0)], day=0), record([done(0, 1, 3000.4)], day=1)]
        self.assertEqual(self.badges(same)["dejavu"], 1)
        apart = [record([done(0, 1, 3000.0)], day=0), record([done(0, 1, 3001.0)], day=1)]
        self.assertNotIn("dejavu", self.badges(apart))

    def test_dejavu_counts_across_modes(self):
        records = [record([done(0, 1, 3000.0)], mode=0), record([done(0, 1, 3000.0)], mode=1)]
        self.assertEqual(self.badges(records)["dejavu"], 1)

    def test_lanterne_rouge_is_last_of_a_full_field_of_ten(self):
        ten = record([done(p, p + 1, 3000.0 + p) for p in range(10)])
        result = run([ten])
        self.assertEqual(result["players"][9]["badges"]["lanterne_rouge"], 0)
        for player in range(9):
            self.assertNotIn("lanterne_rouge", result["players"][player]["badges"])

    def test_lanterne_rouge_needs_ten_entrants_who_all_finished(self):
        nine = record([done(p, p + 1, 3000.0 + p) for p in range(9)])
        with_dnf = record([done(p, p + 1, 3000.0 + p) for p in range(10)] + [dnf(10)])
        anonymous = record([done(p, p + 1, 3000.0 + p) for p in range(10)], n=11)
        for race in (nine, with_dnf, anonymous):
            result = run([race])
            for player in range(11):
                self.assertNotIn("lanterne_rouge", result["players"][player]["badges"])

    def test_keys_simple_and_fun_tiers_count_finishes_in_their_mode(self):
        cases = (
            (KEYS_MODES, "keys", "locksmith", highlights.KEYS_TIERS),
            (SIMPLE_MODES, "simpler_times", "simpler_life", highlights.SIMPLE_TIERS),
            (FUN_MODES, "had_fun", "kept_having_fun", highlights.FUN_TIERS),
        )
        for modes, low, high, (low_target, high_target) in cases:
            with self.subTest(mode=modes[1]):
                finishes = [
                    record([done(0, 1, 3000.0 + day)], mode=1, day=day)
                    for day in range(high_target)
                ]
                # A DNF in the mode and finishes elsewhere don't count.
                records = [record([dnf(0), done(1, 1, 3000.0)], mode=1)] + solo_finishes(3)
                badges = self.badges(records + finishes, modes=modes)
                self.assertEqual(badges[low], 4 + low_target - 1)
                self.assertEqual(badges[high], 4 + high_target - 1)
                short = run(records + finishes[:-1], modes=modes)["players"][0]
                self.assertNotIn(high, short["badges"])
                self.assertEqual(short["progress"][high], high_target - 1)


class UpsetTests(unittest.TestCase):
    def upset_race(self, finishers=(1, 0, 2), day=5):
        return record(
            [done(p, place + 1, 3000.0 + 100 * place) for place, p in enumerate(finishers)],
            day=day,
        )

    def test_low_chance_win_over_the_favourite_is_an_upset(self):
        records = warmup([0, 1, 2], 5) + [self.upset_race()]
        result = run(records, means={0: 2.0})
        self.assertEqual(tags_of(result, 5, "upset"), [["upset", 1, 0, 11.9]])
        self.assertEqual(result["diagnostics"]["upset_share"], round(1 / 6, 4))

    def test_chance_above_threshold_is_not_an_upset(self):
        records = warmup([0, 1, 2], 5) + [self.upset_race()]
        result = run(records, means={0: 1.0})
        self.assertEqual(tags_of(result, 5, "upset"), [])

    def test_favourite_winning_is_not_an_upset(self):
        records = warmup([0, 1, 2], 5) + [self.upset_race((0, 1, 2))]
        self.assertEqual(tags_of(run(records, means={0: 2.0}), 5, "upset"), [])

    def test_provisional_favourite_suppresses_the_upset(self):
        records = warmup([0, 1, 2], 4) + warmup([1, 2], 1) + [self.upset_race(day=6)]
        # Racer 0 has 4 finishes (provisional); racers 1 and 2 are the candidates.
        result = run(records, means={0: 2.0})
        self.assertEqual(tags_of(result, 5, "upset"), [])

    def test_provisional_favourite_is_skipped_for_the_next_best(self):
        records = warmup([0, 1, 2], 4) + warmup([1, 2], 1) + [self.upset_race((2, 0, 1), day=6)]
        result = run(records, means={0: 3.0, 1: 2.0})
        self.assertEqual(tags_of(result, 5, "upset"), [["upset", 2, 1, 11.9]])

    def test_needs_three_identified_entrants(self):
        records = warmup([0, 1], 5) + [duel(1, 0, day=5)]
        self.assertEqual(tags_of(run(records, means={0: 2.0}), 5, "upset"), [])

    def test_tag_order_within_a_race(self):
        records = warmup([0, 1, 2], 5)
        records.append(
            record(
                [done(1, 1, 2000.0), done(0, 2, 2001.0), done(2, 3, 3000.0)],
                day=5,
            )
        )
        result = run(records, means={0: 2.0})
        kinds = [tag[0] for tag in result["race_tags"][5]]
        self.assertEqual(kinds, ["record", "first_win", "upset", "photo", "pb", "pb", "pb", "badge", "badge"])
        order = highlights.TAG_KINDS
        self.assertEqual(order.index("preset_record"), order.index("record") + 1)
        self.assertEqual(order.index("season_record"), order.index("preset_record") + 1)
        self.assertEqual(order.index("preset_pb"), order.index("pb") + 1)
        self.assertIn("preset_record", result["diagnostics"]["tag_counts"])
        self.assertIn("season_record", result["diagnostics"]["tag_counts"])
        self.assertIn("preset_pb", result["diagnostics"]["tag_counts"])


class PresetTests(unittest.TestCase):
    presets = ({"m": 0, "n": "Easy"}, {"m": 0, "n": "Hard"})

    def races(self):
        records = []
        for i in range(8):
            records.append(
                record(
                    [done(0, 1, 1000.0 + i), done(1, 2, 2000.0 + i), dnf(2)],
                    preset=0,
                    day=i,
                )
            )
            records.append(
                record(
                    [done(0, 1, 3000.0 + i), done(1, 2, 3500.0 + i), dnf(2), dnf(3)],
                    preset=1,
                    day=i,
                    n=5,
                )
            )
        return records

    def test_preset_stats(self):
        stats = run(self.races(), presets=self.presets)["preset_stats"]
        self.assertEqual(stats[0]["races"], 8)
        self.assertEqual(
            set(stats[0]),
            {"races", "dnf_rate", "median_seconds", "median_win_seconds", "mean_field", "best"},
        )
        self.assertEqual(stats[0]["dnf_rate"], round(8 / 24, 4))
        self.assertEqual(stats[0]["median_win_seconds"], 1004)
        self.assertEqual(stats[0]["mean_field"], 3.0)
        self.assertEqual(stats[0]["best"], [0, 1000, 0])
        self.assertEqual(stats[1]["dnf_rate"], 0.5)
        self.assertEqual(stats[1]["mean_field"], 5.0)
        self.assertEqual(stats[0]["median_seconds"], 1504)

    def test_hardest_preset_has_the_highest_dnf_rate(self):
        self.assertEqual(run(self.races(), presets=self.presets)["hardest_preset"], 1)

    def test_hardest_preset_needs_eight_races(self):
        records = [r for r in self.races() if r["p"] == 0] + [r for r in self.races() if r["p"] == 1][:7]
        self.assertEqual(run(records, presets=self.presets)["hardest_preset"], 0)

    def test_no_hardest_preset_without_enough_races(self):
        self.assertIsNone(run(self.races()[:4], presets=self.presets)["hardest_preset"])

    def test_races_without_preset_are_ignored(self):
        stats = run([duel(0, 1)], presets=self.presets)["preset_stats"]
        self.assertEqual(stats[0]["races"], 0)
        self.assertIsNone(stats[0]["median_seconds"])
        self.assertIsNone(stats[0]["best"])


class RecordBoardTests(unittest.TestCase):
    def test_photo_board_is_smallest_margin_first(self):
        records = [duel(0, 1, margin=3.0), duel(2, 3, margin=0.5), duel(4, 5, margin=9.0)]
        self.assertEqual(
            run(records)["records"]["photo"], [[1, 2, 3, 0.5], [0, 0, 1, 3.0]]
        )

    def test_blowout_board_is_largest_margin_first(self):
        field = highlights.BLOWOUT_MIN_FIELD
        records = [
            duel(0, 1, margin=3.0, n=field),
            duel(2, 3, margin=900.0, n=field),
            duel(4, 5, margin=90.0, n=field),
        ]
        self.assertEqual(
            run(records)["records"]["blowouts"],
            [[1, 2, 3, 900], [2, 4, 5, 90], [0, 0, 1, 3]],
        )

    def test_blowout_board_skips_fields_under_five(self):
        field = highlights.BLOWOUT_MIN_FIELD
        records = [duel(0, 1, margin=5000.0, n=field - 1), duel(2, 3, margin=60.0, n=field)]
        self.assertEqual(run(records)["records"]["blowouts"], [[1, 2, 3, 60]])

    def test_boards_are_capped_at_ten(self):
        records = [
            duel(0, 1, margin=1.0 + i / 10, n=highlights.BLOWOUT_MIN_FIELD) for i in range(15)
        ]
        result = run(records)["records"]
        self.assertEqual(len(result["photo"]), 10)
        self.assertEqual(len(result["blowouts"]), 10)

    def test_most_races_board(self):
        records = [duel(0, 1), duel(0, 2), duel(0, 1)]
        self.assertEqual(run(records)["records"]["most_races"], [[0, 3], [1, 2], [2, 1]])

    def test_rivals_board_counts_shared_races(self):
        trio = record([done(2, 1, 3600.0), done(1, 2, 3700.0), dnf(0)])
        records = [duel(0, 1), duel(1, 0), duel(0, 2), trio]
        self.assertEqual(
            run(records)["records"]["rivals"], [[0, 1, 3], [0, 2, 2], [1, 2, 1]]
        )


class SeasonBoardTests(unittest.TestCase):
    def boards(self, records, seasons):
        return run(records, seasons=seasons)["records"]["seasons"]

    def test_without_seasons_there_are_no_season_boards(self):
        self.assertEqual(run([duel(0, 1)])["records"]["seasons"], {})

    def test_season_keys_are_the_seasons_with_races(self):
        records = [duel(0, 1), duel(0, 1), duel(0, 1)]
        self.assertEqual(sorted(self.boards(records, [None, 2, 4])), ["2", "4"])

    def test_boards_count_only_the_seasons_races(self):
        records = [duel(0, 1, margin=3.0), duel(2, 3, margin=0.5), duel(4, 5, margin=9.0)]
        boards = self.boards(records, [1, 2, 2])
        self.assertEqual(boards["1"]["photo"], [[0, 0, 1, 3.0]])
        self.assertEqual(boards["2"]["photo"], [[1, 2, 3, 0.5]])

    def test_blowout_and_big_field_boards_split_by_season(self):
        field = highlights.BIG_FIELD_SIZE
        records = [
            duel(0, 1, margin=900.0, n=field),
            duel(2, 3, margin=60.0, n=field),
        ]
        boards = self.boards(records, [1, 2])
        self.assertEqual(boards["1"]["blowouts"], [[0, 0, 1, 900]])
        self.assertEqual(boards["2"]["blowouts"], [[1, 2, 3, 60]])
        self.assertEqual(boards["1"]["big_field"], [[0, 0, field]])
        self.assertEqual(boards["2"]["big_field"], [[1, 2, field]])

    def test_most_races_and_rivals_count_per_season(self):
        records = [duel(0, 1), duel(0, 2), duel(0, 1), duel(0, 1)]
        boards = self.boards(records, [1, 1, 2, 2])
        self.assertEqual(boards["1"]["most_races"], [[0, 2], [1, 1], [2, 1]])
        self.assertEqual(boards["2"]["most_races"], [[0, 2], [1, 2]])
        self.assertEqual(boards["1"]["rivals"], [[0, 1, 1], [0, 2, 1]])
        self.assertEqual(boards["2"]["rivals"], [[0, 1, 2]])

    def test_a_race_without_a_season_counts_only_all_time(self):
        records = [duel(0, 1), duel(0, 1)]
        result = run(records, seasons=[None, 1])["records"]
        self.assertEqual(result["most_races"], [[0, 2], [1, 2]])
        self.assertEqual(result["seasons"]["1"]["most_races"], [[0, 1], [1, 1]])
        self.assertEqual(result["seasons"]["1"]["rivals"], [[0, 1, 1]])

    def test_a_win_streak_is_cut_at_a_season_boundary(self):
        records = [duel(0, 1, day=day) for day in range(4)]
        result = run(records, seasons=[1, 1, 2, 2])["records"]
        self.assertEqual(result["streaks"]["win"]["best"][0], [0, 4, 0, 3])
        seasons = result["seasons"]
        self.assertEqual(seasons["1"]["streaks"]["win"]["best"], [[0, 2, 0, 1]])
        self.assertEqual(seasons["2"]["streaks"]["win"]["best"], [[0, 2, 2, 3]])

    def test_podium_and_finish_streaks_are_per_season(self):
        records = [duel(0, 1, day=day) for day in range(3)]
        seasons = self.boards(records, [1, 2, 2])
        self.assertEqual(seasons["1"]["streaks"]["finish"]["best"], [[0, 1, 0, 0], [1, 1, 0, 0]])
        self.assertEqual(seasons["2"]["streaks"]["podium"]["best"], [[0, 2, 1, 2]])

    def test_an_excused_dnf_leaves_the_season_finish_run_alone(self):
        records = [
            duel(0, 1, day=0),
            record([done(0, 1, 3000.0), dnf(1)], day=1),
            duel(0, 1, day=2),
        ]
        finish = self.boards(records, [1, 1, 1])["1"]["streaks"]["finish"]["best"]
        self.assertEqual(finish, [[0, 3, 0, 2], [1, 2, 0, 2]])

    def test_daily_streaks_are_counted_per_season(self):
        # One calendar day, 2026-03-02, ends season 1 and opens season 2.
        records = [duel(0, 1, day=0), duel(0, 1, day=1), duel(0, 1, day=1), duel(0, 1, day=2)]
        result = run(records, seasons=[1, 1, 2, 2])["records"]
        self.assertEqual(result["streaks"]["daily"]["best"][0], [0, 3, "2026-03-01", "2026-03-03"])
        seasons = result["seasons"]
        self.assertEqual(seasons["1"]["streaks"]["daily"]["best"][0], [0, 2, "2026-03-01", "2026-03-02"])
        self.assertEqual(seasons["2"]["streaks"]["daily"]["best"][0], [0, 2, "2026-03-02", "2026-03-03"])

    def test_all_time_boards_ignore_the_seasons(self):
        records = [
            duel(0, 1, margin=2.0),
            duel(0, 2, day=1),
            duel(0, 1, day=3),
            record([done(2, 1, 3000.0), dnf(0)], day=4),
        ]
        plain = run(records)
        seasoned = run(records, seasons=[None, 1, 1, 2])
        for key in ("modes", "presets", "photo", "blowouts", "big_field", "most_races",
                    "rivals", "streaks"):
            self.assertEqual(plain["records"][key], seasoned["records"][key], key)
        self.assertEqual(plain["facts"], seasoned["facts"])
        self.assertEqual(plain["players"], seasoned["players"])


class OutputTests(unittest.TestCase):
    def test_empty_input(self):
        result = run([])
        self.assertEqual(result["race_tags"], [])
        self.assertEqual(result["facts"], [])
        self.assertEqual(result["diagnostics"]["racer_count"], 0)
        self.assertEqual(result["diagnostics"]["upset_share"], 0.0)

    def test_race_tags_align_with_records_and_players_with_player_list(self):
        result = run([duel(0, 1), duel(2, 3)])
        self.assertEqual(len(result["race_tags"]), 2)
        self.assertEqual(len(result["players"]), 40)
        self.assertEqual(result["players"][39]["streaks"]["daily"], {"current": None})

    def test_diagnostics_count_tags_and_badge_holders(self):
        result = run([duel(0, 1, margin=1.0)])
        diagnostics = result["diagnostics"]
        self.assertEqual(diagnostics["tag_counts"]["photo"], 1)
        self.assertEqual(diagnostics["tag_counts"]["first_win"], 1)
        self.assertEqual(diagnostics["badge_holders"]["sniper"], 1)
        self.assertEqual(diagnostics["badge_holders"]["sniped"], 1)
        self.assertEqual(diagnostics["badge_holders"]["first_blood"], 1)
        self.assertEqual(diagnostics["racer_count"], 2)

    def test_facts_are_deterministic_sentences_with_numbers(self):
        records = [duel(0, 1, margin=0.5, day=i, first_seconds=5001.0) for i in range(3)]
        first = run(records)["facts"]
        self.assertEqual(first, run(records)["facts"])
        self.assertGreaterEqual(len(first), 8)
        for fact in first:
            self.assertEqual(len(fact), 3, fact)
            self.assertTrue(all(isinstance(part, str) for part in fact), fact)
            self.assertTrue(any(char.isdigit() for char in fact[1]), fact)
            self.assertTrue("".join(fact).endswith("."), fact)
        sentences = ["".join(fact) for fact in first]
        self.assertIn("The closest photo finish was 0.50 seconds, with P0 edging out P1.", sentences)
        self.assertIn("The Mode0 record is 1:23:21, held by P0.", sentences)
        self.assertIn("P0 raced on 3 days in a row, from Mar 1, 2026 to Mar 3, 2026.", sentences)
        self.assertIn("3 finish times read the same both ways, like 1:23:21.", sentences)
        photo = next(fact for fact in first if fact[0].startswith("The closest photo"))
        self.assertEqual(photo[1], "0.50")

    def test_a_name_with_digits_leaves_the_headline_alone(self):
        records = [duel(0, 1, day=i) for i in range(3)]
        facts = run(records, names={0: "Steinchen89"})["facts"]
        self.assertIn(["Steinchen89 and P1 have shared ", "3", " races."], facts)

    def test_unknown_mode_is_left_out_of_mode_facts(self):
        records = [duel(0, 1, mode=1, day=i) for i in range(3)]
        result = run(records, modes=["mode0", highlights.UNKNOWN_MODE])
        sentences = ["".join(fact) for fact in result["facts"]]
        self.assertFalse(any("record is" in sentence for sentence in sentences))
        self.assertFalse(any("Unknown" in sentence for sentence in sentences))

    def test_mode_label_capitalises_and_spaces_the_raw_id(self):
        self.assertEqual(highlights.mode_label("entrance"), "Entrance")
        self.assertEqual(highlights.mode_label("ladder_x"), "Ladder x")

    def test_blowout_fact_uses_the_biggest_winning_margin(self):
        race = record(
            [done(0, 1, 3000.0), done(1, 2, 5500.0), dnf(2), dnf(3), dnf(4)]
        )
        facts = run([race])["facts"]
        self.assertIn(
            ["P0 beat P1 by ", "0:41:40", ", the biggest winning margin yet."], facts
        )

    def test_win_streak_fact(self):
        facts = run([duel(0, 1, day=i) for i in range(3)])["facts"]
        self.assertIn(["P0 won ", "3", " races in a row."], facts)

    def test_win_podium_and_finish_streak_facts_need_a_run_of_two(self):
        one = run([duel(0, 1, day=0)])["facts"]
        two = run([duel(0, 1, day=0), duel(0, 1, day=1)])["facts"]
        for before in ("P0 won ", "P0 finished on the podium ", "P0 finished "):
            with self.subTest(before=before):
                self.assertNotIn([before, "1", " race in a row."], one)
                self.assertIn([before, "2", " races in a row."], two)

    def test_comeback_fact_needs_a_long_enough_break(self):
        long_break = run([duel(0, 1, day=0), duel(0, 1, day=40)])["facts"]
        self.assertIn(["P0 came back after ", "40", " days away."], long_break)
        days = highlights.TOUCHED_GRASS_DAYS - 1
        short_break = run([duel(0, 1, day=0), duel(0, 1, day=days)])["facts"]
        self.assertFalse(any(fact[2].endswith(" days away.") for fact in short_break))

    def test_busiest_weekday_fact(self):
        # 2026-03-01 is a Sunday, so day 6 is a Saturday.
        records = [duel(0, 1, day=6), duel(0, 1, day=6), duel(0, 1, day=0)]
        facts = run(records)["facts"]
        self.assertIn(["Saturday is the busiest day of the week, with ", "2", " races."], facts)

    def test_biggest_upset_fact(self):
        records = warmup([0, 1, 2], 5) + [UpsetTests().upset_race()]
        facts = run(records, means={0: 2.0})["facts"]
        self.assertIn(
            ["P1 had a ", "11.9%", " win chance against P0 and won, the biggest upset yet."],
            facts,
        )


def claim_inputs(count, stats=None, badges=None):
    """Zeroed racer stats, with overrides, for `count` racers; badges maps racer to badge ids."""
    states = {index: highlights._Player() for index in range(count)}
    holders = {badge.id: 0 for badge in highlights.BADGES}
    for index, ids in (badges or {}).items():
        states[index].badges = {badge_id: 0 for badge_id in ids}
        for badge_id in ids:
            holders[badge_id] += 1
    table = {kind: {index: 0 for index in states} for kind in highlights.CLAIM_KINDS}
    for kind, values in (stats or {}).items():
        table[kind].update(values)
    return table, states, holders


class ClaimTests(unittest.TestCase):
    def claims(self, count, stats=None, badges=None):
        return highlights._claims(*claim_inputs(count, stats, badges))

    def test_rarest_badge_wins_when_it_has_the_lowest_count(self):
        badges = {0: ["first_blood", "sniper"], 1: ["first_blood"], 2: ["first_blood"]}
        stats = {"wins": {0: 5, 1: 5, 2: 5}}
        self.assertEqual(self.claims(40, stats, badges)[0], ["badge", "sniper", 1])

    def test_a_stat_ranks_ahead_of_a_badge_on_equal_counts(self):
        stats = {"wins": {0: 3}}
        self.assertEqual(self.claims(20, stats, {0: ["sniper"]})[0], ["wins", 3, 1])

    def test_stat_count_is_the_racers_at_or_above_the_value(self):
        stats = {"wins": {0: 9, 1: 7, 2: 7, 3: 3}}
        claims = self.claims(40, stats)
        self.assertEqual(claims[0], ["wins", 9, 1])
        self.assertEqual(claims[1], ["wins", 7, 3])
        self.assertEqual(claims[2], ["wins", 7, 3])
        self.assertEqual(claims[3], ["wins", 3, 4])

    def test_no_claim_above_ten_percent_of_racers(self):
        two = {"wins": {0: 5, 1: 5}}
        three = {"wins": {0: 5, 1: 5, 2: 5}}
        self.assertEqual(self.claims(20, two)[0], ["wins", 5, 2])
        self.assertIsNone(self.claims(20, three)[0])
        self.assertIsNone(self.claims(20, {}, {0: ["first_blood"], **{i: ["first_blood"] for i in range(1, 5)}})[0])

    def test_values_below_two_never_claim(self):
        self.assertIsNone(self.claims(20, {"wins": {0: 1}})[0])

    def test_equal_counts_go_to_the_earlier_kind(self):
        stats = {"races": {0: 4}, "wins": {0: 3}, "night": {0: 9}}
        self.assertEqual(self.claims(20, stats)[0], ["wins", 3, 1])

    def test_a_racer_who_never_raced_has_no_claim(self):
        result = run([duel(0, 1)])
        self.assertIsNone(result["players"][5]["claim"])
        self.assertTrue(all("claim" in player for player in result["players"]))

    def test_a_claim_flows_into_the_players(self):
        # Forty identified racers, so one winner of two races is within the top ten percent.
        crowd = [done(p, p + 1, 3000.0 + 10 * p) for p in range(40)]
        result = run([record(crowd, day=0), record(crowd, day=1)])
        self.assertEqual(result["players"][0]["claim"], ["wins", 2, 1])

    def test_longest_break(self):
        self.assertEqual(highlights._longest_break([]), 0)
        self.assertEqual(highlights._longest_break(["2026-03-01"]), 0)
        dates = ["2026-03-01", "2026-03-03", "2026-03-04", "2026-04-10"]
        self.assertEqual(highlights._longest_break(dates), 37)

    def test_racer_stats_cover_every_claim_kind(self):
        records = [
            duel(0, 1, day=0, hour=2),
            duel(0, 1, day=1, hour=2, first_seconds=3000.0),
            duel(1, 2, day=9),
        ]
        with mock.patch.object(
            highlights, "_racer_stats", wraps=highlights._racer_stats
        ) as spy:
            run(records)
        stats = highlights._racer_stats(*spy.call_args.args)
        self.assertEqual(tuple(stats), highlights.CLAIM_KINDS)
        self.assertEqual(stats["wins"], {0: 2, 1: 1, 2: 0})
        self.assertEqual(stats["races"], {0: 2, 1: 3, 2: 1})
        self.assertEqual(stats["night"], {0: 2, 1: 2, 2: 0})
        self.assertEqual(stats["opponents"], {0: 1, 1: 2, 2: 1})
        # Both racers beat their own first time on day 1; P2 has only a baseline.
        self.assertEqual(stats["pbs"], {0: 1, 1: 1, 2: 0})
        self.assertEqual(stats["daily"], {0: 2, 1: 2, 2: 1})
        self.assertEqual(stats["comeback"], {0: 1, 1: 8, 2: 0})


    def test_format_duration(self):
        self.assertEqual(highlights.format_duration(5001), "1:23:21")
        self.assertEqual(highlights.format_duration(59.6), "0:01:00")


if __name__ == "__main__":
    unittest.main()
