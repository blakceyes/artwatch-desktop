import queue
import re
import threading
import tkinter as tk
from tkinter import ttk
from tkinter.font import Font

import requests


def suggest(site, word, proxy):
    opts = {"timeout": (4, 6), "proxies": {"https": proxy} if proxy else None}
    if site == "Pixiv":
        response = requests.get("https://www.pixiv.net/rpc/cps.php", params={"keyword": word, "lang": "zh"},
                                headers={"Referer": "https://www.pixiv.net/"}, **opts)
        response.raise_for_status()
        return [row["tag_name"] for row in response.json()["candidates"]][:10]
    response = requests.post("https://api.e-hentai.org/api.php", json={"method":"tagsuggest","text":word},
                             headers={"Referer":"https://e-hentai.org/"}, **opts)
    response.raise_for_status()
    tags = response.json()["tags"]
    return [f'{row["ns"]}:{row["tn"]}' for row in tags.values()][:10] if tags else []


class TagEditor(ttk.Frame):
    def __init__(self, parent, proxy):
        super().__init__(parent)
        self.proxy = proxy
        self.site = None
        self.values = []
        self.serial = 0
        self.timer = None
        self.results = queue.Queue()
        self.chips = ttk.Frame(self)
        self.chips.pack(fill="x")
        self.text = tk.StringVar(self)
        self.input = ttk.Entry(self, textvariable=self.text, width=50)
        self.input.pack(fill="x", pady=(4, 2))
        self.listbox = tk.Listbox(self, height=5, exportselection=False, activestyle="dotbox")
        self.note = ttk.Label(self, text="")
        self.note.pack(anchor="w")
        self.text.trace_add("write", self.changed)
        self.input.bind("<Return>", self.commit)
        self.input.bind("<Down>", self.focus_candidates)
        self.listbox.bind("<ButtonRelease-1>", self.pick)
        self.listbox.bind("<Return>", self.pick)
        self.poll_timer = self.after(100, self.receive)

    def destroy(self):
        if self.timer:
            self.after_cancel(self.timer)
        self.after_cancel(self.poll_timer)
        super().destroy()

    def set_site(self, site):
        if site != self.site:
            self.site = site
            self.values.clear()
            self.text.set("")
            self.render()

    def changed(self, *_):
        self.serial += 1
        if self.timer:
            self.after_cancel(self.timer)
            self.timer = None
        self.listbox.delete(0, "end")
        self.listbox.pack_forget()
        self.note.configure(text="")
        word = self.text.get().strip()
        if self.site and word:
            self.timer = self.after(350, self.lookup, self.serial, self.site, word)

    def lookup(self, version, site, word):
        self.timer = None
        def work():
            try:
                options = suggest(site, word, self.proxy)
                self.results.put((version, options, ""))
            except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError):
                self.results.put((version, [], "联想暂时不可用，可按回车添加。"))
        threading.Thread(target=work, daemon=True).start()

    def receive(self):
        while not self.results.empty():
            version, options, notice = self.results.get_nowait()
            if version != self.serial:
                continue
            for value in dict.fromkeys(options):
                self.listbox.insert("end", value)
            if options:
                self.listbox.configure(height=min(len(options), 6))
                self.listbox.pack(fill="x", before=self.note)
            else:
                self.note.configure(text=notice or "没有匹配的联想词，可按回车添加。")
        self.poll_timer = self.after(100, self.receive)

    def focus_candidates(self, event):
        if self.listbox.size():
            self.listbox.focus_set()
            self.listbox.selection_set(0)
        return "break"

    def pick(self, event):
        selected = self.listbox.curselection()
        if selected:
            value = self.listbox.get(selected[0])
            if self.site != "Pixiv":
                ns, name = value.split(":", 1)
                value = f'{ns}:"{name}$"' if " " in name else f"{ns}:{name}$"
            self.add(value)
        return "break"

    def commit(self, event=None):
        raw = self.text.get().strip()
        tokens = raw.split() if self.site=="Pixiv" else re.findall(r'(?:[^\s"]+|"[^"]*")+', raw)
        for value in tokens:
            self.add(value)
        return "break"

    def add(self, value):
        if value and value not in self.values:
            self.values.append(value)
            self.render()
        self.text.set("")
        self.input.focus_set()

    def remove(self, value):
        self.values.remove(value)
        self.render()
        self.input.focus_set()

    def render(self):
        for widget in self.chips.winfo_children():
            widget.destroy()
        used = 0
        line = None
        font = Font(font=self.input.cget("font"))
        for value in self.values:
            width = min(font.measure(value),315)+42
            if line is None or used+width > 380:
                line = ttk.Frame(self.chips)
                line.pack(anchor="w")
                used = 0
            chip = tk.Frame(line, bg="#dcefeb", padx=5, pady=2)
            tk.Label(chip, text=value, bg="#dcefeb", fg="#164a50", wraplength=315).pack(side="left")
            tk.Button(chip, text="×", relief="flat", bd=0, bg="#dcefeb", fg="#164a50",
                      command=lambda v=value:self.remove(v)).pack(side="right", anchor="n")
            chip.pack(side="left",padx=(0,6),pady=3)
            used += width
