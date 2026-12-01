import argparse
from contextlib import contextmanager
from datetime import timezone
import difflib
from getpass import getpass
import os
from pathlib import Path
import sys
from sqlite3 import Error as DatabaseError

from cryptography.exceptions import InvalidTag

from .engine import GameCode
from .policy import NEXT, clean_text
from .provider import DemoProvider, LiveProvider
from .storage import GameCodeError, LicenseExpired, State, state_dir


@contextmanager
def terminal_reader():
    if os.name == "nt":
        import msvcrt

        def read():
            char = msvcrt.getwch()
            if char in {"\x00", "\xe0"}:
                msvcrt.getwch()
                return ""
            return char

        yield read
        return

    import termios
    import tty

    descriptor = sys.stdin.fileno()
    original = termios.tcgetattr(descriptor)
    try:
        tty.setcbreak(descriptor)
        yield lambda: sys.stdin.read(1)
    finally:
        termios.tcsetattr(descriptor, termios.TCSADRAIN, original)


def task_input(game):
    prefix = lambda: f"[{game.active}] > "
    if not sys.stdin.isatty():
        return input(prefix())
    buffer = []
    print(prefix(), end="", flush=True)
    with terminal_reader() as read:
        while True:
            char = read()
            if char in {"\r", "\n"}:
                print()
                return "".join(buffer)
            if char in {"\x04", "\x1a"}:
                raise EOFError
            if char == "\x03":
                raise KeyboardInterrupt
            if char == "\t":
                try:
                    agent = game.switch()
                    print(f"\n{agent.label}", flush=True)
                except LicenseExpired:
                    print()
                    raise
                print(prefix() + "".join(buffer), end="", flush=True)
            elif char in {"\x08", "\x7f"} and buffer:
                buffer.pop()
                print("\b \b", end="", flush=True)
            elif char.isprintable() and len(buffer) < 12_000:
                buffer.append(char)
                print(char, end="", flush=True)


def file_preview(root, path, content):
    target = root / path
    original = []
    if target.is_file():
        with target.open("rb") as handle:
            original = handle.read(32_000).decode("utf-8", errors="replace").splitlines()
    preview = "\n".join(difflib.unified_diff(
        original, content.splitlines(), fromfile=f"current/{path}", tofile=f"proposed/{path}", lineterm="",
    ))
    return preview or "The proposal has the same visible lines. Applying it may change file formatting or create an empty file."


def confirm(root, path, content):
    print(clean_text(file_preview(root, path, content)))
    return sys.stdin.isatty() and input(f"Apply the proposed change to {clean_text(path)}? [y/N] ").strip().lower() == "y"


def run_terminal(game):
    expiry = game.expires().astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    print("\n  GameCode")
    print("  " + "  ·  ".join(agent.label for agent in game.available()))
    print(f"  Tab switches agents. Ctrl+C exits. License ends {expiry}.\n")
    while True:
        try:
            game.state.require_license()
            line = task_input(game)
            if line.strip():
                print(game.ask(line, lambda path, text: confirm(game.root, path, text)), end="\n\n")
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        except LicenseExpired:
            raise
        except GameCodeError as exc:
            print(f"{exc}\n\n{NEXT}\n")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="GameCode")
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--engine", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--activate", action="store_true", help="connect a workspace credential")
    parser.add_argument("--gui", action="store_true", help="open the graphical client")
    parser.add_argument("--demo", action="store_true", help="use isolated offline demonstration data")
    args = parser.parse_args(argv)
    try:
        state = State(state_dir() / ("demo" if args.demo else "live"))
        state.require_license()
        provider = DemoProvider() if args.demo else LiveProvider(args.engine)
        game = GameCode(args.workspace, state, provider)
        if args.activate:
            key = getpass("Workspace credential (Enter to skip): ").strip()
            if not key:
                print("Build and Plan are available.")
                return 0
            router = "" if args.demo else getpass("Optional reviewer credential (Enter to skip): ").strip()
            game.connect(key, router)
            print("Workspace connected. Five additional agents are available.")
            return 0
        try:
            game.restore_connection()
        except LicenseExpired:
            raise
        except GameCodeError:
            print("Credential verification failed. Build and Plan are available.", file=sys.stderr)
        if args.gui:
            from .gui import run_gui
            return run_gui(game)
        return run_terminal(game)
    except GameCodeError as exc:
        print(exc, file=sys.stderr)
        return 2
    except (OSError, ValueError, DatabaseError, InvalidTag) as exc:
        print(f"GameCode could not access local data ({type(exc).__name__}).", file=sys.stderr)
        return 2
    except (EOFError, KeyboardInterrupt):
        return 0
