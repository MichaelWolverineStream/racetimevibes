#!/usr/bin/env python3
"""Convert badge art to the site standard: 128x128 transparent WebP (plus a still if animated)."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# Supports both `python3 scripts/badge_images.py` and `from scripts import badge_images`.
try:
    from scripts import avatar_mirror
except ImportError:
    import avatar_mirror


DEFAULT_OUT_DIR = Path(__file__).resolve().parents[1] / "site" / "assets" / "badges"
SIZE = 128
SVG_DENSITY = 1152
SMOOTH_QUALITY = 90
ANIMATED_QUALITY = 80
LOSSLESS_OPTIONS = ["-define", "webp:lossless=true", "-define", "webp:method=6"]


class BadgeImageError(RuntimeError):
    """Raised when a badge image cannot be read or converted."""


def read_webp(path: Path) -> avatar_mirror.WebpInfo:
    """Return WebP header metadata for `path`, raising BadgeImageError if unreadable."""
    try:
        return avatar_mirror.webp_info(path.read_bytes())
    except (OSError, ValueError) as error:
        raise BadgeImageError(f"{path.name}: {error}") from error


def is_standard_webp(path: Path) -> bool:
    """True for a WebP on a 128x128 canvas that is static or loops forever."""
    info = read_webp(path)
    return (info.width, info.height) == (SIZE, SIZE) and (not info.animated or info.loop == 0)


def _lossy_options(quality: int) -> list[str]:
    return [
        "-quality",
        str(quality),
        "-define",
        "webp:method=6",
        "-define",
        "webp:use-sharp-yuv=true",
    ]


def encode_options(source: Path, pixel_art: bool) -> list[str]:
    """Return the resize and encoder options for the chosen treatment."""
    if source.suffix.lower() == ".svg":
        return ["-filter", "Lanczos", "-resize", f"{SIZE}x{SIZE}", *LOSSLESS_OPTIONS]
    if pixel_art:
        data = subprocess.run(
            ["magick", "identify", "-format", "%w %h\n", f"{source}[0]"],
            capture_output=True, text=True, check=True,
        ).stdout.split()
        factor = -(-SIZE // max(int(data[0]), int(data[1])))
        return [
            "-filter", "point", "-resize", f"{factor * 100}%",
            "-filter", "Lanczos", "-resize", f"{SIZE}x{SIZE}",
            *LOSSLESS_OPTIONS,
        ]
    return ["-filter", "Lanczos", "-resize", f"{SIZE}x{SIZE}", *_lossy_options(SMOOTH_QUALITY)]


def convert(source: Path, target: Path, options: list[str], frame: int | None) -> None:
    """Write target from source; frame keeps only that frame, None keeps them all."""
    command = ["magick"]
    if source.suffix.lower() == ".svg":
        command += ["-background", "none", "-density", str(SVG_DENSITY)]
    command += [str(source), "-coalesce"]
    if frame is not None:
        if frame > 0:
            command += ["-delete", f"0-{frame - 1}"]
        command += ["-delete", "1--1"]
    command += options
    command += ["-background", "none", "-gravity", "center", "-extent", f"{SIZE}x{SIZE}", "-loop", "0", str(target)]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        raise BadgeImageError(f"magick failed for {source}: {result.stderr.strip()}")


def _write_smallest_still(
    main_path: Path, still_path: Path, still_frame: int, *, pixel_art: bool
) -> None:
    """Write the still frame of an animated badge, keeping pixel art lossless."""
    is_lossless_source = pixel_art or (b"VP8L" in main_path.read_bytes() and b"VP8 " not in main_path.read_bytes())
    if is_lossless_source:
        convert(main_path, still_path, LOSSLESS_OPTIONS, still_frame)
        return
    with tempfile.TemporaryDirectory() as directory:
        lossy = Path(directory) / "lossy.webp"
        lossless = Path(directory) / "lossless.webp"
        convert(main_path, lossy, _lossy_options(SMOOTH_QUALITY), still_frame)
        convert(main_path, lossless, LOSSLESS_OPTIONS, still_frame)
        chosen = lossy if lossy.stat().st_size <= lossless.stat().st_size else lossless
        shutil.copyfile(chosen, still_path)


def convert_badge(source: Path, badge_id: str, out_dir: Path, pixel_art: bool, still_frame: int) -> bool:
    """Convert `source` into `out_dir`; return True when a separate `-still.webp` was written."""
    main_path = out_dir / f"{badge_id}.webp"
    still_path = out_dir / f"{badge_id}-still.webp"
    out_dir.mkdir(parents=True, exist_ok=True)
    options = encode_options(source, pixel_art)
    if source.suffix.lower() == ".webp" and is_standard_webp(source):
        shutil.copyfile(source, main_path)
    else:
        convert(source, main_path, options, None)
    if read_webp(main_path).animated:
        _write_smallest_still(main_path, still_path, still_frame, pixel_art=pixel_art)
        return True
    if still_path.exists():
        still_path.unlink()
    return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("badge_id")
    parser.add_argument("--pixel-art", action="store_true", help="upscale by whole factors first")
    parser.add_argument("--still-frame", type=int, default=0, help="frame used for the still")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    args = parser.parse_args(argv)
    if shutil.which("magick") is None:
        print("error: ImageMagick 7 (`magick`) is not on PATH", file=sys.stderr)
        return 1
    if not args.source.is_file():
        print(f"error: source not found: {args.source}", file=sys.stderr)
        return 1
    try:
        animated = convert_badge(args.source, args.badge_id, args.out_dir, args.pixel_art, args.still_frame)
    except (BadgeImageError, subprocess.CalledProcessError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    suffix = " and -still.webp" if animated else ""
    print(f"wrote {args.out_dir / args.badge_id}.webp{suffix}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
