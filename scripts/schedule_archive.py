#!/usr/bin/env python3
"""Mirror the alttpr.racing ladder schedule and modes into archive/ladder-schedule/.

The module also joins the mirrored slots to the archived races they became, for the
dashboard build and the schedule planner.
"""

from __future__ import annotations

import argparse
import bisect
import json
import re
import statistics
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

# Supports both `python3 scripts/schedule_archive.py` and `from scripts import schedule_archive`.
try:
    from scripts import race_archive
except ImportError:
    import race_archive


BASE_URL = "https://alttpr.racing/api/v1"
SCHEDULE_DIRECTORY = "ladder-schedule"
MODES_FILE = "modes.json"
SEASON_FILE = re.compile(r"season-(\d+)\.json")
SCHEDULE_TIMEZONE_NAME = "America/New_York"
SCHEDULE_TIMEZONE = ZoneInfo(SCHEDULE_TIMEZONE_NAME)
MODE_PATTERN = re.compile(
    r"^\s*Step\s+Ladder\s+Series\s*-\s*\[([^\[\]]+)\]",
    re.IGNORECASE,
)
PRESET_PATTERN = re.compile(
    r"^\s*Step\s+Ladder\s+Series\s*-\s*\[[^\[\]]+\][ \t]*-[ \t]*([^\n]*)",
    re.IGNORECASE,
)
# Some rooms put the seed link and hash on the first line, as "Preset owner/slug - URL - (hash)".
PRESET_URL_TAIL = re.compile(r"(?:^|\s+)(?:-\s*)?https?://.*$")
# A room slug such as "jem041/xkeydrophunt"; crystal settings such as "7/7" have no letters.
PRESET_SLUG_TAIL = re.compile(r"\s+(?=[\w.-]*[A-Za-z])[\w.-]+/(?=[\w.-]*[A-Za-z])[\w.-]+$")
GRAB_BAG_PATTERN = re.compile(r"Grab Bag\s*\(", re.IGNORECASE)
EXCLUDED_MODES = {"ladder test", "ladder_test"}
# alttpr.racing names no archetypes. Archetype 8 never became a race, and its Crosskeys
# presets place it in entrance; the rest of the map is checked against the races they became.
ARCHETYPE_CATEGORIES = {
    1: "simple",
    2: "entrance",
    3: "inverted",
    4: "keys",
    5: "glitched",
    6: "fun",
    7: "mystery",
    8: "entrance",
    9: "spoiler",
}
SEED_RACE_PATTERN = re.compile(r"getseed\.php\?race=(\d+)")
# A race without a seed number joins a slot it started from 5 minutes before to 30 after.
JOIN_EARLY = timedelta(minutes=5)
JOIN_LATE = timedelta(minutes=30)
# The newest day is left out, because its rooms may not be archived yet.
SETTLE = timedelta(days=1)
# Far above the real number of seasons; it only stops a server that never answers 404.
MAX_SEASONS = 1000

JsonObject = dict[str, Any]
ModesFetcher = Callable[[], Any]
SeasonFetcher = Callable[[int], Any]


@dataclass(frozen=True)
class SyncResult:
    seasons: int
    slots: int
    files_changed: int


def fetch_modes() -> Any:
    return race_archive.get_json(f"{BASE_URL}/modes", "Modes", expect_object=False)


def fetch_season(season: int) -> Any:
    """Fetch one season's schedule, returning None once the season does not exist (404)."""
    return race_archive.get_json(
        f"{BASE_URL}/schedule/{season}",
        f"Schedule season {season}",
        allow_404=True,
        expect_object=False,
    )


def _list_of_objects(payload: Any, label: str) -> list[JsonObject]:
    if not isinstance(payload, list):
        raise race_archive.ArchiveError(f"{label} is not a list")
    for index, row in enumerate(payload):
        if not isinstance(row, dict):
            raise race_archive.ArchiveError(f"{label} row {index} is not an object")
    return payload


def validate_modes(payload: Any, label: str = "Modes") -> list[JsonObject]:
    for index, mode in enumerate(_list_of_objects(payload, label)):
        if (
            not race_archive.is_int(mode.get("id"))
            or not race_archive.is_int(mode.get("archetype"))
            or not isinstance(mode.get("name"), str)
            or not isinstance(mode.get("active"), bool)
        ):
            raise race_archive.ArchiveError(f"{label} row {index} is not a valid mode")
    return payload


