import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from app import Desktop
from sources import Page, SitePause, fetch
from store import accept, connect, next_scan


class UpdateFlow(unittest.TestCase):
    def test_history_detail_cached_and_shown_without_renotifying(self):
        import json
        from sources import work_details
        db=connect(':memory:')
        root=tk.Tk()
        self.addCleanup(db.close)
        self.addCleanup(root.destroy)
        ui=Desktop(root,db)
        db.execute("INSERT INTO rules(site,kind,query) VALUES('Pixiv','作者','11')")
        def check(items,details):
            rule=db.execute('SELECT * FROM rules').fetchone()
            return accept(db,rule,next_scan(db,rule),Page(items,details=details),1000,900)
        check([], {})
        item=('12','作品','https://www.pixiv.net/artworks/12')
        data=work_details({'user':{'name':'画师'},'page_count':8,'tags':[{'name':str(i)} for i in range(25)]})
        self.assertEqual(check([item],{'12':data}),1)
        self.assertEqual(check([item],{'12':data}),0)
        ui.refresh()
        ui.hist.selection_set(ui.hist.get_children()[0])
        ui.history_details.show()
        self.assertEqual(ui.hist.item(ui.hist.selection()[0],'values')[-2:],('画师','8'))
        self.assertIn('24',ui.history_details.tags.get('1.0','end'))
        self.assertEqual(json.loads(db.execute('SELECT detail FROM history').fetchone()[0]),data)

    def test_auto_round_and_saved_interval_in_settings(self):
        from tkinter import ttk
        from store import schedule_round, setting
        db=connect(":memory:")
        root=tk.Tk()
        self.addCleanup(db.close)
        self.addCleanup(root.destroy)
        db.executemany("INSERT INTO rules(site,kind,query) VALUES('Pixiv','标签组合',?)",[("A",),("B",)])
        ui=Desktop(root,db)
        self.assertEqual(schedule_round(db,1000,900,{},False),(0,4))
        for i,(rule_id, stream) in enumerate(db.execute("SELECT rule,stream FROM auto_work ORDER BY rule,stream").fetchall()):
            r=db.execute("SELECT * FROM rules WHERE id=?",(rule_id,)).fetchone()
            scan=next_scan(db,r,stream=stream)
            accept(db,r,scan,Page([]),1000+i*30,900)
            state=schedule_round(db,1000+i*30,900,{},False)
            self.assertEqual(state[1],3-i)
        self.assertEqual(state,(1990,0))
        self.assertEqual(schedule_round(db,1989,900,{},False),(1990,0))

        ui.settings()
        def widgets(parent):
            for child in parent.winfo_children():
                yield child
                yield from widgets(child)
        window=next(w for w in root.winfo_children() if isinstance(w,tk.Toplevel))
        entry=next(w for w in widgets(window) if isinstance(w,ttk.Entry))
        save=next(w for w in widgets(window) if isinstance(w,ttk.Button) and w.cget('text')=='保存')
        self.assertEqual(entry.get(),'15')
        with patch('app.messagebox.showinfo') as notice, patch('app.time.time',return_value=1990):
            for bad in ('0','-1','4','','5.1','1441','²'):
                entry.delete(0,'end')
                entry.insert(0,bad)
                save.invoke()
                self.assertEqual(setting(db,'interval','15'),'15')
            self.assertEqual(notice.call_count,7)
            entry.delete(0,'end')
            entry.insert(0,'5')
            save.invoke()
        self.assertEqual(setting(db,'interval','15'),'5')
        self.assertEqual(schedule_round(db,2289,300,{},False),(2290,0))
        self.assertEqual(schedule_round(db,2290,300,{},False),(0,4))

    def test_paused_rule_skips_manual_and_auto_checks(self):
        db=connect(":memory:")
        root=tk.Tk()
        self.addCleanup(db.close)
        self.addCleanup(root.destroy)
        db.execute("INSERT INTO rules(site,kind,query) VALUES('Pixiv','作者','11')")
        ui=Desktop(root,db)
        ui.rules.selection_set("1")
        ui.toggle_pause()
        with patch("app.threading.Thread") as worker:
            ui.check_selected()
            ui.poll()
            worker.assert_not_called()
            self.assertEqual(ui.rules.set("1","检查状态"),"已暂停")
            ui.toggle_pause()
            ui.poll()
            worker.return_value.start.assert_called_once()
            ui.toggle_pause()
            ui.results.put((Page([('12','title','url')]),None))
            ui.poll()
            self.assertFalse(db.execute("SELECT * FROM seen").fetchone())

    def test_tag_editor_chips_and_multiword_suggestions(self):
        from tag_editor import TagEditor
        root=tk.Tk()
        self.addCleanup(root.destroy)
        widget=TagEditor(root,"")
        widget.set_site("Pixiv")
        widget.text.set("風景 夜景 風景")
        widget.commit()
        self.assertEqual(widget.values,["風景","夜景"])
        chip=widget.chips.winfo_children()[0].winfo_children()[0]
        chip.winfo_children()[-1].invoke()
        self.assertEqual(widget.values,["夜景"])
        widget.set_site("ExHentai")
        widget.listbox.insert(0,"artist:sample author")
        widget.listbox.selection_set(0)
        widget.pick(None)
        self.assertEqual(widget.values,['artist:"sample author$"'])

    def test_one_manual_round_even_if_next_stream_runs_after_interval(self):
        db=connect(":memory:")
        root=tk.Tk()
        self.addCleanup(db.close)
        self.addCleanup(root.destroy)
        db.execute("INSERT INTO rules(site,kind,query) VALUES('Pixiv','标签组合','风景')")
        ui=Desktop(root,db)
        ui.rules.selection_set("1")
        with patch("app.time.time",return_value=1000) as clock, patch("app.threading.Thread") as worker:
            ui.check_selected()
            self.assertEqual(ui.scan["stream"],"artworks")
            ui.results.put((Page([]),None))
            ui.poll()
            self.assertIn("检查中",ui.rules.set("1","检查状态"))
            ui.check_selected()
            clock.return_value=2000
            ui.poll()
            self.assertEqual(ui.scan["stream"],"novels")
            ui.results.put((Page([]),None))
            ui.poll()
            ui.poll()
            self.assertEqual(worker.return_value.start.call_count,2)
            self.assertFalse(ui.manual)
            self.assertEqual(ui.rules.set("1","检查状态"),"手动检查完成 · 共新增 0 件")
            self.assertEqual([r[0] for r in db.execute("SELECT due FROM scans")],[2900,2900])

    def test_manual_check_priority_cooldown_and_repeat_clicks(self):
        db=connect(":memory:")
        root=tk.Tk()
        self.addCleanup(db.close)
        self.addCleanup(root.destroy)
        db.executemany("INSERT INTO rules(site,kind,query) VALUES('Pixiv','作者',?)",[("11",),("22",)])
        db.execute("INSERT INTO sites VALUES('Pixiv',1010,'')")
        ui=Desktop(root,db)
        ui.rules.selection_set("2")
        with patch("app.time.time",return_value=1000), patch("app.threading.Thread") as worker:
            ui.check_selected()
            ui.check_selected()
            self.assertIn("10 秒",ui.rules.set("2","检查状态"))
            worker.assert_not_called()
        with patch("app.time.time",return_value=1010), patch("app.threading.Thread") as worker:
            ui.poll()
            ui.check_selected()
            self.assertEqual(ui.active,2)
            self.assertEqual(ui.rules.set("2","检查状态"),"正在检查…")
            worker.return_value.start.assert_called_once()
            ui.results.put((Page([]),None))
            ui.poll()
            self.assertFalse(ui.manual)

    def test_baseline_update_dedup_and_site_pause(self):
        with tempfile.TemporaryDirectory() as folder:
            db=connect(Path(folder)/"test.sqlite")
            root=tk.Tk()
            try:
                ui=Desktop(root,db)
                for query in ("artist one","artist two"):
                    db.execute("INSERT INTO rules(site,kind,query) VALUES('Pixiv','作者',?)",(query,))
                items=[("1","旧作","https://www.pixiv.net/artworks/1")]
                def finish(rule, data, error=None):
                    ui.active=rule
                    ui.scan=next_scan(db,db.execute("SELECT * FROM rules WHERE id=?",(rule,)).fetchone())
                    ui.results.put((Page(data),error))
                    db.execute("INSERT OR REPLACE INTO sites VALUES('Pixiv',9999999999,'')")
                    ui.poll()
                finish(1,items)
                finish(2,items)
                self.assertIsNone(ui.banner)
                root.withdraw()
                # Exercise the real window lifecycle without a visible desktop alert.
                toplevel=tk.Toplevel
                def invisible_window(*args,**kwargs):
                    window=toplevel(*args,**kwargs)
                    window.withdraw()
                    window.attributes("-alpha",0)
                    return window
                items.append(("2","模拟新作","https://www.pixiv.net/artworks/2"))
                import winsound
                with patch("app.winsound.PlaySound") as sound, patch("app.tk.Toplevel",side_effect=invisible_window):
                    finish(1,items)
                    root.update()
                    self.assertTrue(ui.banner.winfo_ismapped())
                    self.assertEqual(ui.banner.attributes("-alpha"),0.0)
                    self.assertTrue(ui.banner.attributes("-topmost"))
                    finish(2,items)
                    finish(1,items)
                    sound.assert_called_once_with("SystemNotification",winsound.SND_ALIAS | winsound.SND_ASYNC)
                finish(1,[],SitePause("模拟限流",7200))
                self.assertEqual(db.execute("SELECT count(*) FROM history").fetchone()[0],1)
                self.assertEqual(db.execute("SELECT note FROM sites").fetchone()[0],"模拟限流")
                self.assertEqual(db.execute("SELECT failures FROM rules WHERE id=1").fetchone()[0],1)
                db.close()
                db=connect(Path(folder)/"test.sqlite")
                self.assertEqual(db.execute("SELECT count(*) FROM seen").fetchone()[0],4)
            finally:
                root.destroy()
                db.close()


