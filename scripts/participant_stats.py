#!/usr/bin/env python3
"""Build the per-racer leaderboard dataset from fetched ladder races."""

from __future__ import annotations

import re
import statistics
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

# Supports both `python3 scripts/build_stats.py` and `from scripts import participant_stats`.
try:
    from scripts import (
        avatar_mirror,
        badge_overrides as badge_overrides_module,
        featured,
        highlights,
        ladder_rating,
        pokemon_avatars,
        schedule_archive,
        season_names as season_names_module,
        season_ratings,
    )
except ImportError:
    import avatar_mirror
    import badge_overrides as badge_overrides_module
    import featured
    import highlights
    import ladder_rating
    import pokemon_avatars
    import schedule_archive
    import season_names as season_names_module
    import season_ratings


PARTICIPANT_SCHEMA_VERSION = 23
# At least two days of runway even at one slot an hour, so a page built up to two hours
# earlier still has races to show.
UPCOMING_SLOTS = 48
STATUS_CODES = {"done": 0, "dnf": 1, "dq": 2}
OTHER_STATUS_CODE = 3
DONE_STATUS_CODE = STATUS_CODES["done"]
DQ_STATUS_CODE = STATUS_CODES["dq"]
ALL_MODES = "all"
DURATION_PATTERN = re.compile(
    r"^P(?!$)(?:(\d+(?:\.\d+)?)D)?"
    r"(?:T(?!$)(?:(\d+(?:\.\d+)?)H)?(?:(\d+(?:\.\d+)?)M)?(?:(\d+(?:\.\d+)?)S)?)?$"
)

JsonObject = dict[str, Any]


class ParticipantDataError(RuntimeError):
    """Raised when entrant data cannot produce a trustworthy leaderboard."""


def parse_finish_seconds(value: str | None) -> float | None:
    """Convert an ISO 8601 duration such as PT1H23M45.6S into exact seconds."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ParticipantDataError(f"Finish time {value!r} is not a string")
    match = DURATION_PATTERN.match(value)
    if not match:
        raise ParticipantDataError(f"Finish time {value!r} is not an ISO 8601 duration")
    days, hours, minutes, seconds = (
        float(part) if part else 0.0 for part in match.groups()
    )
    return days * 86400 + hours * 3600 + minutes * 60 + seconds


def _status_value(entrant: JsonObject) -> str:
    status = entrant.get("status")
    value = status.get("value") if isinstance(status, dict) else None
    return value if isinstance(value, str) and value else "unknown"


def _entrant_identity(entrant: JsonObject) -> tuple[str, str] | None:
    user = entrant.get("user")
    if not isinstance(user, dict):
        return None
    user_id = user.get("id")
    if not isinstance(user_id, str) or not user_id:
        return None
    name = user.get("name")
    if not isinstance(name, str) or not name.strip():
        return user_id, user_id
    return user_id, name.strip()


def _has_comment(entrant: JsonObject) -> bool:
    """True for a comment that isn't blank, the ones the comments dataset keeps."""
    text = entrant.get("comment")
    return isinstance(text, str) and bool(text.strip())


def _entrant_place(entrant: JsonObject, race_name: str) -> int | None:
    place = entrant.get("place")
    if place is None:
        return None
    if not isinstance(place, int) or isinstance(place, bool) or place < 1:
        raise ParticipantDataError(
            f"Race {race_name} has entrant place {place!r} that is not a positive integer"
        )
    return place


def racer_ids(race: JsonObject) -> frozenset[str]:
    """Return the user IDs of a race's identified entrants, rejecting the records `_race_entries` rejects for identity."""
    race_name = race.get("name", "<unnamed>")
    ids = set()
    for entrant in race["entrants"]:
        if not isinstance(entrant, dict):
            raise ParticipantDataError(f"Race {race_name} contains a malformed entrant record")
        identity = _entrant_identity(entrant)
        if identity is None:
            continue
        if identity[0] in ids:
            raise ParticipantDataError(f"Race {race_name} contains a duplicate entrant user ID")
        ids.add(identity[0])
    return frozenset(ids)


