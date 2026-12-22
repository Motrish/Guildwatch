import unittest
from theme_config import PALETTES,SURFACES,contrast,accessible_class_color,palette,validate_accent
from app import CLASS_COLORS
from wow_assets import QUALITY

class ThemeContrastTests(unittest.TestCase):
    def test_all_text_roles_on_all_surfaces(self):
        for theme,p in PALETTES.items():
            for surface in SURFACES:
                for key in ("text","muted","gold","green","red","warning","tank-color","damage-color","label-color","hero-text"):
                    self.assertGreaterEqual(contrast(p[key],p[surface]),4.5,(theme,surface,key))
                for token,color in CLASS_COLORS.items():
                    self.assertGreaterEqual(contrast(accessible_class_color(theme,color),p[surface]),4.5,(theme,token,surface))
                for quality,color in QUALITY.items():
                    self.assertGreaterEqual(contrast(accessible_class_color(theme,color),p[surface]),4.5,(theme,quality,surface))
            for bg in ("accent-start","accent-end"):
                self.assertGreaterEqual(contrast(p["accent-ink"],p[bg]),4.5,(theme,bg))
        self.assertNotEqual(accessible_class_color("light","#FFFFFF"),"#FFFFFF")
    def test_accent_separate_from_semantic_colors(self):
        self.assertTrue(validate_accent("light","#111111"))
        custom=palette("light","#111111")
        self.assertEqual(custom["gold"],"#111111")
        for key in ("green","red","warning","tank-color","damage-color"):
            self.assertEqual(custom[key],PALETTES["light"][key])
        self.assertEqual(palette("classic","#000000;--red:red"),PALETTES["classic"])

    def test_classic_parchment_is_distinct_and_has_warm_surfaces(self):
        p=PALETTES["parchment"]
        self.assertEqual(p["scheme"],"light")
        self.assertNotEqual(p,PALETTES["light"])
        self.assertEqual(set(p),set(PALETTES["light"]))
        self.assertTrue(validate_accent("parchment","#111111"))
        self.assertFalse(validate_accent("parchment","#ffffff"))
        custom=palette("parchment","#111111")
        self.assertEqual(custom["gold"],"#111111")
        for key in ("green","red","warning","tank-color","damage-color"):
            self.assertEqual(custom[key],p[key])
        self.assertEqual(palette("parchment",""),p)

    def test_quality_filter_uses_request_palette(self):
        from app import app
        from flask import g
        for theme in PALETTES:
            with app.test_request_context():
                g.preferences={"theme":theme}
                for quality,color in QUALITY.items():
                    self.assertEqual(app.jinja_env.filters["quality_color"](quality),accessible_class_color(theme,color))
