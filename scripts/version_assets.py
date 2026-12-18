#!/usr/bin/env python3
"""Stamp the static site with a content version so browsers refetch after a deploy."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path


SITE_DIR = Path(__file__).resolve().parents[1] / "site"
INDEX_NAME = "index.html"
VERSION_NAME = "version.json"
VERSION_LENGTH = 12
VERSION_META_PATTERN = re.compile(r'(<meta name="app-version" content=")([^"]*)(">)')
# Local relative .css/.js asset URLs only (excludes http(s):// and query-string URLs).
ASSET_REFERENCE_PATTERN = re.compile(
    r'((?:href|src)=")([^":?/]+\.(?:css|js))(?:\?v=[^"]*)?(")'
)


class VersionError(RuntimeError):
    """Raised when the site cannot be stamped with a content version."""


def discover_assets(html: str) -> tuple[str, ...]:
    """Return the unique local .css/.js assets referenced in `html`, in document order."""
    seen: list[str] = []
    for _prefix, asset, _suffix in ASSET_REFERENCE_PATTERN.findall(html):
        if asset not in seen:
            seen.append(asset)
    if not seen:
        raise VersionError(f"{INDEX_NAME} references no local CSS or JS assets")
    return tuple(seen)


def strip_version(html: str) -> str:
    """Return index.html with any existing version stamp removed."""
    html = ASSET_REFERENCE_PATTERN.sub(r"\g<1>\g<2>\g<3>", html)
    return VERSION_META_PATTERN.sub(r"\g<1>\g<3>", html)


def compute_version(
    stripped_html: str, assets: dict[str, bytes], order: tuple[str, ...]
) -> str:
    """Hash the unstamped markup and every discovered asset into one short token."""
    digest = hashlib.sha256()
    digest.update(stripped_html.encode("utf-8"))
    for asset in order:
        digest.update(asset.encode("utf-8"))
        digest.update(assets[asset])
    return digest.hexdigest()[:VERSION_LENGTH]


def apply_version(stripped_html: str, version: str) -> str:
    """Return index.html with every local CSS/JS reference and the meta tag stamped."""
    html = ASSET_REFERENCE_PATTERN.sub(rf"\g<1>\g<2>?v={version}\g<3>", stripped_html)
    html, count = VERSION_META_PATTERN.subn(rf"\g<1>{version}\g<3>", html)
    if count != 1:
        raise VersionError(f"{INDEX_NAME} needs exactly one app-version meta tag")
    return html


def render(site_dir: Path = SITE_DIR) -> tuple[str, str, str]:
    """Return the content version, the stamped index.html, and the version manifest."""
    index_path = site_dir / INDEX_NAME
    if not index_path.is_file():
        raise VersionError(f"{index_path} does not exist")

    stripped = strip_version(index_path.read_text(encoding="utf-8"))
    order = discover_assets(stripped)
    assets: dict[str, bytes] = {}
    for asset in order:
        asset_path = site_dir / asset
        if not asset_path.is_file():
            raise VersionError(f"{asset_path} does not exist")
        assets[asset] = asset_path.read_bytes()

    version = compute_version(stripped, assets, order)
    manifest = json.dumps({"version": version}, separators=(",", ":")) + "\n"
    return version, apply_version(stripped, version), manifest


def is_current(site_dir: Path = SITE_DIR) -> bool:
    """Report whether the committed site already carries its current content version."""
    _version, index_html, manifest = render(site_dir)
    index_path = site_dir / INDEX_NAME
    version_path = site_dir / VERSION_NAME
    if not version_path.is_file():
        return False
    return (
        index_path.read_text(encoding="utf-8") == index_html
        and version_path.read_text(encoding="utf-8") == manifest
    )


def stamp(site_dir: Path = SITE_DIR) -> str:
    """Write the stamped index.html and version manifest, returning the version."""
    version, index_html, manifest = render(site_dir)
    (site_dir / INDEX_NAME).write_text(index_html, encoding="utf-8")
    (site_dir / VERSION_NAME).write_text(manifest, encoding="utf-8")
    return version


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--site",
        type=Path,
        default=SITE_DIR,
        help=f"site directory to stamp (default: {SITE_DIR})",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="exit non-zero when the site needs restamping instead of writing",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        if args.check:
            if is_current(args.site):
                print("Site version stamp is current.")
                return 0
            print(
                "Site version stamp is stale; run python3 scripts/version_assets.py",
                file=sys.stderr,
            )
            return 1
        version = stamp(args.site)
    except VersionError as error:
        print(f"Version stamp failed: {error}", file=sys.stderr)
        return 1

    print(f"Stamped {args.site} with version {version}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