def _race_entries(race: JsonObject, diagnostics: Counter[str]) -> list[list[Any]]:
    race_name = race.get("name", "<unnamed>")
    entrants = race.get("entrants")
    if not isinstance(entrants, list):
        raise ParticipantDataError(f"Race {race_name} is missing its entrants array")

    entries: list[list[Any]] = []
    seen: set[str] = set()
    for entrant in entrants:
        if not isinstance(entrant, dict):
            raise ParticipantDataError(
                f"Race {race_name} contains a malformed entrant record"
            )
        status_value = _status_value(entrant)
        diagnostics[f"status:{status_value}"] += 1
        identity = _entrant_identity(entrant)
        if identity is None:
            diagnostics["unidentified_entry_count"] += 1
            continue
        user_id, name = identity
        if user_id in seen:
            raise ParticipantDataError(
                f"Race {race_name} contains a duplicate entrant user ID"
            )
        seen.add(user_id)
        status_code = STATUS_CODES.get(status_value, OTHER_STATUS_CODE)
        place = _entrant_place(entrant, race_name)
        seconds = parse_finish_seconds(entrant.get("finish_time"))
        if status_code == DONE_STATUS_CODE:
            if place is None:
                diagnostics["finishes_without_place"] += 1
            if seconds is None:
                diagnostics["finishes_without_time"] += 1
        entries.append([user_id, name, place, status_code, seconds])
    return entries


def _is_finisher(place: int | None, status_code: int) -> bool:
    return status_code == DONE_STATUS_CODE and place is not None


def _blank_row(player_index: int) -> JsonObject:
    return {
        "p": player_index,
        "races": 0,
        "dnf": 0,
        "dq": 0,
        "wins": 0,
        "diamond": 0,
        "gold": 0,
        "silver": 0,
        "bronze": 0,
        "times": [],
    }


def _finalize_row(row: JsonObject) -> JsonObject:
    times = row.pop("times")
    return row | {
        "podiums": sum(row[name] for name in highlights.MEDALS),
        "median_seconds": statistics.median(times) if times else None,
    }


def _add_entry(
    totals: dict[int, JsonObject], race: JsonObject, entry: tuple | list
) -> None:
    """Add one race entry to a leaderboard's totals, starting the racer's row on first sight."""
    player_index, place, status_code, seconds, *_rating = entry
    row = totals.get(player_index)
    if row is None:
        row = totals[player_index] = _blank_row(player_index)
    row["races"] += 1
    if _is_finisher(place, status_code):
        if seconds is not None:
            row["times"].append(seconds)
        if place == 1:
            row["wins"] += 1
        earned = highlights.medal(place, race["n"])
        if earned is not None:
            row[earned] += 1
    elif status_code == DQ_STATUS_CODE:
        row["dq"] += 1
    else:
        row["dnf"] += 1


def _ranked_rows(totals: dict[int, JsonObject], players: list[JsonObject]) -> list[JsonObject]:
    rows = [_finalize_row(row) for row in totals.values()]
    rows.sort(
        key=lambda row: (
            -row["diamond"],
            -row["gold"],
            -row["silver"],
            -row["bronze"],
            -row["races"],
            players[row["p"]]["name"].casefold(),
        )
    )
    return rows