def validate_season(payload: Any, season: int, label: str | None = None) -> list[JsonObject]:
    label = label or f"Schedule season {season}"
    for index, row in enumerate(_list_of_objects(payload, label)):
        time_value = row.get("time")
        if (
            not race_archive.is_int(row.get("id"))
            or not race_archive.is_int(row.get("season"))
            or not race_archive.is_int(row.get("mode"))
            or not (row.get("raceId") is None or race_archive.is_int(row.get("raceId")))
            or not isinstance(time_value, str)
            or not time_value.isascii()
            or not time_value.isdigit()
        ):
            raise race_archive.ArchiveError(f"{label} row {index} is not a valid slot")
        if row["season"] != season:
            raise race_archive.ArchiveError(
                f"{label} row {index} belongs to season {row['season']}"
            )
    return payload


def _read_envelope(path: Path, key: str) -> list[JsonObject]:
    try:
        envelope = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise race_archive.ArchiveError(f"{path} is not valid JSON") from error
    if (
        not isinstance(envelope, dict)
        or envelope.get("schema_version") != race_archive.ARCHIVE_SCHEMA_VERSION
        or not isinstance(envelope.get("fetched_at"), str)
        or key not in envelope
    ):
        raise race_archive.ArchiveError(f"{path} is not a schedule archive file")
    try:
        race_archive.parse_timestamp(envelope["fetched_at"], "fetched_at")
    except ValueError as error:
        raise race_archive.ArchiveError(f"{path} has no valid fetched_at") from error
    return envelope[key]


def _read_modes(path: Path) -> list[JsonObject]:
    return validate_modes(_read_envelope(path, "modes"), str(path))


def _read_season(path: Path, season: int) -> list[JsonObject]:
    return validate_season(_read_envelope(path, "schedule"), season, str(path))


def _season_paths(directory: Path) -> list[tuple[int, Path]]:
    """Return (season, path) for every season file, in numeric season order."""
    found = []
    for path in directory.glob("season-*.json"):
        match = SEASON_FILE.fullmatch(path.name)
        if match:
            found.append((int(match.group(1)), path))
    return sorted(found)


def load_modes(archive_dir: Path = race_archive.ARCHIVE_DIR) -> list[JsonObject]:
    """Return the archived modes verbatim, or [] if they were never fetched."""
    path = archive_dir / SCHEDULE_DIRECTORY / MODES_FILE
    return _read_modes(path) if path.exists() else []


def load_schedule(archive_dir: Path = race_archive.ARCHIVE_DIR) -> list[JsonObject]:
    """Return every archived slot in season order, once per slot ID.

    The same ID with identical content is kept once. The same ID with different content
    raises ArchiveError.
    """
    directory = archive_dir / SCHEDULE_DIRECTORY
    slots: dict[int, JsonObject] = {}
    for season, path in _season_paths(directory):
        for row in _read_season(path, season):
            known = slots.get(row["id"])
            if known is None:
                slots[row["id"]] = row
            elif known != row:
                raise race_archive.ArchiveError(
                    f"Schedule slot {row['id']} appears twice with different content"
                )
    return list(slots.values())


# The join -------------------------------------------------------------------


def seed_race_id(info: Any) -> int | None:
    """Return the alttpr.racing race id in a race's seed link, or None without one."""
    match = SEED_RACE_PATTERN.search(info) if isinstance(info, str) else None
    return int(match.group(1)) if match else None


def slot_time(row: JsonObject) -> datetime:
    return datetime.fromtimestamp(int(row["time"]), UTC)


def mode_category(mode: JsonObject | None) -> str | None:
    """The category of a mode's archetype, or None when unlisted or unmapped."""
    return ARCHETYPE_CATEGORIES.get(mode["archetype"]) if mode else None


@dataclass(frozen=True)
class JoinedSlot:
    """A slot and the included race it became, if any."""

    row: JsonObject
    started_at: datetime
    # The slot's mode as modes.json lists it, or None when it is not listed.
    mode: JsonObject | None
    # The included race context it became, or None.
    race: JsonObject | None

    @property
    def category(self) -> str | None:
        return mode_category(self.mode)

    @property
    def pulled(self) -> bool:
        """Whether the slot was pulled from the schedule: no race id and no race."""
        return self.race is None and self.row["raceId"] is None