class GalleryScan(unittest.TestCase):
    def test_blank_saved_session_renews_only_after_fresh_gallery_verified(self):
        from unittest.mock import MagicMock
        from requests import Response
        import gallery_session as g
        blank=Response()
        blank.status_code=200
        blank._content=b''
        gallery=Response()
        gallery.status_code=200
        gallery._content=b'<a class="glink">Example</a>'
        for granted in (False,True):
            context=MagicMock()
            context.cookies.return_value=[{'name':n,'value':'fixture'} for n in ('ipb_member_id','ipb_pass_hash')]
            fresh=context.browser.new_context.return_value
            issued={'name':'igneous','domain':'.exhentai.org','value':'fixture'}
            fresh.cookies.return_value=[issued]
            pages=[blank,gallery,gallery] if granted else [blank,blank]
            with patch.object(g,'navigate',side_effect=pages) as navigate:
                status=g.verify_profile_ex(context,'')
            fresh.close.assert_called_once()
            if granted:
                self.assertEqual(status,'已验证')
                context.add_cookies.assert_called_with([issued])
                self.assertIs(navigate.call_args.args[0],context)
            else:
                self.assertEqual(status,'里站返回空白页')
                self.assertEqual(context.add_cookies.call_count,1)

    def test_shared_gallery_account_states(self):
        from accounts import protect
        import gallery_session as g
        from requests import Response
        login=protect(g.PREFIX+'a'*32)
        with patch.object(g,'background') as background, patch.object(g,'navigate') as read:
            response=Response()
            response.status_code=200
            response._content=b'<a class="glink">gallery</a>'
            read.return_value=response
            self.assertEqual(g.verify_ex_account(login,''),('已验证',login))
            read.assert_called_once_with(background.return_value.__enter__.return_value,g.CHECK['ExHentai'])
            response._content=b'<html></html>'
            self.assertEqual(g.verify_ex_account(login,''),('里站返回空白页',None))
            response._content=b'<input name="f_search">No hits found'
            self.assertEqual(g.verify_ex_account(login,''),('已验证',login))
            response._content=b'<input type="password">'
            self.assertIn('登录',g.verify_ex_account(login,'')[0])
            response.status_code=403
            self.assertIn('403',g.verify_ex_account(login,'')[0])
            read.side_effect=TimeoutError()
            self.assertIn('待验证',g.verify_ex_account(login,'')[0])

    def test_profile_still_referenced_after_single_site_changes(self):
        from accounts import protect
        import gallery_session as g
        db=connect(':memory:')
        root=tk.Tk()
        self.addCleanup(db.close)
        self.addCleanup(root.destroy)
        app=Desktop(root,db)
        ref=g.PREFIX+'c'*32
        db.execute("INSERT INTO settings VALUES('account:E-Hentai',?)",(protect(ref),))
        with patch('app.threading.Thread') as thread:
            app.retire_gallery_profile(protect(ref))
            thread.assert_not_called()

    def test_gallery_verify_retry_reuses_profile_and_finishes_explicitly(self):
        import threading
        from requests import Response
        from accounts import reveal
        import gallery_session as g
        finish=threading.Event()
        finish.set()
        cancel=threading.Event()
        progress=[]
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ",{"LOCALAPPDATA":tmp}), \
             patch.object(g,"default_browser",return_value=Path("msedge.exe")), \
             patch.object(g.subprocess,"Popen") as launch, patch.object(g,"visible_windows",return_value=[22]), \
             patch.object(g,"close_login_windows") as close, patch.object(g,"read_page") as read:
            launch.return_value.poll.return_value=None
            response=Response()
            response.status_code=200
            response.url='https://forums.e-hentai.org/index.php'
            response._content=b'Logged in as: test'
            read.return_value=response
            with self.assertRaisesRegex(ValueError,'访问权限'):
                g.login('E-Hentai','',cancel,finish,progress.append)
            pending=g.pending_profile('E-Hentai')
            response.url=g.CHECK['E-Hentai']
            response._content=b'<h1>Image Limits</h1>'
            reference=reveal(g.login('E-Hentai','',cancel,finish,progress.append))
            self.assertEqual(reference,g.PREFIX+pending)
            self.assertEqual(close.call_count,2)
            self.assertIn(g.CHECK['E-Hentai'],launch.call_args.args[0])
            self.assertIn('正在验证画廊访问…',progress)
            g.mark_saved('E-Hentai',reference)
            self.assertFalse(g.pending_file('E-Hentai').exists())
            self.assertTrue(g.directory(pending).is_dir())

    @patch('gallery_session.read_page')
    @patch('sources.requests.get')
    def test_private_profile_handles_both_gallery_lists_and_details(self,ordinary,reader):
        from gallery_session import PREFIX, verified
        from sources import detail_request
        from requests import Response
        ref=PREFIX+'a'*32
        response=Response()
        response.status_code=200
        reader.return_value=response
        for site,host in [('E-Hentai','e-hentai.org'),('ExHentai','exhentai.org')]:
            url='https://'+host+'/g/112/abc/'
            response._content=f'<a href="{url}"><span class="glink">demo</span></a>'.encode()
            result=fetch(site,'全部新作','','','main','',ref)
            self.assertEqual(result.items[0][2],url)
            self.assertEqual(reader.call_args.args[:2],(ref,site))
            response._content=b'<div id="gdd">Length: 12 pages</div><div id="taglist"></div>'
            self.assertEqual(detail_request(site,'112',url,'',ref)['pages'],12)
        response._content=b'<img src="blank.gif">'
        self.assertFalse(verified('ExHentai',response))
        response._content=b'<form><input type="password"></form>'
        self.assertFalse(verified('E-Hentai',response))
        ordinary.assert_not_called()

    def test_automatic_backfill_yields_and_resumes_after_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"test.sqlite"
            db=connect(path)
            db.execute("INSERT INTO rules(site,kind,query) VALUES('E-Hentai','作者','demo')")
            def step(ident,cursor,now):
                r=db.execute("SELECT * FROM rules").fetchone()
                accept(db,r,next_scan(db,r),Page([(ident,ident,'')],cursor),now,900)
            step("1","next",1000)
            step("5","a",1900)
            step("4","b",1930)
            step("3","c",1960)
            db.close()
            db=connect(path)
            try:
                self.assertEqual(db.execute("SELECT due,cursor,batch_count FROM scans").fetchone()[:],(2860,"c",0))
                self.assertIn("进度已保存",db.execute("SELECT status FROM rules").fetchone()[0])
                step("1","d",2860)
                self.assertEqual(db.execute("SELECT cursor,due FROM scans").fetchone()[:],("",3760))
            finally:
                db.close()

    def test_missing_anchor_stops_at_previous_publication_window(self):
        db=connect(":memory:")
        self.addCleanup(db.close)
        db.execute("INSERT INTO rules(site,kind,query) VALUES('Pixiv','作者','11')")
        for work,minute in [("10",100),("9",90)]:
            r=db.execute("SELECT * FROM rules").fetchone()
            accept(db,r,next_scan(db,r),Page([(work,work,'')],"next",published={work:minute}),minute+1000,900)
        self.assertEqual(db.execute("SELECT cursor FROM scans").fetchone()[0],"")
        self.assertEqual(db.execute("SELECT count(*) FROM history").fetchone()[0],0)

    def test_resume_and_deduplicate_across_galleries(self):
        db=connect(":memory:")
        self.addCleanup(db.close)
        for site in ("ExHentai","E-Hentai"):
            db.execute("INSERT INTO rules(site,kind,query) VALUES(?,'全部新作','全部新作')",(site,))
        def page(rule_id,ids,cursor=""):
            rule=db.execute("SELECT * FROM rules WHERE id=?",(rule_id,)).fetchone()
            scan=next_scan(db,rule)
            result=Page([(i,"作品 "+i,"https://example.org/"+i) for i in ids],cursor)
            return accept(db,rule,scan,result,123,900)
        self.assertEqual(page(1,["2","1"],"next"),0)
        self.assertEqual(page(2,["2","1"],"next"),0)
        self.assertEqual(page(1,["6","5"],"5"),2)
        self.assertEqual(db.execute("SELECT cursor FROM scans WHERE rule=1").fetchone()[0],"5")
        self.assertEqual(page(1,["4","3"],"3"),2)
        self.assertEqual(page(1,["2","1"],"1"),0)
        self.assertEqual(db.execute("SELECT cursor FROM scans WHERE rule=1").fetchone()[0],"")
        self.assertEqual(page(2,["6","2"],"2"),0)
        self.assertEqual(db.execute("SELECT count(*) FROM history").fetchone()[0],4)

    @patch("sources.requests.get")
    def test_exhentai_login_scope_and_pagination(self,get):
        from accounts import cookie_header, protect, reveal
        from requests import Response
        cookie=cookie_header("ExHentai","ipb_member_id=demo; ipb_pass_hash=demo; igneous=demo; unrelated=drop")
        self.assertNotIn("unrelated",cookie)
        self.assertEqual(reveal(protect(cookie)),cookie)
        with self.assertRaisesRegex(ValueError,"登录"):
            fetch("ExHentai","全部新作","","","main","","")
        get.assert_not_called()
        res=Response()
        res.status_code=200
        res._content=b'<a href="https://exhentai.org/g/3/abc/"><div class="glink">demo</div></a><a id="unext" href="/?next=3">Next</a>'
        get.return_value=res
        page=fetch("ExHentai","全部新作","","","main","7",cookie)
        self.assertEqual(page.cursor,"3")
        self.assertEqual(page.items[0][2],"https://exhentai.org/g/3/abc/")
        self.assertEqual(get.call_args.args,("https://exhentai.org/",))
        self.assertFalse(get.call_args.kwargs["allow_redirects"])
        self.assertEqual(get.call_args.kwargs["params"],{"next":"7"})
        res.status_code=302
        res.headers["Location"]="https://example.org/"
        with self.assertRaisesRegex(ValueError,"登录"):
            fetch("ExHentai","全部新作","","","main","",cookie)


