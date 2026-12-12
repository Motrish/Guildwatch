"""Run separately with Playwright/Chromium installed; no external data or live service."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import json,threading,time
from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server
from test_portal import PortalTest,app,connect,fixture_session

fixture=PortalTest()
fixture.setUp()
stamp=int(time.time())
assert fixture.upload(payload=dict(fixture.payload,region="EU",ruleset="PvE",faction="Alliance")).status_code==200
with connect() as db:
    db.execute("INSERT INTO ginvite_visibility VALUES ('g1',1)")
    db.execute("INSERT INTO recipe_visibility VALUES ('g1',1)")
    db.execute("INSERT INTO raid_role_visibility VALUES ('g1',1)")
    for module in ("loot","community","groups"):
        db.execute("INSERT INTO guild_view_visibility VALUES (?,?,1)",("g1",module))
        entry=dict(title="Eintrag",character="VeryLongMainCharacterName Example",detail="VeryLongMainCharacterName Example hat etwas erreicht.",timestamp=stamp,itemId=2840 if module=="loot" else 0,classToken="PALADIN",value=1)
        db.execute("INSERT INTO guild_view_data VALUES (?,?,?,?)",("g1",module,stamp,json.dumps([entry])))
    db.execute("INSERT INTO guild_view_visibility VALUES ('g1','wishlist',1)")
    db.execute("INSERT INTO ginvite_rosters VALUES (?,?,?)",("g1",stamp,json.dumps([dict(name="VeryLongMainCharacterName Example",level=60,role="TH",specialization="Protection / Holy",classToken="PALADIN"),dict(name="VeryLongTwinkCharacterName Example",main="VeryLongMainCharacterName Example",level=42,role="D",classToken="MAGE")])))
    db.execute("INSERT INTO ginvite_crafters VALUES (?,?,?,?)",("g1","verylongmaincharactername example",stamp,json.dumps(dict(name="VeryLongMainCharacterName Example",updatedAt=stamp,professions=[dict(professionId=186,name="Mining",skill=300,maxSkill=300,recipes=[dict(spellId=2657,itemId=2840)])]))))
    db.execute("INSERT INTO recipe_catalog VALUES (2657,2840,'Kupfer verhütten','Smelt Copper','mining')")
    db.execute("INSERT INTO armory_visibility VALUES (?,?)",("g1",json.dumps(["gear","statistics","specializations","professions","quests","reputations","pvp-summary"])))
    slug="verylongmaincharactername-example"
    db.execute("INSERT INTO armory_cache VALUES (?,?,?,?)",("eu",slug,stamp,json.dumps([dict(id=2840,name="Sehr langer Ausrüstungsgegenstand mit Testwerten",slot="Kopf",slotType="HEAD",quality=3,level=60,tooltip=["+19 Intelligenz","Setbonus: Test"])])))
    db.execute("INSERT INTO armory_sections VALUES (?,?,?,?,?)",("eu",slug,"statistics",stamp,json.dumps(dict(rows=[dict(name="Intelligenz",value="314")]))))
    db.execute("INSERT INTO armory_sections VALUES (?,?,?,?,?)",("eu",slug,"specializations",stamp,json.dumps(dict(groups=[dict(name="Skillung 1",active=True,trees=[dict(name="Heilig",points=31,talents=[dict(name="Testtalent",rank=5,id=42)])])]))))
    db.execute("INSERT INTO armory_sections VALUES (?,?,?,?,?)",("eu",slug,"quests",stamp,json.dumps(dict(active_count=1,active_records=[dict(id=42,name="Eine sehr lange aktive Quest im Testgebiet",zone="Testgebiet",level=60,status="")]))))
    db.execute("INSERT INTO armory_sections VALUES (?,?,?,?,?)",("eu",slug,"quests/completed",stamp,json.dumps(dict(total=1,records=[dict(id=43,name="Erledigte Quest",zone="Testgebiet",level=60,status="")]))))
    db.execute("INSERT INTO armory_sections VALUES (?,?,?,?,?)",("eu",slug,"reputations",stamp,json.dumps(dict(reputations=[dict(id=21,name="Beutebucht",standing="Wohlwollend",value=50,maximum=100,percent=50)]))))
    db.execute("INSERT INTO armory_sections VALUES (?,?,?,?,?)",("eu",slug,"pvp-summary",stamp,json.dumps(dict(rank=5,rank_name="Test Rang",rows=[dict(name="Ehrenhafte Siege",value="10")],maps=[]))))
    db.execute("INSERT INTO item_catalog VALUES (2840,'Kupferbarren','Copper Bar','inv_ingot_02',1)")
    db.execute("INSERT INTO item_tooltips VALUES (?,?,?)",(2840,stamp,json.dumps(dict(id=2840,name="Kupferbarren",quality=1,lines=[dict(t="Handwerksmaterial",r="",c="",k="")],notes=[]))))
server=make_server("127.0.0.1",0,app,threaded=True)
thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
base=f"http://127.0.0.1:{server.server_port}"
def browser_login(context):
    serializer=app.session_interface.get_signing_serializer(app)
    context.add_cookies([dict(name="session",value=serializer.dumps(dict(sid=fixture_session())),url=base)])
try:
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True)
        for width in (320,390,768,1280):
            mobile=width<=700
            context=browser.new_context(viewport={"width":width,"height":850},device_scale_factor=1,is_mobile=mobile,has_touch=mobile)
            page=context.new_page()
            def visit(path):
                response=page.goto(base+path)
                assert response and response.ok,(width,path,response.status if response else None)
                page.wait_for_load_state("networkidle")
                dimensions=page.evaluate("({w:document.documentElement.clientWidth,s:document.documentElement.scrollWidth})")
                assert dimensions["s"]<=dimensions["w"]+1,(width,path,dimensions)
            for path in ("/","/guild/g1/overview","/guild/g1","/guild/g1/roster","/guild/g1/recipes","/guild/g1/month?month=2099-12","/guild/g1/modules/wishlist"):
                visit(path)
            visit("/guild/g1/month?month=2099-12")
            assert page.locator(".month-agenda").is_visible()==mobile
            assert page.locator(".calendar-scroll").is_visible()!=mobile
            if mobile:
                page.locator(".mobile-guild-nav summary").click()
                assert page.locator(".mobile-guild-nav nav").is_visible()
            visit("/guild/g1/character/VeryLongMainCharacterName%20Example")
            assert page.get_by_role("heading",name="Ausrüstung").is_visible()
            assert page.locator(".armory-item").count()==1
            visit("/guild/g1/character/VeryLongMainCharacterName%20Example?tab=statistics")
            assert page.get_by_text("314",exact=True).is_visible()
            visit("/guild/g1/character/VeryLongMainCharacterName%20Example?tab=specializations")
            assert page.locator(".talent-node").filter(has_text="Testtalent").is_visible()
            assert page.locator(".talent-node strong").inner_text()=="5"
            for tab in ("professions","quests","reputations","pvp-summary"):
                visit("/guild/g1/character/VeryLongMainCharacterName%20Example?tab="+tab)
            visit("/guild/g1/character/VeryLongMainCharacterName%20Example?tab=quests")
            assert page.locator(".quest-active .quest-entry").count()==1
            assert page.locator(".quest-completed .quest-entry").count()==1
            visit("/guild/g1/roster")
            assert page.locator(".main-row a.character-link").count()==1
            if mobile:page.locator(".main-row a.character-link").tap()
            else:page.locator(".main-row a.character-link").click()
            page.wait_for_url("**/character/VeryLongMainCharacterName%20Example")
            visit("/guild/g1/roster")
            twink=page.locator(".twink-row")
            assert not twink.is_visible()
            page.locator("[data-twink-toggle]").click()
            assert twink.is_visible()
            page.locator("[data-collapse-all]").click()
            assert not twink.is_visible()
            page.locator('[data-member-filter="name"]').fill("LongTwink")
            assert twink.is_visible()
            assert page.locator(".main-row.member-context").is_visible()
            assert page.locator("[data-member-count]").inner_text()=="1 / 2 Charaktere"
            page.locator('[data-member-filter="class"]').select_option("PRIEST")
            assert page.locator("[data-member-empty]").is_visible()
            page.locator("[data-member-reset]").click()
            assert not twink.is_visible()
            for module in ("loot","community","groups"):
                visit("/guild/g1/modules/"+module)
            visit("/guild/g1/modules/loot")
            columns=page.locator(".loot-columns").evaluate("(e)=>getComputedStyle(e).gridTemplateColumns.split(' ').length")
            assert columns==(1 if mobile else 2),(width,columns)
            visit("/guild/g1/recipes")
            recipe=page.locator(".craft-ref").first
            if mobile:
                recipe.tap()
                page.locator(".wow-tooltip.touch-open").wait_for(state="visible")
                page.locator(".wow-tooltip").get_by_text("Handwerksmaterial").wait_for()
                page.locator(".wow-tooltip-close").tap()
                assert not page.locator(".wow-tooltip").is_visible()
                page.locator(".craft-chevron").first.tap()
                assert page.locator(".craft-detail").first.is_visible()
            else:
                recipe.hover()
                page.locator(".wow-tooltip").get_by_text("Handwerksmaterial").wait_for()
            visit("/login")
            assert page.get_by_role("button",name="Mit Battle.net anmelden").is_visible()
            assert page.locator('input[name="password"]').count()==0
            browser_login(context)
            visit("/dashboard")
            visit("/guild/g1/settings")
            visit("/guild/g1/claims")
            visit("/my-characters")
            context.close()
        origin=base
        context=browser.new_context()
        page=context.new_page()
        browser_login(context)
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
        page.goto(origin+"/dashboard")
        page.get_by_role("link",name="Control Center").click()
        page.locator('[name="theme"]').select_option("violet")
        with page.expect_navigation():
            page.get_by_role("button",name="Änderungen speichern").click()
        assert page.locator("html").get_attribute("data-theme")=="violet"
        page.locator('#modules input[type="checkbox"][value="groups"]').uncheck()
        with page.expect_navigation():
            page.get_by_role("button",name="Module speichern").click()
        assert not page.locator('#modules input[type="checkbox"][value="groups"]').is_checked()
        assert page.locator("html").get_attribute("data-theme")=="violet"
        for width in (375,1280):
            page.set_viewport_size({"width":width,"height":812})
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        context.close()
        # Exercise the actual login POST and client-side navigation with CSP
        # enforced by Chromium. No requests reach the real Blizzard service.
        import os
        from unittest.mock import patch
        from werkzeug.middleware.proxy_fix import ProxyFix
        previous_wsgi=app.wsgi_app
        app.wsgi_app=ProxyFix(previous_wsgi,x_proto=1)
        try:
            with patch.dict(os.environ,BLIZZARD_CLIENT_ID="fixture-client",BLIZZARD_CLIENT_SECRET="fixture-secret",GUILDWATCH_PUBLIC_ORIGIN=base.replace("http://","https://",1)):
                for javascript in (True,False):
                    context=browser.new_context(java_script_enabled=javascript,extra_http_headers={"X-Forwarded-Proto":"https"})
                    page=context.new_page()
                    violations=[]
                    page.on("console",lambda msg: violations.append(msg.text) if "form-action" in msg.text else None)
                    page.route("https://oauth.battle.net/**",lambda route:route.fulfill(status=200,content_type="text/html",body="<h1>Mock Blizzard login</h1>"))
                    page.goto(base+"/login")
                    page.get_by_role("button",name="Mit Battle.net anmelden").click()
                    if not javascript:
                        page.get_by_role("link",name="Weiter zu Battle.net").click()
                    page.wait_for_url("https://oauth.battle.net/authorize?**")
                    assert page.get_by_role("heading",name="Mock Blizzard login").is_visible()
                    assert not violations,violations
                    context.close()
        finally:
            app.wsgi_app=previous_wsgi
        browser.close()
finally:
    server.shutdown();thread.join(timeout=5)
print("Responsive Chromium smoke tests passed.")
