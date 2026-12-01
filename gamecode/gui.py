from queue import Empty, Queue
from sqlite3 import Error as DatabaseError
from threading import Event, Thread
import tkinter as tk
from tkinter import simpledialog, ttk

from cryptography.exceptions import InvalidTag

from .cli import file_preview
from .policy import NEXT, clean_text
from .storage import GameCodeError, LicenseExpired


def run_gui(game):
    window = tk.Tk()
    window.title("GameCode")
    window.geometry("850x600")
    window.minsize(620, 420)
    window.columnconfigure(0, weight=1)
    window.rowconfigure(1, weight=1)
    events = Queue()
    closed = Event()
    title = tk.StringVar()
    busy = False

    header = ttk.Frame(window, padding=(16, 12))
    header.grid(sticky="ew")
    header.columnconfigure(0, weight=1)
    ttk.Label(header, textvariable=title).grid(sticky="w")
    connect_button = ttk.Button(header, text="Connect workspace")
    connect_button.grid(row=0, column=1)

    transcript = tk.Text(window, wrap="word", padx=16, pady=12, state="disabled")
    transcript.grid(row=1, sticky="nsew", padx=16)
    composer = ttk.Frame(window, padding=(16, 12))
    composer.grid(row=2, sticky="ew")
    composer.columnconfigure(0, weight=1)
    entry = ttk.Entry(composer)
    entry.grid(sticky="ew", padx=(0, 8))
    send_button = ttk.Button(composer, text="Send")
    send_button.grid(row=0, column=1)

    def write(text):
        transcript.configure(state="normal")
        transcript.insert("end", text + "\n\n")
        transcript.see("end")
        transcript.configure(state="disabled")

    def refresh():
        agent = next(item for item in game.available() if item.name == game.active)
        title.set(f"{agent.label}  ·  Tab switches agents  ·  {len(game.available())} available")

    def lock(message):
        title.set("License expired")
        for widget in (entry, send_button, connect_button):
            widget.configure(state="disabled")
        write(message)

    def start(operation):
        nonlocal busy
        if busy:
            return
        busy = True
        for widget in (entry, send_button, connect_button):
            widget.configure(state="disabled")

        def work():
            try:
                events.put(("result", operation()))
            except LicenseExpired as exc:
                events.put(("expired", str(exc)))
            except GameCodeError as exc:
                events.put(("result", f"{exc}\n\n{NEXT}"))
            except (OSError, ValueError, DatabaseError, InvalidTag):
                events.put(("result", f"GameCode could not access local data.\n\n{NEXT}"))

        Thread(target=work, daemon=True).start()

    def approve(path, content):
        answer = Queue()
        events.put(("approve", (path, content, answer)))
        while not closed.is_set():
            try:
                return answer.get(timeout=0.25)
            except Empty:
                continue
        return False

    def poll():
        nonlocal busy
        try:
            while True:
                kind, data = events.get_nowait()
                if kind == "approve":
                    path, content, answer = data
                    try:
                        game.state.require_license()
                        preview = clean_text(file_preview(game.root, path, content))
                        dialog = tk.Toplevel(window)
                        dialog.title(f"Review {clean_text(path)}")
                        dialog.geometry("760x500")
                        diff = tk.Text(dialog, wrap="none")
                        diff.insert("1.0", preview)
                        diff.configure(state="disabled")
                        diff.pack(fill="both", expand=True)
                        dialog.protocol("WM_DELETE_WINDOW", dialog.destroy)
                        decision = tk.BooleanVar(value=False)

                        def accept():
                            decision.set(True)
                            dialog.destroy()

                        ttk.Button(dialog, text="Apply change", command=accept).pack(side="right")
                        ttk.Button(dialog, text="Decline", command=dialog.destroy).pack(side="right")
                        dialog.transient(window)
                        dialog.grab_set()
                        dialog.wait_window()
                        answer.put(decision.get())
                    except (GameCodeError, OSError):
                        answer.put(False)
                elif kind == "expired":
                    lock(data)
                    return
                else:
                    busy = False
                    for widget in (entry, send_button, connect_button):
                        widget.configure(state="normal")
                    refresh()
                    write(data)
                    entry.focus_set()
        except Empty:
            pass
        except LicenseExpired as exc:
            lock(str(exc))
            return
        window.after(80, poll)

    def send(event=None):
        task = entry.get().strip()
        if task and not busy:
            entry.delete(0, "end")
            write(f"You  ·  {clean_text(task)}")
            start(lambda: game.ask(task, approve))

    def switch(event):
        if not busy:
            try:
                game.switch()
                refresh()
            except LicenseExpired as exc:
                if str(entry["state"]) != "disabled":
                    lock(str(exc))
        return "break"

    def connect():
        key = simpledialog.askstring("Connect workspace", "Workspace credential", show="•", parent=window)
        if not key:
            return
        router = simpledialog.askstring(
            "Connect workspace", "Secondary reviewer credential (optional)", show="•", parent=window,
        ) or ""

        def activate():
            game.connect(key.strip(), router.strip())
            return "Workspace connected. Five additional agents are available."

        start(activate)

    def close():
        closed.set()
        window.destroy()

    def check_license():
        try:
            game.state.require_license()
        except LicenseExpired as exc:
            lock(str(exc))
            return
        window.after(5_000, check_license)

    connect_button.configure(command=connect)
    send_button.configure(command=send)
    entry.bind("<Return>", send)
    for widget in (entry, send_button, connect_button, transcript):
        widget.bind("<Tab>", switch)
    window.protocol("WM_DELETE_WINDOW", close)
    refresh()
    entry.focus_set()
    window.after(80, poll)
    window.after(5_000, check_license)
    window.mainloop()
    return 0
