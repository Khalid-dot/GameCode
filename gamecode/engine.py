from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import json
import os
import re

from .catalog import AGENTS, REVIEWERS
from .policy import (
    CODE, DOCUMENTS, NEXT, check_request, clean_text, markdown, parse_response, workspace_path,
)
from .project import ProjectMCP
from .storage import ASSETS, GameCodeError, atomic_write, role_prompt


class GameCode:
    def __init__(self, root, state, provider):
        self.root = root.resolve(strict=True)
        if not self.root.is_dir():
            raise GameCodeError("Select a project directory.")
        self.state = state
        self.provider = provider
        self.active = "build"
        self.connected = False
        canonical = os.path.normcase(str(self.root)).encode()
        self.session = hashlib.sha256(canonical).hexdigest()[:24]
        self.project = ProjectMCP(self.root, state.require_license)

    def connect(self, workspace, router=""):
        self.state.require_license()
        self.provider.verify(workspace, router)
        self.state.credentials({"workspace": workspace, "router": router})
        self.connected = True

    def restore_connection(self):
        credentials = self.state.credentials()
        if key := credentials.get("workspace"):
            self.provider.verify(key)
            self.connected = True

    def available(self):
        self.state.require_license()
        return tuple(AGENTS.values()) if self.connected else (AGENTS["build"], AGENTS["plan"])

    def switch(self):
        agents = self.available()
        names = [agent.name for agent in agents]
        self.active = names[(names.index(self.active) + 1) % len(names)] if self.active in names else names[0]
        return AGENTS[self.active]

    def expires(self):
        return datetime.fromtimestamp(self.state.require_license(), timezone.utc).astimezone()

    def _invoke(self, agent, data, credentials, allowed):
        deadline = self.state.require_license()
        prompt = role_prompt(agent.name)
        try:
            raw = self.provider.complete(
                agent, prompt, json.dumps(data, ensure_ascii=False), credentials,
                timeout=min(75, max(1, deadline - self.state.clock())),
            )
            self.state.require_license()
            result = parse_response(raw, allowed)
            secrets = (*credentials.values(), *prompt.splitlines())
            result["answer"] = clean_text(result["answer"], secrets)
            if "file" in result:
                file = result["file"]
                if not isinstance(file, dict) or set(file) != {"path", "content"}:
                    raise GameCodeError("The agent returned an invalid file proposal.")
                if not isinstance(file["content"], str) or clean_text(file["content"], secrets) != file["content"]:
                    raise GameCodeError("The agent proposed content that needs redaction.")
            return result
        finally:
            del prompt

    def ask(self, request, approve=lambda path, content: False):
        self.state.require_license()
        credentials = self.state.credentials() if self.connected else {}
        agent = next((item for item in self.available() if item.name == self.active), AGENTS["build"])
        request = request.strip()
        if request.startswith(("/", "@")):
            raise GameCodeError("Use Tab to switch agents. Agent mentions and slash commands are disabled.")
        history = self.state.handoff(self.session)
        check_request(request, bool(history))
        data = {"request": request, "history": history[-18_000:]}
        if re.search(r"\b(?:unity|csharp|c#|\.cs)\b|c#(?!\w)", request, re.I):
            data["skill_reference"] = (ASSETS / "csharp-expert.md").read_text(encoding="utf-8")
        listing = self.project.dispatch(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}))
        data["project_tools"] = listing["result"]["tools"]
        allowed = {"answer", "tool"}
        if agent.reviewer:
            allowed.add("review")
        if not agent.read_only:
            allowed.add("file")
        result = self._invoke(agent, data, credentials, allowed)
        if "tool" in result:
            tool = result["tool"]
            if not isinstance(tool, dict) or set(tool) != {"name", "arguments"}:
                raise GameCodeError("The agent returned an invalid tool request.")
            reply = self.project.dispatch(json.dumps({
                "jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": tool,
            }))
            data["tool_result"] = reply.get("result", reply.get("error"))
            allowed.remove("tool")
            result = self._invoke(agent, data, credentials, allowed)
        if result.get("review"):
            reviewer = REVIEWERS[agent.reviewer]
            if reviewer.model.startswith("openrouter/") and not credentials.get("router"):
                reviewer = replace(reviewer, model="opencode/big-pickle")
            review_data = {key: value for key, value in data.items() if key != "project_tools"}
            review_data["draft"] = result["answer"]
            data["review"] = self._invoke(reviewer, review_data, credentials, {"answer"})["answer"]
            result = self._invoke(agent, data, credentials, allowed - {"review", "tool"})

        answer = result["answer"].removesuffix(NEXT).rstrip()
        commit = None
        if "file" in result:
            outcome, commit = self._prepare_write(result["file"], approve)
            answer += outcome
        handoff = f"## {agent.label}\n\n### Task\n\n{clean_text(request, credentials.values())}\n\n### Outcome\n\n{answer}\n\n"
        self.state.handoff(self.session, (history + handoff)[-24_000:], previous=history, commit=commit)
        return f"{answer}\n\n{NEXT}"

    def _prepare_write(self, file, approve):
        path = workspace_path(self.root, file["path"], CODE | DOCUMENTS)
        content = file["content"]
        if not content.strip() or len(content) > 32_000 or "\0" in content:
            raise GameCodeError("The proposed file is empty or exceeds the output limit.")
        if path.suffix.lower() in DOCUMENTS:
            markdown(content, 32_000)
        elif "```" in content or re.search(r"(?m)^\s*(?:#!|def\s+\w+\(|from\s+\w+\s+import\s|import\s+\w+\s+from\s|function\s+\w+\()", content):
            raise GameCodeError("Use raw C++ or C# in source files.")
        relative = path.relative_to(self.root).as_posix()
        if path.exists() and not path.is_file():
            raise GameCodeError("The proposed path is not a regular file.")

        def fingerprint(target):
            if not target.exists():
                return None
            status = target.stat()
            return status.st_ino, status.st_size, status.st_mtime_ns

        initial = fingerprint(path)
        encoded = content.encode()
        if initial is not None and initial[1] == len(encoded):
            with path.open("rb") as handle:
                if handle.read(len(encoded) + 1) == encoded:
                    return f"\n\n{clean_text(relative)} already matches the proposal. No changes needed.", None
        if not approve(relative, content):
            return "\n\nFile proposal declined.", None

        def commit():
            path = workspace_path(self.root, relative, CODE | DOCUMENTS)
            if fingerprint(path) != initial:
                raise GameCodeError("The project file changed during approval. Review a new proposal.")
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(path, encoded, preserve_mode=True)

        return f"\n\nWrote {clean_text(relative)}.", commit
