import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
DIST = ROOT / "dist"
PACKAGING = ROOT / "packaging"
ASSETS = ROOT / "gamecode/assets"
DIST.mkdir(exist_ok=True)


def run(*args):
    env = os.environ.copy()
    env.setdefault("PYINSTALLER_CONFIG_DIR", str(BUILD / "pyinstaller-cache"))
    env.setdefault("COPYFILE_DISABLE", "1")
    subprocess.run(args, cwd=ROOT, env=env, check=True)


run(sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir", "--name", "GameCode",
    "--paths", str(ROOT), "--specpath", str(BUILD), "--workpath", str(BUILD / "pyinstaller"),
    "--add-data", f"{ASSETS}{';' if os.name == 'nt' else ':'}gamecode/assets",
    str(PACKAGING / "launch.py"))
app = DIST / "GameCode"
engine = "gamecode-engine.exe" if os.name == "nt" else "gamecode-engine"
shutil.copy2(BUILD / engine, app / engine)
for path in (ROOT / "README.md", PACKAGING / "ASSESSMENT-LICENSE.txt", *ASSETS.glob("*.LICENSE")):
    shutil.copy2(path, app / path.name)

if os.name == "nt":
    makensis = shutil.which("makensis") or Path(r"C:\Program Files (x86)\NSIS\makensis.exe")
    run(str(makensis), f"/DSTAGE={app}", f"/DOUTPUT={DIST / 'GameCode-Setup.exe'}", str(PACKAGING / "installer.nsi"))
elif sys.platform == "darwin":
    launcher = app / "GameCode.app/Contents"
    (launcher / "MacOS").mkdir(parents=True)
    shutil.copy2(PACKAGING / "mac-launch", launcher / "MacOS/GameCodeDesktop")
    shutil.copy2(PACKAGING / "Info.plist", launcher / "Info.plist")
    shutil.copy2(PACKAGING / "Uninstall GameCode.command", app)
    run("pkgbuild", "--root", str(app), "--identifier", "com.gamecode.assessment",
        "--version", "0.1.0", "--install-location", "/Applications/GameCode",
        str(DIST / "GameCode-macOS.pkg"))
