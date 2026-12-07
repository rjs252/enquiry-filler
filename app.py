"""Enquiry Filler - drop Scope of Work PDFs in, get filled-in (unsaved) enquiry tabs in Chrome."""
import ctypes
import os
import sys
import tkinter as tk
from tkinter import filedialog

from tkinterdnd2 import DND_FILES, TkinterDnD

import extract
from filler import Filler

# ---- look -----------------------------------------------------------------------------------
BG, CARD, INK, MUTED, LINE = "#F3F6FA", "#FFFFFF", "#1B2430", "#6B7787", "#DDE3EC"
BLUE, BLUE_T = "#1B75A8", "#E3F1F9"
GREEN, GREEN_T = "#1E9E5A", "#E2F5EA"
AMBER, AMBER_T = "#D98A00", "#FFF3D6"
RED, RED_T = "#D64545", "#FDE6E6"
GREY, GREY_T = "#8A94A3", "#ECEFF4"
FONT = "Segoe UI"

SEV = {"fix": (RED, RED_T, "NEEDS FIXING"), "check": (AMBER, AMBER_T, "CHECK"), "info": (GREY, GREY_T, "INFO")}


def classify(note):
    n = note.lower()
    if ("removed from the description" in n or "nearest entries" in n
            or "no framework number" in n):
        return "info"
    if any(k in n for k in ("not selected", "could not be filled", "not found on", "changed it to",
                            "left blank", "not found - ")):
        return "fix"
    return "check"


def rounded(canvas, x1, y1, x2, y2, r, **kw):
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2, x2 - r, y2,
           x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return canvas.create_polygon(pts, smooth=True, **kw)


class Card:
    """One result card per PDF."""

    def __init__(self, app, name):
        self.app = app
        self.outer = tk.Frame(app.list_inner, bg=BG)
        self.outer.pack(fill="x", pady=(0, 10), padx=2)
        self.box = tk.Frame(self.outer, bg=CARD, highlightthickness=1, highlightbackground=LINE)
        self.box.pack(fill="x")
        self.stripe = tk.Frame(self.box, bg=BLUE, width=5)
        self.stripe.pack(side="left", fill="y")
        self.body = tk.Frame(self.box, bg=CARD)
        self.body.pack(side="left", fill="both", expand=True, padx=12, pady=10)
        top = tk.Frame(self.body, bg=CARD)
        top.pack(fill="x")
        self.title = tk.Label(top, text=name, bg=CARD, fg=INK, font=(FONT, 10, "bold"),
                              anchor="w", justify="left")
        self.title.pack(side="left", fill="x", expand=True)
        app.wrap_labels.append((self.title, 150))
        self.chip = tk.Label(top, text="", font=(FONT, 8, "bold"), padx=8, pady=2)
        self.chip.pack(side="right", padx=(8, 0))
        self.notes = tk.Frame(self.body, bg=CARD)
        self.notes.pack(fill="x")
        self.set_status("Opening…", BLUE, BLUE_T)

    def set_status(self, text, fg, tint):
        self.stripe.configure(bg=fg)
        self.chip.configure(text=text, fg=fg, bg=tint)

    def clear_notes(self):
        for w in self.notes.winfo_children():
            w.destroy()

    def add_note(self, text, kind):
        fg, tint, label = SEV[kind]
        row = tk.Frame(self.notes, bg=CARD)
        row.pack(fill="x", pady=(6, 0))
        tag = tk.Label(row, text=label, bg=tint, fg=fg, font=(FONT, 7, "bold"), padx=5, pady=1, width=11)
        tag.pack(side="left", anchor="n")
        msg = tk.Label(row, text=text, bg=CARD, fg=INK, font=(FONT, 9), anchor="w", justify="left")
        msg.pack(side="left", fill="x", expand=True, padx=(8, 0))
        self.app.wrap_labels.append((msg, 150))

    def finish(self, ok, notes):
        self.clear_notes()
        if not ok:
            self.set_status("Failed", RED, RED_T)
            for n in notes:
                self.add_note(n, "fix")
            return
        kinds = [(classify(n), n) for n in notes]
        order = {"fix": 0, "check": 1, "info": 2}
        for k, n in sorted(kinds, key=lambda x: order[x[0]]):
            self.add_note(n, k)
        if any(k == "fix" for k, _ in kinds):
            self.set_status("Needs your input", RED, RED_T)
        elif any(k == "check" for k, _ in kinds):
            self.set_status("Check before saving", AMBER, AMBER_T)
        else:
            self.set_status("Ready to review", GREEN, GREEN_T)

    def preview(self, d):
        self.set_status("Preview only", BLUE, BLUE_T)
        self.clear_notes()
        grid = tk.Frame(self.notes, bg=CARD)
        grid.pack(fill="x", pady=(8, 0))
        rows = [("Project title", "title"), ("Site name", "site_name"), ("Address", "address"),
                ("Postcode", "postcode"), ("Contact", "contact"), ("Email", "email"),
                ("Phone", "phone"), ("Tender date", "tender_text"), ("Region", "region")]
        for i, (label, key) in enumerate(rows):
            val = d.get(key, "")
            tk.Label(grid, text=label, bg=CARD, fg=MUTED, font=(FONT, 9), anchor="w", width=12).grid(
                row=i, column=0, sticky="nw", pady=1)
            lab = tk.Label(grid, text=val or "Not found", bg=CARD, fg=INK if val else RED,
                           font=(FONT, 9, "bold" if not val else "normal"), anchor="w", justify="left")
            lab.grid(row=i, column=1, sticky="w", padx=(6, 0), pady=1)
            self.app.wrap_labels.append((lab, 260))
        for n in ([d["tender_note"]] if d.get("tender_note") else []) + \
                 ([d["region_note"]] if d.get("region_note") else []):
            self.add_note(n, "check")
        if d["missing"]:
            self.set_status("Some fields not found", AMBER, AMBER_T)


