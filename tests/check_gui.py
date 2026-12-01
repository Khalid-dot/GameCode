"""Exercise Tab through Tk's event dispatch on a desktop session."""
from pathlib import Path
from tempfile import TemporaryDirectory
import tkinter as tk
from tkinter import ttk
from unittest.mock import patch

from gamecode.engine import GameCode
from gamecode.gui import run_gui
from gamecode.provider import DemoProvider
from gamecode.storage import State


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


def main():
    with TemporaryDirectory() as directory:
        root = Path(directory)
        game = GameCode(root, State(root / "state"), DemoProvider())
        game.connect("gamecode-demo")
        window = tk.Tk()
        errors = []

        def check():
            try:
                widgets = tuple(descendants(window))
                entry = next(widget for widget in widgets if isinstance(widget, ttk.Entry))
                header = next(widget for widget in widgets if isinstance(widget, ttk.Label))
                entry.insert(0, "Draft Unity task")
                entry.focus_force()
                window.update()
                for agent in ("Plan", "Agent1 · Architecture", "Agent2 · Unity"):
                    entry.event_generate("<KeyPress-Tab>")
                    assert header.cget("text").startswith(f"{agent}  ·"), header.cget("text")
                    assert window.focus_get() == entry
                    assert entry.get() == "Draft Unity task"
            except Exception as exc:
                errors.append(exc)
            finally:
                window.destroy()

        window.after(300, check)
        with patch("gamecode.gui.tk.Tk", return_value=window):
            run_gui(game)
        if errors:
            raise errors[0]
        print("Tab switched Build → Plan → Agent1 → Agent2 and preserved the draft and focus.")


if __name__ == "__main__":
    main()
