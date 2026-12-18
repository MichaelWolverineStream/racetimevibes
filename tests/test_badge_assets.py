import unittest
from pathlib import Path

from scripts import avatar_mirror, badge_images, highlights


SITE_DIR = Path(__file__).resolve().parents[1] / "site"
BADGE_DIR = SITE_DIR / "assets" / "badges"


class CommittedBadgeAssetTests(unittest.TestCase):
    def test_every_badge_has_standard_image_and_still_if_animated(self):
        for badge in highlights.BADGES:
            image_rel, still_rel = highlights.badge_image_paths(badge.id)
            image = SITE_DIR / image_rel
            with self.subTest(badge=badge.id, file=image.name):
                self.assertTrue(image.is_file())
                info = avatar_mirror.webp_info(image.read_bytes())
                self.assertEqual((info.width, info.height), (badge_images.SIZE, badge_images.SIZE))
            if info.animated:
                with self.subTest(badge=badge.id, check="loop"):
                    self.assertEqual(info.loop, 0)
                with self.subTest(badge=badge.id, check="still"):
                    self.assertIsNotNone(still_rel)
                    still = SITE_DIR / still_rel
                    self.assertTrue(still.is_file())
                    still_info = avatar_mirror.webp_info(still.read_bytes())
                    self.assertEqual((still_info.width, still_info.height), (badge_images.SIZE, badge_images.SIZE))
                    self.assertFalse(still_info.animated)
            else:
                with self.subTest(badge=badge.id, check="no-duplicate-still"):
                    self.assertIsNone(still_rel)
                    self.assertFalse((BADGE_DIR / f"{badge.id}-still.webp").exists())

    def test_folder_holds_only_badge_images(self):
        expected = {
            Path(p).name
            for badge in highlights.BADGES
            for p in highlights.badge_image_paths(badge.id)
            if p is not None
        }
        self.assertEqual({p.name for p in BADGE_DIR.iterdir() if not p.name.startswith(".")}, expected)


if __name__ == "__main__":
    unittest.main()