class PixivRating(unittest.TestCase):
    @patch("sources.requests.get")
    def test_rating_visibility_and_notification(self,get):
        from requests import Response
        import json
        def search():
            return fetch("Pixiv","标签组合","R-18","","artworks","","test-session")
        def feed(rows):
            res=Response()
            res.status_code=200
            res._content=json.dumps({"body":{"illustManga":{"data":rows,"lastPage":1,"total":len(rows)}}}).encode()
            get.return_value=res
        with self.assertRaisesRegex(ValueError,"登录"):
            fetch("Pixiv","标签组合","R-18","","artworks","","")
        get.assert_not_called()
        public={"id":"100","xRestrict":0}
        old={"id":"101","xRestrict":1}
        new={"id":"102","xRestrict":1}
        feed([public])
        with self.assertRaisesRegex(ValueError,"分级"):
            search()
        feed([dict(old,isMasked=True)])
        with self.assertRaisesRegex(ValueError,"分级"):
            search()
        db=connect(":memory:")
        self.addCleanup(db.close)
        db.execute("INSERT INTO rules(site,kind,query) VALUES('Pixiv','标签组合','R-18')")
        rule=db.execute("SELECT * FROM rules").fetchone()
        scan=next_scan(db,rule)
        feed([public,old])
        self.assertEqual(accept(db,rule,scan,search(),100,60),0)
        scan=db.execute("SELECT * FROM scans WHERE stream='artworks'").fetchone()
        feed([new,public,old])
        self.assertEqual(accept(db,rule,scan,search(),160,60),1)
        self.assertEqual(db.execute("SELECT work,pending FROM history").fetchone()[:],("102",1))
        self.assertEqual(get.call_args.kwargs["params"]["mode"],"r18")


class WebLogin(unittest.TestCase):
    @patch("web_login.requests.get")
    def test_save_only_after_site_confirms_login(self, get):
        from requests import Response
        from accounts import reveal
        from web_login import verify
        response = Response()
        response.status_code = 200
        response._content = b'{"error":true,"body":[]}'
        get.return_value = response
        with self.assertRaises(ValueError):
            verify("Pixiv","PHPSESSID=mock","")
        response._content = b'{"error":false,"body":{"bookmarkCount":1}}'
        self.assertEqual(reveal(verify("Pixiv","PHPSESSID=mock","")),"PHPSESSID=mock")
        response._content = b"<html><title>Login</title></html>"
        with self.assertRaises(ValueError):
            verify("ExHentai","ipb_member_id=1; ipb_pass_hash=mock","")
        response._content = b'<a class="glink">Example</a>'
        response.cookies.set("igneous","test-only")
        self.assertIn("igneous=test-only",reveal(verify("ExHentai","ipb_member_id=1; ipb_pass_hash=mock","")))
        self.assertFalse(get.call_args.kwargs["allow_redirects"])


if __name__=="__main__":
    unittest.main()

