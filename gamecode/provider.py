import json
import os
from pathlib import Path
import ssl
import subprocess
import sys
import tempfile
from urllib.error import HTTPError, URLError
from urllib.request import HTTPSHandler, HTTPRedirectHandler, Request, build_opener

import certifi

from .storage import GameCodeError

CONSOLE = "https://opencode.ai/console/api/v1/models"
ROUTER = "https://openrouter.ai/api/v1"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def request(url, token, payload=None, timeout=35):
    data = json.dumps(payload).encode() if payload is not None else None
    req = Request(url, data=data, headers={
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    })
    try:
        trust = ssl.create_default_context()
        trust.load_verify_locations(cafile=certifi.where())
        with build_opener(NoRedirect(), HTTPSHandler(context=trust)).open(req, timeout=timeout) as response:
            return json.loads(response.read(2_000_000))
    except HTTPError as exc:
        if exc.code in {401, 403}:
            raise GameCodeError("The service rejected the credential or its permissions.") from None
        raise GameCodeError("The inference service is unavailable.") from None
    except (URLError, TimeoutError, ValueError, OSError):
        raise GameCodeError("The inference service is unavailable.") from None


def validate_token(token):
    if not token or len(token) > 2048 or not token.isascii() or any(c.isspace() for c in token):
        raise GameCodeError("Enter a valid workspace credential.")


def free_chat_model(model):
    if not isinstance(model, dict) or model.get("type") != "chat":
        return False
    prices = model.get("cost", {})
    if not isinstance(prices, dict):
        return False
    text = prices.get("text", {})
    if not isinstance(text, dict):
        return False
    return all(isinstance(text.get(direction), dict) and text[direction].get("price") == 0
               for direction in ("input", "output"))


class LiveProvider:
    def __init__(self, backend=None):
        filename = "gamecode-engine.exe" if os.name == "nt" else "gamecode-engine"
        bundled = Path(sys.executable).parent / filename
        default = bundled if bundled.is_file() else Path("build") / filename
        self.backend = (backend or default).resolve()
        self.free_models = set()

    def verify(self, workspace, router=""):
        validate_token(workspace)
        result = request(CONSOLE, workspace)
        if not isinstance(result, dict) or not all(
            isinstance(provider, dict) and isinstance(provider.get("models"), dict)
            for provider in result.values()
        ):
            raise GameCodeError("The credential could not be verified.")
        models = result.get("opencode", {}).get("models", {})
        self.free_models = {name for name, model in models.items() if free_chat_model(model)}
        if router:
            validate_token(router)
            info = request(f"{ROUTER}/key", router)
            if not isinstance(info, dict) or not isinstance(info.get("data"), dict):
                raise GameCodeError("The reviewer credential could not be verified.")

    def complete(self, agent, system, payload, credentials, timeout=75):
        if agent.model.startswith("openrouter/"):
            key = credentials.get("router")
            if not key:
                raise GameCodeError("This reviewer needs a secondary credential.")
            result = request(f"{ROUTER}/chat/completions", key, {
                "model": agent.model.split("/", 1)[1],
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": payload}],
                "max_tokens": 3000,
            }, timeout=min(35, timeout))
            try:
                return result["choices"][0]["message"]["content"]
            except (KeyError, IndexError, TypeError):
                raise GameCodeError("The reviewer returned an invalid response.") from None

        if not self.backend.is_file():
            raise GameCodeError("The inference engine is missing. Launch the packaged build or build the engine.")
        if not credentials.get("workspace"):
            raise GameCodeError("Connect a workspace credential to use live inference.")
        if agent.model.split("/", 1)[1] not in self.free_models:
            raise GameCodeError("The assigned free model is unavailable for this workspace.")
        upstream_agent = "plan" if agent.read_only else "build"
        with tempfile.TemporaryDirectory(prefix="gamecode-engine-") as temporary:
            env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "PATH", "LANG", "TMPDIR", "TEMP", "TMP") if k in os.environ}
            env.update({k: temporary for k in (
                "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CACHE_HOME",
                "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME",
            )})
            env.update({
                "GAMECODE_SYSTEM_PROMPT": system,
                "GAMECODE_ENGINE_AGENT": upstream_agent,
                "OPENCODE_TEST_HOME": temporary,
                "OPENCODE_API_KEY": credentials.get("workspace", ""),
                "OPENCODE_DISABLE_PROJECT_CONFIG": "1",
                "OPENCODE_DISABLE_MODELS_FETCH": "1",
                "OPENCODE_DISABLE_DEFAULT_PLUGINS": "1",
                "OPENCODE_DISABLE_AUTOUPDATE": "1",
                "OPENCODE_DISABLE_AUTOCOMPACT": "1",
                "OPENCODE_DISABLE_LSP_DOWNLOAD": "1",
                "OPENCODE_DISABLE_EXTERNAL_SKILLS": "1",
                "OPENCODE_EXPERIMENTAL_OUTPUT_TOKEN_MAX": "3500",
                "OPENCODE_CONFIG_CONTENT": json.dumps({
                    "share": "disabled", "autoupdate": False, "snapshot": False, "permission": {"*": "deny"},
                    "enabled_providers": ["opencode"],
                }),
            })
            try:
                output = subprocess.run(
                    [str(self.backend), "run", "--format", "json", "--agent", upstream_agent, "--model", agent.model],
                    input=payload, cwd=temporary, env=env, encoding="utf-8", errors="replace",
                    timeout=timeout, capture_output=True, check=False,
                )
            except (OSError, subprocess.TimeoutExpired):
                raise GameCodeError("The inference engine did not complete the request.") from None
            fragments = []
            for line in output.stdout.splitlines():
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if isinstance(event, dict) and event.get("type") == "error":
                    raise GameCodeError("The selected agent could not complete live inference.")
                if isinstance(event, dict) and event.get("type") == "text":
                    part = event.get("part", {}).get("text")
                    if isinstance(part, str):
                        fragments.append(part)
            if output.returncode or not fragments:
                raise GameCodeError("The selected agent could not complete live inference.")
            return "\n".join(fragments)


class DemoProvider:
    def verify(self, workspace, router=""):
        if workspace != "gamecode-demo":
            raise GameCodeError("Demo credential rejected.")

    def complete(self, agent, system, payload, credentials, timeout=75):
        data = json.loads(payload)
        if agent.name == "unity":
            return json.dumps({"answer": "Review the component lifecycle and keep frame-time allocations near zero."})
        if agent.name == "documentation":
            return json.dumps({"answer": "Document the integration steps and their verification commands."})
        answer = f"{agent.label} reviewed the C++ and C# task."
        if data["history"]:
            answer += " I received the prior hand-off."
        if data.get("review"):
            answer += " Reviewer: " + data["review"]
        response = {"answer": answer}
        if agent.reviewer and not data.get("review"):
            response["review"] = True
        if not agent.read_only and "write demo.md" in data["request"].lower():
            response["file"] = {"path": "demo.md", "content": "# Implementation notes\n\nReview the game integration."}
        return json.dumps(response)
