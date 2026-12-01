import json
import os
from pathlib import Path
import shutil
import subprocess

from .policy import READABLE, workspace_path
from .storage import GameCodeError

TOOLS = [
    {"name": "inventory", "description": "List up to 150 C++/C#/Markdown project files.",
     "inputSchema": {"type": "object", "additionalProperties": False}},
    {"name": "read", "description": "Read one C++/C#/Markdown project file.",
     "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}},
                     "required": ["path"], "additionalProperties": False}},
    {"name": "tracked", "description": "Run the fixed Git tracked-file inspection command.",
     "inputSchema": {"type": "object", "additionalProperties": False}},
]


class ProjectMCP:
    def __init__(self, root, require_license):
        self.root = root
        self.require_license = require_license

    def dispatch(self, message):
        self.require_license()
        result = {"jsonrpc": "2.0", "id": None}
        try:
            request = json.loads(message)
        except (ValueError, UnicodeError):
            return result | {"error": {"code": -32700, "message": "Invalid JSON"}}
        if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
            return result | {"error": {"code": -32600, "message": "Invalid request"}}
        if "id" not in request:
            return None
        method = request.get("method")
        result["id"] = request["id"]
        try:
            if method == "initialize":
                value = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}},
                         "serverInfo": {"name": "gamecode-project", "version": "0.1.0"}}
            elif method == "ping":
                value = {}
            elif method == "tools/list":
                value = {"tools": TOOLS}
            elif method == "tools/call":
                params = request["params"]
                text = self.call(params["name"], params["arguments"])
                value = {"content": [{"type": "text", "text": text}]}
            else:
                return result | {"error": {"code": -32601, "message": "Unknown method"}}
        except (KeyError, TypeError, GameCodeError, OSError, UnicodeError):
            return result | {"error": {"code": -32602, "message": "Project tool rejected the request"}}
        return result | {"result": value}

    def call(self, name, args):
        self.require_license()
        if name == "read" and isinstance(args, dict) and set(args) == {"path"}:
            path = workspace_path(self.root, args["path"], READABLE)
            if not path.is_file():
                raise GameCodeError("Choose an existing project file.")
            with path.open("rb") as handle:
                data = handle.read(24_001)
            if len(data) > 24_000:
                raise GameCodeError("The project file exceeds the read limit.")
            return data.decode()
        if args != {}:
            raise GameCodeError("Invalid arguments.")
        if name == "inventory":
            files = []
            for index, (directory, dirs, names) in enumerate(os.walk(self.root, followlinks=False)):
                dirs[:] = sorted(d for d in dirs if not d.startswith(".") and
                                 d.lower() not in {"library", "intermediate", "binaries", "node_modules", "build"})
                for filename in sorted(names):
                    path = Path(directory) / filename
                    if path.suffix.lower() in READABLE and not path.is_symlink() and not filename.startswith("."):
                        files.append(path.relative_to(self.root).as_posix())
                    if len(files) >= 150:
                        return "\n".join(files)
                if index >= 1000:
                    break
            return "\n".join(files)
        if name == "tracked":
            git = shutil.which("git")
            if not git:
                return "Git is unavailable."
            env = {key: os.environ[key] for key in ("PATH", "SystemRoot", "WINDIR") if key in os.environ}
            env.update({"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_OPTIONAL_LOCKS": "0"})
            try:
                result = subprocess.run(
                    [git, "-c", "core.fsmonitor=false", "ls-files", "-z", "--", "*.cs", "*.cpp", "*.h", "*.md"],
                    cwd=self.root, env=env, capture_output=True, timeout=5, check=False,
                )
            except (OSError, subprocess.TimeoutExpired):
                return "Git inspection unavailable."
            return result.stdout[:12_000].decode("utf-8", errors="replace").replace("\0", "\n") if not result.returncode else "Git inspection unavailable."
        raise GameCodeError("Unknown project tool.")
