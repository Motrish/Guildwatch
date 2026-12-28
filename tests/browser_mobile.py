"""Run separately with Playwright/Chromium installed; no external data or live service."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import json,threading,time,os
from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server
from test_portal import PortalTest,app,connect,fixture_session

fixture=PortalTest()
fixture.setUp()
# Isolated visual fixture only.
import quest_tracker
quest_tracker.LEGENDARY_READY = True
quest_tracker.ATTUNEMENT_READY = True
stamp=int(time.time())
with connect() as db:
    db.execute("UPDATE guilds SET realm='Forever:EU:PvE:Alliance' WHERE id='g1'")
fixture.seed_events()
with connect() as db:
    db.execute("INSERT INTO roster_visibility VALUES ('g1',1)")
    db.execute("INSERT INTO recipe_visibility VALUES ('g1',1)")
    db.execute("INSERT INTO guild_view_visibility VALUES ('g1','loot',1)")
    entry=dict(title="Eintrag",character="VeryLongMainCharacterName Example",detail="",timestamp=stamp,itemId=2840,classToken="PALADIN",value=1)
    db.execute("INSERT INTO guild_view_data VALUES ('g1','loot',%s,%s)",(stamp,json.dumps([entry])))
    roster=[
        dict(id=42,slug="verylongmaincharactername-example",name="VeryLongMainCharacterName Example",level=60,classToken="PALADIN",rank=0),
        dict(id=43,slug="verylongtwinkcharactername-example",name="VeryLongTwinkCharacterName Example",level=42,classToken="SHAMAN",rank=3),
    ]
    db.execute("INSERT INTO bnet_rosters VALUES ('g1','guild-a',1,%s,0,%s)",(stamp,json.dumps(roster)))
    for player in roster:
        key=player["name"].casefold()
        db.execute("INSERT INTO character_claims VALUES ('g1',%s,1,%s)",(key,player["name"]))
        db.execute("INSERT INTO bnet_claims VALUES ('g1',%s,1,'eu',%s)",(key,player["id"]))
        db.execute("INSERT INTO bnet_characters VALUES (1,'eu',%s,%s,%s,%s)",(player["id"],player["slug"],player["name"],stamp))
    db.execute("INSERT INTO bnet_main VALUES ('g1',1,'verylongmaincharactername example')")
    data=dict(professions=[dict(id=186,name="Bergbau",skill=300,maximum=300,recipes=["Kupfer verhütten","Bronze verhütten"])])
    db.execute("INSERT INTO armory_sections VALUES ('eu','verylongmaincharactername-example','professions',%s,%s)",(stamp,json.dumps(data)))
    db.execute("INSERT INTO armory_visibility VALUES (%s,%s)",("g1",json.dumps(["gear","character-media","statistics","specializations","professions","quests","reputations","pvp-summary"])))
    slug="verylongmaincharactername-example"
    render="https://render.worldofwarcraft.com/forever-eu/character/20/123-main-raw.png"
    avatar="https://render.worldofwarcraft.com/forever-eu/character/20/123-avatar.jpg"
    db.execute("INSERT INTO armory_sections VALUES (%s,%s,%s,%s,%s)",("eu",slug,"character-media",stamp,json.dumps(dict(render=render,avatar=avatar,fallbacks=[avatar]))))
    db.execute("INSERT INTO armory_static VALUES (%s,%s,%s,%s)",("eu","ui-item-2840",stamp,json.dumps(dict(url="https://render.worldofwarcraft.com/forever/icons/56/inv_ingot_02.jpg"))))
    db.execute("INSERT INTO armory_cache VALUES (%s,%s,%s,%s)",("eu",slug,stamp,json.dumps([dict(id=2840,name="Sehr langer Ausrüstungsgegenstand mit Testwerten",slot="Kopf",slotType="HEAD",quality=3,level=60,tooltip=["+19 Intelligenz","Setbonus: Test"])])))
    db.execute("INSERT INTO armory_sections VALUES (%s,%s,%s,%s,%s)",("eu",slug,"statistics",stamp,json.dumps(dict(rows=[dict(name="Intelligenz",value="314")]))))
    from armory_v2 import tree_nodes
    specs=[(650,"Heilig"),(651,"Schutz"),(652,"Vergeltung")]
    def test_tree(sid,name,rank):
        return dict(spec_id=sid,name=name,points=rank,talents=[dict(id=sid*10+1,name="Testtalent "+name,rank=rank,spell_id=2840,description="Talentbeschreibung")] if rank else [])
    groups=[dict(active=True,trees=[test_tree(sid,name,2 if i==0 else 0) for i,(sid,name) in enumerate(specs)]),dict(active=False,trees=[test_tree(sid,name,1 if i==2 else 0) for i,(sid,name) in enumerate(specs)])]
    db.execute("INSERT INTO armory_sections VALUES (%s,%s,%s,%s,%s)",("eu",slug,"specializations",stamp,json.dumps(dict(groups=groups,layout_version=3))))
    db.execute("INSERT INTO armory_static VALUES (%s,%s,%s,%s)",("eu","tree-index-v3",stamp,json.dumps({str(sid):123 for sid,_ in specs})))
    for sid,name in specs:
        def tip(tid,rank):
            return dict(rank=rank,tooltip=dict(talent=dict(id=tid,name="Testtalent "+name),spell_tooltip=dict(spell=dict(id=2840),description="Talentbeschreibung")))
        nodes=tree_nodes(dict(spec_talent_nodes=[dict(id=sid*10,display_row=1,display_col=2,ranks=[tip(sid*10+1,1),tip(sid*10+1,2)],unlocks=[sid*10+9]),dict(id=sid*10+9,display_row=3,display_col=2,ranks=[tip(sid*10+2,1)],locked_by=[sid*10])]))
        db.execute("INSERT INTO armory_static VALUES (%s,%s,%s,%s)",("eu","tree-v4-"+str(sid),stamp,json.dumps(nodes)))
    db.execute("INSERT INTO armory_sections VALUES (%s,%s,%s,%s,%s)",("eu",slug,"quests",stamp,json.dumps(dict(active_count=1,active_records=[dict(id=42,name="Eine sehr lange aktive Quest im Testgebiet",zone="Testgebiet",level=60,status="")]))))
    db.execute("INSERT INTO armory_sections VALUES (%s,%s,%s,%s,%s)",("eu",slug,"quests/completed",stamp,json.dumps(dict(total=1,records=[dict(id=43,name="Erledigte Quest",zone="Testgebiet",level=60,status="")]))))
    db.execute("INSERT INTO armory_sections VALUES (%s,%s,%s,%s,%s)",("eu",slug,"reputations",stamp,json.dumps(dict(reputations=[dict(id=21,name="Beutebucht",standing="Wohlwollend",value=50,maximum=100,percent=50)]))))
    db.execute("INSERT INTO armory_sections VALUES (%s,%s,%s,%s,%s)",("eu",slug,"pvp-summary",stamp,json.dumps(dict(rank=5,rank_name="Test Rang",rows=[dict(name="Ehrenhafte Siege",value="10")],maps=[]))))
    db.execute("INSERT INTO item_catalog VALUES (2840,'Kupferbarren','Copper Bar','inv_ingot_02',1)")
    db.execute("INSERT INTO item_tooltips VALUES (%s,%s,%s)",(2840,stamp,json.dumps(dict(id=2840,name="Kupferbarren",quality=1,lines=[dict(t="Handwerksmaterial",r="",c="",k="")],notes=[]))))
    # Separate quest snapshots preserve the existing quest-log count assertions.
    tracker_slug="verylongtwinkcharactername-example"
    completed=[dict(id=q,name="Quest "+str(q),zone="",status="") for q in (94859,94874,95013,6502)]
    for section,payload in (("quests/completed",dict(total=len(completed),records=completed)),
                            ("quests",dict(active_count=1,active_records=[dict(id=95249,name="Make a Deal",zone="",status="")]))):
        db.execute("INSERT INTO armory_sections VALUES (%s,%s,%s,%s,%s)",("eu",tracker_slug,section,stamp,json.dumps(payload)))
# Seed valid local image bytes; test render URLs and cached image delivery without external network.
import hashlib
from PIL import Image
from local_assets import cache_dir
cache_dir().mkdir(parents=True,exist_ok=True)
from quest_tracker import TRACKER_ICONS, TALDRAMIR_MEDIA, VESSELS, LATER_STAGES
from wow_assets import ICON_ROOT, CLASS_ICONS, PROF_ICONS
from characters import SPEC_ICONS
from armory_ui import SPEC_ART
# Exercise signed media URLs using local fixture art; no network or Blizzard credentials.
media_ids=set(TALDRAMIR_MEDIA.values())|{("item",266153),("item",266436),("item",18291),("item",274391)}
media_ids.update((kind,id) for _,kind,id in LATER_STAGES)
for _,id,_,_,letter,materials in VESSELS:
    media_ids.update((("item",id),("item",letter)))
    media_ids.update(("item",mid) for mid,_,_ in materials)
with connect() as db:
    for kind,id in sorted(media_ids):
        url=f"https://render.worldofwarcraft.com/forever/icons/56/gw_fixture_{kind}_{id}.jpg"
        db.execute("INSERT INTO armory_static VALUES (%s,%s,%s,%s)",("eu",f"ui-{kind}-{id}",stamp,json.dumps(dict(url=url))))
        Image.new("RGBA",(56,56),(30+id%180,40+id%120,70+id%150,255)).save(cache_dir()/(hashlib.sha256(url.encode()).hexdigest()+".png"))
# All declared named textures and talent backgrounds receive deterministic
# synthetic raster fixtures; these are transport tests, not authentic WoW art.
named=set(TRACKER_ICONS)|set(CLASS_ICONS.values())|set(PROF_ICONS.values())|set(SPEC_ICONS.values())
backgrounds=set()
for entries in SPEC_ART.values():
    for _,art,icon in entries:
        named.add(icon)
        backgrounds.add(f"https://wow.zamimg.com/images/wow/talents/backgrounds/classic/{art}.jpg")
for source in (render,avatar,"https://render.worldofwarcraft.com/forever/icons/56/inv_ingot_02.jpg",*(ICON_ROOT+name+".jpg" for name in named)):
    Image.new("RGBA",(32,32),(30,40,50,255)).save(cache_dir()/(hashlib.sha256(source.encode()).hexdigest()+".png"))
for source in backgrounds:
    Image.new("RGB",(256,384),(36,39,58)).save(cache_dir()/(hashlib.sha256(source.encode()).hexdigest()+".png"))
# The AH catalog uses the same signed local icon transport. Keep the fixture
# self-contained; no real Blizzard, Wowhead or AI request.
from auctionhouse.catalog import load_catalog
from auctionhouse.item_visuals import forever_icon_url
for ident in load_catalog():
    source=forever_icon_url(ident)
    if source:
        Image.new("RGB",(32,32),(30+ident%180,40+ident%120,70+ident%150)).save(cache_dir()/(hashlib.sha256(source.encode()).hexdigest()+".png"))
spell_art="https://render.worldofwarcraft.com/forever/icons/56/gw_fixture_spell_2840.jpg"
with connect() as db:
    db.execute("INSERT INTO armory_static VALUES (%s,%s,%s,%s) ON CONFLICT(region,key) DO UPDATE SET fetched=excluded.fetched,payload=excluded.payload",("eu","ui-spell-2840",stamp,json.dumps(dict(url=spell_art))))
Image.new("RGB",(56,56),(85,130,70)).save(cache_dir()/(hashlib.sha256(spell_art.encode()).hexdigest()+".png"))
# Validate the actual AH market fixture against the native schema before
# starting expensive browser navigation. Do not write activation settings here.
def seed_ah_market(db):
    from datetime import datetime, timezone
    from psycopg.types.json import Jsonb
    now=datetime.now(timezone.utc)
    snapshot=db.execute("INSERT INTO ah_snapshots(market,observed_at,source_at,fingerprint) VALUES ('eu:2:111',%s,%s,'browser-fixture') RETURNING id",(now,now)).fetchone()[0]
    db.execute("INSERT INTO ah_prices(snapshot_id,item_id,units,listings,minimum,market,maximum,cheap_units) VALUES (%s,13444,20,2,10000,12000,15000,1)",(snapshot,))
    from datetime import timedelta
    previous=now-timedelta(days=2,hours=1)
    historical=db.execute("INSERT INTO ah_snapshots(market,observed_at,source_at,fingerprint) VALUES ('eu:2:111',%s,%s,'browser-history') RETURNING id",(previous,previous)).fetchone()[0]
    db.execute("INSERT INTO ah_prices(snapshot_id,item_id,units,listings,minimum,market,maximum,cheap_units) VALUES (%s,13444,20,2,8000,10000,12000,0)",(historical,))
    from auctionhouse.crafting import recipe_signature
    entry=load_catalog()[13444]
    recipe=entry["recipes"][0]
    # Synthetic complete quote with all per-reagent costs represented.
    materials=[dict(i,cost=1000,missing_units=0) for i in recipe["ingredients"]]
    batch=sum(m["cost"] for m in materials)
    unit=(batch+recipe["yield"]-1)//recipe["yield"]
    db.execute("INSERT INTO ah_recipe_quotes(snapshot_id,item_id,recipe_signature,variants) VALUES (%s,13444,%s,%s)",
               (snapshot,recipe_signature(entry),Jsonb([dict(spell_id=recipe["spell_id"],materials=materials,batch_cost=batch,unit_cost=unit)])))
    db.execute("INSERT INTO ah_news(source_key,revision,topic,title,url,published_at,observed_at,body) VALUES ('forum:1','r','forum:1','Browser Bluepost','https://us.forums.blizzard.com/en/wow/t/1/1',%s,%s,'body')",(now,now))

fixture_started=time.perf_counter()
with connect() as db:
    # Roll back all fixture rows, even on success. PostgreSQL sequence gaps
    # are harmless in this disposable schema; no assertion uses these IDs.
    tables = ("ah_snapshots", "ah_prices", "ah_recipe_quotes", "ah_news", "portal_config")
    def counts():
        return tuple(db.execute("SELECT count(*) FROM " + table).fetchone()[0] for table in tables)
    baseline = counts()
    with db.transaction(force_rollback=True):
        seed_ah_market(db)
        assert counts() == tuple(n + delta for n, delta in zip(baseline, (2, 2, 1, 1, 0)))
    assert counts() == baseline
    # A real native constraint failure must roll back the entire seed.
    from psycopg.errors import NotNullViolation
    try:
        with db.transaction(force_rollback=True):
            seed_ah_market(db)
            db.execute("UPDATE ah_prices SET cheap_units=NULL WHERE item_id=13444")
    except NotNullViolation:
        pass
    else:
        raise AssertionError("AH fixture accepted NULL cheap_units")
    assert counts() == baseline
print("CI_BROWSER_SECTION "+json.dumps(dict(section="ah_fixture_preflight",elapsed_ms=round((time.perf_counter()-fixture_started)*1000,3))),flush=True)

server=make_server("127.0.0.1",0,app,threaded=True)
thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
base=f"http://127.0.0.1:{server.server_port}"
def browser_login(context):
    serializer=app.session_interface.get_signing_serializer(app)
    context.add_cookies([dict(name="session",value=serializer.dumps(dict(sid=fixture_session())),url=base)])
try:
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True)
        # Measure actual sections and the existing network-idle waits without
        # changing any browser readiness, assertions, or screenshot behaviour.
        timing = {"section": None, "started": time.perf_counter(), "idle_calls": 0, "idle_ms": 0.0}
        def begin_section(name):
            now = time.perf_counter()
            if timing["section"] is not None:
                print("CI_BROWSER_SECTION " + json.dumps(dict(
                    section=timing["section"], elapsed_ms=round((now-timing["started"])*1000,3),
                    networkidle_calls=timing["idle_calls"], networkidle_ms=round(timing["idle_ms"],3))),
                    flush=True)
            timing.update(section=name, started=now, idle_calls=0, idle_ms=0.0)

        def timed_networkidle(page):
            start = time.perf_counter()
            try:
                page.wait_for_load_state("networkidle")
            finally:
                timing["idle_calls"] += 1
                timing["idle_ms"] += (time.perf_counter()-start)*1000

        begin_section("web_performance")
        # Measure actual loopback HTTP navigation and browser resource transfer,
        # using the same isolated PostgreSQL fixture as the responsive tests.
        import math
        import statistics
        def web_performance(browser):
            def measure(page, path):
                response = page.goto(base+path, wait_until="load")
                assert response and response.ok, (path, response.status if response else None)
                assert "no-store" in response.headers.get("cache-control", "").lower(), path
                metrics = page.evaluate("""() => {
                    const nav = performance.getEntriesByType('navigation')[0];
                    const resources = performance.getEntriesByType('resource');
                    return {
                        ttfb_ms: nav.responseStart - nav.requestStart,
                        response_ms: nav.responseEnd - nav.requestStart,
                        load_ms: nav.loadEventEnd - nav.startTime,
                        html_transfer_bytes: nav.transferSize,
                        total_transfer_bytes: nav.transferSize + resources.reduce((s,r)=>s+r.transferSize,0),
                        css_js_encoded_bytes: resources.filter(r=>['script','link'].includes(r.initiatorType) &&
                            /\\.(css|js)(\\?|$)/.test(r.name)).reduce((s,r)=>s+r.encodedBodySize,0),
                        resource_count: resources.length,
                        cached_resources: resources.filter(r=>r.transferSize===0 && r.decodedBodySize>0).length,
                        external: resources.filter(r=>/^https?:/.test(r.name) && !r.name.startsWith(location.origin+'/')).map(r=>r.name)
                    };
                }""")
                assert not metrics.pop("external"), path
                assert metrics["response_ms"] >= 0 and metrics["html_transfer_bytes"] > 0, (path, metrics)
                return metrics

            def summarize(rows):
                result = {"samples": len(rows)}
                for key in rows[0]:
                    ordered = sorted(row[key] for row in rows)
                    result[key] = {"p50": round(statistics.median(ordered),3),
                                   "p95": round(ordered[math.ceil(.95*len(ordered))-1],3)}
                return result

            for path in ("/guild/g1/overview", "/guild/g1/roster", "/guild/g1/recipes"):
                cold, warm = [], []
                for _ in range(5):
                    context = browser.new_context(viewport={"width":1280,"height":850})
                    try:
                        page = context.new_page()
                        cold.append(measure(page, path))
                        for _ in range(4):
                            warm.append(measure(page, path))
                    finally:
                        context.close()
                print("web_performance " + json.dumps({"path":path,"cold":summarize(cold),
                                                       "warm":summarize(warm)},sort_keys=True),flush=True)

        web_performance(browser)
        begin_section("tooltip_cache")
        def tooltip_cache_regression(browser):
            # Synthetic public tooltip replies; no external API or production data.
            context=browser.new_context()
            try:
                page=context.new_page()
                counts={}
                def reply(route):
                    item=int(route.request.url.split("/")[-2])
                    counts[item]=counts.get(item,0)+1
                    route.fulfill(json={"id":item,"name":"Fixture item "+str(item),
                                        "quality":2,"lines":[{"t":"Fixture detail"}],"notes":[]})
                page.route("**/assets/wow/item/*/tooltip",reply)
                page.goto(base+"/guild/g1/recipes")
                page.evaluate("""() => {
                    const button=document.createElement('button');
                    button.id='cache-regression-probe';
                    button.style.cssText='position:fixed;top:0;left:0;z-index:10000';
                    document.body.append(button);
                }""")
                def open_tip(item):
                    page.evaluate("""id => {
                        const button=document.getElementById('cache-regression-probe');
                        button.dataset.wowItem=String(id);
                        button.dispatchEvent(new FocusEvent('focusin',{bubbles:true}));
                    }""",item)
                    page.wait_for_function("id => document.querySelector('#guildsync-wow-tooltip .wow-tooltip-title')?.textContent === 'Fixture item '+id",arg=item)
                first=100001
                open_tip(first)
                open_tip(first)
                assert counts[first]==1,counts
                for item in range(first+1,first+129):
                    open_tip(item)
                open_tip(first+128)
                assert counts[first+128]==1,counts
                open_tip(first)
                assert counts[first]==2,counts
                # Advance wall time without a real five-minute sleep.
                page.evaluate("() => {const now=Date.now.bind(Date); Date.now=()=>now()+301000}")
                open_tip(first)
                assert counts[first]==3,counts
            finally:
                context.close()
        tooltip_cache_regression(browser)

        # Actual template and styles in Chromium, not a mockup. Optional
        # screenshot artifacts are produced by the isolated CI browser suite.
        visual_dir=os.environ.get("GUILDWATCH_VISUAL_ARTIFACTS")
        if visual_dir:
            Path(visual_dir).mkdir(parents=True,exist_ok=True)
        # Design contract: same main container and semantic compact heading across
        # application routes; public/auth and character content retain intentional layouts.
        import re
        def audit_page(page, name, width, compact=False, capture=True):
            # A form click may return after DOM commit but before the stylesheet
            # has loaded, particularly in the no-JavaScript OAuth fallback.
            # Do not measure the browser's default, unstyled layout.
            page.wait_for_load_state("load")
            page.wait_for_function("""() => {
                const css=getComputedStyle(document.documentElement);
                return css.getPropertyValue('--gw-page-width').trim() !== '' &&
                       css.getPropertyValue('--gw-page-gutter').trim() !== '';
            }""", timeout=10000)
            metrics=page.evaluate("""() => {
                const r=document.documentElement,s=getComputedStyle(r),main=document.querySelector('main.wrap');
                return {viewport:r.clientWidth,scroll:r.scrollWidth,
                        main:main ? main.getBoundingClientRect().width : 0,
                        max:Number.parseFloat(s.getPropertyValue('--gw-page-width')),
                        gutter:Number.parseFloat(s.getPropertyValue('--gw-page-gutter')),
                        theme:r.dataset.theme,
                        topbar:s.getPropertyValue('--topbar').trim(),
                        meta:document.querySelector('meta[name="theme-color"]')?.content};
            }""")
            assert all(math.isfinite(metrics[k]) for k in ("max","gutter","main")),(name,width,metrics)
            assert metrics["max"]==1920 and metrics["gutter"]==(12 if metrics["viewport"]<=700 else 20),(name,width,metrics)
            assert metrics["scroll"]<=metrics["viewport"]+1,(name,width,metrics)
            assert abs(metrics["main"]-min(metrics["max"],metrics["viewport"]-2*metrics["gutter"]))<=2,(name,width,metrics)
            assert metrics["meta"].lower()==metrics["topbar"].lower(),(name,width,metrics)
            if compact:
                heading=page.locator("main > header.compact-page-heading")
                assert heading.count()==1,(name,width)
                assert heading.locator("h1").count()==1,(name,width)
                assert heading.locator("h1").evaluate("(e)=>getComputedStyle(e).fontSize")==page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--gw-font-h1').trim()"),(name,width)
            # Portal stylesheet must be content-versioned, including after a deployment.
            if page.locator("main[data-view]").count():
                import hashlib
                stylesheet=page.locator('link[rel="stylesheet"][href*="wide-layout.css"]')
                assert stylesheet.count()==1,(name,width)
                href=stylesheet.get_attribute("href")
                fingerprint=hashlib.sha256((Path(__file__).resolve().parents[1]/"static"/"wide-layout.css").read_bytes()).hexdigest()[:12]
                assert href.endswith("?v="+fingerprint),(name,width,href)
            # CSS-only layout: no dense packing or visual reordering of widgets.
            grids = page.locator(".gw-widget-grid")
            if grids.count():
                grid=grids.first
                expected=3 if width>=1440 else 2 if width>700 else 1
                layout=grid.evaluate("""e=>{const s=getComputedStyle(e);return {display:s.display,columns:s.gridTemplateColumns.split(' ').length,flow:s.gridAutoFlow,order:[...e.querySelectorAll('[data-dashboard-widget]')].map(c=>getComputedStyle(c).order)}}""")
                assert layout["columns"]==expected,(name,width,layout)
                assert layout["display"]==("grid" if width>700 else "block"),(name,width,layout)
                assert all(x=="0" for x in layout["order"]) and "dense" not in layout["flow"],(name,width,layout)
            if width>=1024:
                for grid in page.locator(".gw-pair-grid").all():
                    assert grid.evaluate("(e)=>getComputedStyle(e).gridTemplateColumns.split(' ').length")==2,(name,width)
            if width>=1440 and page.locator(".loot-columns").count():
                assert page.locator(".loot-columns").evaluate("(e)=>getComputedStyle(e).gridTemplateColumns.split(' ').length")==3,(name,width)
            if width>=1720 and page.locator(".talent-builds").count():
                assert page.locator(".talent-builds").evaluate("(e)=>getComputedStyle(e).gridTemplateColumns.split(' ').length")==2,(name,width)
            if width>=1024 and page.locator(".gw-event-fields").count():
                assert page.locator(".gw-event-fields").evaluate("(e)=>getComputedStyle(e).gridTemplateColumns.split(' ').length")==2,(name,width)
            matrix=page.locator("[data-rank-matrix]")
            if matrix.count():
                assert matrix.get_attribute("data-activation-locked")=="1",(name,width)
                assert matrix.locator("[data-matrix-save]").is_disabled(),(name,width)
            if width>=1440 and page.locator(".raid-plan-board:visible").count():
                board=page.locator(".raid-plan-board")
                groups=page.locator(".raid-plan-group").count()
                assert board.evaluate("(e)=>getComputedStyle(e).gridTemplateColumns.split(' ').length")==max(2,min(4,groups)),(name,width,groups)
            if page.locator(".gw-events-table").count():
                table=page.locator(".gw-events-table")
                assert table.locator("tbody tr").count()>0,(name,width)
                if width>=1024:
                    panel_widths=table.evaluate("""e=>[e.closest(".panel").getBoundingClientRect().width,e.closest(".gw-settings-grid").getBoundingClientRect().width]""")
                    assert abs(panel_widths[0]-panel_widths[1])<=2,(name,width,panel_widths)
                assert table.locator('tbody tr form input[name="event_id"]').count()==table.locator("tbody tr").count(),(name,width)
            if visual_dir and capture:
                page.screenshot(path=str(Path(visual_dir)/f"audit-{name}-{width}.png"),full_page=True,animations="disabled")
        begin_section("responsive_public")
        for width in (320,390,768,1280,1536):
            mobile=width<=700
            context=browser.new_context(viewport={"width":width,"height":850},device_scale_factor=1,is_mobile=mobile,has_touch=mobile)
            page=context.new_page()
            external_assets=[]
            page.on("request",lambda req: external_assets.append(req.url) if not req.url.startswith(base+"/") and not req.is_navigation_request() else None)
            page.on("console",lambda msg: external_assets.append(msg.text) if "Content Security Policy" in msg.text and ("img-src" in msg.text or "font-src" in msg.text or "connect-src" in msg.text) else None)
            def visit(path):
                response=page.goto(base+path)
                assert response and response.ok,(width,path,response.status if response else None)
                timed_networkidle(page)
                dimensions=page.evaluate("({w:document.documentElement.clientWidth,s:document.documentElement.scrollWidth})")
                assert dimensions["s"]<=dimensions["w"]+1,(width,path,dimensions)
                assert not external_assets,(width,path,external_assets)
                if width in (390,1280):
                    name=re.sub(r"[^a-zA-Z0-9]+","-",path).strip("-") or "home"
                    audit_page(page,name,width,capture=True)
            for path in ("/","/guild/g1/overview","/guild/g1","/guild/g1/roster","/guild/g1/recipes","/guild/g1/month?month=2099-12","/guild/g1/modules/loot"):
                visit(path)
            visit("/guild/g1")
            assert page.locator("header.compact-page-heading").count()==1
            assert page.locator(".hero.guild-hero").count()==0
            assert page.locator(".calendar-facts").count()==1
            assert page.locator(".event-card .date-block[datetime]").count()==page.locator(".event-card").count()
            assert page.locator(".event-card .raid-meta").locator("span").filter(has_text="20:00 Uhr").count()==0
            visit("/guild/g1/roster")
            assert page.locator("header.compact-page-heading").count()==1
            assert page.locator(".hero.guild-hero").count()==0
            assert page.locator(".member-table").is_visible()
            assert page.locator(".member-table").evaluate("(e)=>getComputedStyle(e).fontSize")=="13px"
            assert page.locator(".panel").first.evaluate("(e)=>getComputedStyle(e).borderRadius")=="12px"
            if not mobile:
                assert page.locator(".member-table th").first.evaluate("(e)=>getComputedStyle(e).backgroundColor") == page.evaluate("()=>{const e=document.createElement('span');e.style.backgroundColor='var(--surface-inset)';document.body.append(e);const c=getComputedStyle(e).backgroundColor;e.remove();return c}")
            visit("/guild/g1/month?month=2099-12")
            assert page.locator(".month-agenda").is_visible()==mobile
            assert page.locator(".calendar-scroll").is_visible()!=mobile
            if mobile:
                page.locator(".mobile-guild-nav summary").click()
                assert page.locator(".mobile-guild-nav nav").is_visible()
            visit("/guild/g1/character/VeryLongMainCharacterName%20Example")
            assert page.get_by_role("heading",name="Ausrüstung").is_visible()
            assert page.locator(".armory-item").count()==1
            assert page.locator(".armory-render img").get_attribute("src").startswith("/assets/local/")
            assert page.locator(".armory-render img").evaluate("(e)=>e.complete && e.naturalWidth>0")
            # Public image visibility must not leak cached character media.
            with connect() as db:
                original=db.execute("SELECT public_sections FROM armory_visibility WHERE guild_id='g1'").fetchone()[0]
                db.execute("UPDATE armory_visibility SET public_sections=%s WHERE guild_id='g1'",(json.dumps([v for v in json.loads(original) if v!="character-media"]),))
            try:
                visit("/guild/g1/character/VeryLongMainCharacterName%20Example")
                assert page.locator(".armory-render img").count()==0
                assert page.locator(".armory-render").is_visible()
            finally:
                with connect() as db:
                    db.execute("UPDATE armory_visibility SET public_sections=%s WHERE guild_id='g1'",(original,))
            visit("/guild/g1/character/VeryLongMainCharacterName%20Example?tab=statistics")
            assert page.get_by_text("314",exact=True).is_visible()
            visit("/guild/g1/character/VeryLongMainCharacterName%20Example?tab=specializations")
            assert page.locator(".talent-spec").count()==2
            assert page.locator(".talent-tree-panel").count()==6
            assert "/assets/local/" in page.locator(".talent-tree-panel").first.get_attribute("style")
            # Verify real raster transport for the backgrounds, tree heads and
            # talent nodes rather than accepting a 200 question-mark SVG.
            art_urls=page.locator(".talent-tree-panel").evaluate_all("""els=>els.map(e=>e.style.getPropertyValue('--talent-art').replace(/^url\\(['"]?/, '').replace(/['"]?\\)$/, ''))""")
            art_urls+=page.locator(".talent-tree-panel img").evaluate_all("els=>els.map(e=>e.getAttribute('src'))")
            for src in set(art_urls):
                assert src and src.startswith(("/assets/local/","/assets/armory/","/assets/wow/")),src
                image=page.request.get(base+src)
                assert image.ok and image.headers.get("content-type","").startswith("image/png") and image.headers.get("x-guildwatch-asset")!="fallback",(src,image.status,image.headers)
                assert image.body().startswith(b"\x89PNG\r\n\x1a\n"),src
            assert page.locator(".talent-edges").count()==6
            assert page.locator(".talent-node.maxed").count()==1
            assert page.locator(".talent-node.learned").count()==1
            node=page.locator(".talent-node.maxed").first
            assert node.locator("strong").inner_text()=="2/2"
            if mobile:node.tap()
            else:node.hover()
            assert page.get_by_role("tooltip").is_visible()
            assert "Talentbeschreibung" in page.get_by_role("tooltip").inner_text()
            columns=page.locator(".talent-trees").first.evaluate("(e)=>getComputedStyle(e).gridTemplateColumns.split(' ').length")
            assert columns==(1 if width<=720 else 3),(width,columns)
            for tab in ("professions","quests","reputations","pvp-summary"):
                visit("/guild/g1/character/VeryLongMainCharacterName%20Example?tab="+tab)
            tracker_path="/guild/g1/character/VeryLongTwinkCharacterName%20Example?tab="
            # Compare the same character across tabs, not just against a tracker-only layout.
            def character_shell():
                return page.locator(".character-hero").evaluate("""e=>{
                    const n=e.querySelector('.armory-tabs'), main=e.closest('main');
                    const style=x=>{const s=getComputedStyle(x);return [s.padding,s.border,s.borderRadius,s.fontSize,s.display]};
                    const bounds=x=>{const r=x.getBoundingClientRect();return [Math.round(r.x),Math.round(r.width)]};
                    return {main:bounds(main),hero:bounds(e),nav:bounds(n),
                            navClass:n.className,tabs:[...n.querySelectorAll('a')].map(a=>[a.textContent.trim(),style(a).slice(0,1),getComputedStyle(a).borderRadius])};
                }""")
            visit(tracker_path+"gear")
            baseline=character_shell()
            if visual_dir:page.screenshot(path=str(Path(visual_dir)/f"character-gear-{width}.png"),full_page=True,animations="disabled")
            visit(tracker_path+"legendary")
            assert character_shell()==baseline,(width,character_shell(),baseline)
            assert page.locator(".armory-tabs a[aria-current=page]").inner_text()=="Legendary-Tracker"
            assert page.locator(".armory-tabs a[href$='tab=attunement']").count()==1
            assert page.locator(".tracker-subtabs").count()==0
            assert page.locator(".character-hero > .panel.tracker-page").count()==1
            assert page.locator(".character-hero h1").count()==1
            page.locator(".tracker-switch summary").click()
            assert page.locator(".tracker-switch-options a").count()==2
            page.locator(".tracker-switch summary").click()
            assert page.locator(".tracker-step.tracker-done").count()==3
            assert page.locator(".tracker-step.tracker-active").count()==1
            assert page.locator(".tracker-step.tracker-open").count()==3
            assert page.locator(".tracker-vessel").count()==6
            assert page.locator(".tracker-node img").first.get_attribute("src").startswith("/assets/armory/")
            assert page.locator(".tracker-meter progress").first.get_attribute("value")=="3"
            assert page.locator(".tracker-banner .tracker-meter strong").inner_text().strip()=="3 / 7"
            assert page.locator(".tracker-vessel a[href$='quest=95361']").count()==1
            assert page.locator(".tracker-raid-row").count()==3
            assert page.locator(".tracker-raid-row").first.locator(".tracker-complete").count()==1
            # A 200 SVG question mark is not a successful original raster.
            for src in set(page.locator(".tracker-page .tracker-art").evaluate_all("(els)=>els.map(e=>e.getAttribute('src'))")):
                assert src.startswith(("/assets/armory/","/assets/wow/","/assets/local/")),src
                image=page.request.get(base+src)
                assert image.ok and image.headers.get("content-type","").startswith("image/png") and image.headers.get("x-guildwatch-asset")!="fallback",(src,image.status,image.headers)
                assert image.body().startswith(b"\x89PNG\r\n\x1a\n"),src
            layout=page.locator(".tracker-path").evaluate("(e)=>[...e.children].map(n=>({x:n.offsetLeft,y:n.offsetTop}))")
            assert all(b["x"]>a["x"] and b["y"]==a["y"] for a,b in zip(layout,layout[1:])),(width,layout)
            grid=page.locator(".tracker-detail-grid").evaluate("(e)=>getComputedStyle(e).gridTemplateColumns.split(' ').length")
            assert grid==(1 if width<=850 else 2),(width,grid)
            path_bounds=page.locator(".tracker-path-scroll").evaluate("(e)=>({w:e.clientWidth,s:e.scrollWidth})")
            if width>=1536:assert path_bounds["s"]<=path_bounds["w"]+1,(width,path_bounds)
            if visual_dir:page.screenshot(path=str(Path(visual_dir)/f"legendary-{width}.png"),full_page=True,animations="disabled")
            page.locator(".tracker-banner").click()
            assert not page.locator(".tracker-path-panel").is_visible()
            page.locator(".tracker-banner").click()
            assert page.locator(".tracker-path-panel").is_visible()
            visit(tracker_path+"attunement")
            assert character_shell()==baseline,(width,character_shell(),baseline)
            assert page.locator(".armory-tabs a[aria-current=page]").inner_text()=="Attunement"
            assert page.locator(".character-hero > .panel.tracker-page").count()==1
            assert page.locator(".tracker-step").count()==16
            assert page.locator(".tracker-step.tracker-done").count()==1
            assert page.locator(".tracker-banner .tracker-access-confirmed").is_visible()
            assert page.locator(".tracker-banner progress").count()==0
            assert page.locator(".tracker-detail-panel .tracker-status").count()==0
            assert page.locator(".tracker-detail-panel .tracker-complete").is_visible()
            if visual_dir:page.screenshot(path=str(Path(visual_dir)/f"attunement-{width}.png"),full_page=True,animations="disabled")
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
            visit("/guild/g1/modules/loot")
            columns=page.locator(".loot-columns").evaluate("(e)=>getComputedStyle(e).gridTemplateColumns.split(' ').length")
            assert columns==(1 if mobile else 3 if width>=1440 else 2),(width,columns)
            visit("/guild/g1/recipes")
            assert page.get_by_text("Kupfer verhütten",exact=False).first.is_visible()
            assert page.locator(".profession-heading").count()==1
            assert not page.locator("[data-recipe-submit]").is_visible()
            page.locator('[data-recipe-search] input[name=q]').fill("Bronze")
            page.wait_for_function("() => document.querySelector('[data-recipe-results]').textContent.includes('Bronze verhütten') && !document.querySelector('[data-recipe-results]').textContent.includes('Kupfer verhütten')")
            page.locator("[data-recipe-reset]").click()
            page.wait_for_function("() => document.querySelector('[data-recipe-results]').textContent.includes('Kupfer verhütten')")
            if width in (390,1280):
                # Search the complete cached inventory, not just the first 500 rendered recipes.
                many=["Handwerksmaterial %03d"%n for n in range(510)]+["Verborgene Legierung"]
                payload=dict(professions=[dict(id=186,name="Bergbau",skill=200,maximum=300,recipes=many)])
                with connect() as db:
                    db.execute("INSERT INTO armory_sections VALUES ('eu',%s,'professions',%s,%s)",
                               ("verylongtwinkcharactername-example",stamp,json.dumps(payload)))
                try:
                    visit("/guild/g1/recipes")
                    assert not page.get_by_text("Verborgene Legierung",exact=True).count()
                    assert page.locator(".profession-recipe").count()<=15
                    with page.expect_response(lambda response: "recipe_results=1" in response.url) as reply:
                        page.locator('[data-recipe-page="next"]').click()
                    assert reply.value.ok
                    page.locator('[data-recipe-page="previous"]').wait_for(state="visible")
                    assert "page=2" in page.url
                    assert page.locator(".profession-recipe").count()<=15
                    field=page.locator('[data-recipe-search] input[name=q]')
                    with page.expect_response(lambda response: "recipe_results=1" in response.url) as reply:
                        field.press_sequentially("Verborgene Legierung")
                    assert reply.value.ok
                    assert "<!doctype html>" not in reply.value.text()
                    page.get_by_text("Verborgene Legierung",exact=True).wait_for(state="visible")
                    assert field.evaluate("(element)=>document.activeElement===element")
                    assert "recipe_results" not in page.url
                    assert "page=2" not in page.url
                finally:
                    with connect() as db:
                        db.execute("DELETE FROM armory_sections WHERE region='eu' AND slug=%s AND section='professions'",
                                   ("verylongtwinkcharactername-example",))
            visit("/guild/g1/character/VeryLongMainCharacterName%20Example?tab=professions")
            assert page.locator(".profession-heading").count()==1
            assert "Blizzard" not in page.locator("[data-recipe-results]").inner_text()
            page.locator('[data-recipe-search] input[name=q]').fill("Bronze")
            page.wait_for_function("() => document.querySelector('[data-recipe-results]').textContent.includes('Bronze verhütten') && !document.querySelector('[data-recipe-results]').textContent.includes('Kupfer verhütten')")
            page.locator('[data-recipe-search] input[name=q]').fill("NoMatchingRecipe")
            assert page.locator("[data-recipe-empty]").is_visible(timeout=5000) or page.locator("[data-recipe-empty]").wait_for(state="visible",timeout=5000) is None
            visit("/login")
            assert page.get_by_role("button",name="Mit Battle.net anmelden").is_visible()
            assert page.locator('input[name="password"]').count()==0
            browser_login(context)
            visit("/dashboard")
            assert page.locator(".profile-avatar img").get_attribute("src").startswith("/assets/local/")
            visit("/guild/g1/settings")
            for section in ("access","members","professions","discord","loot","events"):
                visit("/guild/g1/settings/"+section)
            visit("/guild/g1/roster")
            visit("/my-characters")
            forms=page.locator(".character-spec-form")
            assert forms.count()>0,(width,"missing specialization controls")
            for form in forms.all():
                assert form.locator("select").count()==3
                assert form.locator(".character-spec-save").count()==1
                layout=form.evaluate("""e=>[...e.querySelectorAll('select,button.character-spec-save')].map(n=>({y:n.getBoundingClientRect().bottom,h:n.getBoundingClientRect().height,w:n.getBoundingClientRect().width}))""")
                if width>=1000:
                    assert max(v["y"] for v in layout)-min(v["y"] for v in layout)<=2,(width,layout)
                    assert max(v["h"] for v in layout)<=36,(width,layout)
                assert all(v["w"]>0 for v in layout),(width,layout)
            context.close()
        begin_section("installed_routes")
        origin=base
        context=browser.new_context()
        page=context.new_page()
        browser_login(context)
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
        # Installed single-guild routes, including all settings destinations.
        audit_paths=[("/dashboard",True),("/guild/overview",True),("/guild",True),
                     ("/guild/roster",True),("/guild/recipes",True),("/guild/modules/loot",True),
                     ("/guild/month?month=2099-12",True),("/guild/events/series",True),
                     ("/guild/events/edit",False),("/settings/account",True),
                     ("/settings/my-characters",True),("/settings/roles",True),
                     ("/settings/guild",True),
                     *[("/settings/guild/"+s,True) for s in ("access","calendar-access","members","professions","discord","loot","events")],
                     *[("/settings/admin/"+s,True) for s in ("appearance","blizzard","warcraft-logs","discord","landing","modules","diagnostics","security-audit")],
                     ("/guild/wishlist/VeryLongMainCharacterName%20Example",True),
                     *[("/guild/character/VeryLongMainCharacterName%20Example?tab="+tab,False) for tab in ("gear","statistics","specializations","professions","quests","reputations","pvp-summary","attunement","legendary","history")]]
        for audit_width in (390,1280):
            page.set_viewport_size({"width":audit_width,"height":850})
            for path,compact in audit_paths:
                response=page.goto(origin+path)
                assert response and response.ok,(audit_width,path,response.status if response else None)
                timed_networkidle(page)
                audit_page(page,"installed-"+re.sub(r"[^a-zA-Z0-9]+","-",path).strip("-"),audit_width,compact)
                if path=="/dashboard":
                    cards=page.locator(".dashboard-characters .dashboard-character")
                    assert cards.count()==2,(audit_width,cards.count())
                    assert cards.first.evaluate("e=>parseFloat(getComputedStyle(e).paddingTop)")<=8
                    assert cards.first.locator(".dashboard-class-icon").evaluate("e=>e.getBoundingClientRect().width")==32
                    assert cards.first.locator('[data-profession-id="186"] img').evaluate("e=>e.getBoundingClientRect().width")==22
                    assert cards.first.locator('[data-profession-id="186"] progress').evaluate("e=>e.getBoundingClientRect().height")==4
                    assert cards.first.locator(".dashboard-character-badge").inner_text()=="Main"
                    assert cards.first.locator(".dashboard-character-link").get_attribute("href").endswith("VeryLongMainCharacterName%20Example")
                    assert cards.first.locator('[data-profession-id="186"] progress').get_attribute("max")=="300"
                    assert cards.first.locator('[data-profession-id="186"].is-complete').count()==1
                    assert cards.first.locator('[data-profession-id="186"] img').get_attribute("src").endswith("trade_mining.jpg")
                    assert cards.nth(1).locator(".dashboard-character-professions").inner_text().strip()=="Keine Cache-Daten"
                    assert page.locator('[data-dashboard-widget="professions"]').count()==0
                    cards.first.scroll_into_view_if_needed()
                    page.wait_for_function("() => {const e=document.querySelector('.dashboard-class-icon');return e && e.complete && e.naturalWidth>0}")
        begin_section("secondary_professions")
        # Secondary professions use a single compact three-column icon/meter row.
        # Keep the existing recipe fixtures unchanged outside this focused check.
        secondary_slug="verylongmaincharactername-example"
        with connect() as db:
            original=db.execute("SELECT payload FROM armory_sections WHERE region='eu' AND slug=%s AND section='professions'",(secondary_slug,)).fetchone()[0]
            secondary_payload=json.loads(original)
            secondary_payload["professions"].extend([
                dict(id=129,name="Erste Hilfe",skill=300,maximum=300,recipes=[]),
                dict(id=185,name="Kochkunst",skill=281,maximum=300,recipes=[]),
                dict(id=356,name="Angeln",skill=2,maximum=75,recipes=[])])
            db.execute("UPDATE armory_sections SET payload=%s WHERE region='eu' AND slug=%s AND section='professions'",(json.dumps(secondary_payload),secondary_slug))
        try:
            for width in (320,390,1280,1920):
                page.set_viewport_size({"width":width,"height":850})
                assert page.goto(origin+"/dashboard").ok
                tiles=page.locator(".dashboard-secondary-professions .dashboard-profession")
                assert tiles.count()==3
                assert tiles.locator(".dashboard-profession-label span").count()==0
                geometry=[tile.bounding_box() for tile in tiles.all()]
                assert max(box["y"] for box in geometry)-min(box["y"] for box in geometry)<=1
                assert all(geometry[i]["x"]<geometry[i+1]["x"] for i in range(2))
                for pid,name,value,maximum in ((129,"Erste Hilfe",300,300),(185,"Kochkunst",281,300),(356,"Angeln",2,75)):
                    tile=page.locator(f'.dashboard-secondary-professions [data-profession-id="{pid}"]')
                    assert tile.inner_text().strip()==f"{value}/{maximum}"
                    assert tile.locator("img").get_attribute("alt")==name
                    assert tile.locator("img").get_attribute("title")==name
                    assert tile.locator("img").evaluate("e=>e.getBoundingClientRect().width")==18
                    assert tile.locator("progress").get_attribute("aria-label")==name
                    assert tile.locator("progress").get_attribute("max")==str(maximum)
                    assert tile.locator("progress").get_attribute("value")==str(value)
                    assert tile.evaluate("e=>e.scrollWidth<=e.clientWidth+1")
                assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
                if visual_dir:page.screenshot(path=str(Path(visual_dir)/f"dashboard-secondary-compact-{width}.png"),full_page=True,animations="disabled")
        finally:
            with connect() as db:
                db.execute("UPDATE armory_sections SET payload=%s WHERE region='eu' AND slug=%s AND section='professions'",(original,secondary_slug))
        # The preview must carry the actual edited matrix and never unlock save.
        for review_width in (390,1280):
            page.set_viewport_size({"width":review_width,"height":850})
            assert page.goto(origin+"/settings/roles").ok
            matrix=page.locator("[data-rank-matrix]")
            matrix.locator('[name="perm_3_events_signup"]').select_option("2")
            with page.expect_navigation() as navigation:
                matrix.locator('button[name="mode"][value="apply"]').click()
            assert navigation.value.ok
            review=page.locator("[data-rank-review]")
            assert review.is_visible()
            assert review.locator('input[name="perm_3_events_signup"]').get_attribute("value")=="2"
            assert review.locator('input[name="review_token"]').get_attribute("value")
            assert review.locator('input[name="confirm_migration"]').is_disabled()
            assert review.locator('button[type="submit"]').is_disabled()
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth+1")
            if visual_dir:page.screenshot(path=str(Path(visual_dir)/f"rank-review-{review_width}.png"),full_page=True,animations="disabled")
        begin_section("wide_routes")
        # Full HD and above-cap desktop: verify fluid growth and the centered width cap.
        wide_paths=[("/dashboard",True),("/guild/roster",True),("/guild/recipes",True),
                    ("/guild/month?month=2099-12",True),("/guild/modules/loot",True),
                    ("/guild/character/VeryLongMainCharacterName%20Example?tab=gear",False),
                    ("/guild/character/VeryLongTwinkCharacterName%20Example?tab=legendary",False),
                    ("/settings/my-characters",True),("/settings/admin/appearance",True)]
        for audit_width in (1920, 2560):
            page.set_viewport_size({"width":audit_width,"height":1080})
            for path,compact in (audit_paths if audit_width==1920 else wide_paths):
                response=page.goto(origin+path)
                assert response and response.ok,(audit_width,path,response.status if response else None)
                timed_networkidle(page)
                audit_page(page,"wide-"+re.sub(r"[^a-zA-Z0-9]+","-",path).strip("-"),audit_width,compact)
        begin_section("palettes")
        # Render representative public, guild, character and admin pages under
        # every persisted palette; restore the original fixture config afterwards.
        page.set_viewport_size({"width":1280,"height":850})
        from theme_config import THEMES
        with connect() as db:
            prior=db.execute("SELECT value FROM portal_config WHERE name='site_preferences'").fetchone()
        try:
            for palette in THEMES:
                prefs=json.loads(prior[0]) if prior else {}
                prefs.update(theme=palette,accent="")
                with connect() as db:
                    db.execute("INSERT INTO portal_config VALUES ('site_preferences',%s) ON CONFLICT(name) DO UPDATE SET value=excluded.value",(json.dumps(prefs),))
                for path,compact in (("/dashboard",True),("/guild/roster",True),("/guild/character/VeryLongMainCharacterName%20Example?tab=gear",False),("/guild/character/VeryLongTwinkCharacterName%20Example?tab=legendary",False),("/settings/admin/appearance",True)):
                    assert page.goto(origin+path).ok,(palette,path)
                    assert page.locator("html").get_attribute("data-theme")==palette
                    audit_page(page,palette+"-"+re.sub(r"[^a-zA-Z0-9]+","-",path).strip("-"),1280,compact)
        finally:
            with connect() as db:
                if prior:db.execute("UPDATE portal_config SET value=%s WHERE name='site_preferences'",(prior[0],))
                else:db.execute("DELETE FROM portal_config WHERE name='site_preferences'")
        begin_section("recipe_activity")
        # Exercise the actual snapshot comparison, not a pre-manufactured activity row.
        from recipe_activity import record_snapshot
        with connect() as db:
            db.execute("INSERT INTO recipe_game_catalog VALUES (12321,22797,18168,'engineering','Disk','Disk') ON CONFLICT DO NOTHING")
            db.execute("INSERT INTO recipe_game_catalog VALUES (51801,1219577,0,'enchanting','Intellect','Intellect') ON CONFLICT DO NOTHING")
            def profession_snapshot(character, pid, ids):
                return {"character":{"name":character},"primaries":[{"profession":{"id":pid},"known_recipes":ids}]}
            for member_slug in (slug,"former-member"):
                record_snapshot(db,"eu",member_slug,stamp-120,profession_snapshot(member_slug,202,[10]))
                record_snapshot(db,"eu",member_slug,stamp-60,profession_snapshot(member_slug,202,[10,12321]))
            record_snapshot(db,"eu",slug,stamp-120,profession_snapshot(slug,333,[20]))
            record_snapshot(db,"eu",slug,stamp-60,profession_snapshot(slug,333,[20,51801]))
        recipe_widget=page.locator('[data-dashboard-widget="new_recipes"]')
        for language,width,title in (("en",1280,"New recipes"),("de",390,"Neue Rezepte")):
            with connect() as db:
                db.execute("""INSERT INTO user_languages VALUES (1,%s,%s) ON CONFLICT(user_id)
                    DO UPDATE SET ui_language=excluded.ui_language,wow_language=excluded.wow_language""",(language,language))
            page.set_viewport_size({"width":width,"height":812})
            assert page.goto(origin+"/dashboard").ok
            assert recipe_widget.get_by_role("heading",name=title).count()==1
            mining=page.locator('.dashboard-characters [data-profession-id="186"]')
            assert mining.count()==1
            assert mining.locator(".dashboard-profession-label span").inner_text()==("Mining" if language=="en" else "Bergbau")
            recipe_icon=recipe_widget.locator('[data-wow-item="18291"] img')
            assert recipe_icon.get_attribute("src").startswith("/assets/armory/eu/item/18291/")
            assert recipe_icon.evaluate("async image => { await image.decode(); return image.naturalWidth; }")==56
            assert recipe_widget.get_by_role("link",name="VeryLongMainCharacterName Example").first.get_attribute("href").startswith("/guild/")
            assert recipe_widget.locator('[data-wow-item="274391"]').count()==1
            assert recipe_widget.locator('[data-wow-item="18291"]').count()==1
            assert "former-member" not in recipe_widget.inner_text().lower()
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            if visual_dir:recipe_widget.screenshot(path=str(Path(visual_dir)/f"dashboard-recipe-{language}-{width}.png"))
        # Stale roster and module denial must be enforced during an actual HTTP render.
        try:
            with connect() as db:
                db.execute("UPDATE bnet_rosters SET fetched=%s WHERE guild_id='g1'",(stamp-43201,))
            assert page.goto(origin+"/dashboard").ok
            assert recipe_widget.locator('[data-wow-item="18291"]').count()==0
            assert recipe_widget.locator('[data-wow-item="274391"]').count()==0
            with connect() as db:
                db.execute("UPDATE bnet_rosters SET fetched=%s WHERE guild_id='g1'",(stamp,))
                db.execute("INSERT INTO disabled_modules VALUES ('g1','dashboard') ON CONFLICT DO NOTHING")
            assert page.goto(origin+"/dashboard").ok
            assert recipe_widget.count()==0
        finally:
            with connect() as db:
                db.execute("UPDATE bnet_rosters SET fetched=%s WHERE guild_id='g1'",(stamp,))
                db.execute("DELETE FROM disabled_modules WHERE guild_id='g1' AND module='dashboard'")
        assert page.goto(origin+"/dashboard").ok
        assert recipe_widget.locator('[data-wow-item="18291"]').count()==1
        widget=page.locator('[data-dashboard-widget="legendary"]')
        widget.locator("summary").click()
        widget.locator('input[name="character"]').check()
        widget.locator('button[type="submit"]').click()
        for visual_width in (390,1536,1920):
            page.set_viewport_size({"width":visual_width,"height":900})
            assert widget.locator(".tracker-summary").count()==1
            assert widget.locator("progress").get_attribute("value")=="3"
            assert "%" not in widget.locator(".tracker-summary .tracker-meter").inner_text()
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            if visual_dir:page.screenshot(path=str(Path(visual_dir)/f"legendary-dashboard-{visual_width}.png"),full_page=True,animations="disabled")
        for width in (375,1280,1920):
            page.set_viewport_size({"width":width,"height":812})
            audit_page(page,"dashboard-widgets-functional",width,compact=True)
            cards=page.locator(".dashboard-characters .dashboard-character")
            assert cards.count()==2
            assert cards.first.evaluate("e=>e.scrollWidth<=e.clientWidth+1")
            if width>=1280:
                panel=page.locator(".dashboard-characters")
                assert panel.evaluate("e=>e.getBoundingClientRect().width/e.parentElement.getBoundingClientRect().width")<=0.51
                assert abs(cards.first.bounding_box()["y"]-cards.nth(1).bounding_box()["y"])<=1
            page.locator(".dashboard-editor summary").click()
            page.locator('[data-widget-id="professions"] input[name=visible]').uncheck()
            page.locator('.dashboard-editor button[value=save]').click()
            assert cards.count()==2 and cards.locator(".dashboard-character-professions").count()==0
            page.locator(".dashboard-editor summary").click()
            page.locator('[data-widget-id="professions"] input[name=visible]').check()
            page.locator('[data-widget-id="characters"] input[name=visible]').uncheck()
            page.locator('.dashboard-editor button[value=save]').click()
            assert page.locator('[data-dashboard-widget="professions"] .dashboard-character').count()==2
            page.locator(".dashboard-editor summary").click()
            page.locator('[data-widget-id="characters"] input[name=visible]').check()
            page.locator('.dashboard-editor button[value=save]').click()
            page.locator(".dashboard-editor summary").click()
            assert page.locator('[data-widget-id="shortcuts"]').count()==0
            assert page.locator('[data-dashboard-widget="shortcuts"]').count()==0
            page.locator('[data-widget-id="calendar"] input[name=visible]').uncheck()
            page.locator('[data-widget-id="new_recipes"] input[name=visible]').uncheck()
            page.locator('.dashboard-editor button[value=save]').click()
            assert page.locator('[data-dashboard-widget="calendar"]').count()==0
            assert recipe_widget.count()==0
            page.locator(".dashboard-editor summary").click()
            page.locator('[data-widget-id="calendar"] input[name=visible]').check()
            page.locator('.dashboard-editor button[value=save]').click()
            assert page.locator("[data-dashboard-widget]").first.get_attribute("data-dashboard-widget")=="calendar"
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            page.locator(".dashboard-editor summary").click()
            page.locator('.dashboard-editor button[value=reset]').click()
        begin_section("auctionhouse")
        # AH is locked by default. Unlock ONLY in this isolated browser fixture.
        from unittest.mock import patch as ah_patch
        from auctionhouse import settings as ah_settings
        with connect() as db:
            value=dict(ah_settings.DEFAULT,revision=1,enabled=True,news_enabled=True)
            db.execute("INSERT INTO portal_config VALUES ('auctionhouse_settings',%s)",(json.dumps(value),))
            previous_blizzard=db.execute("SELECT value FROM portal_config WHERE name='blizzard_settings'").fetchone()
            db.execute("INSERT INTO portal_config VALUES ('blizzard_settings',%s) ON CONFLICT(name) DO UPDATE SET value=excluded.value",
                       (json.dumps(dict(client="fixture-id",secret="fixture-secret",origin="https://example.invalid")),))
            seed_ah_market(db)
        assert page.goto(origin+"/ah").status==404
        with ah_patch.object(ah_settings,"RUNTIME_READY",True), ah_patch.object(ah_settings,"OPTIONAL_RUNTIME_READY",True):
            assert page.goto(origin+"/ah").status==404
            with connect() as db:
                ah_context,blocker=ah_settings.activation_context(db)
                assert blocker is None
                # Synthetic feature-parity fixture, not a production approval.
                db.execute("INSERT INTO portal_config VALUES (%s,%s)",(ah_settings.RECEIPT,ah_settings.receipt(value,ah_context)))
            for width in (390,1280,1920):
                page.set_viewport_size({"width":width,"height":900})
                for path,compact in (("/dashboard",True),("/ah",False),("/ah/items",False),("/ah/items/13444",False),("/ah/news",False)):
                    assert page.goto(origin+path).ok,path
                    audit_page(page,"ah-"+path.replace("/","-"),width,compact=compact,capture=False)
                    if width==390 and path in ("/ah","/ah/items","/ah/items/13444"):
                        assert page.locator(".table-wrap").first.evaluate("""e=>e.scrollWidth>e.clientWidth &&
                           getComputedStyle(e).overflowX==='auto' && e.getBoundingClientRect().right<=window.innerWidth"""),path
                    if width==390 and path in ("/ah/items","/ah/items/13444"):
                        # The scrollable market table must not compress ordinary
                        # item names into fragments of individual words.
                        sample=page.locator('.ah-table tbody a[data-wow-item="13444"] strong').first
                        assert sample.evaluate(r"""e=>{
                            const cell=e.closest('td');
                            if(!cell || cell.getBoundingClientRect().width<192) return false;
                            const node=e.firstChild;
                            if(!node || node.nodeType!==Node.TEXT_NODE) return false;
                            return [...node.textContent.matchAll(/\S+/g)].every(word=>{
                                const range=document.createRange();
                                range.setStart(node,word.index);
                                range.setEnd(node,word.index+word[0].length);
                                return range.getClientRects().length===1;
                            });
                        }"""),path
                    if path in ("/ah","/ah/items"):
                        compact_table=page.locator(".ah-compact-table")
                        assert compact_table.count()==1
                        market_row=compact_table.locator('tbody[data-ah-market-row][data-item-id="13444"]').first
                        assert market_row.get_attribute("data-market")=="12000"
                        assert market_row.get_attribute("data-listings")=="2"
                        assert market_row.get_attribute("data-trend")=="20.0"
                        assert market_row.locator("meter").get_attribute("value")=="2"
                        assert market_row.locator("[data-ah-expand]").get_attribute("aria-expanded")=="false"
                        market_row.locator("[data-ah-expand]").click()
                        assert market_row.locator(".ah-recipe-row").is_visible()
                        assert market_row.locator(".ah-recipe-materials a").count()>0
                        compact_table.locator('[data-ah-sort="market"]').click()
                        assert compact_table.locator("tbody[data-ah-market-row]").first.get_attribute("data-market")=="12000"
                        assert market_row.locator(".ah-recipe-row").is_visible()
                        compact_table.locator('[data-ah-sort="market"]').click()
                        assert compact_table.locator('[data-ah-sort="market"]').evaluate("e=>e.closest('th').getAttribute('aria-sort')")=="descending"
                        market_row.locator("[data-ah-expand]").click()
                        assert not market_row.locator(".ah-recipe-row").is_visible()
                        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
                        if visual_dir:page.screenshot(path=str(Path(visual_dir)/f"ah-market-{path.replace('/','-')}-{width}.png"),full_page=True,animations="disabled")
                        if path=="/ah/items":
                            page.locator('#ah-market-q').fill("13444")
                            page.locator('.ah-market-search button').click()
                            assert page.locator(".ah-compact-table tbody[data-ah-market-row]").count()==1
                            page.locator('.ah-category-chip[href*="category=craftable"]').click()
                            assert page.locator(".ah-compact-table tbody[data-ah-market-row]").count()==1
                            assert page.locator(".ah-category-chip[aria-current=true]").get_attribute("href").find("category=craftable")>=0
                    if path=="/dashboard":
                        for key in ("ah_prices","ah_intelligence","ah_report","ah_events","blueposts"):
                            assert page.locator('[data-dashboard-widget="'+key+'"]').count()==1
                    if path in ("/dashboard","/ah","/ah/items/13444"):
                        chart=page.locator("[data-ah-chart]").first
                        chart.locator("[data-ah-status]").wait_for()
                        page.wait_for_function("() => document.querySelector('[data-ah-status]').textContent.includes('UTC')")
                        chart.locator("[data-ah-period]").select_option("30")
                        page.wait_for_function("() => document.querySelector('[data-ah-status]').textContent.includes('UTC')")
                        if visual_dir:page.screenshot(path=str(Path(visual_dir)/f"ah-{path.replace('/','-')}-{width}.png"),full_page=True,animations="disabled")
            page.goto(origin+"/dashboard")
            page.locator(".dashboard-editor summary").click()
            page.locator('[data-widget-id="ah_prices"] input[name=visible]').uncheck()
            page.locator('.dashboard-editor button[value=save]').click()
            assert page.locator('[data-dashboard-widget="ah_prices"]').count()==0
            page.locator(".dashboard-editor summary").click()
            page.locator('.dashboard-editor button[value=reset]').click()
        with connect() as db:
            db.execute("DELETE FROM portal_config WHERE name IN ('auctionhouse_settings','auctionhouse_activation_receipt','blizzard_settings')")
            if previous_blizzard:
                db.execute("INSERT INTO portal_config VALUES ('blizzard_settings',%s)",(previous_blizzard[0],))
        assert page.goto(origin+"/ah").status==404
        begin_section("raid_lineup")
        # Exercise the actual persisted lineup form, drag/swap and mobile select fallback.
        with connect() as db:
            db.execute("INSERT INTO users VALUES (2,'plan-fixture-member','',0)")
            db.execute("INSERT INTO event_signups VALUES ('g1','web-board-fixture',1,'verylongmaincharactername example','VeryLongMainCharacterName Example','T',6,'paladin_protection')")
            db.execute("INSERT INTO event_signups VALUES ('g1','web-board-fixture',2,'fixture-healer','Fixture Healer','H',6,'')")
            row=db.execute("SELECT payload FROM snapshots WHERE guild='Guild A'").fetchone()
            payload=json.loads(row[0])
            payload["events"].append(dict(id="web-board-fixture",source="web",revision=1,title="Board fixture",startTime="2099-12-11T20:00:00",eventType="raid",capacity=10,roleLimits={},participantsComplete=True,participants=[]))
            db.execute("UPDATE snapshots SET payload=%s WHERE guild='Guild A'",(json.dumps(payload),))
        plan_path=origin+"/guild/events/plan?id=web-board-fixture"
        for width in (375,1280,1920):
            page.set_viewport_size({"width":width,"height":812})
            assert page.goto(plan_path).ok
            assert page.locator(".raid-plan-group").count()==2
            assert page.locator(".raid-plan-slot").count()==10
            audit_page(page,"raid-plan",width,compact=True)
            a=page.locator('[name="position_1"]')
            z=page.locator('[name="position_2"]')
            a.select_option("1")
            z.select_option("2")
            if width>=1280:
                # Start on a dedicated drag handle, not a nested select/link;
                # drop on the slot label, not the occupant's interactive controls.
                page.locator('[data-plan-card="1"] [data-plan-drag]').drag_to(
                    page.locator('[data-plan-drop="2"] .raid-plan-slot-label'))
                page.wait_for_function("""() => document.querySelector('[name="position_1"]').value === '2' &&
                    document.querySelector('[name="position_2"]').value === '1'""")
            else:a.select_option("2")
            assert (a.input_value(),z.input_value())==("2","1"),(width,a.input_value(),z.input_value())
            z.select_option("0")
            assert page.locator('[data-plan-drop="0"] [data-plan-card="2"]').count()==1
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth+1"),width
            with page.expect_navigation():page.locator('[data-raid-plan] button[value="save"]').click()
            assert a.input_value()=="2" and z.input_value()=="0"
            assert page.locator('[data-plan-drop="2"] [data-plan-card="1"]').count()==1
        with connect() as db:
            assert [tuple(x) for x in db.execute("SELECT role,status FROM event_signups WHERE event_id='web-board-fixture' ORDER BY user_id")]==[("T",6),("H",6)]
        # Populated event editor: wide layout must not change submitted identifiers.
        page.set_viewport_size({"width":1920,"height":1080})
        assert page.goto(origin+"/guild/events/edit?id=web-board-fixture").ok
        audit_page(page,"event-editor-populated",1920)
        assert page.locator(".gw-event-with-side").evaluate("(e)=>getComputedStyle(e).gridTemplateColumns.split(' ').length")==2
        assert page.locator('.gw-event-fields input[name="id"]').input_value()=="web-board-fixture"
        assert page.locator('.gw-event-fields input[name="revision"]').count()==1
        assert page.locator('.gw-event-side input[name="participant"]').count()==2
        assert page.goto(plan_path).ok
        begin_section("calendar_density")
        # Real rendered calendar density: two compact events share a desktop row,
        # while a 40-player event retains its entire width. Restore fixture data.
        with connect() as db:
            saved_snapshot=db.execute("SELECT payload FROM snapshots WHERE guild='Guild A'").fetchone()[0]
        dense_payload=json.loads(saved_snapshot)
        dense_payload["events"]=[
            dict(id=event_id,title=title,startTime=f"2099-12-{day:02d}T20:00:00",description="Layout fixture",participantsComplete=True,
                 participants=[dict(name=f"LongFixtureCharacterName {i:02d}",status=6,level=60,**{"class":"MAGE"}) for i in range(count)])
            for event_id,title,day,count in (("wide-small-a","Compact raid A",12,5),("wide-small-b","Compact raid B",13,8),("wide-large","Full raid",14,40))]
        try:
            with connect() as db:
                db.execute("UPDATE snapshots SET payload=%s WHERE guild='Guild A'",(json.dumps(dense_payload),))
            for width in (390,700,701,768,1023,1024,1280,1439,1440,1920,2560):
                page.set_viewport_size({"width":width,"height":1080})
                assert page.goto(origin+"/guild").ok
                small_a=page.locator("#wide-small-a")
                small_b=page.locator("#wide-small-b")
                large=page.locator("#wide-large")
                assert small_a.count()==small_b.count()==large.count()==1,width
                assert small_a.get_attribute("data-compact-raid") is not None
                assert small_b.get_attribute("data-compact-raid") is not None
                assert large.get_attribute("data-compact-raid") is None
                geometry=page.locator(".web-raid-grid").evaluate("""e=>{const r=e.getBoundingClientRect();return {width:r.width,cards:[...e.querySelectorAll('#wide-small-a,#wide-small-b,#wide-large')].map(c=>{const b=c.getBoundingClientRect();return {id:c.id,x:b.x,y:b.y,w:b.width}})}}""")
                cards={c["id"]:c for c in geometry["cards"]}
                assert abs(cards["wide-large"]["w"]-geometry["width"])<=2,(width,geometry)
                if width>=1440:
                    assert abs(cards["wide-small-a"]["y"]-cards["wide-small-b"]["y"])<=2,(width,geometry)
                    assert cards["wide-small-a"]["w"]<geometry["width"]*.6,(width,geometry)
                    assert abs(cards["wide-small-a"]["w"]-cards["wide-small-b"]["w"])<=2,(width,geometry)
                else:
                    assert all(abs(c["w"]-geometry["width"])<=2 for c in cards.values()),(width,geometry)
                summary=large.locator(".roster summary")
                summary.focus()
                summary.press("Enter")
                assert large.locator(".roster").evaluate("(e)=>e.open"),width
                players=large.locator(".raid-player")
                assert players.count()==40 and all(p.is_visible() for p in players.all()),width
                expected=4 if width>=1440 else 3 if width>=1024 else 2 if width>=701 else 1
                grid=large.locator(".imported-roster-players")
                assert grid.count()==1,width
                roster_layout=grid.evaluate("""e=>{
                    const style=getComputedStyle(e), g=e.getBoundingClientRect();
                    const rows=[...e.children].map(c=>{
                        const b=c.getBoundingClientRect();
                        return {x:b.x,y:b.y,right:b.right,bottom:b.bottom,width:b.width,
                                overflow:c.scrollWidth-c.clientWidth,
                                name:c.querySelector('[data-wow-character]').dataset.wowCharacter,
                                order:getComputedStyle(c).order};
                    });
                    return {columns:style.gridTemplateColumns.split(' ').length,flow:style.gridAutoFlow,
                            left:g.left,right:g.right,rows};
                }""")
                assert roster_layout["columns"]==expected and "dense" not in roster_layout["flow"],(width,roster_layout)
                rows=roster_layout["rows"]
                assert [p["name"] for p in rows]==[f"LongFixtureCharacterName {i:02d}" for i in range(40)],width
                assert all(p["order"]=="0" and p["overflow"]<=1 and p["width"]>0 and
                           p["x"]>=roster_layout["left"]-1 and p["right"]<=roster_layout["right"]+1
                           for p in rows),(width,roster_layout)
                assert all(abs(p["y"]-rows[0]["y"])<=1 for p in rows[:expected]),(width,roster_layout)
                assert rows[expected]["y"]>=max(p["bottom"] for p in rows[:expected])-1,(width,roster_layout)
                assert all(rows[i]["x"]>=rows[i-1]["right"]-1 for i in range(1,expected)),(width,roster_layout)
                for compact in (small_a,small_b):
                    compact.locator(".roster summary").click()
                    assert compact.locator(".imported-roster-players").evaluate(
                        "(e)=>getComputedStyle(e).gridTemplateColumns.split(' ').length")==1,width
                if 701<=width<=1023:
                    toolbar=page.locator(".calendar-toolbar").evaluate("""e=>{
                        const heading=e.querySelector('h2'), actions=e.querySelector('.actions');
                        const h=heading.getBoundingClientRect(), a=actions.getBoundingClientRect();
                        const range=document.createRange();range.selectNodeContents(heading);
                        return {headingBottom:h.bottom,actionsTop:a.top,textLines:range.getClientRects().length};
                    }""")
                    assert toolbar["headingBottom"]<=toolbar["actionsTop"]+1 and toolbar["textLines"]==1,(width,toolbar)
                audit_page(page,"calendar-density",width,compact=True,capture=width in (390,768,1280,1920))
                summary.focus()
                summary.press("Enter")
                assert not large.locator(".roster").evaluate("(e)=>e.open"),width
        finally:
            with connect() as db:
                db.execute("UPDATE snapshots SET payload=%s WHERE guild='Guild A'",(saved_snapshot,))
        page.set_viewport_size({"width":1920,"height":1080})
        assert page.goto(plan_path).ok
        begin_section("settings_and_profile")
        # Only quick language controls in the profile; settings navigation stays separate.
        menu=page.locator("#profile-menu")
        assert menu.locator('a[href="/settings"]').count()==0
        assert menu.locator(".language-form").count()==2
        for width in (375,1920):
            page.set_viewport_size({"width":width,"height":812})
            trigger=menu.locator("summary")
            trigger.focus()
            trigger.press("Enter")
            assert menu.evaluate("(e)=>e.open")
            popup=menu.locator(".profile-popup")
            bounds=popup.bounding_box()
            assert bounds and bounds["x"]>=0 and bounds["x"]+bounds["width"]<=width+1,(width,bounds)
            ui=menu.locator(".language-form").filter(has=page.locator('input[name="field"][value="ui_language"]'))
            wow=menu.locator(".language-form").filter(has=page.locator('input[name="field"][value="wow_language"]'))
            assert ui.locator('button[value="de"]').get_attribute("aria-pressed")=="true"
            with page.expect_navigation():
                wow.locator('button[value="en"]').click()
            assert page.url==plan_path
            assert page.locator("html").get_attribute("lang")=="de"
            assert page.locator("html").get_attribute("data-wow-language")=="en"
            trigger.click()
            with page.expect_navigation():
                ui.locator('button[value="en"]').click()
            assert page.url==plan_path
            assert page.locator("html").get_attribute("lang")=="en"
            assert page.locator("html").get_attribute("data-wow-language")=="en"
            trigger.click()
            assert ui.locator('button[value="en"]').get_attribute("aria-pressed")=="true"
            with page.expect_navigation():
                ui.locator('button[value="de"]').click()
            trigger.click()
            with page.expect_navigation():
                wow.locator('button[value="de"]').click()
            assert page.url==plan_path
            assert page.locator("html").get_attribute("lang")=="de"
            assert page.locator("html").get_attribute("data-wow-language")=="de"
            trigger.focus()
            trigger.press("Enter")
            trigger.press("Escape")
            assert not menu.evaluate("(e)=>e.open")
            assert trigger.evaluate("(e)=>document.activeElement===e")
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth+1"),width
        main_tabs=page.locator("nav.desktop-guild-tabs").filter(has=page.locator('a[href="/settings"]'))
        with page.expect_navigation():
            main_tabs.get_by_role("link",name="Einstellungen",exact=True).click()
        assert page.url==origin+"/settings/account"
        for width in (375,1280):
            page.set_viewport_size({"width":width,"height":812})
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth+1"),width
            if width==375:
                tabs=page.locator("details.mobile-guild-nav").filter(has=page.locator('a[href="/settings/admin/appearance"]'))
                if not tabs.evaluate("(element)=>element.open"):
                    tabs.locator("summary").click()
            else:
                tabs=page.locator("nav.desktop-guild-tabs").filter(has=page.locator('a[href="/settings/admin/appearance"]'))
            main = (page.locator("details.mobile-guild-nav").filter(has=page.locator('a[href="/settings"]')) if width==375
                    else page.locator("nav.desktop-guild-tabs").filter(has=page.locator('a[href="/settings"]')))
            if width==375 and not main.evaluate("(element)=>element.open"):
                main.locator("summary").click()
            for group in (main,tabs):
                links=group.locator("nav a" if width==375 else "a")
                assert links.count()>0
                for link in links.all():
                    svg=link.locator("svg.nav-icon")
                    assert svg.count()==1 and svg.is_visible(),(width,link.inner_text())
                    assert svg.get_attribute("aria-hidden")=="true"
                    assert svg.get_attribute("focusable")=="false"
                assert group.locator('a[aria-current="page"] svg.nav-icon').count()==1
            for path in ("/settings/account","/settings/my-characters","/settings/guild","/settings/guild/access","/settings/guild/members","/settings/guild/professions","/settings/guild/discord","/settings/guild/loot","/settings/guild/events","/settings/roles","/settings/admin/appearance"):
                assert tabs.locator('a[href="'+path+'"]').is_visible(),(width,path)
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth+1"),width
        with page.expect_navigation():
            tabs.get_by_role("link",name="Portal & Design",exact=True).click()
        assert page.url==origin+"/settings/admin/appearance"
        # Audit records share the table component; scrolling stays inside its wrapper.
        with page.expect_navigation():
            page.goto(origin+"/settings/admin/security-audit")
        assert page.locator(".data-table-wrap .audit-table").count()==1
        assert page.locator(".data-table-wrap").evaluate("(e)=>getComputedStyle(e).overflowX")=="auto"
        page.goto(origin+"/settings/admin/appearance")
        for width in (375,1280):
            page.set_viewport_size({"width":width,"height":812})
            save=page.get_by_role("button",name="Änderungen speichern",exact=True)
            assert save.locator('svg.action-icon[data-action-icon="save"]').is_visible()
            assert save.locator("svg").get_attribute("aria-hidden")=="true"
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth+1"),width
        page.locator('[name="theme"]').select_option("violet")
        with page.expect_navigation():
            page.get_by_role("button",name="Änderungen speichern").click()
        assert page.locator("html").get_attribute("data-theme")=="violet"
        # Preview, persist and reset a high-contrast accent in the light palette.
        page.locator('[name="theme"]').select_option("light")
        page.locator('[name="accent"]').evaluate("""e=>{e.value='#111111';e.dispatchEvent(new Event('input',{bubbles:true}));}""")
        assert page.locator("html").get_attribute("data-theme")=="light"
        # Shared component geometry and color tokens must also work in the live theme preview.
        assert page.locator(".panel").first.evaluate("(e)=>getComputedStyle(e).borderRadius")=="12px"
        assert page.locator(".theme-sample .btn").evaluate("(e)=>getComputedStyle(e).minHeight")=="42px"
        assert page.locator(".theme-sample .btn").evaluate("(e)=>getComputedStyle(e).borderRadius")=="8px"
        page.set_viewport_size({"width":375,"height":812})
        assert page.locator(".theme-sample .btn").evaluate("(e)=>getComputedStyle(e).minHeight")=="44px"
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth+1")
        page.set_viewport_size({"width":1280,"height":812})
        assert page.evaluate("document.documentElement.style.getPropertyValue('--gold')").strip()=="#111111"
        with page.expect_navigation():
            page.get_by_role("button",name="Änderungen speichern").click()
        assert page.locator('[name="use_accent"]').is_checked()
        assert page.locator('[name="accent"]').input_value()=="#111111"
        page.locator('[data-theme-reset]').click()
        assert not page.locator('[name="use_accent"]').is_checked()
        page.locator('[name="theme"]').select_option("violet")
        with page.expect_navigation():
            page.get_by_role("button",name="Änderungen speichern").click()
        assert page.locator("html").get_attribute("data-theme")=="violet"
        assert not page.locator('[name="use_accent"]').is_checked()
        # Classic parchment: independent palette, preview, locale, persistence and reset.
        page.locator('[name="theme"]').select_option("parchment")
        page.locator('[name="accent"]').evaluate("""e=>{e.value='#111111';e.dispatchEvent(new Event('input',{bubbles:true}));}""")
        assert page.locator("html").get_attribute("data-theme")=="parchment"
        assert page.evaluate("document.documentElement.style.getPropertyValue('--gold')").strip()=="#111111"
        for width in (375,1280):
            page.set_viewport_size({"width":width,"height":812})
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth+1"),width
        with page.expect_navigation():
            page.get_by_role("button",name="Änderungen speichern").click()
        assert page.locator("html").get_attribute("data-theme")=="parchment"
        assert page.locator('[name="use_accent"]').is_checked()
        assert page.locator('[name="accent"]').input_value()=="#111111"
        page.locator('[data-theme-reset]').click()
        with page.expect_navigation():
            page.get_by_role("button",name="Änderungen speichern").click()
        assert page.locator("html").get_attribute("data-theme")=="parchment"
        assert page.evaluate("document.documentElement.style.getPropertyValue('--gold')").strip()=="#654115"
        assert not page.locator('[name="use_accent"]').is_checked()
        assert page.locator('[name="theme"] option[value="parchment"]').inner_text()=="Klassisches Pergament"
        menu.locator("summary").click()
        with page.expect_navigation():
            menu.locator('.language-form').filter(has=page.locator('input[name="field"][value="ui_language"]')).locator('button[value="en"]').click()
        assert page.locator('[name="theme"] option[value="parchment"]').inner_text()=="Classic parchment"
        menu.locator("summary").click()
        with page.expect_navigation():
            menu.locator('.language-form').filter(has=page.locator('input[name="field"][value="ui_language"]')).locator('button[value="de"]').click()
        page.locator('[name="theme"]').select_option("violet")
        with page.expect_navigation():
            page.get_by_role("button",name="Änderungen speichern").click()
        assert page.locator("html").get_attribute("data-theme")=="violet"
        with page.expect_navigation():
            page.locator('nav.desktop-guild-tabs a[href="/settings/admin/modules"]').click()
        assert page.url==origin+"/settings/admin/modules"
        page.locator('#modules input[type="checkbox"][value="loot"]').uncheck()
        with page.expect_navigation():
            page.get_by_role("button",name="Module speichern").click()
        assert not page.locator('#modules input[type="checkbox"][value="loot"]').is_checked()
        assert page.locator("html").get_attribute("data-theme")=="violet"
        for width in (375,1280):
            page.set_viewport_size({"width":width,"height":812})
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        context.close()
        begin_section("public_landing")
        # Public landing: explicit opt-in, language, responsive layout and no external assets.
        with connect() as db:
            db.execute("UPDATE guilds SET visibility='public' WHERE id='g1'")
            db.execute("INSERT INTO portal_config VALUES ('landing_preferences',%s) ON CONFLICT(name) DO UPDATE SET value=excluded.value",(json.dumps(dict(enabled=True,show_about=True,about_de="Gildenbeschreibung",about_en="Guild description",show_events=True,show_overview=True)),))
        for width in (375,1280,1920):
            guest_context=browser.new_context(viewport={"width":width,"height":812})
            guest=guest_context.new_page()
            external=[]
            guest.on("request",lambda req: external.append(req.url) if not req.url.startswith(base+"/") and not req.is_navigation_request() else None)
            assert guest.goto(base+"/?lang=en").ok
            timed_networkidle(guest)
            assert guest.get_by_text("Guild description",exact=True).is_visible()
            assert guest.locator(".public-landing").is_visible()
            audit_page(guest,"public-landing-en",width)
            assert guest.evaluate("document.documentElement.scrollWidth <= window.innerWidth+1")
            assert not external,external
            assert guest.goto(base+"/?lang=de").ok
            assert guest.get_by_text("Gildenbeschreibung",exact=True).is_visible()
            guest_context.close()
        begin_section("oauth")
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
                        page.locator("#bnet-continue").wait_for(state="visible")
                        audit_page(page,"bnet-continue",page.viewport_size["width"])
                        page.get_by_role("link",name="Weiter zu Battle.net").click()
                    page.wait_for_url("https://oauth.battle.net/authorize?**")
                    assert page.get_by_role("heading",name="Mock Blizzard login").is_visible()
                    assert not violations,violations
                    context.close()
            # Fresh setup, not just existing-account login. The fixture server uses
            # loopback HTTP plus trusted proxy HTTPS semantics; Blizzard is intercepted.
            from hashlib import sha256
            fixture.setUp()
            with connect() as db:
                db.execute("DELETE FROM guild_keys")
                db.execute("DELETE FROM guilds")
                db.execute("DELETE FROM users")
            origin_https=base.replace("http://","https://",1)
            with patch.dict(os.environ,BLIZZARD_CLIENT_ID="",BLIZZARD_CLIENT_SECRET="",GUILDWATCH_PUBLIC_ORIGIN=origin_https), patch("bnet_portal.credentials",return_value="fixture-app-token"):
                context=browser.new_context(extra_http_headers={"X-Forwarded-Proto":"https"})
                page=context.new_page()
                page.goto(base+"/setup")
                audit_page(page,"setup-blocked",page.viewport_size["width"])
                button=page.get_by_role("button",name="Mit Battle.net anmelden")
                assert button.is_disabled()
                assert page.locator("#setup-blocked").is_visible()
                assert "Setup-Code" in page.locator("#setup-blocked").inner_text()
                with connect() as db:
                    db.execute("INSERT INTO portal_config VALUES ('setup_token',%s)",(sha256(b"fixture-setup").hexdigest(),))
                page.reload()
                assert button.is_enabled()
                button.click()
                assert page.locator("#setup-validation").is_visible()
                assert "Gildenname" in page.locator("#setup-validation").inner_text()
                assert page.url==base+"/setup"
                context.close()
                for javascript in (True,False):
                    context=browser.new_context(java_script_enabled=javascript,extra_http_headers={"X-Forwarded-Proto":"https"},viewport={"width":375,"height":812})
                    page=context.new_page()
                    violations=[]
                    page.on("console",lambda msg: violations.append(msg.text) if "form-action" in msg.text else None)
                    page.route("https://oauth.battle.net/**",lambda route:route.fulfill(status=200,content_type="text/html",body="<h1>Mock Blizzard setup</h1>"))
                    page.goto(base+"/setup")
                    for name,value in (("name","Fixture Guild"),("origin",origin_https),("client_id","fixture-client"),("client_secret","fixture-secret"),("token","fixture-setup")):
                        page.locator('[name="'+name+'"]').fill(value)
                    for name,value in (("region","EU"),("ruleset","PvE"),("faction","Alliance")):
                        page.locator('[name="'+name+'"]').select_option(value)
                    assert page.locator("#setup-form").evaluate("(form)=>form.checkValidity()")
                    page.get_by_role("button",name="Mit Battle.net anmelden").click()
                    if not javascript:
                        page.get_by_role("link",name="Weiter zu Battle.net").click()
                    page.wait_for_url("https://oauth.battle.net/authorize?**")
                    assert page.get_by_role("heading",name="Mock Blizzard setup").is_visible()
                    assert not violations,violations
                    with connect() as db:
                        assert db.execute("SELECT count(*) FROM users").fetchone()[0]==0
                        assert db.execute("SELECT count(*) FROM portal_config WHERE name='setup_token'").fetchone()[0]==1
                    context.close()
        finally:
            app.wsgi_app=previous_wsgi
        begin_section("wcl_dashboard")
        from browser_wcl_dashboard import check_live_widget
        check_live_widget(browser, visual_dir)
        begin_section(None)
        browser.close()
finally:
    server.shutdown();thread.join(timeout=5)
print("Responsive Chromium smoke tests passed.")
