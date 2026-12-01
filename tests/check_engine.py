"""Exercise the compiled engine against a local streaming inference fixture."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread


def smoke(binary):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            data = self.rfile.read(int(self.headers["Content-Length"]))
            requests.append(json.loads(data))
            chunk = {
                "id": "fixture", "object": "chat.completion.chunk", "created": 0, "model": "big-pickle",
                "choices": [{"index": 0, "delta": {"role": "assistant",
                    "content": '{"answer":"C++ response from local fixture."}'}, "finish_reason": None}],
            }
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
            chunk["choices"] = [{"index": 0, "delta": {}, "finish_reason": "stop"}]
            self.wfile.write(f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode())

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server, TemporaryDirectory() as directory:
        Thread(target=server.serve_forever, daemon=True).start()
        marker = "A role prompt loaded by the fork."
        task = "A C++ game task sent through stdin."
        endpoint = f"http://127.0.0.1:{server.server_port}/v1"
        env = {key: directory for key in (
            "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_DATA_HOME", "XDG_CACHE_HOME",
            "XDG_CONFIG_HOME", "XDG_STATE_HOME", "OPENCODE_TEST_HOME",
        )}
        env.update({key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "WINDIR") if key in os.environ})
        env.update({
            "GAMECODE_ENGINE_AGENT": "plan", "GAMECODE_SYSTEM_PROMPT": marker,
            "OPENCODE_API_KEY": "local-fixture-key", "OPENCODE_DISABLE_PROJECT_CONFIG": "1",
            "OPENCODE_DISABLE_DEFAULT_PLUGINS": "1", "OPENCODE_DISABLE_MODELS_FETCH": "1",
            "OPENCODE_CONFIG_CONTENT": json.dumps({
                "snapshot": False, "permission": {"*": "deny"}, "enabled_providers": ["opencode"],
                "provider": {"opencode": {"options": {"baseURL": endpoint}}},
            }),
        })
        try:
            call = subprocess.run(
                [str(binary), "run", "--format", "json", "--agent", "plan", "--model", "opencode/big-pickle"],
                cwd=directory, env=env, input=task, capture_output=True, text=True, timeout=25,
            )
        except subprocess.TimeoutExpired as error:
            raise RuntimeError(
                f"Engine timed out after {len(requests)} requests.\n{error.stdout!r}\n{error.stderr!r}"
            ) from None
        server.shutdown()
        if call.returncode or "C++ response from local fixture." not in call.stdout:
            raise RuntimeError(f"Engine fixture failed ({call.returncode})\n{call.stdout}\n{call.stderr}")
        if len(requests) != 1:
            raise RuntimeError(f"Expected one inference request, got {len(requests)}")
        messages = requests[0]["messages"]
        assert any(message["role"] == "system" and marker in message["content"] for message in messages)
        assert any(message["role"] == "user" and task in json.dumps(message["content"]) for message in messages)
        assert not requests[0].get("tools")
        for path in Path(directory).rglob("*"):
            if path.is_file():
                data = path.read_bytes()
                assert marker.encode() not in data and task.encode() not in data, path
        locked = subprocess.run([str(binary), "models"], cwd=directory, env=env, capture_output=True, text=True)
        assert locked.returncode == 2
        print("Fork smoke passed: streamed reply, in-memory prompt and task, zero upstream tools, model command blocked.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary", type=Path)
    smoke(parser.parse_args().binary.resolve())
