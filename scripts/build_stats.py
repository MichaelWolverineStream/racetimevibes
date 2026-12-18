#!/usr/bin/env python3
"""Build the static dashboard dataset from the local race archive."""

from __future__ import annotations

import argparse
import bisect
import calendar
import math
import statistics
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

# Supports both `python3 scripts/build_stats.py` and `from scripts import build_stats`.
try:
    from scripts import (
        comment_stats,
        overrides,
        participant_stats,
        pokemon_avatars,
        race_archive,
        racer_bios,
        schedule_archive,
        season_ratings,
    )
except ImportError:
    import comment_stats
    import overrides
    import participant_stats
    import pokemon_avatars
    import race_archive
    import racer_bios
    import schedule_archive
    import season_ratings


DATA_DIR = Path(__file__).resolve().parents[1] / "site" / "data"
OUTPUT_PATH = DATA_DIR / "race-stats.json"
PARTICIPANTS_OUTPUT_PATH = DATA_DIR / "participants.json"
COMMENTS_OUTPUT_PATH = DATA_DIR / "comments.json"
SCHEMA_VERSION = 16
BAND_CODES = {None: 0, "quiet": 1, "normal": 2, "prime": 3}

# Re-exported from schedule_archive so callers/tests keep a single import point.
SCHEDULE_TIMEZONE_NAME = schedule_archive.SCHEDULE_TIMEZONE_NAME
SCHEDULE_TIMEZONE = schedule_archive.SCHEDULE_TIMEZONE
MODE_PATTERN = schedule_archive.MODE_PATTERN
PRESET_PATTERN = schedule_archive.PRESET_PATTERN
PRESET_URL_TAIL = schedule_archive.PRESET_URL_TAIL
PRESET_SLUG_TAIL = schedule_archive.PRESET_SLUG_TAIL
GRAB_BAG_PATTERN = schedule_archive.GRAB_BAG_PATTERN
EXCLUDED_MODES = schedule_archive.EXCLUDED_MODES
Classification = schedule_archive.Classification
extract_mode = schedule_archive.extract_mode
extract_preset = schedule_archive.extract_preset
normalize_preset = schedule_archive.normalize_preset
classify_race = schedule_archive.classify_race
classify_races = schedule_archive.classify_races
included_envelopes = schedule_archive.included_envelopes
included_race_contexts = schedule_archive.included_race_contexts

WEEKDAY_LABELS = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)
MONTH_LABELS = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)
# A weekday-hour gets a band only with at least this many scheduled races.
# Must match BAND_MIN_SCHEDULED in site/app.js and the heatmap legend in site/index.html.
BAND_MIN_SCHEDULED = 5
# A scheduled race has a real field with at least this many racers, the smallest field
# that awards gold and silver (highlights.MEDAL_TIERS).
# Must match REAL_FIELD_MIN in site/app.js and the 05 panel's text in site/index.html.
REAL_FIELD_MIN = 4
# A season week is this many season days, counted from the start of the season's span.
SEASON_WEEK_DAYS = 7
# A newcomer is retained by racing on a later date within this many days of their first.
# Must match NEWCOMER_WINDOW_DAYS in site/app.js.
NEWCOMER_WINDOW_DAYS = 28
NEWCOMER_KEYS = ("newcomer_count", "newcomer_matured_count", "newcomer_retained_count")

JsonObject = dict[str, Any]


class DataError(RuntimeError):
    """Raised when archived data cannot produce a trustworthy aggregate."""


def slot_presets(
    joined: list[schedule_archive.JoinedSlot],
) -> dict[int, tuple[str, str | None]]:
    """Give every joined slot a (mode, preset), keyed by the slot's id.

    A started slot takes its race's. A slot that never started takes those of the
    nearest started slot with the same schedule mode id: the smaller gap between start
    times wins, the earlier slot on a tie. The schedule's names differ from the race
    presets and change over time ("Crosskeys [VT]" slots became races named "Crosskeys"
    until 2026-01-03 and "Crosskeys (VT)" after; "MMMM (Not Slow)" moved from mystery
    to fun), so a cancelled slot is named as its neighbours were. All joined slots
    are searched, not only the counted ones, so a name never depends on the
    counted-through cut. With no started sibling, the slot has its mode's category
    and its normalized schedule name.
    """
    started: dict[int, list[schedule_archive.JoinedSlot]] = defaultdict(list)
    for slot in joined:
        if slot.race is not None:
            started[slot.row["mode"]].append(slot)
    for slots in started.values():
        slots.sort(key=lambda slot: slot.started_at)
    times = {
        mode_id: [slot.started_at for slot in slots] for mode_id, slots in started.items()
    }

    presets: dict[int, tuple[str, str | None]] = {}
    for slot in joined:
        if slot.race is not None:
            presets[slot.row["id"]] = (slot.race["mode"], slot.race["preset"])
            continue
        siblings = started.get(slot.row["mode"])
        if not siblings:
            name = normalize_preset(slot.mode["name"]) if slot.mode else None
            presets[slot.row["id"]] = (slot.category or "unknown", name)
            continue
        sibling_times = times[slot.row["mode"]]
        after = bisect.bisect_left(sibling_times, slot.started_at)
        candidates = siblings[max(after - 1, 0) : after + 1]
        # min keeps the first of equal gaps, which is the earlier slot.
        nearest = min(candidates, key=lambda c: abs(c.started_at - slot.started_at))
        presets[slot.row["id"]] = (nearest.race["mode"], nearest.race["preset"])
    return presets