def _leaderboards(
    races: list[JsonObject],
    players: list[JsonObject],
    modes: list[str],
    mode_index: Mapping[str, int],
) -> list[JsonObject]:
    """Return the all-modes leaderboard, then one per mode, from a single pass over the races.

    Each board's totals start a racer's row at their first race on that board, which
    is the order the stable sort falls back to on ties.
    """
    all_totals: dict[int, JsonObject] = {}
    mode_totals: dict[int, dict[int, JsonObject]] = {mode_index[mode]: {} for mode in modes}
    for race in races:
        in_mode = mode_totals.get(race["m"])
        for entry in race["e"]:
            _add_entry(all_totals, race, entry)
            if in_mode is not None:
                _add_entry(in_mode, race, entry)
    boards = [{"mode": ALL_MODES, "rows": _ranked_rows(all_totals, players)}]
    for mode in modes:
        boards.append({"mode": mode, "rows": _ranked_rows(mode_totals[mode_index[mode]], players)})
    return boards


def _rating_fields(rating: ladder_rating.PlayerRating | None) -> JsonObject:
    """Return a player's published rating fields; an unrated racer has no rating and 0 finishes."""
    if rating is None:
        return {"rating": None, "mu": None, "sigma": None, "finishes": 0}
    return {
        "rating": rating.rating,
        "mu": rating.mu,
        "sigma": rating.sigma,
        "finishes": rating.finishes,
    }


def _mode_rating_fields(rating: ladder_rating.PlayerRating | None) -> JsonObject:
    """Return a mode rating's published fields: its points and finishes, not μ or σ."""
    fields = _rating_fields(rating)
    return {"rating": fields["rating"], "finishes": fields["finishes"]}


def _upcoming(
    schedule: list[JsonObject],
    schedule_modes: list[JsonObject],
    staged: list[JsonObject],
    spans: list[schedule_archive.SeasonSpan],
    modes: list[str],
) -> list[list]:
    """The latest started slot, then the next scheduled slots, as [time, mode name,
    published mode index, season].

    Anchored on the newest included race, never the clock, so a rebuild is identical:
    the last slot at or before it, then the UPCOMING_SLOTS slots after it. The page
    tells started slots from those still to come by its own clock.
    """
    newest_started_at = max(row["started_at"] for row in staged)
    listed = {mode["id"]: mode for mode in schedule_modes}
    latest = schedule_archive.latest_started_slot(schedule, newest_started_at)
    later = schedule_archive.upcoming_slots(schedule, newest_started_at, UPCOMING_SLOTS)
    upcoming = []
    for row in ([latest] if latest is not None else []) + later:
        mode = listed.get(row["mode"])
        if mode is None:
            raise ParticipantDataError(
                f"Schedule slot {row['id']} names mode {row['mode']}, which is not listed"
            )
        category = schedule_archive.mode_category(mode)
        upcoming.append(
            [
                int(row["time"]),
                mode["name"],
                modes.index(category) if category in modes else None,
                schedule_archive.season_of(schedule_archive.slot_time(row), spans),
            ]
        )
    return upcoming


