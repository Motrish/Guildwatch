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

    def test_tracker_evidence_covers_every_signed_route_and_detects_drift(self):
        rows = [{"item_id": 7191, "status": "metadata", "icon": "inv_misc_gear_03"},
                {"item_id": 8170, "status": "metadata", "icon": "inv_staff_13"},
                {"item_id": 266143, "status": "metadata", "icon": ""}]
        good = audit.named_icon_sources("inv_misc_gear_03")[0]
        bad = audit.named_icon_sources(audit.TRACKER_ITEM_ICON_NAMES[8170])[0]
        images = [{"url": good, "status": "raster", "identity": "unverified"},
                  {"url": bad, "status": "raster", "identity": "matches_questionmark_reference"},
                  {"url": audit.FOREVER_HEXXED_ART, "status": "raster", "identity": "unverified"}]
        report = {(r["kind"], r["id"]): r for r in audit.tracker_media_evidence(rows, images)}
        self.assertEqual(len(report), 42)
        self.assertTrue(all(r["sources"] and all(audit.allowed_source(u) for u in r["sources"])
                            for r in report.values()))
        self.assertEqual(report["item", 7191]["evidence"], "metadata_match")
        self.assertEqual(report["item", 7191]["available_sources"], [good])
        self.assertEqual(report["item", 8170]["evidence"], "metadata_mismatch")
        self.assertFalse(report["item", 8170]["available_sources"])
        self.assertEqual(report["item", 266143]["evidence"], "fixed_reference_metadata_missing")
        self.assertEqual(report["item", 266143]["available_sources"], [audit.FOREVER_HEXXED_ART])
        self.assertTrue(all(r["semantic_identity"] == "unverified" for r in report.values()))

    def test_public_role_icons_and_aux_catalog(self):
        manifest = audit.manifest()
        for i in audit.ROLE_EMOJI_IDS.values():
            for size in (64, 128):
                self.assertIn(f"https://cdn.discordapp.com/emojis/{i}.png?size={size}", manifest)
        with patch.object(audit, "read_public", return_value=(b'[{"id":123,"name":"Quest"}]', 200, "application/json")):
            self.assertEqual(audit.probe_aux_catalog("quests")["rows"], 1)
        with patch.object(audit, "read_public", return_value=(b'{"recipes":[]}', 200, "application/json")):
            self.assertEqual(audit.probe_aux_catalog("recipes")["status"], "error")
