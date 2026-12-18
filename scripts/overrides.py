#!/usr/bin/env python3
"""Load and apply hand-maintained repository inputs.

Three hand-maintained JSON files sit at the repository root:
- `season-names.json`: animals naming seasons from Season 11 on (Seasons 1-10 carry
  fixed retro dungeon names).
- `badge-overrides.json`: badges given by hand, unlocking in a racer's last included
  race on an Eastern date, with an optional tooltip note.
- `race-overrides.json`: racers disqualified by hand for a season, applied in memory
  without modifying `archive/`.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any, NamedTuple

# Supports both `python3 scripts/build_stats.py` and `from scripts import overrides`.
try:
    from scripts import highlights, race_archive, schedule_archive, season_ratings
except ImportError:
    import highlights
    import race_archive
    import schedule_archive
    import season_ratings

JsonObject = dict[str, Any]
REPO_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_VERSION = 1


# Shared config JSON loader ----------------------------------------------------


def _load_config_json(
    path: Path,
    field: str,
    expected_type: type,
    type_label: str,
    error_cls: type[RuntimeError],
) -> Any:
    """Read and validate a schema-v1 root config file holding `{schema_version, <field>}`."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as error:
        raise error_cls(f"{path}: the file is missing") from error
    try:
        body = json.loads(text)
    except json.JSONDecodeError as error:
        raise error_cls(f"{path}: is not valid JSON ({error})") from error
    if not isinstance(body, dict):
        raise error_cls(f"{path}: must hold a JSON object")
    if set(body) != {"schema_version", field}:
        raise error_cls(
            f"{path}: must have exactly the keys schema_version and {field}, not {sorted(body)}"
        )
    version = body["schema_version"]
    if not race_archive.is_int(version) or version != SCHEMA_VERSION:
        raise error_cls(f"{path}: schema_version must be {SCHEMA_VERSION}, not {version!r}")
    value = body[field]
    if not isinstance(value, expected_type):
        raise error_cls(f"{path}: {field} must be {type_label}")
    return value


def _check_racer_id(value: Any, path: Path, where: str, error_cls: type[RuntimeError]) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        raise error_cls(f"{path}: {where} racer must be a user ID without surrounding whitespace")
    return value


# Season names -----------------------------------------------------------------

FIRST_CHAMPION_SEASON = 11
RETRO_NAMES = (
    ("EP", "Eastern Palace"),
    ("DP", "Desert Palace"),
    ("ToH", "Tower of Hera"),
    ("PoD", "Palace of Darkness"),
    ("SP", "Swamp Palace"),
    ("SW", "Skull Woods"),
    ("TT", "Thieves' Town"),
    ("IP", "Ice Palace"),
    ("MM", "Misery Mire"),
    ("TR", "Turtle Rock"),
)
assert len(RETRO_NAMES) == FIRST_CHAMPION_SEASON - 1

SEASON_NAMES_PATH = REPO_ROOT / "season-names.json"
MAX_ANIMAL_LENGTH = 40
SEASON_KEY_PATTERN = re.compile(r"[1-9][0-9]*")


class SeasonNamesError(RuntimeError):
    """The season names file is missing or invalid."""


def load_season_names(path: Path = SEASON_NAMES_PATH) -> dict[int, str]:
    """Return {season: animal} from the names file, or raise SeasonNamesError."""
    seasons = _load_config_json(path, "seasons", dict, "an object", SeasonNamesError)
    retro = {word.casefold() for pair in RETRO_NAMES for word in pair}
    animals: dict[int, str] = {}
    seen: dict[str, int] = {}
    for key, entry in seasons.items():
        if not SEASON_KEY_PATTERN.fullmatch(key) or not key.isascii():
            raise SeasonNamesError(f"{path}: season key {key!r} is not a plain whole number")
        season = int(key)
        if season < FIRST_CHAMPION_SEASON:
            raise SeasonNamesError(
                f"{path}: season {season} is named by champions only from season "
                f"{FIRST_CHAMPION_SEASON}"
            )
        if not isinstance(entry, dict) or set(entry) != {"animal"}:
            raise SeasonNamesError(
                f"{path}: season {season} must be an object with exactly the key animal"
            )
        animal = entry["animal"]
        if not isinstance(animal, str) or not animal:
            raise SeasonNamesError(f"{path}: season {season} animal must be a non-empty string")
        if animal != animal.strip():
            raise SeasonNamesError(
                f"{path}: season {season} animal {animal!r} has leading or trailing whitespace"
            )
        if len(animal) > MAX_ANIMAL_LENGTH:
            raise SeasonNamesError(
                f"{path}: season {season} animal is longer than {MAX_ANIMAL_LENGTH} characters"
            )
        folded = animal.casefold()
        if folded in seen:
            raise SeasonNamesError(
                f"{path}: seasons {seen[folded]} and {season} share the animal {animal!r}"
            )
        if folded in retro:
            raise SeasonNamesError(
                f"{path}: season {season} animal {animal!r} is a retro season name"
            )
        seen[folded] = season
        animals[season] = animal
    return animals


