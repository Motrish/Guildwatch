from dataclasses import replace
from pathlib import Path
import unittest

from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape

from test_warcraft_logs_contract import CODE, GUILD, NOW, ZONES, fixture
from warcraft_logs_contract import GuildIdentity, parse_fights, parse_report
from warcraft_logs_dashboard import DashboardSnapshot, dashboard_projection

ROOT = Path(__file__).resolve().parents[1]


def snapshot(code=CODE, *, zone_name="Onyxia", observed=NOW, scope=True):
    raw = fixture()
    raw["code"] = code
    raw["zone"]["name"] = zone_name
    report = parse_report(raw, GUILD, ZONES)
    return DashboardSnapshot(report, parse_fights(raw["fights"], report), observed, scope)


def project(snapshots, **kwargs):
    options = dict(now_ms=NOW, module_enabled=True, can_view_raids=True, language="de")
    options.update(kwargs)
    return dashboard_projection(GUILD, ZONES, snapshots, **options)


def render(model):
    env = Environment(loader=FileSystemLoader(ROOT / "templates"), undefined=StrictUndefined,
                      autoescape=select_autoescape(("html",)))
    return str(env.get_template("warcraft_logs_live_widget.html").module.live_raid_widget(model))


class WarcraftLogsDashboardTest(unittest.TestCase):
    def test_live_widget_has_latest_known_attempts_exact_hp_and_safe_link(self):
        item = snapshot()
        model = project([item])
        card = model["cards"][0]
        self.assertEqual(card["state"], "live")
        self.assertEqual([a["outcome"] for a in card["attempts"]], ["kill", "wipe"])
        self.assertEqual(card["attempts"][1]["health_display"], "12,5")
        html = render(model)
        self.assertIn("12,5 % Boss-HP", html)
        self.assertIn('value="12.5"', html)
        self.assertIn("gerade eben", html)
        self.assertIn('href="https://forever.warcraftlogs.com/reports/' + CODE + '"', html)
        self.assertIn('rel="noopener noreferrer"', html)
        self.assertNotIn("65 %", html)
        self.assertNotIn("FixturePlayer", html)
        self.assertNotIn("Try 3", html)

    def test_revocation_disabled_denied_wrong_scope_and_duplicate_hide_everything(self):
        item = snapshot()
        for samples, opts in (
            ([item], {"module_enabled": False}),
            ([item], {"can_view_raids": False}),
            ([item], {"can_view_raids": 1}),
            ([replace(item, public_scope_confirmed=False)], {}),
            ([replace(item, public_scope_confirmed="true")], {}),
            ([replace(item, report=replace(item.report, guild=GuildIdentity(999, "forever-pve", "eu")))], {}),
            ([replace(item, report=replace(item.report, zone_id=999))], {}),
            ([item, replace(item, public_scope_confirmed=False)], {}),
            ([item, item], {}),
        ):
            with self.subTest(samples=len(samples), opts=opts):
                model = project(samples, **opts)
                self.assertEqual(model["cards"], ())
                self.assertEqual(render(model).strip(), "")
        self.assertEqual(render(project(None, module_enabled=False)).strip(), "")

    def test_stale_recent_and_inactive_without_false_live_link(self):
        item = snapshot()
        recent = replace(item, fights=item.fights[1:])
        self.assertEqual(project([recent])["cards"][0]["state"], "recent")
        stale = project([item], now_ms=NOW + 601000)
        html = render(stale)
        self.assertIn("Veraltet", html)
        self.assertIn("Kein bestätigter Live-Stand.", html)
        self.assertIn("Warcraft-Logs-Report öffnen", html)
        self.assertNotIn("Live-Report öffnen", html)
        self.assertEqual(stale["cards"][0]["age"], "vor 10 Min.")
        self.assertEqual(render(project([item], now_ms=NOW + 1801000)).strip(), "")

    def test_multiple_public_reports_remain_distinct_and_active_sort_first(self):
        a, b = snapshot(), snapshot("B" * 16)
        recent = replace(b, fights=b.fights[1:])
        model = project([recent, a])
        self.assertEqual([x["state"] for x in model["cards"]], ["live", "recent"])
        self.assertEqual([x["report_url"][-16:] for x in model["cards"]], [CODE, "B" * 16])
        model = project([snapshot(chr(65+n)*16) for n in range(8)])
        self.assertEqual(len(model["cards"]), 6)
        self.assertEqual(model["more"], "2 weitere Reports")

    def test_unknown_health_is_not_zero_and_english_escaping_and_rounding(self):
        item = snapshot(zone_name="<script>alert(1)</script>")
        wipe = replace(item.fights[-1], boss_health_percent=None, name="<img src=x onerror=alert(1)>")
        item = replace(item, fights=(wipe, *item.fights[:-1]))
        html = render(project([item], language="en"))
        self.assertIn("Boss HP unknown", html)
        self.assertNotIn("<meter", html)
        self.assertNotIn("<script>", html)
        self.assertNotIn("<img", html)
        self.assertIn("&lt;img", html)
        self.assertIn("Open live report", html)
        for health, expected in ((0, "0"), (0.001, "<0.01"), (99.999, ">99.99"), (100, "100")):
            item = replace(item, fights=(replace(wipe, boss_health_percent=health), *item.fights[1:]))
            self.assertEqual(project([item], language="en")["cards"][0]["attempts"][-1]["health_display"], expected)

    def test_malformed_snapshot_fails_closed_without_poisoning_valid_other_report(self):
        item = snapshot()
        valid = snapshot("B" * 16)
        bad = (
            replace(item, report=replace(item.report, code="javascript:bad")),
            replace(item, report=replace(item.report, zone_id=[])),
            replace(item, observed_ms=NOW+1),
            replace(item, fights=(replace(item.fights[-1], boss_health_percent=float("nan")),)),
            replace(item, fights=(replace(item.fights[-1], report_code="B"*16),)),
            replace(item, fights=item.fights + (item.fights[-1],)),
            replace(item, fights=(replace(item.fights[-1], kill=0),)),
        )
        for invalid in bad:
            with self.subTest(invalid=invalid):
                self.assertEqual(project([invalid])["cards"], ())
                self.assertEqual(len(project([invalid, valid])["cards"]), 1)

    def test_preview_not_wired_into_runtime(self):
        portal = (ROOT / "templates/portal.html").read_text(encoding="utf-8")
        layout = (ROOT / "dashboard_layout.py").read_text(encoding="utf-8")
        self.assertNotIn("warcraft_logs_live_widget.html", portal)
        self.assertNotIn("warcraft_logs_dashboard.css", portal)
        self.assertNotIn("warcraft_logs_dashboard", layout)
        self.assertNotIn("wcl_live", layout)

    def test_limit_to_three_completed_attempts_and_no_fabricated_wipe(self):
        item = snapshot()
        wipe = item.fights[-1]
        earlier = tuple(replace(wipe, fight_id=20+n, end_ms=wipe.end_ms-n*1000) for n in range(1, 5))
        unknown = replace(wipe, fight_id=44, kill=None)
        card = project([replace(item, fights=(*item.fights, *earlier, unknown))])["cards"][0]
        self.assertEqual([a["outcome"] for a in card["attempts"]], ["kill", "wipe", "wipe"])
        self.assertEqual(len(card["attempts"]), 3)
        html = render(project([replace(item, fights=(item.fights[0], unknown))]))
        self.assertIn("Noch keine abgeschlossenen Bossversuche.", html)
        self.assertNotIn('data-wcl-outcome="wipe"', html)


if __name__ == "__main__":
    unittest.main()
