import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
REVISION = "34ebe814ddd130a787455dda089facb23538ca20"
parser = argparse.ArgumentParser()
parser.add_argument("--checkout", type=Path, default=ROOT / "build/upstream")
parser.add_argument("--windows-cross", action="store_true")
args = parser.parse_args()
checkout = args.checkout.resolve()
bun = shutil.which("bun")
if not bun:
    raise SystemExit("Install Bun 1.3.9 before building the inference engine.")


def run(command, **kwargs):
    subprocess.run(command, check=True, **kwargs)


if not checkout.exists():
    checkout.parent.mkdir(parents=True, exist_ok=True)
    run(["git", "clone", "--depth", "1", "--branch", "v1.1.65",
         "https://github.com/anomalyco/opencode.git", str(checkout)])
revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=checkout, text=True).strip()
if revision != REVISION:
    raise SystemExit("Unexpected OpenCode revision.")
run(["git", "restore", "--", "packages/opencode/src/index.ts", "packages/opencode/src/agent/agent.ts",
     "packages/opencode/src/session/prompt.ts", "packages/opencode/src/storage/storage.ts",
     "packages/opencode/script/build.ts"], cwd=checkout)
run([sys.executable, str(ROOT / "packaging/patch_engine.py"), str(checkout)])
env = os.environ | {"HUSKY": "0", "OPENCODE_VERSION": "1.1.65"}
run([bun, "install", "--frozen-lockfile"], cwd=checkout, env=env)
engine = checkout / "packages/opencode"
if args.windows_cross:
    script = engine / "script/build.ts"
    source = script.read_text(encoding="utf-8").replace(
        "const targets = singleFlag", 'const targets = process.argv.includes("--windows-cross")'
        ' ? allTargets.filter((item) => item.os === "win32" && item.avx2 === false) : singleFlag',
    )
    script.write_text(source, encoding="utf-8")
    run([bun, "run", "script/build.ts", "--windows-cross", "--skip-install"], cwd=engine, env=env)
else:
    run([bun, "run", "script/build.ts", "--single", "--skip-install"], cwd=engine, env=env)
filename = "opencode.exe" if os.name == "nt" or args.windows_cross else "opencode"
binary, = (engine / "dist").glob(f"*/bin/{filename}")
output = ROOT / "build" / filename.replace("opencode", "gamecode-engine")
output.parent.mkdir(exist_ok=True)
shutil.copy2(binary, output)
if not args.windows_cross:
    run([str(output), "--version"])