def published_season_names(animals: Mapping[int, str]) -> dict[str, JsonObject]:
    """Return the published name of every season, keyed by season number in numeric order."""
    names: dict[str, JsonObject] = {
        str(season): {"kind": "retro", "text": short, "full": full}
        for season, (short, full) in enumerate(RETRO_NAMES, start=1)
    }
    for season in sorted(animals):
        names[str(season)] = {"kind": "champion", "text": animals[season]}
    return names


# Badge overrides --------------------------------------------------------------

BADGE_OVERRIDES_PATH = REPO_ROOT / "badge-overrides.json"
MAX_NOTE_LENGTH = 160
# First Blood is the badge of the first-win tag (see highlights.compute), so only a win unlocks it.
NOT_BY_HAND = frozenset({"first_blood"})
BADGE_REQUIRED_KEYS = frozenset({"racer", "badge", "date"})
BADGE_OPTIONAL_KEYS = frozenset({"note"})
DATE_PATTERN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


class BadgeOverridesError(RuntimeError):
    """The badge overrides file is missing or invalid, or doesn't match the races."""


class BadgeOverride(NamedTuple):
    """One badge given by hand."""

    racer: str  # racetime.gg user ID
    badge: str  # an id in highlights.BADGES
    date: str  # Eastern date, YYYY-MM-DD
    note: str | None


class ResolvedBadges(NamedTuple):
    """The overrides matched to a build's racers and races."""

    # (player index, badge id) -> index of the race that unlocks it.
    granted: dict[tuple[int, str], int]
    # Player index -> {badge id: note}, for the overrides that have a note.
    notes: dict[int, dict[str, str]]


def load_badge_overrides(path: Path = BADGE_OVERRIDES_PATH) -> list[BadgeOverride]:
    """Return the badge overrides in file order, or raise BadgeOverridesError."""
    entries = _load_config_json(path, "overrides", list, "a list", BadgeOverridesError)
    badge_ids = {badge.id for badge in highlights.BADGES}
    result: list[BadgeOverride] = []
    seen: dict[tuple[str, str], int] = {}
    for number, entry in enumerate(entries, start=1):
        where = f"override {number}"
        if not isinstance(entry, dict):
            raise BadgeOverridesError(f"{path}: {where} must be an object")
        keys = set(entry)
        if not BADGE_REQUIRED_KEYS <= keys <= BADGE_REQUIRED_KEYS | BADGE_OPTIONAL_KEYS:
            raise BadgeOverridesError(
                f"{path}: {where} must have the keys racer, badge and date, and may have note, "
                f"not {sorted(keys)}"
            )
        racer = _check_racer_id(entry["racer"], path, where, BadgeOverridesError)
        badge = entry["badge"]
        if not isinstance(badge, str) or badge not in badge_ids:
            raise BadgeOverridesError(
                f"{path}: {where} badge {badge!r} is not a badge id in highlights.BADGES"
            )
        if badge in NOT_BY_HAND:
            raise BadgeOverridesError(
                f"{path}: {where} badge {badge} can't be given by hand: only a win unlocks it"
            )
        day = entry["date"]
        if not isinstance(day, str) or not DATE_PATTERN.fullmatch(day):
            raise BadgeOverridesError(f"{path}: {where} date {day!r} must be written YYYY-MM-DD")
        try:
            date.fromisoformat(day)
        except ValueError as error:
            raise BadgeOverridesError(f"{path}: {where} date {day} is not a real date") from error
        note = entry.get("note")
        if "note" in entry:
            if not isinstance(note, str) or not note:
                raise BadgeOverridesError(
                    f"{path}: {where} note must be a non-empty string; leave the key out for no note"
                )
            if note != note.strip():
                raise BadgeOverridesError(
                    f"{path}: {where} note has leading or trailing whitespace"
                )
            if not note.isprintable():
                raise BadgeOverridesError(
                    f"{path}: {where} note must be one line of printable text"
                )
            if len(note) > MAX_NOTE_LENGTH:
                raise BadgeOverridesError(
                    f"{path}: {where} note is longer than {MAX_NOTE_LENGTH} characters"
                )
        pair = (racer, badge)
        if pair in seen:
            raise BadgeOverridesError(
                f"{path}: overrides {seen[pair]} and {number} both give {racer} the badge {badge}"
            )
        seen[pair] = number
        result.append(BadgeOverride(racer, badge, day, note))
    return result


