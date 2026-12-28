"""Isolated WCL component browser fixture; no application route or provider call."""
from dataclasses import replace
from pathlib import Path

from test_warcraft_logs_contract import NOW
from test_warcraft_logs_dashboard import project, render, snapshot

ROOT = Path(__file__).resolve().parents[1]


def check_live_widget(browser, visual_dir=None):
    base_css = (ROOT / "static/portal.css").read_text(encoding="utf-8")
    widget_css = (ROOT / "static/warcraft_logs_dashboard.css").read_text(encoding="utf-8")
    first = snapshot(zone_name="Onyxia")
    second = snapshot("B" * 16, zone_name="Sehr langer Raidname " * 7)
    stale_report = replace(second.report, start_ms=second.report.start_ms-700000,
                           end_ms=second.report.end_ms-700000)
    stale_fights = tuple(replace(f, start_ms=f.start_ms-700000, end_ms=f.end_ms-700000)
                         for f in second.fights)
    stale = replace(second, report=stale_report, fights=stale_fights, observed_ms=NOW-601000)
    for width in (320, 390, 1280, 1920):
        for language in ("de", "en"):
            context = browser.new_context(viewport={"width": width, "height": 900}, java_script_enabled=False)
            try:
                requests = []
                def reject(route):
                    requests.append(route.request.url)
                    route.abort()
                context.route("**/*", reject)
                page = context.new_page()
                model = project([stale, first], language=language)
                body = render(model)
                page.set_content(
                    '<!doctype html><html lang="' + language + '"><head><meta charset="utf-8">'
                    '<meta name="viewport" content="width=device-width,initial-scale=1">'
                    '<style>' + base_css + '\n' + widget_css + '</style></head>'
                    '<body><main class="wrap"><h1>Fixture — not live data</h1>'
                    '<div class="dashboard-grid">' + body + '</div></main></body></html>'
                )
                widget = page.locator(".wcl-live-widget")
                assert widget.count() == 1
                assert widget.locator("[data-wcl-state=live]").count() == 1
                assert widget.locator("[data-wcl-state=stale]").count() == 1
                assert widget.locator(".wcl-live-attempt").count() == 4
                assert widget.locator("meter").count() == 2
                assert widget.locator('a[target="_blank"][rel="noopener noreferrer"]').count() == 2
                expected_health = "12,5 % Boss-HP" if language == "de" else "12.5 % Boss HP"
                assert expected_health in widget.inner_text()
                assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
                overflow = widget.evaluate("""e=>[e,...e.querySelectorAll('.wcl-live-report,.wcl-live-attempt,.wcl-live-health')].some(n=>n.scrollWidth>n.clientWidth+1)""")
                assert not overflow, (width, language)
                assert not requests, requests
                if visual_dir and width in (390, 1280, 1920):
                    page.screenshot(path=str(Path(visual_dir) / f"wcl-live-widget-{language}-{width}.png"),
                                    full_page=True, animations="disabled")
                # No template shell, report link or attempts after revoked scope.
                page.set_content(render(project([replace(first, public_scope_confirmed=False)])))
                assert page.locator(".wcl-live-widget").count() == 0
            finally:
                context.close()
    print("Isolated WCL dashboard fixture passed (320/390/1280/1920, DE/EN, no provider calls).")
