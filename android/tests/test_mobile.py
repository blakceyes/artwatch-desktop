import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src" / "main" / "python"))

import mobile
import mobile_accounts
from sources import Page, SitePause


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

    @patch("mobile.time.time", return_value=1000)
    @patch("mobile.fetch", return_value=Page([]))
    def test_public_subscriptions_run_without_gallery_or_pixiv_cookies(self, fetch, clock):
        mobile.add(self.path, "AO3", "作者", "Alice")
        mobile.add(self.path, "LOFTER", "作者", "https://writer.lofter.com/")
        mobile.step(self.path, "pixiv", "gallery", "restricted")
        mobile.step(self.path, "pixiv", "gallery", "restricted")
        self.assertEqual([call.args for call in fetch.call_args_list], [
            ("AO3", "作者", "/users/Alice/works", "", "main", "", ""),
            ("LOFTER", "作者", "writer", "", "main", "", ""),
        ])
        self.assertTrue(all(rule["ready"] for rule in json.loads(mobile.state(self.path))["rules"]))

    @patch("sources.requests.post")
    def test_ao3_verifies_and_checks_using_the_same_browser_transport(self, post):
        mobile.add(self.path, "AO3", "作者", "Alice")
        browser = Mock()
        browser.get.return_value = json.dumps({"status": 403, "challenge": True})
        with self.assertRaisesRegex(ValueError, "连接 AO3"):
            mobile.verify_source(self.path, "AO3", "", browser)
        browser.get.return_value = json.dumps({"status": 200, "body": '<ol class="work index group"></ol>'})
        self.assertEqual(mobile.verify_source(self.path, "AO3", "", browser), "verified")
        mobile.source_session_changed(self.path, "AO3")
        mobile.step(self.path, "", "", "", ao3_browser=browser)
        self.assertTrue(json.loads(mobile.state(self.path))["rules"][0]["ready"])
        self.assertEqual(browser.get.call_count, 3)
        post.assert_not_called()


class AndroidLogin(TestCase):
    def test_pixiv_requires_both_account_and_works_from_background_webview(self):
        account = browser_response({"following": 0})
        works = browser_response({"illusts": {}, "manga": [], "novels": []})
        mobile_accounts.verify_pixiv_browser(account, works, "42")
        with self.assertRaisesRegex(ValueError, "HTTP 403"):
            mobile_accounts.verify_pixiv_browser(account, '{"status":403}', "42")

    def test_pixiv_redirect_requires_reconnection_and_challenge_pauses(self):
        with self.assertRaisesRegex(ValueError, "重新连接"):
            mobile_accounts.web_pixiv_response("https://www.pixiv.net/ajax/user/extra", '{"status":0}')
        with self.assertRaises(SitePause) as raised:
            mobile_accounts.web_pixiv_response("https://www.pixiv.net/ajax/user/extra",
                                               '{"status":503,"challenge":true,"retryAfter":"60"}')
        self.assertEqual(raised.exception.seconds, 60)

    @patch("mobile_accounts.website_get")
    def test_gallery_login_verifies_each_site_and_drops_stale_restricted_identity(self, get):
        get.return_value.content = b"Image Limits"
        get.return_value.cookies = []
        get.side_effect = [get.return_value, ValueError("里站返回空白页")]
        public = mobile_accounts.verify_gallery_public("ipb_member_id=8; ipb_pass_hash=test; ignored=1")
        self.assertEqual(public, "ipb_member_id=8; ipb_pass_hash=test")
        get.assert_called_once_with(mobile_accounts.PUBLIC + "/home.php", public)
        result = json.loads(mobile_accounts.verify_gallery_restricted(
            public, "ipb_member_id=9; ipb_pass_hash=old; igneous=stale"
        ))
        self.assertEqual(result["ExHentai"], "")
        self.assertEqual(result["status"], "里站返回空白页")
        self.assertEqual(get.call_args.args, (mobile_accounts.RESTRICTED + "/", public))

    @patch("mobile_accounts.website_get")
    def test_restricted_gallery_keeps_site_issued_session_after_verifying_a_list(self, get):
        get.return_value.content = b'<a href="/g/42/abc/"><div class="glink">Work</div></a>'
        get.return_value.headers = {"Content-Type": "text/html"}
        get.return_value.cookies = [SimpleNamespace(name="igneous", value="new")]
        public = "ipb_member_id=8; ipb_pass_hash=test"
        result = json.loads(mobile_accounts.verify_gallery_restricted(public, ""))
        self.assertEqual(result, {"ExHentai": "igneous=new; " + public, "status": "已验证"})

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


def browser_response(body):
    return json.dumps({"status": 200, "body": json.dumps({"error": False, "body": body})})


class AndroidPixivCheck(TestCase):
    @patch("mobile.time.time", return_value=1000)
    @patch("sources.requests.get")
    def test_background_pixiv_query_uses_the_webview_and_persists_a_baseline(self, get, clock):
        browser = Mock()
        browser.get.return_value = browser_response({"illusts": {"123": None}, "manga": [], "novels": []})
        with TemporaryDirectory() as folder:
            path = str(Path(folder) / "watch.sqlite3")
            mobile.add(path, "Pixiv", "作者", "42")
            self.assertEqual(mobile.step(path, "", "", "", browser=browser), -1)
            self.assertEqual(json.loads(mobile.state(path))["rules"][0]["ready"], 1)
            self.assertEqual(json.loads(mobile.pending(path)), [])
        browser.get.assert_called_once_with("https://www.pixiv.net/ajax/user/42/profile/all")
        get.assert_not_called()
