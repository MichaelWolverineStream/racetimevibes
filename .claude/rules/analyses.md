---
paths:
  - "scripts/schedule_planner.py"
  - "schedule-plan.json"
  - "tests/analyses/**"
---

# Standalone analyses

- **Spec:** `docs/analyses.md`. Update it in the same change.
- The build never runs `schedule_planner.py`, and it changes nothing in `site/`.
- `schedule_planner.py` reads `schedule-plan.json` and the schedule mirror, and writes CSV/JSON proposals and text summaries.
- Test with `python3 -m unittest discover -s tests/analyses`. The suite has no `__init__.py`, and its shared fixtures are in `tests/analyses/schedule_fixtures.py`.
- `tests/analyses/test_rating_monitors.py` holds statistics over the growing archive. They run locally and never block a deploy; never move them into `tests/`. Test placement follows `docs/testing.md`.