def _average(total: int, count: int) -> float | None:
    return total / count if count else None


def _quartiles(values: list[float]) -> tuple[float | None, float | None]:
    if not values:
        return None, None
    ordered = sorted(values)
    count = len(ordered)
    median = statistics.median(ordered)
    lower = ordered[: count // 2]
    upper = ordered[(count + 1) // 2 :]
    return (
        statistics.median(lower) if lower else median,
        statistics.median(upper) if upper else median,
    )


def _entry_summary(values: list[int]) -> JsonObject:
    count = len(values)
    total = sum(values)
    if not count:
        return {
            "race_count": 0,
            "entrant_total": 0,
            "average_racers": None,
            "median_racers": None,
            "ci95_low": None,
            "ci95_high": None,
        }
    mean = total / count
    median = statistics.median(values)
    if count > 1:
        margin = 1.96 * statistics.stdev(values) / math.sqrt(count)
        ci95_low = max(0.0, mean - margin)
        ci95_high = mean + margin
    else:
        ci95_low = None
        ci95_high = None
    return {
        "race_count": count,
        "entrant_total": total,
        "average_racers": mean,
        "median_racers": median,
        "ci95_low": ci95_low,
        "ci95_high": ci95_high,
    }


def _check_entrant_count(race: JsonObject, entrants_count: int) -> None:
    """Refuse a race whose entrants array disagrees with its entrant count."""
    entrants = race.get("entrants")
    race_name = race.get("name", "<unnamed>")
    if not isinstance(entrants, list):
        raise DataError(f"Race {race_name} is missing its entrants array")
    if len(entrants) != entrants_count:
        raise DataError(
            f"Race {race_name} reports {entrants_count} entrants but returned "
            f"{len(entrants)} entrant records"
        )


def _date_range(started_at_values: list[datetime]) -> JsonObject | None:
    if not started_at_values:
        return None
    return {
        "start": race_archive.format_timestamp(min(started_at_values), seconds=False),
        "end": race_archive.format_timestamp(max(started_at_values), seconds=False),
    }


def _slot_weekday_hourly(slots: list[JsonObject]) -> list[list[Any]]:
    """Scheduled races per weekday and Eastern start hour as 168 positional tuples.

    Each tuple is `[scheduled_count, started_count, average_racers, band_code]` at index
    `weekday * 24 + hour`, where `band_code` maps `BAND_CODES` (0 unbanded, 1 quiet,
    2 normal, 3 prime). Quartiles are computed on unrounded averages before rounding to
    4 decimal places for serialization.
    """
    cells: dict[tuple[int, int], list[JsonObject]] = {
        (weekday, hour): [] for weekday in range(7) for hour in range(24)
    }
    for slot in slots:
        local = slot["local_started_at"]
        cells[(local.weekday(), local.hour)].append(slot)
    rows = []
    for items in cells.values():
        scheduled = len(items)
        started = sum(slot["started"] for slot in items)
        avg = _average(sum(slot["racers"] for slot in items), scheduled)
        rows.append((scheduled, started, avg))
    q1, q3 = _quartiles([avg for scheduled, _started, avg in rows if scheduled >= BAND_MIN_SCHEDULED])
    output: list[list[Any]] = []
    for scheduled, started, avg in rows:
        if scheduled < BAND_MIN_SCHEDULED:
            band = None
        elif avg >= q3:
            band = "prime"
        elif avg <= q1:
            band = "quiet"
        else:
            band = "normal"
        output.append([scheduled, started, None if avg is None else round(avg, 4), BAND_CODES[band]])
    return output


def _season_summary(
    records: list[JsonObject],
    slots: list[JsonObject],
    spans: list[schedule_archive.SeasonSpan],
    counted_through: datetime | None,
    newest_started_at: datetime,
    scheduled_days: dict[date, set[int]],
    joined_races: set[str],
) -> tuple[list[JsonObject], JsonObject]:
    """Return one row per season and the counts of races and slots that fall in none.

    Races are every included race; none is in a season break, so a race without a
    season started before the first season. Slots are the counted, unpulled ones. A
    season is complete once the next season has started within the counted schedule.
    Racers are the identified entrants, counted as distinct people.

    The per-day counts mirror the monthly ones: a scheduled day belongs to every season
    one of its slots falls in, and a race counts only on a scheduled day of its own
    season. A fired race is an included race a slot joined.
    """
    rows: dict[int, JsonObject] = {}

    def row(season: int) -> JsonObject:
        return rows.setdefault(
            season,
            {
                "season": season,
                "is_complete": False,
                "scheduled_count": 0,
                "started_count": 0,
                "real_field_count": 0,
                "race_count": 0,
                "entrant_total": 0,
                "scheduled_day_count": 0,
                "scheduled_day_entrant_total": 0,
                "fired_race_count": 0,
                "fired_entrant_total": 0,
            },
        )

    races_without_season = 0
    season_records: dict[int, list[JsonObject]] = defaultdict(list)
    season_racers: dict[int, set[str]] = defaultdict(set)
    for record in records:
        season = schedule_archive.season_of(record["started_at"], spans)
        if season is None:
            races_without_season += 1
            continue
        row(season)["race_count"] += 1
        row(season)["entrant_total"] += record["entrants_count"]
        if season in scheduled_days.get(record["local_started_at"].date(), ()):
            row(season)["scheduled_day_entrant_total"] += record["entrants_count"]
            if record["name"] in joined_races:
                row(season)["fired_race_count"] += 1
                row(season)["fired_entrant_total"] += record["entrants_count"]
        season_records[season].append(record)
        season_racers[season] |= record["racer_ids"]
    slots_without_season = 0
    for slot in slots:
        season = schedule_archive.season_of(slot["started_at"], spans)
        if season is None:
            slots_without_season += 1
            continue
        row(season)["scheduled_count"] += 1
        row(season)["started_count"] += slot["started"]
        row(season)["real_field_count"] += slot["racers"] >= REAL_FIELD_MIN

    # Only seasons with a race or a counted slot have a row; a scheduled day never makes one.
    for day_seasons in scheduled_days.values():
        for season in day_seasons & rows.keys():
            rows[season]["scheduled_day_count"] += 1

    span_of = {span.season: span for span in spans}
    next_start = {
        span.season: following.first_slot for span, following in zip(spans, spans[1:])
    }
    last_whole_day = _last_whole_day(counted_through)
    newcomers = _newcomers(records, spans, last_whole_day)
    for season, item in rows.items():
        following = next_start.get(season)
        item["is_complete"] = (
            counted_through is not None
            and following is not None
            and following <= counted_through
        )
        racers = season_racers[season]
        previous = season_racers.get(season - 1)
        item["racer_count"] = len(racers)
        item |= _season_weeks(season_records[season], span_of[season], newest_started_at)
        item["previous_racer_count"] = len(previous) if previous else None
        item["returning_count"] = len(previous & racers) if previous else None
        item |= {key: newcomers[season][key] for key in NEWCOMER_KEYS}
    return [rows[season] for season in sorted(rows)], {
        "races_without_season": races_without_season,
        "slots_without_season": slots_without_season,
    }


def _last_whole_day(counted_through: datetime | None) -> date | None:
    """Return the last Eastern date the counted schedule covers in full, or None."""
    if counted_through is None:
        return None
    return counted_through.astimezone(SCHEDULE_TIMEZONE).date() - timedelta(days=1)


def _eastern_wall_clock(moment: datetime) -> datetime:
    """Return the naive Eastern wall-clock time of a moment, so a day is always 24 hours."""
    return moment.astimezone(SCHEDULE_TIMEZONE).replace(tzinfo=None)


def _season_weeks(
    records: list[JsonObject],
    span: schedule_archive.SeasonSpan,
    cutoff: datetime | None,
) -> JsonObject:
    """Summarize the distinct racers of each season week of one season.

    A season day is one Eastern wall-clock day counted from the start of the season's
    span (JOIN_EARLY before its first slot), and a season week is SEASON_WEEK_DAYS of
    them. The season's days counted are the season days that ended by the cutoff, the
    newest included race's start, up to the season day that holds the span's end.
    Every week counts toward the racer-week total, a partial last week by the racers
    of its counted days. Only full weeks count toward the weekly range. A race outside
    the days counted counts toward no week.
    """
    origin = _eastern_wall_clock(span.first_slot - schedule_archive.JOIN_EARLY)

    def season_day(moment: datetime) -> int:
        return (_eastern_wall_clock(moment) - origin) // timedelta(days=1)

    day_count = 0
    if cutoff is not None:
        last_day = season_day(span.last_slot + schedule_archive.JOIN_LATE)
        day_count = max(0, min(season_day(cutoff), last_day + 1))
    full_week_count = day_count // SEASON_WEEK_DAYS
    week_count = -(-day_count // SEASON_WEEK_DAYS)

    weeks: list[set[str]] = [set() for _ in range(week_count)]
    for record in records:
        offset = season_day(record["local_started_at"])
        if 0 <= offset < day_count:
            weeks[offset // SEASON_WEEK_DAYS] |= record["racer_ids"]
    counts = [len(week) for week in weeks[:full_week_count]]
    return {
        "season_day_count": day_count,
        "racer_week_total": sum(len(week) for week in weeks),
        "full_week_count": full_week_count,
        "weekly_racers_min": min(counts) if counts else None,
        "weekly_racers_max": max(counts) if counts else None,
    }


def _newcomers(
    records: list[JsonObject],
    spans: list[schedule_archive.SeasonSpan],
    last_whole_day: date | None,
) -> dict[int, Counter[str]]:
    """Count each season's newcomers, and the matured and retained ones among them.

    A newcomer's first included race falls in the season; a racer who first raced
    before season 1 is no season's newcomer. A newcomer is matured once the
    NEWCOMER_WINDOW_DAYS days after their first race date end on or before the last
    whole day, and retained if they also raced on a later date within those days.
    """
    first_started_at: dict[str, datetime] = {}
    race_days: dict[str, set[date]] = defaultdict(set)
    for record in records:
        for racer in record["racer_ids"]:
            race_days[racer].add(record["local_started_at"].date())
            if racer not in first_started_at or record["started_at"] < first_started_at[racer]:
                first_started_at[racer] = record["started_at"]

    counts: dict[int, Counter[str]] = defaultdict(Counter)
    for racer, started_at in first_started_at.items():
        season = schedule_archive.season_of(started_at, spans)
        if season is None:
            continue
        counts[season]["newcomer_count"] += 1
        first_day = started_at.astimezone(SCHEDULE_TIMEZONE).date()
        window_end = first_day + timedelta(days=NEWCOMER_WINDOW_DAYS)
        if last_whole_day is None or window_end > last_whole_day:
            continue
        counts[season]["newcomer_matured_count"] += 1
        counts[season]["newcomer_retained_count"] += any(
            first_day < day <= window_end for day in race_days[racer]
        )
    return counts


def _scheduled_days(
    joined: list[schedule_archive.JoinedSlot],
    spans: list[schedule_archive.SeasonSpan],
    archive_start: date,
    archive_end: date,
) -> dict[date, set[int]]:
    """Return the archive's Eastern dates that hold a slot, pulled slots included.

    Each date maps to the seasons of its slots; a date whose slots fall in no season
    stays a scheduled day with an empty set.
    """
    days: dict[date, set[int]] = {}
    for slot in joined:
        day = slot.started_at.astimezone(SCHEDULE_TIMEZONE).date()
        if archive_start <= day <= archive_end:
            seasons = days.setdefault(day, set())
            season = schedule_archive.season_of(slot.started_at, spans)
            if season is not None:
                seasons.add(season)
    return days


def _schedule_counted_through(
    schedule: list[JsonObject], newest_started_at: datetime
) -> datetime | None:
    """Return the latest slot start the schedule panels count, or None when none can.

    That is the earlier of a day before the newest race, whose rooms may still be open,
    and the latest slot with a race id, which guards against a stale mirror.
    """
    created = [schedule_archive.slot_time(row) for row in schedule if row["raceId"] is not None]
    if not created:
        return None
    return min(newest_started_at - schedule_archive.SETTLE, max(created))


def quarter_period(local_started_at: date) -> JsonObject:
    year = local_started_at.year
    quarter = (local_started_at.month - 1) // 3 + 1
    start_month = 3 * quarter - 2
    end_month = 3 * quarter
    return {
        "id": f"{year}-Q{quarter}",
        "label": f"Q{quarter} {year}",
        "start": f"{year}-{start_month:02d}-01",
        "end": f"{year}-{end_month:02d}-{calendar.monthrange(year, end_month)[1]}",
    }


def month_period(day: date) -> JsonObject:
    year = day.year
    month = day.month
    return {
        "id": f"{year}-{month:02d}",
        "label": f"{MONTH_LABELS[month - 1]} {year}",
        "start": f"{year}-{month:02d}-01",
        "end": f"{year}-{month:02d}-{calendar.monthrange(year, month)[1]}",
        "quarter_id": quarter_period(day)["id"],
    }


def _monthly_turnout(
    records: list[JsonObject],
    archive_start: date,
    archive_end: date,
    scheduled_days: dict[date, set[int]],
    joined_races: set[str],
) -> list[JsonObject]:
    """Summarize each archive month's races, with entries and fired races per scheduled day.

    A fired race is a scheduled race that started: an included race a slot joined.
    """
    month_values: dict[str, list[int]] = defaultdict(list)
    scheduled_entries: Counter[str] = Counter()
    fired_races: Counter[str] = Counter()
    for record in records:
        local_date = record["local_started_at"].date()
        month_id = f"{local_date.year}-{local_date.month:02d}"
        month_values[month_id].append(record["entrants_count"])
        if local_date in scheduled_days:
            scheduled_entries[month_id] += record["entrants_count"]
            if record["name"] in joined_races:
                fired_races[month_id] += 1
    scheduled_day_counts = Counter(f"{day.year}-{day.month:02d}" for day in scheduled_days)

    monthly = []
    year, month = archive_start.year, archive_start.month
    while (year, month) <= (archive_end.year, archive_end.month):
        period = month_period(date(year, month, 1))
        month_start = date.fromisoformat(period["start"])
        month_end = date.fromisoformat(period["end"])
        scheduled_day_count = scheduled_day_counts[period["id"]]
        scheduled_day_entrant_total = scheduled_entries[period["id"]]
        fired_race_count = fired_races[period["id"]]
        monthly.append(
            period
            | {
                "is_complete": archive_start <= month_start
                and archive_end >= month_end,
                "scheduled_day_count": scheduled_day_count,
                "fired_race_count": fired_race_count,
                "scheduled_day_entrant_total": scheduled_day_entrant_total,
            }
            | _entry_summary(month_values[period["id"]])
            | {
                "fired_per_day": _average(fired_race_count, scheduled_day_count),
                "entries_per_day": _average(
                    scheduled_day_entrant_total, scheduled_day_count
                )
            }
        )
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return monthly


def _period_coverage(
    period: JsonObject,
    records: list[JsonObject],
    archive_start: date,
    archive_end: date,
) -> JsonObject:
    observed_dates = [record["local_started_at"].date() for record in records]
    period_start = date.fromisoformat(period["start"])
    period_end = date.fromisoformat(period["end"])
    is_complete = archive_start <= period_start and archive_end >= period_end
    return {
        "is_complete": is_complete,
        "observed_local_date_range": {
            "start": min(observed_dates).isoformat(),
            "end": max(observed_dates).isoformat(),
        },
    }


def _included_envelopes(
    envelopes: list[JsonObject], classified: list[Classification]
) -> list[JsonObject]:
    return [
        envelope
        for envelope, (context, _reason) in zip(envelopes, classified, strict=True)
        if context is not None
    ]


def _included_contexts(classified: list[Classification]) -> list[JsonObject]:
    return [context for context, _reason in classified if context is not None]


def _preset_slots(
    slot_records: list[JsonObject], spans: list[schedule_archive.SeasonSpan]
) -> list[JsonObject]:
    """Count the counted, unpulled slots and how many started per season, mode and preset.

    A slot is in the season its start falls in, as `_season_summary` buckets it; the
    season None holds those in none, so the rows sum to the slot totals."""
    counts: dict[tuple[int | None, str, str | None], list[int]] = {}
    for slot in slot_records:
        key = (
            schedule_archive.season_of(slot["started_at"], spans),
            slot["mode"],
            slot["preset"],
        )
        scheduled_started = counts.setdefault(key, [0, 0])
        scheduled_started[0] += 1
        scheduled_started[1] += slot["started"]
    rows = [
        {
            "season": season,
            "mode": mode,
            "preset": preset,
            "scheduled_count": scheduled,
            "started_count": started,
        }
        for (season, mode, preset), (scheduled, started) in counts.items()
    ]
    return sorted(
        rows,
        key=lambda row: (
            row["season"] is None,
            row["season"] or 0,
            row["mode"],
            row["preset"] is None,
            (row["preset"] or "").casefold(),
        ),
    )


def aggregate_races(
    races: list[JsonObject],
    *,
    schedule: list[JsonObject],
    modes: list[JsonObject],
    generated_at: datetime | None = None,
) -> JsonObject:
    """Filter and aggregate races and the ladder schedule into the page's JSON schema."""
    spans = schedule_archive.season_spans(schedule)
    stats, _ = _aggregate_classified(
        races,
        classify_races(races, spans),
        spans=spans,
        schedule=schedule,
        modes=modes,
        generated_at=generated_at,
    )
    return stats


def _aggregate_classified(
    races: list[JsonObject],
    classified: list[Classification],
    *,
    spans: list[schedule_archive.SeasonSpan],
    schedule: list[JsonObject],
    modes: list[JsonObject],
    generated_at: datetime | None = None,
) -> tuple[JsonObject, list[JsonObject]]:
    """Aggregate races already classified by `classify_races` (with the same `spans`).

    Returns the race-stats dataset and the per season, mode and preset slot counts
    `participants.json` publishes."""
    excluded_statuses: Counter[str] = Counter()
    excluded_modes: Counter[str] = Counter()
    excluded_in_season_breaks = 0
    invalid_records: Counter[str] = Counter()
    excluded_seeds: set[int] = set()
    contexts: list[JsonObject] = []
    included_records: list[JsonObject] = []
    period_records: dict[str, list[JsonObject]] = defaultdict(list)
    period_metadata: dict[str, JsonObject] = {}
    unknown_mode_count = 0

    for race, (context, reason) in zip(races, classified, strict=True):
        if context is None:
            kind, detail = reason
            if kind == "status":
                excluded_statuses[detail] += 1
            elif kind == "mode":
                excluded_modes[detail] += 1
                seed = schedule_archive.seed_race_id(race.get("info"))
                if seed is not None:
                    excluded_seeds.add(seed)
            elif kind == "season_break":
                excluded_in_season_breaks += 1
            else:
                invalid_records[detail] += 1
            continue

        if context["mode"] == "unknown":
            unknown_mode_count += 1
        _check_entrant_count(race, context["entrants_count"])

        local_started_at = context["local_started_at"]
        period = quarter_period(local_started_at)
        record = {
            "name": race["name"],
            "started_at": context["started_at"],
            "local_started_at": local_started_at,
            "entrants_count": context["entrants_count"],
            # The identified entrants. Only counts of them leave the build.
            "racer_ids": participant_stats.racer_ids(race),
        }
        contexts.append(context)
        included_records.append(record)
        period_records[period["id"]].append(record)
        period_metadata[period["id"]] = period

    if not included_records:
        raise DataError("No races remained after filtering and validation")

    archive_start = min(record["local_started_at"].date() for record in included_records)
    archive_end = max(record["local_started_at"].date() for record in included_records)
    newest_started_at = max(record["started_at"] for record in included_records)
    counted_through = _schedule_counted_through(schedule, newest_started_at)

    joined = schedule_archive.join_races(schedule, modes, contexts, excluded_seeds)
    scheduled_days = _scheduled_days(joined, spans, archive_start, archive_end)
    joined_races = {slot.race["race"]["name"] for slot in joined if slot.race}
    presets = slot_presets(joined)
    slot_records: list[JsonObject] = []
    period_slots: dict[str, list[JsonObject]] = defaultdict(list)
    pulled_count = 0
    for slot in joined:
        local_started_at = slot.started_at.astimezone(SCHEDULE_TIMEZONE)
        if (
            counted_through is None
            or slot.started_at > counted_through
            or local_started_at.date() < archive_start
        ):
            continue
        if slot.mode is None:
            raise DataError(
                f"Schedule slot {slot.row['id']} names mode {slot.row['mode']}, "
                "which is not listed"
            )
        if slot.pulled:
            pulled_count += 1
            continue
        period_id = f"{local_started_at.year}-Q{(local_started_at.month - 1) // 3 + 1}"
        if period_id not in period_metadata:
            raise DataError(
                f"Schedule slot {slot.row['id']} falls in {period_id}, "
                "which has no finished race"
            )
        slot_record = {
            "started_at": slot.started_at,
            "local_started_at": local_started_at,
            "racers": slot.race["entrants_count"] if slot.race else 0,
            "started": slot.race is not None,
            "mode": presets[slot.row["id"]][0],
            "preset": presets[slot.row["id"]][1],
        }
        slot_records.append(slot_record)
        period_slots[period_id].append(slot_record)

    unscheduled_race_count = 0
    if counted_through is not None:
        unscheduled_race_count = sum(
            context["started_at"] <= counted_through
            and context["race"]["name"] not in joined_races
            for context in contexts
        )

    periods = []
    for period_id in sorted(period_records):
        records = period_records[period_id]
        periods.append(
            period_metadata[period_id]
            | _period_coverage(
                period_metadata[period_id], records, archive_start, archive_end
            )
            | {"weekday_hourly": _slot_weekday_hourly(period_slots[period_id])}
        )

    seasons, season_diagnostics = _season_summary(
        included_records,
        slot_records,
        spans,
        counted_through,
        newest_started_at,
        scheduled_days,
        joined_races,
    )

    generated = (generated_at or datetime.now(UTC)).astimezone(UTC)
    included_count = len(included_records)
    included_entrant_count = sum(record["entrants_count"] for record in included_records)

    stats = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": race_archive.format_timestamp(generated, seconds=False),
        "source_url": race_archive.SOURCE_URL,
        "timezone": {
            "label": "Eastern Time",
            "name": SCHEDULE_TIMEZONE_NAME,
        },
        "source": {
            "data_start_local": archive_start.isoformat(),
            "archived_race_count": len(races),
            "included_race_count": included_count,
            "included_entrant_count": included_entrant_count,
            "excluded_archived_race_count": len(races) - included_count,
            "included_date_range": _date_range(
                [record["started_at"] for record in included_records]
            ),
            "schedule_counted_through": (
                race_archive.format_timestamp(counted_through, seconds=False)
                if counted_through
                else None
            ),
        },
        "weekday_hourly": _slot_weekday_hourly(slot_records),
        "seasons": seasons,
        "periods": periods,
        "monthly": _monthly_turnout(
            included_records, archive_start, archive_end, scheduled_days, joined_races
        ),
        "diagnostics": {
            "excluded_by_status": dict(sorted(excluded_statuses.items())),
            "excluded_by_mode": dict(sorted(excluded_modes.items())),
            "excluded_in_season_breaks": excluded_in_season_breaks,
            "invalid_records": dict(sorted(invalid_records.items())),
            "unknown_mode_count": unknown_mode_count,
            "schedule": {
                "scheduled_count": len(slot_records),
                "started_count": sum(slot["started"] for slot in slot_records),
                "pulled_count": pulled_count,
                "unscheduled_race_count": unscheduled_race_count,
            },
            "seasons": season_diagnostics,
        },
    }
    return stats, _preset_slots(slot_records, spans)


@dataclass(frozen=True)
class ArchiveInputs:
    """What a build reads from disk: the archived races, the schedule, the ledgers and
    the disqualifications by hand."""

    envelopes: list[JsonObject]
    schedule: list[JsonObject]
    modes: list[JsonObject]
    ledgers: dict[int, season_ratings.Ledger]
    disqualifications: list[overrides.Disqualification]


def load_archive_inputs(
    archive_dir: Path,
    ledger_dir: Path | None = None,
    race_overrides_path: Path = overrides.RACE_OVERRIDES_PATH,
) -> ArchiveInputs:
    """Read the archive, its schedule, the season ledgers and the race overrides,
    refusing an empty archive or schedule."""
    envelopes = race_archive.load_races(archive_dir)
    if not envelopes:
        raise DataError(
            f"Archive {archive_dir} has no races; run scripts/race_archive.py first"
        )
    schedule = schedule_archive.load_schedule(archive_dir)
    modes = schedule_archive.load_modes(archive_dir)
    if not schedule or not modes:
        raise DataError(
            f"Archive {archive_dir} has no ladder schedule; "
            "run scripts/schedule_archive.py first"
        )
    ledgers = season_ratings.load_ledgers(
        season_ratings.ledger_dir_for(archive_dir) if ledger_dir is None else ledger_dir
    )
    return ArchiveInputs(
        envelopes, schedule, modes, ledgers, overrides.load_race_overrides(race_overrides_path)
    )


def build(
    archive_dir: Path = race_archive.ARCHIVE_DIR,
    output_path: Path = OUTPUT_PATH,
    participants_output_path: Path = PARTICIPANTS_OUTPUT_PATH,
    comments_output_path: Path = COMMENTS_OUTPUT_PATH,
    pokemon_dir: Path = pokemon_avatars.POKEMON_DIR,
    ledger_dir: Path | None = None,
    season_names_path: Path = overrides.SEASON_NAMES_PATH,
    badge_overrides_path: Path = overrides.BADGE_OVERRIDES_PATH,
    race_overrides_path: Path = overrides.RACE_OVERRIDES_PATH,
    inputs: ArchiveInputs | None = None,
) -> tuple[JsonObject, JsonObject, JsonObject]:
    """Build and write the three datasets. It reads the season ledgers in `ledger_dir`,
    by default the one beside the archive, and never writes one. Every dataset reads
    the races with the disqualifications in `race_overrides_path` applied (see
    `overrides.apply_race_overrides`).

    `inputs` is `load_archive_inputs` of the same archive, when the caller has it."""
    if inputs is None:
        inputs = load_archive_inputs(archive_dir, ledger_dir, race_overrides_path)
    schedule = inputs.schedule
    modes = inputs.modes
    generated_at = datetime.now(UTC)
    spans = schedule_archive.season_spans(schedule)
    envelopes = overrides.apply_race_overrides(
        inputs.envelopes, inputs.disqualifications, spans, inputs.ledgers
    )
    races = [envelope["race"] for envelope in envelopes]
    classified = classify_races(races, spans)
    contexts = _included_contexts(classified)
    stats, preset_slots = _aggregate_classified(
        races,
        classified,
        spans=spans,
        schedule=schedule,
        modes=modes,
        generated_at=generated_at,
    )
    participants = participant_stats.build_participant_payload(
        contexts,
        source_url=race_archive.SOURCE_URL,
        timezone_label=stats["timezone"]["label"],
        timezone_name=SCHEDULE_TIMEZONE_NAME,
        generated_at=generated_at,
        current_names=race_archive.load_racer_names(archive_dir),
        envelopes=_included_envelopes(envelopes, classified),
        avatar_observations=race_archive.load_racer_avatars(archive_dir),
        bios=racer_bios.load_racer_bios(archive_dir),
        pokemon=pokemon_avatars.load_catalogue(pokemon_dir),
        schedule=schedule,
        spans=spans,
        ledgers=inputs.ledgers,
        schedule_modes=modes,
        season_names=overrides.load_season_names(season_names_path),
        badge_overrides=overrides.load_badge_overrides(badge_overrides_path),
        featured_barred=frozenset(
            disqualification.racer for disqualification in inputs.disqualifications
        ),
        preset_slots=preset_slots,
        schedule_counted_through=stats["source"]["schedule_counted_through"],
    )
    comments = comment_stats.build_comments_payload(
        contexts, generated_at=generated_at
    )
    race_archive.write_json_atomic(stats, output_path)
    race_archive.write_json_atomic(participants, participants_output_path)
    race_archive.write_json_atomic(comments, comments_output_path)
    return stats, participants, comments


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--archive",
        type=Path,
        default=race_archive.ARCHIVE_DIR,
        help=f"raw race archive directory (default: {race_archive.ARCHIVE_DIR})",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=OUTPUT_PATH,
        help=f"output JSON path (default: {OUTPUT_PATH})",
    )
    parser.add_argument(
        "--participants-output",
        type=Path,
        default=PARTICIPANTS_OUTPUT_PATH,
        help=f"racer leaderboard JSON path (default: {PARTICIPANTS_OUTPUT_PATH})",
    )
    parser.add_argument(
        "--comments-output",
        type=Path,
        default=COMMENTS_OUTPUT_PATH,
        help=f"racer comments JSON path (default: {COMMENTS_OUTPUT_PATH})",
    )
    parser.add_argument(
        "--pokemon",
        type=Path,
        default=pokemon_avatars.POKEMON_DIR,
        help=f"Pokémon sprites and pokédex (default: {pokemon_avatars.POKEMON_DIR})",
    )
    parser.add_argument(
        "--lock-seasons",
        action="store_true",
        help="after building, lock every finished season's ratings into a ledger in "
        f"{season_ratings.LEDGER_DIRECTORY}/ beside the archive (the data bot passes this)",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        inputs = load_archive_inputs(args.archive)
        stats, participants, comments = build(
            args.archive,
            args.output,
            args.participants_output,
            args.comments_output,
            args.pokemon,
            inputs=inputs,
        )
        locks = (
            season_ratings.lock_seasons(
                season_ratings.ledger_dir_for(args.archive),
                participants,
                datetime.now(UTC),
                rows=inputs.schedule,
                envelopes=inputs.envelopes,
                ledgers=inputs.ledgers,
                disqualified=overrides.disqualified_by_season(inputs.disqualifications),
            )
            if args.lock_seasons
            else []
        )
    except (
        DataError,
        race_archive.ArchiveError,
        pokemon_avatars.PokedexError,
        participant_stats.ParticipantDataError,
        comment_stats.CommentDataError,
        season_ratings.SeasonLedgerError,
        overrides.SeasonNamesError,
        overrides.BadgeOverridesError,
        overrides.RaceOverridesError,
    ) as error:
        print(f"Data build failed: {error}", file=sys.stderr)
        return 1

    source = stats["source"]
    print(
        f"Wrote {args.output} with {source['included_race_count']} finished races "
        f"from {source['archived_race_count']} archived races."
    )
    participant_diagnostics = participants["diagnostics"]
    print(
        f"Wrote {args.participants_output} with "
        f"{participant_diagnostics['player_count']} racers across "
        f"{participant_diagnostics['entry_count']} entries."
    )
    print(
        f"Wrote {args.comments_output} with "
        f"{sum(len(entries) for entries in comments['races'].values())} comments "
        f"across {len(comments['races'])} races."
    )
    for season, reason in locks:
        if reason is None:
            print(f"Locked the ratings of season {season}.")
        else:
            print(f"Season {season} stays open: {reason}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
