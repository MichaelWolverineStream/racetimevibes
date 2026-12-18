---
paths:
  - ".github/workflows/**"
  - "scripts/version_assets.py"
  - "tests/test_version_assets.py"
  - "scripts/publish_site.py"
  - "tests/test_publish_site.py"
---

# Workflows and asset versioning

- **Spec:** `docs/operations.md` (refresh steps, options, versioning, tests, deployment, the scheduled refresh). Update it in the same change as any trigger, schedule, input or commit rule.
- Keep `update-data.yml`'s `Committed*` check step (after the avatar mirror, before the commit) without `continue-on-error`: a failure must commit nothing.
- In `update-data.yml` the bio sync runs after the schedule sync, because it reads the schedule's season spans.
- `update-data.yml` is the only caller of `build_stats.py --lock-seasons`. Its pushes use `GITHUB_TOKEN`, which triggers no workflow, so it starts **Deploy GitHub Pages** itself.
- `update-bios.yml` has no `concurrency` group on purpose: the same group as its callee would deadlock.
- `version_assets.py` auto-discovers every local `.css` and `.js` asset referenced in `site/index.html`, hashes `index.html` and those files into one token, rewrites every reference to `?v=<token>` and writes `site/version.json`. The Barlow fonts are not stamped.
- `pages.yml` deploys the copy `publish_site.py` writes to `$RUNNER_TEMP/site`: `site/` (skipping `.DS_Store` and `.claude`) with every CSS comment line removed, and nothing else changed. Keep that step after the tests and the upload pointed at its output. Stamps hash the source, not the copy.
