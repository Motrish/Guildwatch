"""Offline cross-layer regressions for Forever AH icon transport and display."""
import base64
import unittest
from unittest.mock import patch
from flask import Flask, Response, render_template_string
from jinja2 import FileSystemLoader

from auctionhouse.blizzard import Blizzard
from auctionhouse.config import Settings
from auctionhouse.http import TransportError
from auctionhouse.item_visuals import safe_icon_url, forever_icon_url
from local_assets import allowed_source, install_local_assets, local_asset_url, signature

HOST="https://render.worldofwarcraft.com"
PRIMARY=forever_icon_url(13444)
ALTERNATE=HOST+"/forever-eu/icons/56/123456.png"


class MediaTests(unittest.TestCase):
    def test_parser_and_proxy_agree_on_forever_paths(self):
        for prefix in ("", "eu/", "us/", "forever/", "forever-eu/", "forever-us/"):
            value=HOST+"/"+prefix+"icons/56/inv_potion_76.jpg"
            with self.subTest(value=value):
                self.assertEqual(safe_icon_url(value),value)
                self.assertTrue(allowed_source(value))
        for value in (HOST+"/forever/icons/56/a.svg", HOST+"/forever/icons/56/a.jpg?secret=x",
                      HOST+"/forever/icons/56/a.jpg?", HOST+"/forever/icons/56/a.jpg#",
                      HOST+"/forever/icons/56/a.jpg\n", HOST+"/forever/icons/56/a%2fb.jpg", HOST+"/forever/icons/56/a\t.jpg",
                      HOST+"/forever/icons/56/../a.jpg", HOST+":443/forever/icons/56/a.jpg",
                      HOST+".evil.invalid/forever/icons/56/a.jpg",
                      "https://render-eu.worldofwarcraft.com/eu/icons/56/a.jpg",
                      "https://render.worldofwarcraft.com@evil.invalid/forever/icons/56/a.jpg",
                      "http://render.worldofwarcraft.com/forever/icons/56/a.jpg",
                      HOST+"/forever/icons/56/"+"a"*121+".jpg"):
            with self.subTest(value=value):
                self.assertIsNone(safe_icon_url(value))
                self.assertFalse(allowed_source(value))

    def test_bounded_media_status_and_tooltip_fallback(self):
        client=Blizzard(Settings(lambda:None,"eu",2,111,"alliance"))
        item={"id":13444,"description":"Fixture"}
        for assets,status,expected in (
            ([{"key":"icon","value":ALTERNATE}],"validated",ALTERNATE),
            ([{"key":"other","value":ALTERNATE}],"icon_missing",None),
            ([{"key":"icon","value":"https://evil.invalid/MARKER_SECRET"}],"icon_rejected",None),
            ([{"key":"icon","value":"invalid"},{"key":"icon","value":ALTERNATE}],"validated",ALTERNATE),
        ):
            with self.subTest(status=status),patch.object(client,"get",side_effect=[(item,{}),({"id":13444,"assets":assets},{})]):
                icon,tip=client.item_visual(13444,"de_DE")
                self.assertEqual(icon,expected)
                self.assertEqual(client.item_media_status,status)
                self.assertEqual(tip["lines"],["Fixture"])
                self.assertNotIn("MARKER",client.item_media_status)
        with patch.object(client,"get",side_effect=[(item,{}),TransportError("Upstream HTTP 404")]):
            icon,tip=client.item_visual(13444,"de_DE")
            self.assertIsNone(icon)
            self.assertEqual(client.item_media_status,"media_not_found")
            self.assertEqual(tip["lines"],["Fixture"])
        with patch.object(client,"get",side_effect=TransportError("Upstream HTTP 404")):
            self.assertEqual(client.item_visual(13444,"de_DE"),(None,None))
            self.assertEqual(client.item_media_status,"item_not_found")
        with patch.object(client,"get",side_effect=[(item,{}),({"id":123,"assets":[]},{})]):
            with self.assertRaises(TransportError):client.item_visual(13444,"de_DE")
            self.assertIsNone(client.item_media_status)

    def test_signed_pair_uses_alternate_server_side_and_rejects_abuse(self):
        app=Flask(__name__)
        app.secret_key="fixture"
        app.testing=True
        def no_db():self.fail("Asset request must not access the database")
        install_local_assets(app,no_db)
        with app.test_request_context():
            path=local_asset_url(PRIMARY,ALTERNATE)
            single=local_asset_url(PRIMARY)
            self.assertEqual(local_asset_url(PRIMARY,"https://evil.invalid/icon.jpg"),single)
            avatar="https://cdn.discordapp.com/avatars/123456789012345678/"+"a"*32+".png"
            self.assertEqual(local_asset_url(avatar,ALTERNATE),local_asset_url(avatar))
        # Verify the real candidate orchestration advances past an unavailable
        # primary and serves the signed Blizzard alternative without redirects.
        def available(app,url,**kwargs):
            if url==ALTERNATE:return Response(b"fixture",mimetype="image/png")
            return None
        with patch("local_assets.serve_image",side_effect=available) as serve:
            r=app.test_client().get(path)
            self.assertEqual(r.data,b"fixture")
            self.assertEqual([x.args[1] for x in serve.call_args_list],[PRIMARY,ALTERNATE])
            self.assertNotIn("Location",r.headers)
            self.assertEqual(app.test_client().get(path[:-1]+("0" if path[-1]!="0" else "1")).status_code,404)
            for pair in ((PRIMARY,"https://evil.invalid/icon.jpg"),(avatar,ALTERNATE),(PRIMARY,avatar),(PRIMARY,ALTERNATE,ALTERNATE)):
                token=base64.urlsafe_b64encode("\n".join(pair).encode()).decode().rstrip("=")
                self.assertEqual(app.test_client().get("/assets/local/"+token+"/"+signature(app,token)).status_code,404)
            self.assertEqual(serve.call_count,2)

    def test_actual_ah_template_uses_signed_pair_and_pinned_fallback(self):
        from pathlib import Path
        app=Flask(__name__)
        app.secret_key="fixture"
        app.jinja_loader=FileSystemLoader(str(Path(__file__).resolve().parents[1]/"templates"))
        app.jinja_env.filters.update(ui=str,ah_utc=str,ah_money=str)
        install_local_assets(app,lambda:None)
        from flask import Blueprint
        portal=Blueprint("portal",__name__)
        portal.add_url_rule("/ah/<int:item_id>","ah_item",lambda item_id:"")
        app.register_blueprint(portal)
        app.add_url_rule("/wow/<name>","wow_icon",lambda name:"")
        with app.test_request_context():
            for alternate in (ALTERNATE,None,"https://evil.invalid/icon.jpg"):
                row={"item_id":13444,"name":"Fixture","icon_url":PRIMARY,"icon_fallback_url":alternate}
                html=render_template_string('{% from "auctionhouse_components.html" import item %}{{item(row)}}',row=row)
                self.assertIn('src="'+local_asset_url(PRIMARY,alternate)+'"',html)
                self.assertNotIn("https://",html)
            row={"item_id":13444,"name":"Fixture","icon_url":"https://evil.invalid/icon.jpg"}
            html=render_template_string('{% from "auctionhouse_components.html" import item %}{{item(row)}}',row=row)
            self.assertIn('src="/wow/inv_misc_questionmark"',html)
