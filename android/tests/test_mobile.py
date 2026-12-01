import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src" / "main" / "python"))

import mobile
import mobile_accounts
from sources import Page


def page(*ids, cursor=""):
    return Page([(str(i), f"Work {i}", f"https://e-hentai.org/g/{i}/abc/") for i in ids], cursor)


class AndroidCheck(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = str(Path(folder.name) / "watch.sqlite3")

    @patch("mobile.time.time")
    @patch("mobile.fetch")
    def test_baseline_then_manual_check_posts_one_durable_history_item(self, fetch, clock):
        clock.return_value = 1000
        fetch.return_value = page(1)
        mobile.add(self.path, "E-Hentai", "全部新作", "")
        self.assertEqual(mobile.step(self.path, "", "", ""), -1)
        self.assertEqual(json.loads(mobile.pending(self.path)), [])

        rule = json.loads(mobile.state(self.path))["rules"][0]
        mobile.update(self.path, rule["id"], "check")
        self.assertEqual(mobile.step(self.path, "", "", ""), 1030)
        clock.return_value = 1030
        fetch.return_value = page(2, 1)
        self.assertEqual(mobile.step(self.path, "", "", ""), -1)
        self.assertEqual([row["work"] for row in json.loads(mobile.pending(self.path))], ["2"])

        mobile.mark_delivered(self.path, "E-Hentai", "2")
        self.assertEqual(json.loads(mobile.pending(self.path)), [])
        self.assertEqual([row["work"] for row in json.loads(mobile.state(self.path))["history"]], ["2"])

    @patch("mobile.time.time", return_value=1000)
    @patch("mobile.fetch", return_value=page(1))
    def test_pausing_removes_manual_work_and_resuming_checks_again(self, fetch, clock):
        mobile.add(self.path, "E-Hentai", "全部新作", "")
        rule_id = json.loads(mobile.state(self.path))["rules"][0]["id"]
        mobile.update(self.path, rule_id, "check")
        mobile.update(self.path, rule_id, "pause")
        mobile.step(self.path, "", "", "")
        fetch.assert_not_called()
        mobile.update(self.path, rule_id, "resume")
        mobile.step(self.path, "", "", "")
        fetch.assert_called_once()


class AndroidLogin(TestCase):
    @patch("mobile_accounts.requests.get")
    def test_pixiv_verification_uses_web_session_headers_and_discards_unrelated_cookies(self, get):
        get.return_value.status_code = 200
        get.return_value.headers = {}
        get.return_value.is_redirect = False
        get.return_value.json.return_value = {"error": False, "body": {"following": 0}}
        result = json.loads(mobile_accounts.verify_pixiv(
            "unrelated=odd value; PHPSESSID=42_example; p_ab_id=1"
        ))
        self.assertEqual(result, {"uid": "42", "cookie": "PHPSESSID=42_example; p_ab_id=1"})
        self.assertEqual(get.call_args.kwargs["headers"]["Referer"], mobile_accounts.PIXIV + "/")
        self.assertEqual(get.call_args.kwargs["headers"]["X-Requested-With"], "XMLHttpRequest")

    @patch("mobile_accounts.requests.get")
    def test_pixiv_does_not_accept_a_guest_cookie(self, get):
        with self.assertRaisesRegex(ValueError, "尚未收到 Pixiv 登录状态"):
            mobile_accounts.verify_pixiv("PHPSESSID=0_example")
        get.assert_not_called()

    @patch("mobile_accounts.requests.get")
    def test_pixiv_reports_background_rejection_after_web_session_arrives(self, get):
        response = requests.Response()
        response.status_code = 403
        get.return_value = response
        result = json.loads(mobile_accounts.verify_pixiv("PHPSESSID=42_example"))
        self.assertEqual(result, {"blocked": "forbidden", "status": 403})

    @patch("mobile_accounts.requests.get")
    def test_pixiv_reports_browser_challenge_even_when_it_is_not_a_403(self, get):
        response = requests.Response()
        response.status_code = 503
        response.headers["cf-mitigated"] = "challenge"
        get.return_value = response
        result = json.loads(mobile_accounts.verify_pixiv("PHPSESSID=42_example"))
        self.assertEqual(result, {"blocked": "challenge", "status": 503})

    @patch("mobile_accounts.website_get")
    def test_gallery_login_verifies_each_site_and_drops_stale_restricted_identity(self, get):
        get.return_value.content = b"Image Limits"
        get.side_effect = [get.return_value, ValueError("里站返回空白页")]
        result = json.loads(mobile_accounts.verify_gallery(
            "ipb_member_id=8; ipb_pass_hash=test; ignored=1",
            "ipb_member_id=9; ipb_pass_hash=old; igneous=stale",
            True,
        ))
        self.assertEqual(result["E-Hentai"], "ipb_member_id=8; ipb_pass_hash=test")
        self.assertEqual(result["ExHentai"], "")
        self.assertEqual(get.call_args.args, (mobile_accounts.RESTRICTED + "/", result["E-Hentai"]))

    @patch("mobile_accounts.app_get")
    def test_pixiv_oauth_list_uses_endpoint_cursor_and_normalizes_novel_id(self, get):
        get.return_value = {
            "novels": [{"id": 42, "title": "Story", "user": {"name": "Artist"}, "x_restrict": 1}],
            "next_url": "https://app-api.pixiv.net/v1/search/novel?offset=60",
        }
        result = mobile_accounts.app_page("标签组合", "R-18", "novels", "30", "test-token")
        self.assertEqual(result.cursor, "60")
        self.assertEqual(result.items, [("n:42", "Story", "https://www.pixiv.net/novel/show.php?id=42")])
        self.assertEqual(get.call_args.args[0], "/v1/search/novel")
        self.assertEqual(get.call_args.args[2]["offset"], 30)
