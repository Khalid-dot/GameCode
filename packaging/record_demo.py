"""Record the offline terminal scenario into a short GIF replay."""
import argparse
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import textwrap
import time

from PIL import Image, ImageDraw, ImageFont
import pexpect

from gamecode.storage import State, state_dir

ROOT = Path(__file__).resolve().parents[1]


def record(binary=None):
    with TemporaryDirectory(prefix="gamecode-demo-") as temporary:
        home = Path(temporary)
        project = home / "project"
        project.mkdir()
        env = os.environ | {
            "HOME": str(home), "XDG_DATA_HOME": str(home / "data"), "PYTHONUTF8": "1",
            "LOCALAPPDATA": str(home / "data"),
        }

        def open_cli(*flags, alternate_home=None):
            settings = env
            if alternate_home:
                settings = env | {
                    "HOME": str(alternate_home), "XDG_DATA_HOME": str(alternate_home / "data"),
                    "LOCALAPPDATA": str(alternate_home / "data"),
                }
            command = [str(binary.resolve())] if binary else [sys.executable, "-m", "gamecode"]
            child = pexpect.spawn(
                command[0], [*command[1:], "--demo", "--workspace", str(project), *flags],
                cwd=str(ROOT), env=settings, encoding="utf-8", timeout=25 if binary else 6, dimensions=(35, 110),
            )
            child.delaybeforesend = 0.04
            return child

        def activate(value):
            with open_cli("--activate") as child:
                child.expect_exact("Workspace credential (Enter to skip): ")
                child.sendline(value)
                child.expect(pexpect.EOF)
                return child.before.strip()

        failed = activate("invalid")
        assert "Demo credential rejected." in failed
        with open_cli() as child:
            child.expect_exact("[build] > ")
            locked = child.before.strip()
            assert "Build  ·  Plan" in locked
            child.sendcontrol("c")

        activation = activate("gamecode-demo")
        assert "Five additional agents" in activation
        with open_cli() as child:
            child.expect_exact("[build] > ")
            roster = child.before.strip()
            assert "Agent5" in roster
            child.sendline("Write demo.md for the Unity game implementation.")
            child.expect_exact("[y/N]")
            proposal = child.before.strip()
            child.sendline("y")
            child.expect_exact("[build] > ")
            written = child.before.strip()
            assert "Wrote demo.md." in written
            assert (project / "demo.md").exists()
            child.send("\t")
            child.expect_exact("[plan] > ")
            plan = child.before.strip()
            child.send("\t")
            child.expect_exact("[agent1] > ")
            architecture = child.before.strip()
            child.sendline("Continue.")
            child.expect_exact("[agent1] > ")
            handoff = child.before.strip()
            assert "I received the prior hand-off." in handoff
            child.sendline("What's the weather today?")
            child.expect_exact("[agent1] > ")
            refusal = child.before.strip()
            assert "GameCode handles C++ and C# game-development tasks." in refusal
            child.sendline("/models")
            child.expect_exact("[agent1] > ")
            switch_lock = child.before.strip()
            assert "slash commands are disabled" in switch_lock
            child.sendcontrol("c")

        expired_home = home / "expired"
        from unittest.mock import patch

        with patch.dict(os.environ, env | {
            "HOME": str(expired_home), "XDG_DATA_HOME": str(expired_home / "data"),
            "LOCALAPPDATA": str(expired_home / "data"),
        }):
            State(state_dir() / "demo", lambda: time.time() - 172_805)
        with open_cli(alternate_home=expired_home) as child:
            child.expect(pexpect.EOF)
            expired = child.before.strip()
            assert "GameCode license expired" in expired

    return [
        ("01   Credential gate", [
            "$ gamecode --demo --activate", "Workspace credential (Enter to skip):", failed, "",
            "$ gamecode --demo", locked, "[build] >",
        ]),
        ("02   Markdown output", [
            "$ gamecode --demo --activate", activation, "", "$ gamecode --demo", roster, "",
            "[build] > " + proposal, written,
        ]),
        ("03   Agent switch and hand-off", [
            "[build] >  [Tab]", plan, "[plan] >  [Tab]", architecture, "",
            "[agent1] > " + handoff,
        ]),
        ("04   Scope and model lock", ["[agent1] > " + refusal, "", "[agent1] > " + switch_lock]),
        ("05   Expired license", ["$ gamecode --demo", expired]),
    ]


def render(sections, output, font_path):
    font = ImageFont.truetype(str(font_path), 18)
    heading = ImageFont.truetype(str(font_path), 35)
    small = ImageFont.truetype(str(font_path), 15)
    frames = []
    for title, blocks in sections:
        frame = Image.new("RGB", (1120, 752), "#0e1620")
        draw = ImageDraw.Draw(frame)
        draw.text((44, 27), "GameCode", font=heading, fill="#e8f1f7")
        draw.text((46, 79), title, font=font, fill="#79d6c7")
        draw.rounded_rectangle((38, 114, 1082, 694), radius=14, fill="#131e2c", outline="#34465b")
        y = 135
        for block in blocks:
            for line in block.replace("\r", "").split("\n"):
                for row in textwrap.wrap(line, 90, replace_whitespace=False, drop_whitespace=False) or [""]:
                    color = "#8ed8cd" if row.startswith(("$", "[")) else "#d6e2ed"
                    draw.text((58, y), row, font=font, fill=color)
                    y += 21
        if y > 694:
            raise RuntimeError(f"Frame overflows: {title}")
        draw.text((46, 713), "Captured terminal output · Offline assessment fixture", font=small, fill="#95a8bc")
        frames.append(frame)
    output.parent.mkdir(parents=True, exist_ok=True)
    frames[0].save(output, save_all=True, append_images=frames[1:], duration=[4500, 6500, 5500, 5500, 3500], loop=0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path, help="exercise a packaged GameCode executable")
    parser.add_argument("--font", type=Path, default=Path("/System/Library/Fonts/Menlo.ttc"))
    parser.add_argument("--output", type=Path, default=ROOT / "dist/GameCode-Demo.gif")
    options = parser.parse_args()
    render(record(options.binary), options.output, options.font)