def join_races(
    rows: list[JsonObject],
    modes: list[JsonObject],
    contexts: list[JsonObject],
    excluded_seeds: set[int],
) -> list[JoinedSlot]:
    """Join slots, in (time, id) order, to the included races they became.

    `contexts` are included races as `build_stats.classify_race` returns them. A slot
    takes the race whose seed link carries its `raceId`. Failing that, it takes a race
    without a seed link, in the category of its mode's archetype, that started from
    JOIN_EARLY before to JOIN_LATE after it; each such race joins once. A slot whose
    `raceId` is in `excluded_seeds`, the races excluded for their mode, is left out.
    """
    modes_by_id = {mode["id"]: mode for mode in modes}
    by_seed: dict[int, JsonObject] = {}
    unseeded: list[JsonObject] = []
    for context in contexts:
        seed = seed_race_id(context["race"].get("info"))
        if seed is None:
            unseeded.append(context)
        else:
            by_seed[seed] = context

    joined = []
    used: set[str] = set()
    for row in sorted(rows, key=lambda row: (int(row["time"]), row["id"])):
        if row["raceId"] in excluded_seeds:
            continue
        started_at = slot_time(row)
        mode = modes_by_id.get(row["mode"])
        context = by_seed.get(row["raceId"]) or _race_by_time(
            unseeded, started_at, mode_category(mode), used
        )
        if context is not None:
            used.add(context["race"]["name"])
        joined.append(JoinedSlot(row, started_at, mode, context))
    return joined


def _race_by_time(
    contexts: list[JsonObject], started_at: datetime, category: str | None, used: set[str]
) -> JsonObject | None:
    """Return the race without a seed id that started at this slot in its category."""
    for context in contexts:
        if (
            context["mode"] == category
            and context["race"]["name"] not in used
            and started_at - JOIN_EARLY <= context["started_at"] <= started_at + JOIN_LATE
        ):
            return context
    return None


# Seasons ----------------------------------------------------------------------


def _grouped_slot_times(rows: list[JsonObject]) -> dict[int, list[datetime]]:
    times: dict[int, list[datetime]] = {}
    for row in rows:
        times.setdefault(row["season"], []).append(slot_time(row))
    return times


def _season_starts_from(times: dict[int, list[datetime]]) -> list[tuple[int, datetime]]:
    starts: list[tuple[int, datetime]] = []
    for season in sorted(times):
        ordered = sorted(times[season])
        if not starts:
            starts.append((season, ordered[0]))
            continue
        previous_season, previous_start = starts[-1]
        middle = max(previous_start, _median_time(times[previous_season]))
        later = [started_at for started_at in ordered if started_at > middle]
        if later:
            starts.append((season, later[0]))
    return starts


def season_starts(rows: list[JsonObject]) -> list[tuple[int, datetime]]:
    """Return (season, start) for every season that has a start, in season order.

    Season 1 starts at its first slot. Every later season starts at its first slot
    after the middle of the season before it: the later of that season's start and
    the median time of its slots. alttpr.racing files the odd slot under the wrong
    season, far from that season's run, and this keeps such a slot from moving a
    boundary. A season with no slot after that point has no start yet.
    """
    return _season_starts_from(_grouped_slot_times(rows))


def _median_time(times: list[datetime]) -> datetime:
    return datetime.fromtimestamp(statistics.median(t.timestamp() for t in times), UTC)


@dataclass(frozen=True)
class SeasonSpan:
    """A season's run: from JOIN_EARLY before its first slot to JOIN_LATE after its last."""

    season: int
    first_slot: datetime
    last_slot: datetime

    def holds(self, started_at: datetime) -> bool:
        return self.first_slot - JOIN_EARLY <= started_at <= self.last_slot + JOIN_LATE


def season_spans(rows: list[JsonObject]) -> list[SeasonSpan]:
    """Return the span of every season that has a start, in season order.

    A season's first slot is its start (`season_starts`). Its last slot is the latest
    slot filed under it from that start until the next season's start, or from that
    start on for the newest season, so a misfiled slot never moves an end.
    """
    slots_by_season = _grouped_slot_times(rows)
    starts = _season_starts_from(slots_by_season)
    spans = []
    for index, (season, start) in enumerate(starts):
        following = starts[index + 1][1] if index + 1 < len(starts) else None
        own = slots_by_season[season]
        last_slot = max(
            started_at
            for started_at in own
            if start <= started_at and (following is None or started_at < following)
        )
        spans.append(SeasonSpan(season, start, last_slot))
    return spans


