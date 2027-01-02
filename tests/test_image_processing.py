"""Offline regression tests for Pillow-backed proxy and Discord image paths."""
import io
import unittest
from unittest.mock import patch

from PIL import Image, PngImagePlugin

import local_assets
import discord_visuals


def fixture_image(fmt="PNG", size=(256, 128)):
    stream = io.BytesIO()
    image = Image.new("RGBA", size, (20, 40, 60, 128))
    if fmt == "PNG":
        metadata = PngImagePlugin.PngInfo()
        metadata.add_text("comment", "fixture metadata")
        image.save(stream, format=fmt, pnginfo=metadata)
    else:
        image.convert("RGB").save(stream, format=fmt)
    return stream.getvalue()


class ImageProcessingTests(unittest.TestCase):
    def test_asset_proxy_decodes_and_strips_metadata(self):
        url = "https://cdn.discordapp.com/emojis/898011741735235645.png?size=64"
        for fmt in ("PNG", "JPEG", "WEBP"):
            with self.subTest(fmt=fmt), patch.object(local_assets._opener, "open", return_value=io.BytesIO(fixture_image(fmt))):
                result = local_assets.fetch_image(url)
                with Image.open(io.BytesIO(result)) as image:
                    image.load()
                    self.assertEqual((image.format, image.size), ("PNG", (256, 128)))
                    self.assertNotIn("comment", image.info)
                    if fmt == "PNG":
                        self.assertEqual(image.mode, "RGBA")
                        self.assertEqual(image.getpixel((0, 0)), (20, 40, 60, 128))
        with patch.object(local_assets._opener, "open", return_value=io.BytesIO(fixture_image("TIFF"))):
            with self.assertRaises(ValueError):
                local_assets.fetch_image(url)

    def test_discord_role_emoji_transcodes_and_preserves_alpha(self):
        with patch.object(discord_visuals, "urlopen", return_value=io.BytesIO(fixture_image())):
            result = discord_visuals.fetch_role_icon("H")
        with Image.open(io.BytesIO(result)) as image:
            image.load()
            self.assertEqual((image.format, image.mode, image.size), ("PNG", "RGBA", (128, 64)))
            self.assertEqual(image.getpixel((64, 32))[3], 128)
            self.assertNotIn("comment", image.info)
        with patch.object(discord_visuals, "urlopen", return_value=io.BytesIO(fixture_image("JPEG"))):
            with self.assertRaises(ValueError):
                discord_visuals.fetch_role_icon("H")

    def test_discord_tooltip_renders_embedded_icon_and_text(self):
        data = {"name": "Krol Blade", "quality": 4, "lines": [{"t": "+10 Stärke", "r": "", "c": "g"}]}
        with Image.open(discord_visuals.render_tooltip(data, fixture_image())) as image:
            image.load()
            self.assertEqual((image.format, image.mode, image.width), ("PNG", "RGB", 460))
            self.assertGreater(image.height, 70)
            self.assertEqual(image.getpixel((40, 38)), (20, 40, 60))
