import threading
import unittest
from unittest.mock import patch

from pixiv_oauth import app_page, authorize
from store import accept, connect, next_scan


class BackgroundLogin(unittest.TestCase):
    @patch("pixiv_oauth.run")
    def test_novel_rating_checked_locally(self, run):
        run.side_effect=[{"user_id":42},{"records":[{"id":10,"x_restrict":0},{"id":11,"x_restrict":1}],
                                         "pagination":{"has_more":True,"next_page":2}}]
        page=app_page("标签组合","R-18","novels","","","42")
        self.assertNotIn("--rating",run.call_args.args[0])
        self.assertEqual([item[0] for item in page.items],["n:11"])
        self.assertEqual(page.cursor,"120/2")

    @patch("pixiv_oauth.get_environ_proxies")
    def test_login_and_checks_share_windows_proxy(self, system):
        from pixiv_oauth import network_proxy
        system.return_value={"https":"http://127.0.0.1:7897"}
        for args in (["auth","login"],["search"],["user","novels"]):
            self.assertEqual(network_proxy("",args),"http://127.0.0.1:7897")
        system.reset_mock()
        self.assertEqual(network_proxy("http://localhost:8080",["search"]),"http://localhost:8080")
        self.assertEqual(network_proxy("",["whoami"]),"")
        system.assert_not_called()

    def test_callback_diagnostics_exclude_sensitive_url(self):
        from types import SimpleNamespace
        from pixiv_oauth import result
        with self.assertRaisesRegex(ValueError,"HTTP 400") as raised:
            result(SimpleNamespace(returncode=1),b"",b"login url example?state=429\nerror: HTTP status 400: secret-test")
        self.assertNotIn("secret-test",str(raised.exception))

    @patch("pixiv_oauth.run")
    def test_login_baseline_then_new_work_without_browser(self, run):
        cancel = threading.Event()
        identity = {"user_id": 42}
        old = {"id":"10","title":"Existing","x_restrict":1}
        new = {"id":"11","title":"New","x_restrict":1}
        paging = {"has_more":False, "next_page":None}
        run.side_effect = [identity,identity,{"records":[old],"pagination":paging},
                           identity,{"records":[new,old],"pagination":paging}]
        uid = authorize("",cancel)
        self.assertEqual(uid,"42")
        db=connect(":memory:")
        self.addCleanup(db.close)
        db.execute("INSERT INTO rules(site,kind,query) VALUES('Pixiv','标签组合','R-18')")
        for expected in [0,1]:
            rule=db.execute("SELECT * FROM rules").fetchone()
            next_scan(db,rule,app_api=True)
            scan=db.execute("SELECT * FROM scans WHERE stream='artworks'").fetchone()
            page=app_page(rule["kind"],rule["query"],"artworks","","",uid)
            self.assertEqual(accept(db,rule,scan,page,123,900),expected)
        self.assertEqual(db.execute("SELECT work,pending FROM history").fetchone()[:],("11",1))
        args=[call.args[0][0] for call in run.call_args_list]
        self.assertEqual(args,["auth","whoami","search","whoami","search"])

    @patch("pixiv_oauth.run")
    def test_cancel_and_account_switch(self,run):
        run.side_effect=[None,{"user_id":43}]
        self.assertIsNone(authorize("",threading.Event()))
        with self.assertRaisesRegex(ValueError,"账号"):
            app_page("作者","11","novels","","","42")