def season_of(started_at: datetime, spans: list[SeasonSpan]) -> int | None:
    """Return the season a race that started at `started_at` belongs to, or None.

    A race belongs to the season whose span holds its start; where two spans overlap,
    to the later season. A race before the first season, or in a break between two
    seasons (see `in_season_break`), has none.

    `spans` must come from `season_spans`: in season order, with starts, and so lower
    bounds (`first_slot - JOIN_EARLY`) and upper bounds (`last_slot + JOIN_LATE`), rising.
    """
    # The last span whose lower bound is at or before the start is the only candidate.
    # An earlier span that held the start would have a lower bound at or before it and an
    # upper bound at or after it; the candidate's upper bound is no smaller, so the
    # candidate would hold it too. Hence if the candidate does not, no earlier span does,
    # and if it does, it is the later of any overlapping spans, as the rule says.
    index = bisect.bisect_right(spans, started_at, key=lambda span: span.first_slot - JOIN_EARLY)
    if index and spans[index - 1].holds(started_at):
        return spans[index - 1].season
    return None


def in_season_break(started_at: datetime, spans: list[SeasonSpan]) -> bool:
    """Whether a race started in a season break: after the first season's span opens,
    in no season's span. Without spans nothing is in a break."""
    return (
        bool(spans)
        and started_at >= spans[0].first_slot - JOIN_EARLY
        and season_of(started_at, spans) is None
    )


def stray_slots(rows: list[JsonObject], spans: list[SeasonSpan]) -> int:
    """Count the slots outside their own season's span: before it, in a break, or in
    another season's span."""
    return sum(1 for row in rows if season_of(slot_time(row), spans) != row["season"])


def upcoming_slots(rows: list[JsonObject], after: datetime, limit: int) -> list[JsonObject]:
    """Return the first `limit` slots strictly after `after`, in (time, id) order."""
    later = [row for row in rows if slot_time(row) > after]
    later.sort(key=lambda row: (int(row["time"]), row["id"]))
    return later[:limit]


def latest_started_slot(rows: list[JsonObject], at: datetime) -> JsonObject | None:
    """Return the last slot at or before `at`, in (time, id) order, or None."""
    started = [row for row in rows if slot_time(row) <= at]
    return max(started, key=lambda row: (int(row["time"]), row["id"]), default=None)


# Sync -------------------------------------------------------------------------


def _write_if_changed(
    path: Path,
    key: str,
    body: list[JsonObject],
    read: Callable[[Path], list[JsonObject]],
    fetched_at: str,
) -> bool:
    if path.exists() and read(path) == body:
        return False
    race_archive.write_json_atomic(
        {
            "schema_version": race_archive.ARCHIVE_SCHEMA_VERSION,
            "fetched_at": fetched_at,
            key: body,
        },
        path,
    )
    return True


