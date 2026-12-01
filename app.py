import ctypes
import json
import os
import queue
import re
import sqlite3
import threading
import time
import tkinter as tk
import webbrowser
import winsound
from datetime import datetime
from dataclasses import dataclass
from pathlib import Path
from tkinter import messagebox, ttk
from urllib.parse import urlsplit

import requests

from sources import SUBSCRIPTION_KINDS, SitePause, connection_url, fetch, subscription_query
from store import accept, connect, connection_query, next_scan, resume_connection, scan_streams, schedule_round, setting
from accounts import FIELDS, cookie_header, protect, reveal
import gallery_session
import pixiv_oauth
from tag_editor import TagEditor
from history_details import HistoryDetails


def stamp(value):
    return datetime.fromtimestamp(value).strftime("%m-%d %H:%M") if value else "—"


def display_error(error):
    if isinstance(error, requests.Timeout):
        return "连接超时，请检查网络或代理"
    if isinstance(error, requests.ConnectionError):
        return "连接失败，请检查网络或代理"
    return str(error)[:140]


@dataclass
class ManualCheck:
    streams: list
    started: bool = False
    added: int = 0


class Desktop:
    def __init__(self, root, db):
        self.root, self.db = root, db
        self.results = queue.Queue()
        self.manual = {}
        self.schedule_state = None
        self.active = None
        self.discard_active = False
        self.connecting_site = None
        self.scan = None
        self.banner = None
        root.title("ArtWatch · 作品订阅")
        root.geometry("950x610")
        root.minsize(790, 490)
        style = ttk.Style()
        style.theme_use("clam")
        root.option_add("*Font", ("Microsoft YaHei UI", 10))
        style.configure(".", font=("Microsoft YaHei UI", 10))
        style.configure("Treeview", rowheight=32, background="white", fieldbackground="white")
        style.configure("Treeview.Heading", font=("Microsoft YaHei UI", 9, "bold"))
        style.configure("Accent.TButton", foreground="white", background="#155e63", padding=(12,6))
        style.map("Accent.TButton", background=[("active","#104c50")])
        outer = ttk.Frame(root, padding=18)
        outer.pack(fill="both", expand=True)
        top = ttk.Frame(outer)
        top.pack(fill="x", pady=(0,12))
        ttk.Label(top, text="作品订阅", font=("Microsoft YaHei UI",19,"bold")).pack(side="left")
        ttk.Button(top,text="设置",command=self.settings).pack(side="right")
        ttk.Button(top,text="测试提醒",command=lambda:self.popup("测试提醒","发现新作品时，你会看到这个弹窗并听到提示音。")).pack(side="right",padx=8)
        self.book = ttk.Notebook(outer)
        self.book.pack(fill="both", expand=True)
        sub, hist = ttk.Frame(self.book,padding=12), ttk.Frame(self.book,padding=12)
        self.book.add(sub,text="  我的订阅  ")
        self.book.add(hist,text="  更新记录  ")
        actions = ttk.Frame(sub)
        actions.pack(fill="x",pady=(0,10))
        ttk.Button(actions,text="＋ 添加订阅",style="Accent.TButton",command=self.add_dialog).pack(side="left")
        ttk.Button(actions,text="检查所选",command=self.check_selected).pack(side="left",padx=8)
        self.pause_button=ttk.Button(actions,text="暂停",command=self.toggle_pause,state="disabled")
        self.pause_button.pack(side="left",padx=(0,8))
        ttk.Button(actions,text="移除",command=self.remove).pack(side="left")
        self.rules = self.table(sub, ("平台","类型","订阅条件","上次成功","检查状态"),(84,62,180,105,245))
        self.rules.bind("<<TreeviewSelect>>",lambda _:self.update_pause_button())
        self.hist = self.table(hist, ("发现时间","平台","作品","作者","页数"),(105,80,375,150,55))
        self.history_details=HistoryDetails(hist,self.hist,self.db)
        self.hist.bind("<Double-1>",lambda _:self.open_selected())
        ttk.Button(hist,text="打开所选作品",command=self.open_selected).pack(anchor="e",pady=(8,0))
        self.footer = ttk.Label(outer)
        self.footer.pack(anchor="w",pady=(10,0))
        self.refresh()
        self.timer=root.after(250,self.tick)
        root.bind("<Destroy>",lambda event: root.after_cancel(self.timer) if event.widget is root else None,add="+")

    def table(self, parent, columns, widths):
        frame = ttk.Frame(parent)
        frame.pack(fill="both",expand=True)
        view = ttk.Treeview(frame,columns=columns,show="headings",selectmode="browse")
        for name,width in zip(columns,widths):
            view.heading(name,text=name,anchor="w")
            view.column(name,width=width,minwidth=45)
        bar=ttk.Scrollbar(frame,command=view.yview)
        view.configure(yscrollcommand=bar.set)
        bar.pack(side="right",fill="y")
        view.pack(fill="both",expand=True)
        return view

    def refresh(self):
        selected = self.rules.selection()
        self.rules.delete(*self.rules.get_children())
        now=time.time()
        for r in self.db.execute("SELECT r.*, s.due AS hold,s.note FROM rules r LEFT JOIN sites s ON s.site=r.site ORDER BY id"):
            state = r["status"]
            if r["hold"] and r["hold"]>now and r["note"]:
                state=f'{r["note"]} · {stamp(r["hold"])} 再试'
            if self.active==r["id"]:
                state="正在检查…" if r["id"] in self.manual else "本轮自动检查中…"
            if r["paused"]:
                state="已暂停"
            self.rules.insert("", "end",iid=str(r["id"]),values=(r["site"],r["kind"],r["query"],stamp(r["last_ok"]),state))
        if selected and self.rules.exists(selected[0]):
            self.rules.selection_set(selected[0])
        selected_history=self.hist.selection()
        self.hist.delete(*self.hist.get_children())
        for r in self.db.execute("SELECT rowid,* FROM history ORDER BY found DESC,rowid DESC LIMIT 500"):
            detail=json.loads(r["detail"] or "{}")
            self.hist.insert("","end",iid=str(r["rowid"]),values=(stamp(r["found"]),r["site"],r["title"],detail.get("author") or "—",detail.get("pages") or "—"))
        if selected_history and self.hist.exists(selected_history[0]):
            self.hist.selection_set(selected_history[0])
        self.update_schedule_footer()

    def update_schedule_footer(self):
        interval=setting(self.db,"interval","15")
        deadline,pending=self.schedule_state or (0,0)
        text="正在读取计划"
        if pending:
            text=f"本轮自动检查中 · 剩余 {pending} 项分类"
        elif deadline:
            text=f"下轮自动检查 {datetime.fromtimestamp(deadline):%H:%M:%S}"
        self.footer.configure(text=f"{text}   ·   每轮结束后等待 {interval} 分钟   ·   最小化后继续运行")

    def dialog(self,title):
        win=tk.Toplevel(self.root)
        win.title(title)
        win.transient(self.root)
        win.resizable(False,False)
        win.grab_set()
        panel=ttk.Frame(win,padding=20)
        panel.pack(fill="both",expand=True)
        return win,panel

    def add_dialog(self):
        win,p=self.dialog("添加订阅")
        site=tk.StringVar(value="Pixiv")
        kind=tk.StringVar(value="作者")
        ttk.Label(p,text="平台").grid(row=0,column=0,sticky="w")
        ttk.Label(p,text="追踪方式").grid(row=0,column=1,sticky="w")
        for col,var,options in [(0,site,tuple(SUBSCRIPTION_KINDS)),(1,kind,SUBSCRIPTION_KINDS["Pixiv"])]:
            choice=ttk.Combobox(p,textvariable=var,values=options,state="readonly",width=20)
            choice.grid(row=1,column=col,sticky="ew",padx=(0,6),pady=(4,12))
        hint=ttk.Label(p)
        hint.grid(row=2,column=0,columnspan=2,sticky="w")
        entry=ttk.Entry(p,width=52)
        entry.grid(row=3,column=0,columnspan=2,sticky="ew",pady=6)
        tags=TagEditor(p,setting(self.db,"proxy",""))
        def hints(*_):
            choices=SUBSCRIPTION_KINDS[site.get()]
            choice.configure(values=choices)
            if kind.get() not in choices:
                kind.set("作者")
            author_hint={"Pixiv":"创作者数字 ID 或主页链接", "AO3":"用户名、作者主页或作品列表链接",
                         "LOFTER":"博主域名前缀或个人主页链接"}.get(site.get(),"画师标签名，例如 kantoku")
            hints_by_kind={"作者":author_hint,
                           "标签":"标签名称、标签页或 Atom 链接" if site.get()=="AO3" else "标签名、标签页或 RSSHub 链接",
                           "标签组合":"输入标签，点击联想词或按回车添加",
                           "全部新作":"追踪此画廊向你展示的全部新上传"}
            hint.configure(text=hints_by_kind[kind.get()])
            entry.configure(state="disabled" if kind.get()=="全部新作" else "normal")
            if kind.get()=="标签组合":
                entry.grid_remove()
                tags.grid(row=3,column=0,columnspan=2,sticky="ew",pady=6)
                tags.set_site(site.get())
                tags.input.focus_set()
            else:
                tags.grid_remove()
                tags.set_site(None)
                entry.grid()
        for var in (site,kind):
            var.trace_add("write",hints)
        hints()
        def save():
            q=entry.get()
            if kind.get()=="标签组合":
                tags.commit()
                q=" ".join(tags.values)
            try:
                q=subscription_query(site.get(),kind.get(),q)
                with self.db:
                    targets=("E-Hentai","ExHentai") if site.get()=="E-Hentai + ExHentai" else (site.get(),)
                    added=self.db.executemany("INSERT OR IGNORE INTO rules(site,kind,query) VALUES(?,?,?)",
                                              [(target,kind.get(),q) for target in targets]).rowcount
                    if not added:
                        return messagebox.showinfo("添加订阅","这项订阅已经存在。",parent=win)
            except ValueError as error:
                return messagebox.showinfo("添加订阅",str(error),parent=win)
            except sqlite3.IntegrityError:
                return messagebox.showinfo("添加订阅","这项订阅已经存在。",parent=win)
            win.destroy()
            self.refresh()
        ttk.Button(p,text="添加并开始检查",style="Accent.TButton",command=save).grid(row=4,column=0,columnspan=2,sticky="e",pady=(10,0))
        entry.focus_set()
        entry.bind("<Return>",lambda _:save())

    def settings(self):
        win,p=self.dialog("检查设置")
        interval=tk.StringVar(value=setting(self.db,"interval","15"))
        proxy=tk.StringVar(value=setting(self.db,"proxy",""))
        for label,var in [("自动检查轮次间隔（分钟，5–1440）",interval),("HTTP 代理地址（留空使用系统网络）",proxy)]:
            ttk.Label(p,text=label).pack(anchor="w")
            ttk.Entry(p,width=46,textvariable=var).pack(fill="x",pady=(4,12))
        entries={}
        deletions={}
        status={}
        advanced=ttk.Frame(p)
        ttk.Label(p,text="站点账号").pack(anchor="w")
        for site in FIELDS:
            row=ttk.Frame(p)
            row.pack(fill="x",pady=2)
            stored=bool(setting(self.db,"account:"+site,"") or (site=="Pixiv" and setting(self.db,pixiv_oauth.SESSION_KEY,"")))
            caption=setting(self.db,"access:"+site,"已保存" if stored else "未登录") if site in gallery_session.CHECK else ("已保存" if stored else "未登录")
            if site=="ExHentai" and not stored and setting(self.db,"account:E-Hentai",""):
                caption=setting(self.db,"access:ExHentai","待验证")
            status[site]=tk.StringVar(value=f"{site} · {caption}")
            ttk.Label(row,textvariable=status[site],width=23).pack(side="left")
            if site=="Pixiv":
                ttk.Button(row,text="默认浏览器登录 Pixiv",command=lambda:self.browser_login(win,"Pixiv",proxy.get().strip(),status["Pixiv"],deletions["Pixiv"],oauth=True)).pack(side="left")
            elif site=="E-Hentai":
                ttk.Button(row,text="登录画廊账号",command=lambda:self.browser_login(win,"E-Hentai",proxy.get().strip(),status, deletions)).pack(side="left")
            else:
                ttk.Button(row,text="重试里站验证",command=lambda:self.browser_login(win,"ExHentai",proxy.get().strip(),status,deletions,retry=True)).pack(side="left")
            field=ttk.Frame(advanced)
            field.pack(fill="x",pady=2)
            ttk.Label(field,text=site,width=13).pack(side="left")
            entries[site]=ttk.Entry(field,show="●",width=34)
            entries[site].pack(side="left")
            if site=="ExHentai":
                deletions[site]=deletions["E-Hentai"]
            else:
                deletions[site]=tk.BooleanVar()
                ttk.Checkbutton(row,text="清除画廊账号" if site=="E-Hentai" else "清除",variable=deletions[site]).pack(side="left")
        for site,text in (("AO3","连接 AO3"),("LOFTER","登录 LOFTER")):
            row=ttk.Frame(p)
            row.pack(fill="x",pady=2)
            stored=setting(self.db,"account:"+site,"")
            status[site]=tk.StringVar(value=f"{site} · {'已验证' if stored else '未连接'}")
            ttk.Label(row,textvariable=status[site],width=23).pack(side="left")
            ttk.Button(row,text=text,command=lambda s=site:self.source_login(win,s,proxy.get().strip(),status[s])).pack(side="left")
            deletions[site]=tk.BooleanVar()
            ttk.Checkbutton(row,text="清除",variable=deletions[site]).pack(side="left")
        ttk.Label(p,text="Pixiv 授权完成后可关闭浏览器，作品订阅由 ArtWatch 继续检查。").pack(anchor="w",pady=(6,0))
        def toggle_manual():
            if advanced.winfo_manager():
                advanced.pack_forget()
            else:
                advanced.pack(fill="x",before=save_button)
        ttk.Button(p,text="手动输入 Cookie…",command=toggle_manual).pack(anchor="w",pady=6)
        def save():
            address=proxy.get().strip()
            minutes=interval.get().strip()
            if not re.fullmatch(r"[0-9]{1,4}",minutes) or not 5<=int(minutes)<=1440:
                return messagebox.showinfo("检查间隔","请输入 5 至 1440 之间的整数。",parent=win)
            minutes=int(minutes)
            if address and (urlsplit(address).scheme not in ("http","https") or not urlsplit(address).hostname):
                return messagebox.showinfo("代理地址","请输入包含 http:// 或 https:// 的地址。",parent=win)
            try:
                changes={}
                for site,entry in entries.items():
                    value=entry.get().strip()
                    if deletions[site].get():
                        changes[site]=""
                    elif value:
                        changes[site]=protect(cookie_header(site,value))
                for site in ("AO3","LOFTER"):
                    if deletions[site].get():
                        changes[site]=""
            except (ValueError, TypeError) as error:
                return messagebox.showinfo("登录信息",str(error),parent=win)
            previous_interval=setting(self.db,"interval","15")
            old_profiles=[]
            with self.db:
                self.db.executemany("INSERT OR REPLACE INTO settings VALUES(?,?)",[("interval",str(minutes)),("proxy",address)])
                if int(previous_interval)!=minutes and int(setting(self.db,"auto_next","0"))>0:
                    self.db.execute("UPDATE settings SET value=? WHERE key='auto_next'",(str(int(time.time())+minutes*60),))
                for site,value in changes.items():
                    if site in (*gallery_session.CHECK,"AO3","LOFTER"):
                        old_profiles.append(setting(self.db,"account:"+site,""))
                        self.db.execute("DELETE FROM settings WHERE key=?",("access:"+site,))
                    if site=="Pixiv" and setting(self.db,pixiv_oauth.SESSION_KEY,""):
                        self.db.execute("DELETE FROM settings WHERE key=?",(pixiv_oauth.SESSION_KEY,))
                        self.reset_pixiv_scans()
                    self.db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)",("account:"+site,value))
                    self.db.execute("UPDATE rules SET due=0 WHERE site=?",(site,))
            for previous in old_profiles:
                self.retire_gallery_profile(previous)
            win.destroy()
            self.refresh()
        save_button=ttk.Button(p,text="保存",command=save)
        save_button.pack(anchor="e")

    def retire_gallery_profile(self,encrypted):
        try:
            reference=reveal(encrypted)
        except ValueError:
            return
        if reference.startswith(gallery_session.PREFIX):
            for site in (*gallery_session.CHECK,"AO3","LOFTER"):
                current=setting(self.db,"account:"+site,"")
                if current and reveal(current)==reference:
                    return
            threading.Thread(target=gallery_session.discard,args=(reference,),daemon=True).start()

    def reset_pixiv_scans(self):
        self.db.execute("DELETE FROM auto_work WHERE rule IN (SELECT id FROM rules WHERE site='Pixiv')")
        for row in self.db.execute("SELECT id FROM rules WHERE site='Pixiv'"):
            self.manual.pop(row["id"],None)
        self.db.execute("DELETE FROM scans WHERE rule IN (SELECT id FROM rules WHERE site='Pixiv')")
        self.db.execute("UPDATE rules SET ready=0,due=0,failures=0,status='等待新账号首次检查' WHERE site='Pixiv'")
        if self.db.execute("SELECT 1 FROM rules WHERE id=? AND site='Pixiv'",(self.active,)).fetchone():
            self.discard_active=True

    def source_login(self,parent,site,proxy,status):
        if proxy and (urlsplit(proxy).scheme not in ("http","https") or not urlsplit(proxy).hostname):
            return messagebox.showinfo("代理地址","请先填写有效的 HTTP 代理地址。",parent=parent)
        saved=setting(self.db,"account:"+site,"")
        query=connection_query(self.db,site)
        win,panel=self.dialog(f"连接 {site}")
        instruction=("请在浏览器完成 AO3 要求的验证。需要查看仅登录可见的内容时，请在官网登录。"
                     if site=="AO3" else "请在浏览器登录 LOFTER，确认标签页能打开。")
        prompt=tk.StringVar(win,value=instruction)
        ttk.Label(panel,textvariable=prompt,wraplength=340).pack(pady=(0,10))
        cancel,finish=threading.Event(),threading.Event()
        results=queue.Queue()
        self.connecting_site=site

        def close():
            cancel.set()
            self.connecting_site=None
            win.destroy()
            if parent.winfo_exists():
                parent.grab_set()

        def verify_now():
            button.configure(state="disabled")
            prompt.set("正在读取实际订阅，请稍候…")
            finish.set()

        def worker():
            def verify(reference):
                fetch(site,"标签",query,proxy,"main","",reference)
            try:
                account=gallery_session.login(site,proxy,cancel,finish,lambda _:None,
                                              url=connection_url(site,query),verify=verify,saved=reveal(saved))
                results.put((account,""))
            except Exception as error:
                results.put((None,display_error(error) if isinstance(error,(ValueError,SitePause,requests.RequestException))
                             else "无法验证后台访问，请检查浏览器和网络后重试。"))

        def check():
            try:
                account,error=results.get_nowait()
            except queue.Empty:
                win.after(250,check)
                return
            close()
            if error:
                return messagebox.showinfo("验证未完成",error,parent=parent)
            if account:
                with self.db:
                    self.db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)",("account:"+site,account))
                    self.db.execute("INSERT OR REPLACE INTO settings VALUES('proxy',?)",(proxy,))
                    resume_connection(self.db,site)
                gallery_session.mark_saved(site,reveal(account))
                status.set(site+" · 已验证")
                self.refresh()

        win.protocol("WM_DELETE_WINDOW",close)
        button=ttk.Button(panel,text="已完成，验证并保存",command=verify_now)
        button.pack(side="left")
        ttk.Button(panel,text="取消",command=close).pack(side="right")
        def launch():
            if cancel.is_set():
                return
            if self.db.execute("SELECT 1 FROM rules WHERE id=? AND site=?", (self.active,site)).fetchone():
                win.after(250,launch)
                return
            threading.Thread(target=worker,daemon=True).start()
        launch()
        win.after(250,check)

    def browser_login(self,parent,site,proxy,status,clear,oauth=False,retry=False):
        if proxy and (urlsplit(proxy).scheme not in ("http","https") or not urlsplit(proxy).hostname):
            return messagebox.showinfo("代理地址","请先填写有效的 HTTP 代理地址。",parent=parent)
        saved=setting(self.db,"account:E-Hentai","")
        if retry and not saved:
            return messagebox.showinfo("里站验证","请先登录画廊账号。",parent=parent)
        if not oauth:
            gallery_status=status
            status=gallery_status[site]
            clear=clear[site]
        win=tk.Toplevel(parent)
        win.title(f"{site} 网页登录")
        win.transient(parent)
        win.grab_set()
        old_status=status.get()
        prompt=("请在默认浏览器完成 Pixiv 登录。\n若浏览器显示「表单不安全」，请返回并取消本次登录。"
                if oauth else ("正在使用已保存的画廊账号验证里站…" if retry else "请在专用窗口登录画廊账号，然后点击「我已登录，立即验证」。\nArtWatch 会用同一账号分别检查表站和里站。"))
        prompt_var=tk.StringVar(win,value=prompt)
        ttk.Label(win,textvariable=prompt_var,padding=18).pack()
        cancel=threading.Event()
        finish=threading.Event()
        phases=queue.Queue()
        results=queue.Queue()
        status.set(site+(" · 验证中" if retry else " · 等待登录"))
        def close():
            cancel.set()
            status.set(old_status)
            win.destroy()
            if parent.winfo_exists():
                parent.grab_set()
        win.protocol("WM_DELETE_WINDOW",close)
        if not oauth and not retry:
            def verify_now():
                verify_button.configure(state="disabled")
                prompt_var.set("正在关闭专用窗口并验证登录…")
                status.set(site+" · 验证中")
                finish.set()
            verify_button=ttk.Button(win,text="我已登录，立即验证",command=verify_now)
            verify_button.pack(pady=4)
        ttk.Button(win,text="取消",command=close).pack(pady=(0,12))
        def worker():
            try:
                encrypted=saved if retry else (pixiv_oauth.authorize(proxy,cancel) if oauth else gallery_session.login("E-Hentai",proxy,cancel,finish,phases.put))
                if cancel.is_set() and encrypted and not oauth:
                    return
                if encrypted and not oauth:
                    phases.put("正在检查里站访问权限…")
                    ex_state,ex_account=gallery_session.verify_ex_account(encrypted,proxy)
                    results.put(((encrypted,ex_state,ex_account),None))
                    return
                results.put((encrypted,None))
            except ValueError as error:
                results.put((None,str(error)))
            except Exception:
                results.put((None,"无法验证登录，请检查网络或代理设置。"))
        def check():
            if not phases.empty():
                prompt_var.set(phases.get_nowait())
                status.set(site+" · 验证中")
                if not retry and not oauth:
                    verify_button.configure(state="disabled")
            try:
                encrypted,error=results.get_nowait()
            except queue.Empty:
                win.after(250,check)
                return
            close()
            if error:
                return messagebox.showinfo("网页登录",error,parent=parent)
            if encrypted:
                if not oauth:
                    account,ex_state,ex_account=encrypted
                    previous_accounts=[setting(self.db,"account:"+s,"") for s in gallery_session.CHECK]
                    with self.db:
                        if not retry:
                            self.db.execute("INSERT OR REPLACE INTO settings VALUES('account:E-Hentai',?)",(account,))
                            self.db.execute("INSERT OR REPLACE INTO settings VALUES('access:E-Hentai','已验证')")
                            self.db.execute("UPDATE rules SET due=0 WHERE site='E-Hentai'")
                        self.db.execute("INSERT OR REPLACE INTO settings VALUES('access:ExHentai',?)",(ex_state,))
                        if ex_account or not retry:
                            self.db.execute("INSERT OR REPLACE INTO settings VALUES('account:ExHentai',?)",(ex_account or "",))
                        if ex_account:
                            self.db.execute("UPDATE rules SET due=0 WHERE site='ExHentai'")
                    if not retry:
                        gallery_session.mark_saved("E-Hentai",reveal(account))
                        gallery_status["E-Hentai"].set("E-Hentai · 已验证")
                    gallery_status["ExHentai"].set("ExHentai · "+ex_state)
                    for old in set(previous_accounts):
                        self.retire_gallery_profile(old)
                    clear.set(False)
                    self.refresh()
                    return
                with self.db:
                    self.reset_pixiv_scans()
                    self.db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)",(pixiv_oauth.SESSION_KEY,encrypted))
                    self.db.execute("UPDATE rules SET due=0 WHERE site=?",(site,))
                clear.set(False)
                status.set(site+" · 已验证")
                self.refresh()
        threading.Thread(target=worker,daemon=True).start()
        win.after(250,check)

    def update_pause_button(self):
        selected=self.rules.selection()
        row=self.db.execute("SELECT paused FROM rules WHERE id=?",selected).fetchone() if selected else None
        self.pause_button.configure(text="恢复" if row and row[0] else "暂停",state="normal" if row else "disabled")

    def toggle_pause(self):
        sel=self.rules.selection()
        if not sel:
            return
        rule_id=int(sel[0])
        with self.db:
            self.db.execute("DELETE FROM auto_work WHERE rule=?",(rule_id,))
            self.db.execute("""UPDATE rules SET paused=1-paused,
                due=CASE WHEN paused=1 THEN 0 ELSE due END WHERE id=?""",(rule_id,))
        self.manual.pop(rule_id,None)
        if self.active==rule_id:
            self.discard_active=True
        self.refresh()
        self.update_pause_button()

    def check_selected(self):
        sel=self.rules.selection()
        if not sel:
            self.footer.configure(text="请先选中一项订阅，再点击「检查所选」。")
            return
        rule_id=int(sel[0])
        if self.db.execute("SELECT paused FROM rules WHERE id=?",(rule_id,)).fetchone()[0]:
            self.footer.configure(text="这项订阅已暂停，点击「恢复」后可继续检查。")
            return
        if rule_id not in self.manual:
            rule=self.db.execute("SELECT * FROM rules WHERE id=?",(rule_id,)).fetchone()
            app_api=rule["site"]=="Pixiv" and bool(setting(self.db,pixiv_oauth.SESSION_KEY,""))
            streams=list(scan_streams(rule,app_api))
            self.manual[rule_id]=ManualCheck(streams,started=self.active==rule_id)
            with self.db:
                self.db.execute("DELETE FROM auto_work WHERE rule=?",(rule_id,))
                self.db.execute("UPDATE rules SET due=0 WHERE id=?",(rule_id,))
        self.poll()

    def show_manual_queue(self,now):
        for rule_id,check in self.manual.items():
            if self.active==rule_id or not self.rules.exists(str(rule_id)):
                continue
            row=self.db.execute("""SELECT s.due,s.note FROM rules r LEFT JOIN sites s ON s.site=r.site
                                   WHERE r.id=?""",(rule_id,)).fetchone()
            if row is None:
                continue
            remaining=(row["due"] or 0)-now
            if check.started:
                name={"artworks":"插画漫画","novels":"小说","manga":"漫画","main":"作品"}[check.streams[0]]
                status=f"检查中 · 下一步：{name}"
                if remaining>0:
                    status+=f"（{remaining} 秒）"
            elif remaining>0:
                reason=row["note"] or "同站请求间隔"
                status=f"已排队 · {reason} · {remaining} 秒后可检查"
            else:
                status="已排队 · 等待当前检查结束"
            self.rules.set(str(rule_id),"检查状态",status)

    def remove(self):
        sel=self.rules.selection()
        if sel and messagebox.askyesno("移除订阅","移除选中的订阅？已收到的更新记录会保留。",parent=self.root):
            with self.db:
                self.db.execute("DELETE FROM rules WHERE id=?",sel)
            self.manual.pop(int(sel[0]),None)
            self.refresh()

    def open_selected(self):
        sel=self.hist.selection()
        if sel:
            row=self.db.execute("SELECT url FROM history WHERE rowid=?",sel).fetchone()
            if row:
                webbrowser.open(row[0])

    def popup(self,title,body):
        if self.banner and self.banner.winfo_exists():
            self.banner.destroy()
        w=tk.Toplevel(self.root)
        w.withdraw()
        self.banner=w
        w.overrideredirect(True)
        w.attributes("-topmost",True)
        p=tk.Frame(w,bg="#164a50",padx=16,pady=12)
        p.pack(fill="both",expand=True)
        tk.Label(p,text=title,background="#164a50",foreground="white",font=("Microsoft YaHei UI",13,"bold")).pack(anchor="w")
        tk.Label(p,text=body[:170],wraplength=320,justify="left",background="#164a50",foreground="white").pack(anchor="w",pady=6)
        buttons=ttk.Frame(p)
        buttons.pack(anchor="e")
        def show():
            self.root.deiconify()
            self.root.lift()
            self.book.select(1)
            w.destroy()
        ttk.Button(buttons,text="查看更新",command=show).pack(side="left")
        ttk.Button(buttons,text="关闭",command=w.destroy).pack(side="left")
        w.update_idletasks()
        w.geometry(f"+{max(0,w.winfo_screenwidth()-w.winfo_width()-24)}+{max(0,w.winfo_screenheight()-w.winfo_height()-72)}")
        w.deiconify()
        w.after(15000,w.destroy)
        winsound.PlaySound("SystemNotification", winsound.SND_ALIAS | winsound.SND_ASYNC)

    def tick(self):
        try:
            self.history_details.poll()
            self.poll()
        finally:
            self.timer=self.root.after(800,self.tick)

    def poll(self):
        now=int(time.time())
        self.show_manual_queue(now)
        interval=int(setting(self.db,"interval","15"))*60
        if self.active is not None:
            try:
                items,error=self.results.get_nowait()
            except queue.Empty:
                return
            r=self.db.execute("SELECT * FROM rules WHERE id=?",(self.active,)).fetchone()
            self.active=None
            if self.discard_active:
                if r:
                    self.manual.pop(r["id"],None)
                r=None
                self.discard_active=False
            if r:
                if error:
                    self.manual.pop(r["id"],None)
                    delay=min(86400,max(900,interval)*2**min(6,r["failures"]))
                    note=display_error(error)
                    with self.db:
                        self.db.execute("DELETE FROM auto_work WHERE rule=?",(r["id"],))
                        if isinstance(error,SitePause):
                            self.db.execute("DELETE FROM auto_work WHERE rule IN (SELECT id FROM rules WHERE site=?)",(r["site"],))
                            delay=max(delay,error.seconds,3600)
                            self.db.execute("INSERT OR REPLACE INTO sites VALUES(?,?,?)",(r["site"],now+delay,note))
                        self.db.execute("UPDATE rules SET status=?,due=?,failures=failures+1 WHERE id=?",
                                        (f"{note} · {stamp(now+delay)} 再试",now+delay,r["id"]))
                else:
                    try:
                        check=self.manual.get(r["id"])
                        added=accept(self.db,r,self.scan,items,now,interval,manual=check is not None)
                        if check:
                            check.added+=added
                            stream=self.scan["stream"]
                            cursor=self.db.execute("SELECT cursor FROM scans WHERE rule=? AND stream=?",
                                                   (r["id"],stream)).fetchone()[0]
                            if not cursor:
                                check.streams.remove(stream)
                            with self.db:
                                if check.streams:
                                    self.db.execute("UPDATE rules SET due=? WHERE id=?",(now,r["id"]))
                                else:
                                    self.manual.pop(r["id"])
                                    summary=f"手动检查完成 · 共新增 {check.added} 件"
                                    warning=self.db.execute("SELECT warning FROM scans WHERE rule=? AND warning<>'' LIMIT 1",(r["id"],)).fetchone()
                                    if warning:
                                        summary+=" · "+warning[0]
                                    self.db.execute("UPDATE scans SET due=? WHERE rule=?",(now+interval,r["id"]))
                                    self.db.execute("UPDATE rules SET due=?,status=? WHERE id=?",(now+interval,summary,r["id"]))
                    except ValueError as problem:
                        self.manual.pop(r["id"],None)
                        with self.db:
                            self.db.execute("DELETE FROM auto_work WHERE rule=?",(r["id"],))
                            self.db.execute("UPDATE rules SET due=?,status=? WHERE id=?",(now+interval,str(problem),r["id"]))
            self.refresh()
        pending=self.db.execute("SELECT site,title FROM history WHERE pending=1 ORDER BY found DESC,rowid DESC").fetchall()
        if pending:
            self.popup(f"发现 {len(pending)} 件新作品",f'{pending[0]["site"]}  ·  {pending[0]["title"]}')
            with self.db:
                self.db.execute("UPDATE history SET pending=0 WHERE pending=1")
        state=schedule_round(self.db,now,interval,self.manual,bool(setting(self.db,pixiv_oauth.SESSION_KEY,"")))
        if state!=self.schedule_state:
            self.schedule_state=state
            self.update_schedule_footer()
        available=self.db.execute("""SELECT r.*, EXISTS(SELECT 1 FROM auto_work WHERE rule=r.id) AS queued
            FROM rules r LEFT JOIN sites s ON s.site=r.site WHERE r.paused=0 AND COALESCE(s.due,0)<=? AND r.site<>?
            ORDER BY r.due,r.id""",(now,self.connecting_site or ""))
        eligible={row["id"]:row for row in available if row["queued"] or row["id"] in self.manual}
        r=next((eligible[i] for i in self.manual if i in eligible),None)
        if r is None:
            r=next(iter(eligible.values()),None)
        if r:
            self.active=r["id"]
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO sites VALUES(?,?,?)",(r["site"],now+30,""))
            proxy=setting(self.db,"proxy","")
            token=setting(self.db,pixiv_oauth.SESSION_KEY,"") if r["site"]=="Pixiv" else ""
            check=self.manual.get(r["id"])
            if check:
                check.started=True
            stream=check.streams[0] if check else self.db.execute(
                "SELECT stream FROM auto_work WHERE rule=? ORDER BY stream LIMIT 1",(r["id"],)).fetchone()[0]
            self.scan=next_scan(self.db,r,app_api=bool(token),stream=stream)
            scan=self.scan
            account=setting(self.db,"account:"+r["site"],"")
            def work():
                try:
                    if token:
                        page=pixiv_oauth.app_page(r["kind"],r["query"],scan["stream"],scan["cursor"],proxy,token)
                    else:
                        page=fetch(r["site"],r["kind"],r["query"],proxy,scan["stream"],scan["cursor"],reveal(account))
                    self.results.put((page,None))
                except Exception as error:
                    self.results.put((None,error))
            threading.Thread(target=work,daemon=True).start()
            self.refresh()
        self.show_manual_queue(now)


def main():
    from ctypes import wintypes
    kernel=ctypes.WinDLL("kernel32",use_last_error=True)
    kernel.CreateMutexW.argtypes=(wintypes.LPVOID,wintypes.BOOL,wintypes.LPCWSTR)
    kernel.CreateMutexW.restype=wintypes.HANDLE
    mutex=kernel.CreateMutexW(None,False,r"Local\ArtWatchDesktop.v1")
    if ctypes.get_last_error()==183:
        ctypes.windll.user32.MessageBoxW(None,"ArtWatch 已在运行，请从任务栏打开。","ArtWatch",64)
        return
    folder=Path(os.environ["LOCALAPPDATA"])/"ArtWatch"
    folder.mkdir(exist_ok=True)
    db=connect(folder/"subscriptions.sqlite")
    root=tk.Tk()
    Desktop(root,db)
    root.mainloop()
    db.close()


if __name__=="__main__":
    main()

