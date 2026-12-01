import argparse
import json
from pathlib import Path
import sys

from .project import ProjectMCP
from .storage import GameCodeError, State, state_dir


def main():
    parser = argparse.ArgumentParser(prog="GameCode Project MCP")
    parser.add_argument("--workspace", required=True, type=Path)
    args = parser.parse_args()
    try:
        state = State(state_dir() / "live")
        state.require_license()
        root = args.workspace.resolve(strict=True)
        if not root.is_dir():
            raise GameCodeError("Select a project directory.")
        server = ProjectMCP(root, state.require_license)
        for packet in sys.stdin.buffer:
            if len(packet) > 65_536:
                print(json.dumps({"jsonrpc": "2.0", "id": None, "error": {
                    "code": -32600, "message": "Request exceeds the message limit",
                }}), flush=True)
                continue
            result = server.dispatch(packet)
            if result is not None:
                print(json.dumps(result), flush=True)
    except (GameCodeError, OSError) as exc:
        print(exc, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
