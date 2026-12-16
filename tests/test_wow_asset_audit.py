import importlib.util
import io
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

spec=importlib.util.spec_from_file_location("wow_asset_audit", Path(__file__).resolve().parents[1]/"scripts/audit-wow-assets.py")
audit=importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


class PublicAssetAuditTests(unittest.TestCase):
    def test_manifest_only_approved_deduplicated_public_urls(self):
        urls=audit.manifest()
        self.assertEqual(urls, sorted(set(urls)))
        self.assertTrue(all(audit.allowed_source(url) for url in urls))
        self.assertTrue(audit.VERIFIED_FOREVER_ART.issubset(urls))
        self.assertTrue(all("/character/" not in url and "/avatars/" not in url for url in urls))
        self.assertIn(266153,audit.tracker_items())
        self.assertIn(271789,audit.tracker_items())

    def test_raster_is_not_semantic_verification(self):
        out=io.BytesIO()
        Image.new("RGB",(2,3),(10,20,30)).save(out,format="PNG")
        with patch.object(audit,"read_public",return_value=(out.getvalue(),200,"image/png")):
            row=audit.probe_image(audit.ICON_ROOT+"inv_staff_13.jpg")
        self.assertEqual((row["status"],row["width"],row["height"]),("raster",2,3))
        self.assertEqual(row["identity"],"unverified")

    def test_invalid_source_and_non_raster(self):
        with patch.object(audit,"read_public",return_value=(b"<html>not an image</html>",200,"text/html")) as read:
            self.assertEqual(audit.probe_image("https://example.invalid/a.png")["status"],"rejected")
            read.assert_not_called()
            self.assertEqual(audit.probe_image(audit.ICON_ROOT+"inv_staff_13.jpg")["status"],"error")
