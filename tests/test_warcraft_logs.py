import unittest
from unittest.mock import patch

from warcraft_logs import Client, WarcraftLogsError, config, public_config, TOKEN_URL, API_URL


class WarcraftLogsTest(unittest.TestCase):
    def setUp(self):
        self.cfg = dict(enabled=True, client="fixture-id", secret="fixture-value", verified_at=0)
        self.code = "A" * 16
        self.token = dict(access_token="fixture-access", expires_in=600)
        self.quota = dict(limitPerHour=100, pointsSpentThisHour=1, pointsResetIn=300)
        self.report = dict(code=self.code, visibility="public", zone=dict(id=3001, name="Onyxia"))

    def payload(self):
        return dict(data=dict(rateLimitData=self.quota, reportData=dict(report=self.report)))

    def test_default_and_public_config(self):
        import os, psycopg
        with psycopg.connect(os.environ["GUILDWATCH_TEST_POSTGRES_DSN"]) as db:
            db.execute("CREATE TEMP TABLE portal_config(name TEXT PRIMARY KEY,value TEXT NOT NULL)")
            self.assertFalse(config(db)["enabled"])
        self.assertNotIn("secret", public_config(self.cfg))

    def test_disabled_never_calls_network(self):
        with patch("warcraft_logs.post_json") as post:
            with self.assertRaisesRegex(WarcraftLogsError, "disabled"):
                Client(dict(self.cfg, enabled=False)).verify_forever(self.code)
            post.assert_not_called()

    def test_probe_and_token_reuse(self):
        with patch("warcraft_logs.post_json", side_effect=[self.token,self.payload(),self.payload()]) as post:
            client=Client(self.cfg)
            self.assertTrue(client.verify_forever(self.code))
            self.assertTrue(client.verify_forever(self.code))
            self.assertEqual([call.args[0] for call in post.call_args_list],[TOKEN_URL, API_URL, API_URL])

    def test_reject_other_zone_private_and_graphql_errors(self):
        for report in (dict(self.report,visibility="private"),dict(self.report,visibility="unlisted"),
                       dict(self.report,zone=dict(id=1)),None):
            with patch("warcraft_logs.post_json",side_effect=[self.token,dict(data=dict(rateLimitData=self.quota,reportData=dict(report=report)))]):
                with self.assertRaises(WarcraftLogsError): Client(self.cfg).verify_forever(self.code)
        with patch("warcraft_logs.post_json",side_effect=[self.token,dict(errors=[dict(message="upstream detail")])]):
            with self.assertRaisesRegex(WarcraftLogsError,"graphql"): Client(self.cfg).verify_forever(self.code)

    def test_retry_401_once_and_quota(self):
        self.quota["pointsSpentThisHour"]=95
        with patch("warcraft_logs.post_json",side_effect=[self.token,WarcraftLogsError("unauthorized"),self.token,self.payload()]) as post:
            client=Client(self.cfg)
            self.assertTrue(client.verify_forever(self.code))
            with self.assertRaisesRegex(WarcraftLogsError,"rate_limit"): client.verify_forever(self.code)
            self.assertEqual(post.call_count,4)

    def test_malformed_quota_numbers_fail_with_fixed_error(self):
        for field, value in (
            ("limitPerHour", 10 ** 400),
            ("limitPerHour", True),
            ("limitPerHour", 0),
            ("pointsSpentThisHour", 10 ** 400),
            ("pointsSpentThisHour", float("inf")),
            ("pointsSpentThisHour", float("nan")),
            ("pointsSpentThisHour", -1),
            ("pointsSpentThisHour", True),
            ("pointsResetIn", 3601),
        ):
            with self.subTest(field=field, value=value):
                quota = dict(self.quota, **{field: value})
                payload = dict(data=dict(rateLimitData=quota, reportData=dict(report=self.report)))
                with patch("warcraft_logs.post_json", side_effect=[self.token, payload]) as post:
                    with self.assertRaisesRegex(WarcraftLogsError, "^quota$"):
                        Client(self.cfg).verify_forever(self.code)
                    self.assertEqual(post.call_count, 2)

    def test_fractional_quota_points_are_valid(self):
        self.quota["pointsSpentThisHour"] = 1.25
        with patch("warcraft_logs.post_json", side_effect=[self.token, self.payload()]):
            self.assertTrue(Client(self.cfg).verify_forever(self.code))

    def test_http_rate_limit(self):
        with patch("warcraft_logs.post_json",side_effect=[self.token,WarcraftLogsError("rate_limit")]) as post:
            client=Client(self.cfg)
            for _ in range(2):
                with self.assertRaisesRegex(WarcraftLogsError,"rate_limit"): client.verify_forever(self.code)
            self.assertEqual(post.call_count,2)


if __name__ == "__main__":
    unittest.main()
