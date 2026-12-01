import json
import queue
import threading
import tkinter as tk
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText

from accounts import reveal
import pixiv_oauth
from sources import LIST_DETAIL_SITES, detail_request, work_details
from store import setting


def load_detail(row, known, proxy, cookie, uid):
    site, work = row['site'], row['work']
    data = dict(known)
    if site == 'Pixiv' and uid and not (data.get('author') and data.get('tags') is not None):
        media = 'novel' if work.startswith('n:') else 'artwork'
        if str(pixiv_oauth.run(['whoami']).get('user_id')) != uid:
            raise ValueError('Pixiv 账号已变更')
        result = pixiv_oauth.run(['detail',work.removeprefix('n:'),'--type',media],proxy)
        data.update(work_details(result))
    if any(data.get(field) is None for field in ('author','pages','tags')):
        try:
            extra=detail_request(site,work,row['url'],proxy,reveal(cookie))
        except Exception:
            if not data:
                raise
            return data, '部分详情暂时无法读取，可点击「重试」'
        data.update({k:v for k,v in extra.items() if v is not None})
    return data, ''


class HistoryDetails:
    def __init__(self, parent, tree, db):
        self.tree, self.db = tree, db
        self.results = queue.Queue()
        self.busy = False
        self.last = None
        self.error = ''
        self.selected_key = None
        bar=ttk.Frame(parent)
        bar.pack(fill='x',pady=(6,0))
        self.caption=ttk.Label(bar,text='选择作品查看详情')
        self.caption.pack(side='left')
        self.retry=ttk.Button(bar,text='重试',command=self.reload)
        self.tags=ScrolledText(parent,height=3,wrap='char',font=('Microsoft YaHei UI',10),state='disabled')
        self.tags.pack(fill='x',pady=(4,0))
        tree.bind('<<TreeviewSelect>>',lambda _:self.show())

    def reload(self):
        self.last=None
        self.error=''
        self.show()

    def show(self):
        sel=self.tree.selection()
        row=self.db.execute('SELECT rowid,* FROM history WHERE rowid=?',sel).fetchone() if sel else None
        if row is None:
            self.selected_key=None
            self.last=None
            self.caption.configure(text='选择作品查看详情')
            self.set_tags('')
            self.retry.pack_forget()
            return
        key=(row['site'],row['work'])
        if key!=self.selected_key:
            self.error=''
            self.selected_key=key
            if not self.busy:
                self.last=None
        data=json.loads(row['detail'] or '{}')
        missing=row['site'] not in LIST_DETAIL_SITES and any(data.get(k) is None for k in ('author','pages','tags'))
        if missing and not self.busy and self.last!=key:
            self.busy=True
            self.last=key
            proxy=setting(self.db,'proxy','')
            cookie=setting(self.db,'account:'+row['site'],'')
            uid=setting(self.db,pixiv_oauth.SESSION_KEY,'')
            def worker():
                try:
                    detail, error=load_detail(row,data,proxy,cookie,uid)
                except Exception:
                    detail, error={}, '详情暂时无法读取，可点击「重试」'
                self.results.put((key,detail,error))
            threading.Thread(target=worker,daemon=True).start()
        pages=data.get('pages')
        note=self.error or ('正在读取…' if missing and self.busy else '')
        caption=f"作者  {data.get('author') or '—'}"
        if row['site'] not in LIST_DETAIL_SITES:
            caption+=f"      页数  {pages or '未提供'}"
        self.caption.configure(text=f"{caption}      {note}")
        if self.error:
            self.retry.pack(side='right')
        else:
            self.retry.pack_forget()
        tags=data.get('tags')
        self.set_tags('全部标签  '+('  ·  '.join(tags) if tags else ('无' if tags==[] else '—')))

    def set_tags(self,text):
        if self.tags.get('1.0','end-1c')!=text:
            self.tags.configure(state='normal')
            self.tags.delete('1.0','end')
            self.tags.insert('1.0',text)
            self.tags.configure(state='disabled')

    def poll(self):
        try:
            key,data,error=self.results.get_nowait()
        except queue.Empty:
            return
        self.busy=False
        if data:
            with self.db:
                self.db.execute('UPDATE history SET detail=? WHERE site=? AND work=?',(json.dumps(data,ensure_ascii=False),*key))
            row=self.db.execute('SELECT rowid FROM history WHERE site=? AND work=?',key).fetchone()
            if row and self.tree.exists(str(row[0])):
                self.tree.set(str(row[0]),'作者',data.get('author') or '—')
                self.tree.set(str(row[0]),'页数',data.get('pages') or '—')
        if self.selected_key==key:
            self.error=error
        self.show()