def build_participant_payload(
    contexts: list[JsonObject],
    *,
    source_url: str,
    timezone_label: str,
    timezone_name: str,
    generated_at: datetime | None = None,
    current_names: Mapping[str, str] | None = None,
    envelopes: list[JsonObject] | None = None,
    avatar_observations: Mapping[str, list[str | None]] | None = None,
    bios: Mapping[str, list] | None = None,
    pokemon: pokemon_avatars.Catalogue | None = None,
    schedule: list[JsonObject] | None = None,
    ledgers: Mapping[int, season_ratings.Ledger] | None = None,
    schedule_modes: list[JsonObject] | None = None,
    season_names: Mapping[int, str] | None = None,
    badge_overrides: Sequence[badge_overrides_module.Override] | None = None,
    featured_barred: frozenset[str] = frozenset(),
    preset_slots: list[JsonObject] | None = None,
    schedule_counted_through: str | None = None,
) -> JsonObject:
    """Build the racer leaderboard payload from included race contexts.

    A racer is shown under their name in `current_names` when present, otherwise
    under the name on their most recent race. Their avatar is the file name that
    `avatar_mirror.mirror_name` gives their most recently observed avatar URL, taken
    from every archived race file in `envelopes` and from `avatar_observations`.
    Given a Pokémon `pokemon` catalogue, `pokemon_avatars.assign` replaces it with the
    favourite Pokémon their entry in `bios` names, or a random one if the favourite is
    `random`, and gives a racer with neither a random Pokémon; racers are ordered by
    their first included race, then user ID.

    Given the ladder `schedule`, every race also gets its season and its entrants'
    season ratings (see `season_ratings`); `ledgers` hold the seasons already locked.
    Without a schedule no race has a season.

    `season_names` holds the animals that name seasons from 11 on. The last slot of the
    schedule at or before the newest included race, then the next UPCOMING_SLOTS slots
    after it, are published as `upcoming`, each mode named by the `schedule_modes` row
    it points to.

    `badge_overrides` are badges given by hand (see `badge_overrides`): each unlocks in
    its racer's last race on its date, and its note is published in `badge_notes`.
    `featured_barred` are user IDs never picked as the Featured racer (see
    `featured.replay`).

    `preset_slots` are the build's per season, mode and preset slot counts, published
    in `preset_slots` as rows [season, mode index, preset, scheduled, started] with the
    day the schedule was counted through (`schedule_counted_through`, an ISO time).
    Without them the rows are empty.
    """
    if not contexts:
        raise ParticipantDataError("No races were supplied for the racer leaderboard")

    diagnostics: Counter[str] = Counter()
    ordered = sorted(
        contexts,
        key=lambda context: (context["started_at"], context["race"].get("name") or ""),
    )

    names: dict[str, str] = {}
    first_race: dict[str, int] = {}
    staged: list[JsonObject] = []
    for race_number, context in enumerate(ordered):
        race = context["race"]
        entries = _race_entries(race, diagnostics)
        for user_id, name, *_rest in entries:
            names[user_id] = name
            first_race.setdefault(user_id, race_number)
        commenters: set[str] = set()
        for entrant in race["entrants"]:
            identity = _entrant_identity(entrant)
            if identity is not None and _has_comment(entrant):
                commenters.add(identity[0])
        staged.append(
            {
                "r": race.get("name"),
                "started_at": context["started_at"],
                "mode": context["mode"],
                "preset": context.get("preset"),
                "d": context["local_started_at"].date().isoformat(),
                "h": context["local_started_at"].hour,
                "n": len(race["entrants"]),
                "entries": entries,
                "commenters": commenters,
            }
        )

    if not names:
        raise ParticipantDataError("No identified racers remained after validation")
    for user_id, name in (current_names or {}).items():
        if user_id in names:
            names[user_id] = name

    racetime_urls = avatar_mirror.current_avatar_urls(envelopes or [], avatar_observations or {})
    avatars = {user_id: avatar_mirror.mirror_name(url) for user_id, url in racetime_urls.items()}
    if pokemon is not None:
        order = sorted(names, key=lambda user_id: (first_race[user_id], user_id))
        avatars.update(pokemon_avatars.assign(order, set(avatars), bios or {}, pokemon))

    ordered_players = sorted(names.items(), key=lambda item: (item[1].casefold(), item[0]))
    players = [{"id": user_id, "name": name} for user_id, name in ordered_players]
    player_index = {user_id: index for index, (user_id, _name) in enumerate(ordered_players)}

    # Racers whose avatar changed, newest first. A favourite change always counts. An
    # upload change, including its removal, counts unless a favourite hides the upload;
    # a favourite of `random` hides it too.
    # Random Pokémon picks never count: they can reshuffle when other racers change.
    zone = ZoneInfo(timezone_name)
    upload_changes = avatar_mirror.avatar_change_times(envelopes or [], avatar_observations or {})
    favourite_changes: dict[str, datetime] = {}
    favourite_holders: set[str] = set()
    if pokemon is not None:
        favourite_changes = pokemon_avatars.favourite_change_times(bios or {}, pokemon)
        favourite_holders = {
            user_id
            for user_id, favourite in pokemon_avatars.current_favourites(bios or {}, pokemon).items()
            if favourite is not None
        }
    changed = []
    for user_id, index in player_index.items():
        if user_id not in avatars:  # nothing published, e.g. no catalogue and no upload
            continue
        times = [favourite_changes.get(user_id)]
        if user_id not in favourite_holders:
            times.append(upload_changes.get(user_id))
        times = [changed_at for changed_at in times if changed_at is not None]
        if times:
            changed.append((max(times), index))
    changed.sort(key=lambda item: (-item[0].timestamp(), item[1]))
    avatar_changes = [
        [index, changed_at.astimezone(zone).date().isoformat()] for changed_at, index in changed
    ]

    modes = sorted({row["mode"] for row in staged})
    mode_index = {mode: index for index, mode in enumerate(modes)}

    preset_keys = sorted(
        {(mode_index[row["mode"]], row["preset"]) for row in staged if row["preset"]},
        key=lambda key: (key[0], key[1].casefold(), key[1]),
    )
    preset_index = {key: index for index, key in enumerate(preset_keys)}
    presets = [{"m": mode, "n": name} for mode, name in preset_keys]

    records = [
        {
            "r": row["r"],
            "m": mode_index[row["mode"]],
            "mode": row["mode"],
            "d": row["d"],
            "h": row["h"],
            # The exact start, for the Rando Sicko window and the published `u`.
            "started_at": row["started_at"],
            "n": row["n"],
            "p": preset_index.get((mode_index[row["mode"]], row["preset"])),
            "e": [
                (player_index[user_id], place, status_code, seconds)
                for user_id, _name, place, status_code, seconds in row["entries"]
            ],
            # Who left a comment, for the Yap badge; never published.
            "c": {player_index[user_id] for user_id in row["commenters"]},
            # Each entrant's name as archived with this race, so a later rename never
            # changes the alphabetical badges; never published.
            "names": {player_index[user_id]: name for user_id, name, *_ in row["entries"]},
        }
        for row in staged
    ]
    diagnostics["races_without_preset"] = sum(1 for record in records if record["p"] is None)

    ratings = ladder_rating.rate(records, len(players))
    mode_ratings = ladder_rating.rate_by_mode(records, len(players))

    # Seasons: each race's season, and its entrants' points in the season and in the
    # season's mode, as computed now or as a locked season's ledger holds them.
    schedule = schedule or []
    ledgers = ledgers or {}
    spans = schedule_archive.season_spans(schedule)
    season_races = [
        season_ratings.Race(
            row["r"],
            row["started_at"],
            row["mode"],
            tuple(user_id for user_id, *_rest in row["entries"]),
        )
        for row in staged
    ]
    assignment = season_ratings.assign(season_races, spans, ledgers)
    # A locked season's points come from its ledger (overlay ignores what is computed),
    # so skip rating its races: they count as outside every season here only.
    to_rate = [None if season in ledgers else season for season in assignment.seasons]
    season_points = season_ratings.overlay(
        season_races,
        assignment.seasons,
        ladder_rating.rate_by_season(records, len(players), to_rate).points(),
        ledgers,
    )
    upcoming = _upcoming(schedule, schedule_modes or [], staged, spans, modes)
    by_hand = badge_overrides_module.resolve(badge_overrides or [], records, players)
    derived = highlights.compute(
        records,
        players=players,
        modes=modes,
        presets=presets,
        ratings=ratings,
        seasons=assignment.seasons,
        granted=by_hand.granted,
    )

    for index, (player, (user_id, _name)) in enumerate(zip(players, ordered_players)):
        rating = ratings.players[index]
        if user_id in avatars:
            player["a"] = avatars[user_id]
        player.update(_rating_fields(rating))
        player["mode_ratings"] = {
            str(mode): _mode_rating_fields(by_player[index])
            for mode, by_player in mode_ratings.players.items()
            if by_player[index] is not None
        }
        player.update(derived["players"][index])
        if index in by_hand.notes:
            player["badge_notes"] = by_hand.notes[index]

    races = []
    for index, record in enumerate(records):
        points = season_points[index] or [(None, None)] * len(record["e"])
        race_row = {
            "r": record["r"],
            "m": record["m"],
            "d": record["d"],
            "u": int(record["started_at"].timestamp()),
            "n": record["n"],
            "p": record["p"],
            "e": [
                [
                    player,
                    place,
                    status_code,
                    None if seconds is None else round(seconds),
                    ratings.display(after),
                    mode_ratings.display(mode_after),
                    season_after,
                    season_mode_after,
                ]
                for (player, place, status_code, seconds), after, mode_after, (
                    season_after,
                    season_mode_after,
                ) in zip(
                    record["e"], ratings.post[index], mode_ratings.post[index], points
                )
            ],
        }
        if assignment.seasons[index] is not None:
            race_row["s"] = assignment.seasons[index]
        if derived["race_tags"][index]:
            race_row["t"] = derived["race_tags"][index]
        if derived["race_repeats"][index]:
            race_row["b"] = derived["race_repeats"][index]
        races.append(race_row)

    leaderboards = _leaderboards(races, players, modes, mode_index)

    generated = (generated_at or datetime.now(UTC)).astimezone(UTC)
    status_counts = {
        key.removeprefix("status:"): value
        for key, value in sorted(diagnostics.items())
        if key.startswith("status:")
    }

    return {
        "schema_version": PARTICIPANT_SCHEMA_VERSION,
        "generated_at": generated.isoformat().replace("+00:00", "Z"),
        "source_url": source_url,
        "timezone": {"label": timezone_label, "name": timezone_name},
        "modes": modes,
        "presets": [
            preset | stats for preset, stats in zip(presets, derived["preset_stats"])
        ],
        "hardest_preset": derived["hardest_preset"],
        "preset_min_races": highlights.PRESET_MIN_RACES,
        "blowout_min_field": highlights.BLOWOUT_MIN_FIELD,
        "medal_tiers": [[field, list(medals)] for field, medals in highlights.MEDAL_TIERS],
        "players": players,
        "avatar_changes": avatar_changes,
        "races": races,
        "leaderboards": leaderboards,
        "badges": derived["badges"],
        "records": derived["records"],
        "facts": derived["facts"],
        # The coming featured racers, each with their current bio (see featured.published).
        "featured": featured.published(
            races, [player["id"] for player in players], modes, bios or {}, featured_barred
        ),
        "rating": ratings.params,
        "seasons": season_ratings.published_seasons(
            assignment.seasons, [record["d"] for record in records], spans, ledgers
        ),
        "season_names": season_names_module.published_names(season_names or {}),
        "upcoming": upcoming,
        "preset_slots": {
            "counted_through": schedule_counted_through,
            "rows": [
                [
                    row["season"],
                    modes.index(row["mode"]) if row["mode"] in modes else None,
                    row["preset"],
                    row["scheduled_count"],
                    row["started_count"],
                ]
                for row in preset_slots or []
            ],
        },
        "diagnostics": {
            "race_count": len(races),
            "player_count": len(players),
            "entry_count": sum(len(race["e"]) for race in races),
            "unidentified_entry_count": diagnostics["unidentified_entry_count"],
            "finishes_without_place": diagnostics["finishes_without_place"],
            "finishes_without_time": diagnostics["finishes_without_time"],
            "races_without_preset": diagnostics["races_without_preset"],
            "seasons": {
                "stray_slots": schedule_archive.stray_slots(schedule, spans),
                "races_without_season": assignment.seasons.count(None),
                "left_out_of_locked_seasons": assignment.left_out,
                "mismatched_locked_races": assignment.mismatched,
            },
            "status_counts": status_counts,
            "highlights": derived["diagnostics"],
        },
    }