def resolve_badge_overrides(
    overrides: Sequence[BadgeOverride],
    records: Sequence[JsonObject],
    players: Sequence[JsonObject],
) -> ResolvedBadges:
    """Match each badge override to its racer's last race on its date."""
    player_index = {player["id"]: index for index, player in enumerate(players)}
    last_race: dict[tuple[int, str], int] = {}
    for race_index, record in enumerate(records):
        for entry in record["e"]:
            last_race[(entry[0], record["d"])] = race_index

    granted: dict[tuple[int, str], int] = {}
    notes: dict[int, dict[str, str]] = {}
    for override in overrides:
        where = f"badge override {override.badge} for {override.racer} on {override.date}"
        index = player_index.get(override.racer)
        if index is None:
            raise BadgeOverridesError(f"{where}: no included race has this racer")
        race_index = last_race.get((index, override.date))
        if race_index is None:
            raise BadgeOverridesError(
                f"{where}: {players[index]['name']} entered no included race that day"
            )
        granted[(index, override.badge)] = race_index
        if override.note is not None:
            notes.setdefault(index, {})[override.badge] = override.note
    return ResolvedBadges(granted, notes)


# Race disqualifications -------------------------------------------------------

RACE_OVERRIDES_PATH = REPO_ROOT / "race-overrides.json"
RACE_ENTRY_KEYS = frozenset({"racer", "season"})
DQ_STATUS = {
    "value": "dq",
    "verbose_value": "DQ",
    "help_text": "Disqualified by a category moderator.",
}


class RaceOverridesError(RuntimeError):
    """The race overrides file is missing or invalid, or doesn't match the races or ledgers."""


class Disqualification(NamedTuple):
    """One racer disqualified in every race of one season."""

    racer: str  # racetime.gg user ID
    season: int


def load_race_overrides(path: Path = RACE_OVERRIDES_PATH) -> list[Disqualification]:
    """Return the disqualifications in file order, or raise RaceOverridesError."""
    entries = _load_config_json(path, "disqualifications", list, "a list", RaceOverridesError)
    disqualifications: list[Disqualification] = []
    seen: dict[tuple[str, int], int] = {}
    for number, entry in enumerate(entries, start=1):
        where = f"disqualification {number}"
        if not isinstance(entry, dict):
            raise RaceOverridesError(f"{path}: {where} must be an object")
        if set(entry) != RACE_ENTRY_KEYS:
            raise RaceOverridesError(
                f"{path}: {where} must have exactly the keys racer and season, not {sorted(entry)}"
            )
        racer = _check_racer_id(entry["racer"], path, where, RaceOverridesError)
        season = entry["season"]
        if not race_archive.is_int(season) or season < 1:
            raise RaceOverridesError(
                f"{path}: {where} season must be a season number, not {season!r}"
            )
        pair = (racer, season)
        if pair in seen:
            raise RaceOverridesError(
                f"{path}: disqualifications {seen[pair]} and {number} both name {racer} in season {season}"
            )
        seen[pair] = number
        disqualifications.append(Disqualification(racer, season))
    return disqualifications


