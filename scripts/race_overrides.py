#!/usr/bin/env python3
"""Disqualify racers by hand, the way racetime.gg's category moderators do.

`race-overrides.json` at the repository root is hand-maintained, like
`badge-overrides.json`. Each disqualification names a racer and a season, and the
build treats every race of that season the racer entered as if a moderator had
disqualified them on racetime.gg, which can no longer happen once a race is recorded.
`load` validates the file on its own, and `apply` checks it against the archive and
the season ledgers and returns the races the build reads. The archive is never changed.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple

# Supports both `python3 scripts/build_stats.py` and `from scripts import race_overrides`.
try:
    from scripts import race_archive, schedule_archive, season_ratings
except ImportError:
    import race_archive
    import schedule_archive
    import season_ratings

JsonObject = dict[str, Any]

OVERRIDES_PATH = Path(__file__).resolve().parents[1] / "race-overrides.json"
SCHEMA_VERSION = 1
ENTRY_KEYS = frozenset({"racer", "season"})
# The status racetime.gg gives an entrant its category moderators disqualify.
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


def load(path: Path = OVERRIDES_PATH) -> list[Disqualification]:
    """Return the disqualifications in file order, or raise RaceOverridesError naming the problem."""

    def fail(problem: str) -> RaceOverridesError:
        return RaceOverridesError(f"{path}: {problem}")

    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as error:
        raise fail("the file is missing") from error
    try:
        body = json.loads(text)
    except json.JSONDecodeError as error:
        raise fail(f"is not valid JSON ({error})") from error
    if not isinstance(body, dict):
        raise fail("must hold a JSON object")
    if set(body) != {"schema_version", "disqualifications"}:
        raise fail(
            "must have exactly the keys schema_version and disqualifications, "
            f"not {sorted(body)}"
        )
    if body["schema_version"] != SCHEMA_VERSION or isinstance(body["schema_version"], bool):
        raise fail(f"schema_version must be {SCHEMA_VERSION}, not {body['schema_version']!r}")
    entries = body["disqualifications"]
    if not isinstance(entries, list):
        raise fail("disqualifications must be a list")

    disqualifications: list[Disqualification] = []
    seen: dict[tuple[str, int], int] = {}
    for number, entry in enumerate(entries, start=1):
        where = f"disqualification {number}"
        if not isinstance(entry, dict):
            raise fail(f"{where} must be an object")
        if set(entry) != ENTRY_KEYS:
            raise fail(f"{where} must have exactly the keys racer and season, not {sorted(entry)}")
        racer = entry["racer"]
        if not isinstance(racer, str) or not racer or racer != racer.strip():
            raise fail(f"{where} racer must be a user ID without surrounding whitespace")
        season = entry["season"]
        if not isinstance(season, int) or isinstance(season, bool) or season < 1:
            raise fail(f"{where} season must be a season number, not {season!r}")
        pair = (racer, season)
        if pair in seen:
            raise fail(f"disqualifications {seen[pair]} and {number} both name {racer} in season {season}")
        seen[pair] = number
        disqualifications.append(Disqualification(racer, season))
    return disqualifications


def by_season(disqualifications: Sequence[Disqualification]) -> dict[int, frozenset[str]]:
    """The disqualified racers' user IDs, by season."""
    seasons: dict[int, set[str]] = {}
    for disqualification in disqualifications:
        seasons.setdefault(disqualification.season, set()).add(disqualification.racer)
    return {season: frozenset(racers) for season, racers in seasons.items()}


def apply(
    envelopes: Sequence[JsonObject],
    disqualifications: Sequence[Disqualification],
    spans: list[schedule_archive.SeasonSpan],
    ledgers: Mapping[int, season_ratings.Ledger],
) -> list[JsonObject]:
    """Return `envelopes` in order, each race with its disqualified entrants applied.

    A race in a season disqualifies the racers named for that season, as `disqualify`
    describes. A race a ledger holds is in that ledger's season; any other race is in
    the season whose span holds its start (`schedule_archive.season_of`). A changed race comes in a
    new envelope; the input is never mutated. Raises RaceOverridesError when a season
    has no span, when no race of the season has the racer, or when a locked season's
    ledger was locked with other disqualifications than the file names: a locked season
    never changes.
    """
    disqualified = by_season(disqualifications)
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

    # A race a ledger holds is in the ledger's season, as `season_ratings.assign` has it.
    locked = {name: ledger.season for ledger in ledgers.values() for name in ledger.races}
    found: set[tuple[str, int]] = set()
    result: list[JsonObject] = []
    for envelope in envelopes:
        race = envelope["race"]
        entrants = race.get("entrants")
        season = _season(race, spans, locked) if disqualified else None
        racers = disqualified.get(season, frozenset()) if season is not None else frozenset()
        # A race without an entrants list is left for the build to refuse.
        present = (
            racers & {_user_id(entrant) for entrant in entrants}
            if racers and isinstance(entrants, list)
            else frozenset()
        )
        if not present:
            result.append(envelope)
            continue
        found.update((racer, season) for racer in present)
        result.append({**envelope, "race": disqualify(race, present)})

    for disqualification in disqualifications:
        if (disqualification.racer, disqualification.season) not in found:
            raise RaceOverridesError(
                f"disqualification of {disqualification.racer} in season "
                f"{disqualification.season}: no race of the season has this racer"
            )
    return result


def disqualify(race: JsonObject, racers: frozenset[str]) -> JsonObject:
    """Return a copy of `race` with `racers` disqualified, as racetime.gg does it.

    Each one gets the DQ status and no place, keeps their finish time, and is listed
    after every other entrant. Every remaining finisher's place becomes one more than
    the number of remaining finishers placed ahead of them, so shared places stay
    shared. Only the fields the build reads change: `status`, `place` and the order.
    """
    kept = [entrant for entrant in race["entrants"] if _user_id(entrant) not in racers]
    places = [entrant["place"] for entrant in kept if _is_finisher(entrant)]
    renumbered = [
        {**entrant, "place": 1 + sum(place < entrant["place"] for place in places)}
        if _is_finisher(entrant)
        else entrant
        for entrant in kept
    ]
    removed = [
        {**entrant, "status": dict(DQ_STATUS), "place": None}
        for entrant in race["entrants"]
        if _user_id(entrant) in racers
    ]
    return {**race, "entrants": renumbered + removed}


def _is_finisher(entrant: JsonObject) -> bool:
    status = entrant.get("status")
    return (
        isinstance(status, dict)
        and status.get("value") == "done"
        and isinstance(entrant.get("place"), int)
    )


def _user_id(entrant: Any) -> str | None:
    user = entrant.get("user") if isinstance(entrant, dict) else None
    return user.get("id") if isinstance(user, dict) else None


def _season(
    race: JsonObject, spans: list[schedule_archive.SeasonSpan], locked: Mapping[str, int]
) -> int | None:
    """The race's season: its ledger's, else the one whose span holds its start, else None.

    A race without a valid start, which no build includes, has none.
    """
    if race.get("name") in locked:
        return locked[race["name"]]
    try:
        started_at = race_archive.parse_timestamp(race.get("started_at"), "started_at")
    except ValueError:
        return None
    return schedule_archive.season_of(started_at, spans)


def _racers(racers: frozenset[str]) -> str:
    return ", ".join(sorted(racers)) if racers else "no racers"
