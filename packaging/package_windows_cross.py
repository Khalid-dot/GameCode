import argparse
import os
from pathlib import Path
import shutil
import subprocess
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
DIST = ROOT / "dist"
ASSETS = ROOT / "gamecode/assets"
parser = argparse.ArgumentParser()
parser.add_argument("--makensis", required=True, type=Path)
parser.add_argument("--nsis-dir", type=Path)
args = parser.parse_args()
downloads = BUILD / "windows-downloads"
app = BUILD / "windows-stage"
app.mkdir(exist_ok=True)
DIST.mkdir(exist_ok=True)
with ZipFile(downloads / "python.zip") as archive:
    archive.extractall(app)
(app / "python312._pth").write_text("python312.zip\n.\npackages\n", encoding="ascii")
packages = app / "packages"
packages.mkdir(exist_ok=True)
wheels = sorted(downloads.glob("*.whl"))
if {wheel.name.split("-", 1)[0] for wheel in wheels} != {"certifi", "cffi", "cryptography", "pycparser"}:
    raise SystemExit("The Windows dependency wheels are missing or unexpected.")
for wheel in wheels:
    with ZipFile(wheel) as archive:
        archive.extractall(packages)
shutil.copytree(ROOT / "gamecode", app / "gamecode", dirs_exist_ok=True,
                ignore=shutil.ignore_patterns("__pycache__"))
for path in (ROOT / "README.md", ROOT / "packaging/ASSESSMENT-LICENSE.txt",
             BUILD / "gamecode-engine.exe", *ASSETS.glob("*.LICENSE")):
    shutil.copy2(path, app / path.name)
env = os.environ.copy()
if args.nsis_dir:
    env["NSISDIR"] = str(args.nsis_dir.resolve())
subprocess.run([
    str(args.makensis.resolve()), "-DEMBEDDED_PYTHON", f"-DSTAGE={app}",
    f"-DOUTPUT={DIST / 'GameCode-Setup.exe'}", str(ROOT / "packaging/installer.nsi"),
], env=env, check=True)