def disqualified_by_season(
    disqualifications: Sequence[Disqualification],
) -> dict[int, frozenset[str]]:
    """The disqualified racers' user IDs, by season."""
    seasons: dict[int, set[str]] = {}
    for disqualification in disqualifications:
        seasons.setdefault(disqualification.season, set()).add(disqualification.racer)
    return {season: frozenset(racers) for season, racers in seasons.items()}


def apply_race_overrides(
    envelopes: Sequence[JsonObject],
    disqualifications: Sequence[Disqualification],
    spans: list[schedule_archive.SeasonSpan],
    ledgers: Mapping[int, season_ratings.Ledger],
) -> list[JsonObject]:
    """Return `envelopes` in order, each race with its disqualified entrants applied."""
    disqualified = disqualified_by_season(disqualifications)
    known = {span.season for span in spans}
    for disqualification in disqualifications:
        if disqualification.season not in known:
            raise RaceOverridesError(
                f"disqualification of {disqualification.racer} in season "
                f"{disqualification.season}: the season has no schedule"
            )
    for season, ledger in sorted(ledgers.items()):
        named = disqualified.get(season, frozenset())
        if ledger.disqualified != named:
            raise RaceOverridesError(
                f"season {season} is locked with {_racers(ledger.disqualified)} disqualified, "
                f"but race-overrides.json names {_racers(named)}. A locked season never "
                f"changes; delete {season_ratings.LEDGER_DIRECTORY}/season-{season}.json "
                "on purpose to lock it again with today's rating."
            )

    locked = {name: ledger.season for ledger in ledgers.values() for name in ledger.races}
    found: set[tuple[str, int]] = set()
    result: list[JsonObject] = []
    for envelope in envelopes:
        race = envelope["race"]
        entrants = race.get("entrants")
        season = _season(race, spans, locked) if disqualified else None
        racers = disqualified.get(season, frozenset()) if season is not None else frozenset()
        present = (
            racers & {race_archive.entrant_user_id(entrant) for entrant in entrants}
            if racers and isinstance(entrants, list)
            else frozenset()
        )
        if not present:
            result.append(envelope)
            continue
        found.update((racer, season) for racer in present)
        result.append({**envelope, "race": disqualify_race(race, present)})

    for disqualification in disqualifications:
        if (disqualification.racer, disqualification.season) not in found:
            raise RaceOverridesError(
                f"disqualification of {disqualification.racer} in season "
                f"{disqualification.season}: no race of the season has this racer"
            )
    return result


def disqualify_race(race: JsonObject, racers: frozenset[str]) -> JsonObject:
    """Return a copy of `race` with `racers` disqualified, as racetime.gg does it."""
    kept = [entrant for entrant in race["entrants"] if race_archive.entrant_user_id(entrant) not in racers]
    places = [entrant["place"] for entrant in kept if _is_done_finisher(entrant)]
    renumbered = [
        {**entrant, "place": 1 + sum(place < entrant["place"] for place in places)}
        if _is_done_finisher(entrant)
        else entrant
        for entrant in kept
    ]
    removed = [
        {**entrant, "status": dict(DQ_STATUS), "place": None}
        for entrant in race["entrants"]
        if race_archive.entrant_user_id(entrant) in racers
    ]
    return {**race, "entrants": renumbered + removed}


def _is_done_finisher(entrant: JsonObject) -> bool:
    status = entrant.get("status")
    return (
        isinstance(status, dict)
        and status.get("value") == "done"
        and isinstance(entrant.get("place"), int)
    )


def _season(
    race: JsonObject, spans: list[schedule_archive.SeasonSpan], locked: Mapping[str, int]
) -> int | None:
    if race.get("name") in locked:
        return locked[race["name"]]
    try:
        started_at = race_archive.parse_timestamp(race.get("started_at"), "started_at")
    except ValueError:
        return None
    return schedule_archive.season_of(started_at, spans)


def _racers(racers: frozenset[str]) -> str:
    return ", ".join(sorted(racers)) if racers else "no racers"
