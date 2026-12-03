"""Enquiry Filler - drop Scope of Work PDFs in, get filled-in (unsaved) enquiry tabs in Chrome."""
import threading
import tkinter as tk
from tkinter import filedialog, scrolledtext

from tkinterdnd2 import DND_FILES, TkinterDnD

import extract
from filler import Filler

filler = None


def main():
    root = TkinterDnD.Tk()
    root.title("Enquiry Filler")
    root.geometry("460x420")
    root.attributes("-topmost", True)

    preview = tk.BooleanVar(value=False)
    drop = tk.Label(root, text="Drop Scope of Work PDFs here\n(or click to browse)",
                    bg="#e8f0fe", fg="#1a3c7a", relief="groove", bd=3,
                    font=("Segoe UI", 13), height=5, cursor="hand2")
    drop.pack(fill="x", padx=12, pady=12)
    tk.Checkbutton(root, text="Check only - show what was read, don't open Chrome",
                   variable=preview).pack(anchor="w", padx=12)
    log = scrolledtext.ScrolledText(root, height=14, font=("Consolas", 9), state="disabled")
    log.pack(fill="both", expand=True, padx=12, pady=8)

    def say(msg):
        def w():
            log.configure(state="normal")
            log.insert("end", msg + "\n")
            log.see("end")
            log.configure(state="disabled")
        root.after(0, w)

    def handle(paths):
        global filler
        for p in paths:
            name = p.replace("\\", "/").split("/")[-1]
            if not p.lower().endswith(".pdf"):
                say(f"Skipped {name} (not a PDF)")
                continue
            try:
                d = extract.read_scope(p)
            except Exception as e:
                say(f"{name}: could not read this PDF ({type(e).__name__})")
                continue
            if preview.get():
                say(f"--- {name}")
                for k in ("title", "site_name", "address", "postcode", "contact", "email",
                          "phone", "tender_date", "tender_text"):
                    say(f"  {k}: {d.get(k, '')}")
                if d["missing"]:
                    say("  NOT FOUND: " + ", ".join(d["missing"]))
                continue
            if filler is None:
                filler = Filler()
            say(f"{name}: opening enquiry...")
            filler.submit(d, lambda ok, notes, n=name: (
                say(f"{n}: " + ("filled in - please review and save." if ok else "FAILED")),
                [say("   ! " + x) for x in notes]))

    def on_drop(event):
        handle(root.tk.splitlist(event.data))

    def browse(_e=None):
        files = filedialog.askopenfilenames(filetypes=[("PDF files", "*.pdf")])
        if files:
            handle(files)

    drop.drop_target_register(DND_FILES)
    drop.dnd_bind("<<Drop>>", on_drop)
    drop.bind("<Button-1>", browse)
    say("Ready. First time on this PC: sign in to the system in the Chrome window that opens.")
    say("The program never saves - you review and save each enquiry yourself.")
    root.mainloop()


if __name__ == "__main__":
    main()
