import unittest
from theme_config import PALETTES,SURFACES,contrast,accessible_class_color,palette,validate_accent
from app import CLASS_COLORS

class ThemeContrastTests(unittest.TestCase):
    def test_all_text_roles_on_all_surfaces(self):
        for theme,p in PALETTES.items():
            for surface in SURFACES:
                for key in ("text","muted","gold","green","red","warning","tank-color","damage-color","label-color","hero-text"):
                    self.assertGreaterEqual(contrast(p[key],p[surface]),4.5,(theme,surface,key))
                for token,color in CLASS_COLORS.items():
                    self.assertGreaterEqual(contrast(accessible_class_color(theme,color),p[surface]),4.5,(theme,token,surface))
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
