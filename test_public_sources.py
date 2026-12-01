import unittest
from contextlib import closing
from unittest.mock import Mock, patch

from sources import LOFTER_TAG_API, SitePause, fetch, subscription_query
from store import accept, connect, connection_query, next_scan, resume_connection


class PublicSources(unittest.TestCase):
    def test_subscription_inputs(self):
        self.assertEqual(subscription_query("AO3", "作者", "https://archiveofourown.org/users/Alice/profile"),
                         "/users/Alice/works")
        self.assertEqual(subscription_query("AO3", "作者", "archiveofourown.org/users/Alice/pseuds/Pen%20Name/works"),
                         "/users/Alice/pseuds/Pen%20Name/works")
        tag = subscription_query("AO3", "标签", "A/B & C")
        self.assertEqual(tag, "/tags/A*s*B%20*a*%20C/works")
        self.assertEqual(subscription_query("AO3", "标签", f"https://archiveofourown.org{tag}?page=2"), tag)
        self.assertEqual(subscription_query("LOFTER", "作者", "http://Example.lofter.com/view"), "example")
        self.assertEqual(subscription_query("LOFTER", "标签", "https://feeds.example/lofter/tag/摄影"),
                         "https://feeds.example/lofter/tag/%E6%91%84%E5%BD%B1/new")
        self.assertEqual(subscription_query("LOFTER", "标签", "https://www.lofter.com/tag/%E6%91%84%E5%BD%B1/new"), "摄影")
        for site, kind, value in (("AO3", "作者", "https://archiveofourown.org.example/users/Alice"),
                                  ("LOFTER", "作者", "https://author.lofter.com.example/"),
                                  ("LOFTER", "标签", "https://feeds.example/lofter/tag/test/week")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                subscription_query(site, kind, value)

    @patch("sources.requests.get")
    def test_ao3_works_use_posted_order_and_resume_the_next_page(self, get):
        get.return_value = Mock(status_code=200, is_redirect=False, url="https://archiveofourown.org/users/Alice/works", headers={}, content=b"""
            <ol class="work index group"><li class="work" id="work_42">
              <h4 class="heading"><a href="/works/42">Fic</a> by <a rel="author">Alice</a></h4>
              <h5 class="fandoms"><a class="tag">Example fandom</a></h5>
              <ul class="tags"><li><a class="tag">Alternate Universe</a></li></ul>
            </li><li id="work_41" class="mystery work"></li></ol>
            <ol class="pagination"><li class="next"><a href="?page=3">Next</a></li></ol>
        """)
        page = fetch("AO3", "作者", "/users/Alice/works", "", "main", "2", "")
        self.assertEqual(get.call_args.args[0], "https://archiveofourown.org/users/Alice/works")
        self.assertEqual(get.call_args.kwargs["params"], {
            "page": "2", "work_search[sort_column]": "created_at", "work_search[sort_direction]": "desc",
        })
        self.assertEqual(page.cursor, "3")
        self.assertEqual(page.items, [("42", "Fic", "https://archiveofourown.org/works/42")])
        self.assertEqual(page.details["42"], {"author": "Alice", "tags": ["Example fandom", "Alternate Universe"]})

    @patch("sources.requests.get")
    def test_ao3_atom_handles_metadata_and_rejects_error_pages(self, get):
        get.return_value = Mock(status_code=200, is_redirect=False, url="https://archiveofourown.org/tags/10/feed.atom", headers={}, content=b"""
            <feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Work &amp; title</title>
            <link rel="alternate" href="https://archiveofourown.org/works/42"/>
            <author><name>Alice</name></author><author><name>Bob</name></author>
            <summary type="html">&lt;ul&gt;&lt;li&gt;&lt;a href='/tags/A/works'&gt;A&lt;/a&gt;&lt;/li&gt;&lt;/ul&gt;</summary>
            </entry></feed>
        """)
        page = fetch("AO3", "标签", "/tags/10/feed.atom", "", "main", "", "")
        self.assertEqual(page.items, [("42", "Work & title", "https://archiveofourown.org/works/42")])
        self.assertEqual(page.details["42"], {"author": "Alice、Bob", "tags": ["A"]})
        get.return_value.content = b"<html>Login required</html>"
        with self.assertRaisesRegex(ValueError, "Atom"):
            fetch("AO3", "标签", "/tags/10/feed.atom", "", "main", "", "")
        get.return_value.status_code = 429
        get.return_value.headers = {"Retry-After": "90"}
        with self.assertRaises(SitePause) as pause:
            fetch("AO3", "标签", "/tags/10/feed.atom", "", "main", "", "")
        self.assertEqual(pause.exception.seconds, 90)

    @patch("sources.requests.get")
    def test_ao3_browser_challenge_pauses_and_verified_transport_reads_the_list(self, get):
        get.return_value = Mock(status_code=403, headers={"cf-mitigated": "challenge"})
        with self.assertRaisesRegex(SitePause, "连接 AO3"):
            fetch("AO3", "作者", "/users/Alice/works", "", "main", "", "")
        browser_get = Mock(return_value=Mock(status_code=200, headers={}, is_redirect=False,
                                            url="https://archiveofourown.org/users/Alice/works",
                                            content=b'<ol class="work index group"></ol>'))
        self.assertEqual(fetch("AO3", "作者", "/users/Alice/works", "", "main", "", "", ao3_get=browser_get).items, [])
        self.assertEqual(get.call_count, 1)
        self.assertEqual(browser_get.call_args.args[0], "https://archiveofourown.org/users/Alice/works")

    @patch("sources.requests.get")
    @patch("sources.requests.post")
    def test_lofter_login_filters_cookies_and_reads_tag_posts(self, post, get):
        script = r'''
          var s0=[];var s1={};var s2={};var s3={};
          s1.post=s2;s0[0]=s1;s2.blogInfo=s3;
          s2.title="\u6444\u5F71 \"A\"";s3.blogNickName="Writer";
          s2.blogPageUrl="https://blog.lofter.com/post/7_2a";
          s2.publishTime=1764576000100;s2.tag="\u6444\u5F71,Travel";
          dwr.engine._remoteHandleCallback('1','0',s0);
        '''
        post.return_value = Mock(status_code=200, is_redirect=False, content=script.encode())
        with self.assertRaisesRegex(ValueError, "登录 LOFTER"):
            fetch("LOFTER", "标签", "摄影", "", "main", "", "")
        post.assert_not_called()
        page = fetch("LOFTER", "标签", "摄影", "", "main", "", "LOFTER_SESS=test; another=ignored")
        self.assertEqual(page.items, [("42", '摄影 "A"', "https://blog.lofter.com/post/7_2a")])
        self.assertEqual(page.details["42"], {"author": "Writer", "tags": ["摄影", "Travel"]})
        self.assertEqual(post.call_args.args, (LOFTER_TAG_API,))
        self.assertEqual(post.call_args.kwargs["headers"]["Cookie"], "LOFTER_SESS=test")
        get.assert_not_called()

        post.return_value.content = b"dwr.engine._remoteHandleCallback('1','0',[]);"
        get.return_value = Mock(status_code=302, is_redirect=True)
        with self.assertRaisesRegex(ValueError, "重新登录 LOFTER"):
            fetch("LOFTER", "标签", "摄影", "", "main", "", "LOFTER_SESS=expired")
        get.return_value = Mock(status_code=200, is_redirect=False, content=b"<html>Tag page</html>")
        self.assertEqual(fetch("LOFTER", "标签", "摄影", "", "main", "", "LOFTER_SESS=test").items, [])

    def test_reconnection_queues_the_affected_rules_and_preserves_existing_history(self):
        with closing(connect(":memory:")) as db:
            db.executemany("INSERT INTO rules(site, kind, query, due, ready) VALUES(?,?,?,500,1)", [
                ("AO3", "作者", "/users/Alice/works"), ("LOFTER", "作者", "blog"),
                ("LOFTER", "标签", "摄影"), ("LOFTER", "标签", "https://feeds.example/lofter/tag/A/new"),
            ])
            db.execute("INSERT INTO sites VALUES('AO3',500,'AO3 要求浏览器验证')")
            self.assertEqual(connection_query(db,"AO3"), "/users/Alice/works")
            self.assertEqual(connection_query(db,"LOFTER"), "摄影")
            resume_connection(db,"AO3")
            resume_connection(db,"LOFTER")
            self.assertIsNone(db.execute("SELECT 1 FROM sites WHERE site='AO3'").fetchone())
            self.assertEqual([tuple(row) for row in db.execute("SELECT due,ready FROM rules ORDER BY id")],
                             [(0,1), (500,1), (0,1), (500,1)])

    @patch("sources.requests.get")
    @patch("sources.requests.post")
    def test_lofter_author_and_tag_use_one_identity_and_one_notification(self, post, get):
        post.return_value = Mock(status_code=200)
        get.return_value = Mock(status_code=200)

        def responses(identities):
            posts = [{"post": {"title": "Entry", "blogPageUrl": f"https://blog.lofter.com/post/7_{i:x}",
                               "blogInfo": {"blogNickName": "Writer"}, "tagList": ["Tag"], "publishTime": i * 1000}}
                     for i in identities]
            post.return_value.json.return_value = {"meta": {"status": 200}, "response": {"posts": posts}}
            rows = "".join(f"<item><title>Entry</title><link>http://blog.lofter.com/post/7_{i:x}/</link>"
                           "<dc:creator>Writer</dc:creator><category>Tag</category></item>" for i in identities)
            get.return_value.content = (f'<rss xmlns:dc="http://purl.org/dc/elements/1.1/">'
                                        f'<channel>{rows}</channel></rss>').encode()

        with closing(connect(":memory:")) as db, db:
            db.executemany("INSERT INTO rules(site,kind,query) VALUES('LOFTER',?,?)", [
                ("作者", "blog"), ("标签", "https://feeds.example/lofter/tag/Tag/new"),
            ])

            def check(now):
                return [accept(db, rule, next_scan(db, rule),
                               fetch("LOFTER", rule["kind"], rule["query"], "", "main", "", ""), now, 900)
                        for rule in db.execute("SELECT * FROM rules ORDER BY id").fetchall()]

            responses([41])
            self.assertEqual(check(1000), [0, 0])
            responses([42, 41])
            self.assertEqual(check(1900), [1, 0])
            self.assertEqual(check(2800), [0, 0])
            history = db.execute("SELECT work,url,pending FROM history").fetchall()
            self.assertEqual([tuple(row) for row in history], [("42", "https://blog.lofter.com/post/7_2a", 1)])