def sync(
    archive_dir: Path = race_archive.ARCHIVE_DIR,
    *,
    fetch_modes: ModesFetcher = fetch_modes,
    fetch_season: SeasonFetcher = fetch_season,
    clock: Callable[[], datetime] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> SyncResult:
    """Fetch the modes and every season, then rewrite the files whose content changed.

    Everything is fetched and validated before any file is written. Seasons are fetched
    from 1 until the first one the server does not have. Files are never deleted.
    """
    now = clock or (lambda: datetime.now(UTC))
    modes = validate_modes(fetch_modes())

    seasons: list[tuple[int, list[JsonObject]]] = []
    for season in range(1, MAX_SEASONS + 1):
        sleep(race_archive.REQUEST_DELAY_SECONDS)
        payload = fetch_season(season)
        if payload is None:
            break
        seasons.append((season, validate_season(payload, season)))
    else:
        raise race_archive.ArchiveError(f"Schedule has more than {MAX_SEASONS} seasons")

    directory = archive_dir / SCHEDULE_DIRECTORY
    fetched_at = race_archive.format_timestamp(now())
    changed = _write_if_changed(
        directory / MODES_FILE, "modes", modes, _read_modes, fetched_at
    )
    files_changed = int(changed)
    for season, rows in seasons:
        files_changed += _write_if_changed(
            directory / f"season-{season}.json",
            "schedule",
            rows,
            lambda path, season=season: _read_season(path, season),
            fetched_at,
        )
    return SyncResult(
        seasons=len(seasons),
        slots=sum(len(rows) for _, rows in seasons),
        files_changed=files_changed,
    )


# Race classification ----------------------------------------------------------


Classification = tuple[JsonObject | None, tuple[str, str] | None]


def extract_mode(info: str) -> str:
    match = MODE_PATTERN.search(info)
    if not match:
        return "unknown"
    mode = match.group(1).strip().lower()
    return mode or "unknown"


def _collapse_grab_bag(preset: str) -> str:
    """Drop the parenthesized option list after "Grab Bag", nesting included."""
    match = GRAB_BAG_PATTERN.search(preset)
    if not match:
        return preset
    depth = 1
    end = match.end()
    while end < len(preset) and depth:
        depth += {"(": 1, ")": -1}.get(preset[end], 0)
        end += 1
    return f"{preset[: match.start()]}Grab Bag{preset[end:]}"


def normalize_preset(text: str) -> str | None:
    """Return a preset name with brackets as parentheses, whitespace collapsed and
    the Grab Bag option list dropped, or None when nothing is left."""
    preset = text.replace("[", "(").replace("]", ")")
    preset = " ".join(preset.split())
    preset = " ".join(_collapse_grab_bag(preset).split())
    return preset or None


def extract_preset(info: str) -> str | None:
    """Return the normalized preset named after the mode on the first line."""
    match = PRESET_PATTERN.search(info)
    if not match:
        return None
    preset = match.group(1).strip()
    if PRESET_URL_TAIL.search(preset):
        preset = PRESET_SLUG_TAIL.sub("", PRESET_URL_TAIL.sub("", preset))
    return normalize_preset(preset)


def classify_race(
    race: JsonObject, spans: list[SeasonSpan]
) -> Classification:
    """Return a race's mode and timing context, or the reason it is excluded.

    `spans` are the seasons' spans (`season_spans`); a race that started in a break
    between them is excluded.
    """
    status = race.get("status")
    status_value = status.get("value") if isinstance(status, dict) else None
    if status_value != "finished":
        return None, ("status", str(status_value or "missing"))

    try:
        started_at = race_archive.parse_timestamp(race.get("started_at"), "started_at")
    except (TypeError, ValueError):
        return None, ("invalid", "invalid_started_at")

    local_started_at = started_at.astimezone(SCHEDULE_TIMEZONE)

    entrants_count = race.get("entrants_count")
    if not race_archive.is_int(entrants_count) or entrants_count < 0:
        return None, ("invalid", "invalid_entrants_count")

    info = race.get("info")
    if not isinstance(info, str):
        return None, ("invalid", "invalid_info")

    mode = extract_mode(info)
    if mode in EXCLUDED_MODES:
        return None, ("mode", mode)

    if in_season_break(started_at, spans):
        return None, ("season_break", "season_break")

    return {
        "race": race,
        "started_at": started_at,
        "local_started_at": local_started_at,
        "entrants_count": entrants_count,
        "mode": mode,
        "preset": extract_preset(info),
    }, None


def classify_races(races: list[JsonObject], spans: list[SeasonSpan]) -> list[Classification]:
    """Return `classify_race` for every race, in order, so one build classifies each race once."""
    return [classify_race(race, spans) for race in races]


def included_envelopes(envelopes: list[JsonObject], spans: list[SeasonSpan]) -> list[JsonObject]:
    """Return the archive envelopes whose races pass the dashboard filters."""
    return [
        envelope
        for envelope, (context, _reason) in zip(
            envelopes, classify_races([envelope["race"] for envelope in envelopes], spans), strict=True
        )
        if context is not None
    ]


def included_race_contexts(races: list[JsonObject], spans: list[SeasonSpan]) -> list[JsonObject]:
    """Return the context for every race that passes the dashboard filters."""
    return [context for context, _reason in classify_races(races, spans) if context is not None]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--archive",
        type=Path,
        default=race_archive.ARCHIVE_DIR,
        help=f"raw race archive directory (default: {race_archive.ARCHIVE_DIR})",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        result = sync(args.archive)
    except race_archive.ArchiveError as error:
        print(f"Schedule sync failed: {error}", file=sys.stderr)
        return 1
    print(
        f"Schedule: {result.seasons} seasons, {result.slots} slots, "
        f"{result.files_changed} files changed."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
