import base64
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import secrets
import sqlite3
import stat
import sys
import tempfile
import time

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ASSETS = Path(__file__).with_name("assets")
LICENSE_SECONDS = 48 * 60 * 60


class GameCodeError(Exception):
    pass


class LicenseExpired(GameCodeError):
    pass


def state_dir():
    if sys.platform == "win32":
        return Path(os.environ["LOCALAPPDATA"]) / "GameCode"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "GameCode"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "gamecode"


def seal(key, data, context):
    nonce = secrets.token_bytes(12)
    return nonce + AESGCM(key).encrypt(nonce, data, context)


def unseal(key, data, context):
    return AESGCM(key).decrypt(data[:12], data[12:], context)


def atomic_write(path, data, *, preserve_mode=False):
    descriptor, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            if preserve_mode and path.exists():
                os.chmod(name, stat.S_IMODE(path.stat().st_mode))
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


class State:
    def __init__(self, directory, clock=time.time, duration=LICENSE_SECONDS):
        self.directory = directory
        self.clock = clock
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.database = directory / "state.sqlite"
        with self.transaction() as db:
            db.execute("CREATE TABLE IF NOT EXISTS records (id TEXT PRIMARY KEY, data BLOB NOT NULL)")
            path = directory / "local.key"
            if not path.exists():
                if db.execute("SELECT 1 FROM records LIMIT 1").fetchone():
                    raise GameCodeError("The local encryption key is missing.")
                atomic_write(path, secrets.token_bytes(32))
            self.key = path.read_bytes()
            if self._read(db, "license") is None:
                now = int(clock())
                self._write(db, "license", {"expires": now + duration, "seen": now})

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self.database, timeout=15)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def _read(self, db, name):
        row = db.execute("SELECT data FROM records WHERE id = ?", (name,)).fetchone()
        return json.loads(unseal(self.key, row[0], name.encode())) if row else None

    def _write(self, db, name, value):
        data = seal(self.key, json.dumps(value).encode(), name.encode())
        db.execute("INSERT OR REPLACE INTO records VALUES (?, ?)", (name, data))

    def _require_license(self, db):
        license_data = self._read(db, "license")
        now = int(self.clock())
        if now < license_data["seen"] or now >= license_data["expires"]:
            raise LicenseExpired("GameCode license expired or the system clock moved backwards.")
        if now > license_data["seen"]:
            license_data["seen"] = now
            self._write(db, "license", license_data)
        return license_data["expires"]

    def require_license(self):
        with self.transaction() as db:
            return self._require_license(db)

    def credentials(self, value=None):
        with self.transaction() as db:
            self._require_license(db)
            if value is not None:
                self._write(db, "credentials", value)
            return self._read(db, "credentials") or {}

    def handoff(self, session, content=None, *, previous=None, commit=None):
        path = self.directory / f"handoff-{session}.md"
        context = f"handoff:{session}".encode()
        header = "# GameCode hand-off\n\n```aes256gcm\n"
        with self.transaction() as db:
            self._require_license(db)
            current = ""
            if path.exists():
                envelope = path.read_text(encoding="utf-8").removeprefix(header).splitlines()[0]
                current = unseal(self.key, base64.b64decode(envelope, validate=True), context).decode()
            if content is None:
                return current
            if current != previous:
                raise GameCodeError("The hand-off changed in another window. Retry the task.")
            envelope = base64.b64encode(seal(self.key, content.encode(), context)).decode()
            if commit is not None:
                commit()
            atomic_write(path, f"{header}{envelope}\n```\n".encode())
            return content


def role_prompt(name):
    return unseal(
        (ASSETS / "prompts.key").read_bytes(),
        (ASSETS / f"{name}.enc").read_bytes(),
        f"prompt:{name}".encode(),
    ).decode()