def resource(name):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


class App:
    def __init__(self, root):
        self.root = root
        self.filler = None
        self.wrap_labels = []
        self.preview_only = tk.BooleanVar(value=False)
        root.title("Enquiry Filler")
        try:                                       # window / taskbar icon
            root.iconbitmap(resource("icon.ico"))
        except Exception:
            try:
                self.icon = tk.PhotoImage(file=resource("icon.png"))
                root.iconphoto(True, self.icon)
            except Exception:
                pass
        root.geometry("560x760")
        root.minsize(480, 560)
        root.configure(bg=BG)
        root.attributes("-topmost", True)

        head = tk.Frame(root, bg=BG)
        head.pack(fill="x", padx=22, pady=(18, 8))
        tk.Label(head, text="Enquiry Filler", bg=BG, fg=INK, font=(FONT, 20, "bold")).pack(anchor="w")
        tk.Label(head, text="Drop in your Scope of Work PDFs. Each one opens as a filled-in enquiry in "
                            "Chrome for you to check and save.", bg=BG, fg=MUTED, font=(FONT, 9),
                 justify="left", wraplength=500, anchor="w").pack(anchor="w", pady=(2, 0))

        self.drop = tk.Canvas(root, height=120, bg=BG, highlightthickness=0, cursor="hand2")
        self.drop.pack(fill="x", padx=22, pady=(6, 8))
        self.drop.bind("<Configure>", lambda e: self.draw_drop(False))
        self.drop.bind("<Button-1>", self.browse)
        self.drop.drop_target_register(DND_FILES)
        self.drop.dnd_bind("<<Drop>>", self.on_drop)
        self.drop.dnd_bind("<<DropEnter>>", lambda e: self.draw_drop(True))
        self.drop.dnd_bind("<<DropLeave>>", lambda e: self.draw_drop(False))

        opts = tk.Frame(root, bg=BG)
        opts.pack(fill="x", padx=22)
        tk.Checkbutton(opts, text="Check only - show what was read, don't open Chrome",
                       variable=self.preview_only, bg=BG, activebackground=BG, fg=INK,
                       font=(FONT, 9), selectcolor=CARD, bd=0, highlightthickness=0).pack(side="left")
        clear = tk.Label(opts, text="Clear results", bg=BG, fg=BLUE, font=(FONT, 9, "underline"),
                         cursor="hand2")
        clear.pack(side="right")
        clear.bind("<Button-1>", lambda e: self.clear())

        legend = tk.Frame(root, bg=BG)
        legend.pack(fill="x", padx=22, pady=(10, 4))
        for kind, text in (("fix", "Needs fixing"), ("check", "Please check"), ("info", "For information")):
            fg = SEV[kind][0]
            tk.Label(legend, text="●", fg=fg, bg=BG, font=(FONT, 10)).pack(side="left")
            tk.Label(legend, text=text, fg=MUTED, bg=BG, font=(FONT, 8)).pack(side="left", padx=(2, 14))

        wrap = tk.Frame(root, bg=BG)
        wrap.pack(fill="both", expand=True, padx=(22, 10), pady=(4, 0))
        self.canvas = tk.Canvas(wrap, bg=BG, highlightthickness=0)
        sb = tk.Scrollbar(wrap, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.list_inner = tk.Frame(self.canvas, bg=BG)
        self.win = self.canvas.create_window((0, 0), window=self.list_inner, anchor="nw")
        self.list_inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", self.on_resize)
        root.bind_all("<MouseWheel>", lambda e: self.canvas.yview_scroll(int(-e.delta / 120), "units"))
        self.empty = tk.Label(self.list_inner, text="Results will appear here.", bg=BG, fg=MUTED,
                              font=(FONT, 10))
        self.empty.pack(pady=30)

        tk.Label(root, text="Nothing is ever saved by this program - you review and save each enquiry yourself.",
                 bg=BG, fg=MUTED, font=(FONT, 8), wraplength=500).pack(pady=8)

    # -- layout helpers
    def on_resize(self, e):
        self.canvas.itemconfigure(self.win, width=e.width)
        for lab, pad in self.wrap_labels:
            try:
                lab.configure(wraplength=max(120, e.width - pad))
            except tk.TclError:
                pass

    def draw_drop(self, hot):
        c = self.drop
        c.delete("all")
        w, h = c.winfo_width(), c.winfo_height()
        if w < 20:
            return
        rounded(c, 2, 2, w - 2, h - 2, 18, fill=BLUE_T if hot else CARD,
                outline=BLUE if hot else LINE, width=2)
        c.create_text(w / 2, h / 2 - 8, text="Drop Scope of Work PDFs here", fill=INK,
                      font=(FONT, 13, "bold"))
        c.create_text(w / 2, h / 2 + 18, text="or click to browse", fill=MUTED, font=(FONT, 9))

    def clear(self):
        for w in self.list_inner.winfo_children():
            w.destroy()
        self.wrap_labels = []
        self.empty = tk.Label(self.list_inner, text="Results will appear here.", bg=BG, fg=MUTED,
                              font=(FONT, 10))
        self.empty.pack(pady=30)

    # -- actions
    def browse(self, _e=None):
        files = filedialog.askopenfilenames(filetypes=[("PDF files", "*.pdf")])
        if files:
            self.handle(files)

    def on_drop(self, event):
        self.draw_drop(False)
        self.handle(self.root.tk.splitlist(event.data))

    def new_card(self, name):
        if self.empty is not None and self.empty.winfo_exists():
            self.empty.destroy()
            self.empty = None
        return Card(self, name)

    def handle(self, paths):
        for p in paths:
            name = p.replace("\\", "/").split("/")[-1]
            card = self.new_card(name)
            if not p.lower().endswith(".pdf"):
                card.set_status("Skipped", GREY, GREY_T)
                card.add_note("Not a PDF.", "info")
                continue
            try:
                d = extract.read_scope(p)
            except Exception as e:
                card.finish(False, [f"Could not read this PDF ({type(e).__name__})."])
                continue
            if self.preview_only.get():
                card.preview(d)
                continue
            if self.filler is None:
                self.filler = Filler()
            self.filler.submit(d, lambda ok, notes, c=card: self.root.after(0, c.finish, ok, notes))
        self.root.after(50, lambda: self.canvas.yview_moveto(1.0))


def main():
    try:                                   # crisp text on high-DPI screens
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    root = TkinterDnD.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
