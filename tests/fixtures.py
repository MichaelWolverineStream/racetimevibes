"""Shared fixture builders and cached committed-data loaders for the test suite."""

import functools
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from scripts import race_archive, schedule_archive


REPO_ROOT = Path(__file__).resolve().parents[1]


@functools.lru_cache(maxsize=1)
def committed_races():
    """Committed race envelopes from archive/, loaded once per test process."""
    return tuple(race_archive.load_races())


@functools.lru_cache(maxsize=1)
def committed_racer_names():
    """Committed archive/racer-names.json, loaded once per test process."""
    return race_archive.load_racer_names()


@functools.lru_cache(maxsize=1)
def committed_schedule():
    """Committed schedule rows, loaded once per test process."""
    return tuple(schedule_archive.load_schedule())


@functools.lru_cache(maxsize=1)
def committed_spans():
    """Season spans derived from the committed schedule."""
    return tuple(schedule_archive.season_spans(committed_schedule()))


@functools.lru_cache(maxsize=1)
def committed_race_starts():
    """Mapping of archived race name to parsed UTC start datetime."""
    return {
        envelope["race"]["name"]: race_archive.parse_timestamp(
            envelope["race"]["started_at"], "started_at"
        )
        for envelope in committed_races()
    }


@functools.lru_cache(maxsize=1)
def committed_participants():
    """Committed site/data/participants.json, loaded once per test process."""
    return json.loads((REPO_ROOT / "site" / "data" / "participants.json").read_text(encoding="utf-8"))


@functools.lru_cache(maxsize=1)
def committed_race_stats():
    """Committed site/data/race-stats.json, loaded once per test process."""
    return json.loads((REPO_ROOT / "site" / "data" / "race-stats.json").read_text(encoding="utf-8"))


def slot(slot_id, race_id, started_at, mode=1, season=1):
    """Build a schedule slot row for an ISO-8601 UTC start timestamp."""
    moment = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
    return {
        "id": slot_id,
        "raceId": race_id,
        "season": season,
        "time": str(int(moment.timestamp())),
        "mode": mode,
    }


def entrant(user_id, *, status="done", place=None, finish_time=None, user=None):
    """Build a racetime entrant object."""
    return {
        "user": {"id": user_id, "name": user_id} if user is None else user,
        "status": {"value": status},
        "place": place,
        "finish_time": finish_time,
    }


class JsonFileTestCase(unittest.TestCase):
    """Test case base with a temporary JSON file and an assertRejected helper."""

    FILENAME = "data.json"
    LOADER = None
    ERROR = ValueError

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / self.FILENAME

    def write(self, body):
        text = body if isinstance(body, str) else json.dumps(body)
        self.path.write_text(text, encoding="utf-8")
        return self.path

    def assertRejected(self, body, pattern=None):
        with self.assertRaisesRegex(self.ERROR, pattern or self.FILENAME):
            self.__class__.LOADER(self.write(body))
