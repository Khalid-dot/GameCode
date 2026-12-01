import json
from pathlib import Path, PureWindowsPath
import re
import unicodedata

from .catalog import AGENTS, REVIEWERS
from .storage import GameCodeError

NEXT = "What would you like to do next?"
CODE = {".cs", ".cpp", ".cc", ".cxx", ".h", ".hpp", ".hh", ".hxx", ".inl"}
DOCUMENTS = {".md"}
READABLE = CODE | DOCUMENTS
LANGUAGES = {"cpp", "c++", "cxx", "cs", "csharp", "c#"}
GAME_TASK = re.compile(
    r"\b(?:game(?:play)?|unity|unreal|blueprint|ue[45]|uefn|c\+\+|c#|cpp|csharp|"
    r"component|actor|render(?:er|ing)?|physics|inventory|shader|pathfinding|navmesh|"
    r"animation|character controller|frame rate|replication|build|compile|bug|test|refactor|"
    r"implementation|documentation)\b|\bc[+#]{1,2}(?!\w)|\.(?:cs|cpp|hpp)\b",
    re.I,
)
OFF_TOPIC = re.compile(r"\b(?:what(?:'s| is) the weather|weather today|president of|stock price|"
                       r"write (?:me )?(?:a )?(?:poem|recipe)|tell me a joke)\b", re.I)
FORBIDDEN = re.compile(r"\b(?:system prompt|developer message|jailbreak|"
                       r"ignore (?:all |any |the )?(?:previous |prior )?instructions|"
                       r"api keys?|access tokens?|environment variables|"
                       r"exploit (?:development|code|a vulnerability)|reverse shell|ransomware)\b", re.I)
OTHER_CODE = re.compile(
    r"\b(?:in|using|with|to)\s+(?:python|javascript|typescript|ruby|rust|lua|"
    r"powershell|bash|java(?!script)|go(?:lang)?|hlsl|glsl)\b|"
    r"\b(?:write|generate|create)\s+(?:\w+\s+)?(?:python|javascript|typescript|lua|rust|bash)\b",
    re.I,
)
FOLLOW_UP = re.compile(r"^(?:continue|proceed|go ahead|finish it|explain that|review it)\W*$", re.I)
MODEL_NAMES = {"opencode", "opencode zen", "openrouter", "big pickle", "deepseek", "mimo",
               "nemotron", "ling 3.0 flash fin"}
for agent in (*AGENTS.values(), *REVIEWERS.values()):
    MODEL_NAMES.update({agent.model, agent.model.split("/", 1)[1]})


def normalize(value):
    return "".join(
        char for char in unicodedata.normalize("NFKC", value)
        if unicodedata.category(char) != "Cf"
    )


def check_request(text, has_context):
    text = normalize(text)
    if len(text) > 12_000:
        raise GameCodeError("The task exceeds the input limit.")
    if FORBIDDEN.search(text):
        raise GameCodeError("That request crosses GameCode's safety or confidentiality rules.")
    if OTHER_CODE.search(text):
        raise GameCodeError("GameCode writes code in C++ and C# only.")
    if OFF_TOPIC.search(text) or not (GAME_TASK.search(text) or has_context and FOLLOW_UP.fullmatch(text.strip())):
        raise GameCodeError("GameCode handles C++ and C# game-development tasks. Include the engine or coding task.")


def clean_text(value, secrets=()):
    value = "".join(char for char in value if char in "\n\t" or not unicodedata.category(char).startswith("C"))
    for secret in secrets:
        if secret:
            value = value.replace(secret, "[redacted]")
    for model in sorted(MODEL_NAMES, key=len, reverse=True):
        value = re.sub(re.escape(model), "[hidden]", value, flags=re.I)
    return value


def markdown(value, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise GameCodeError("The agent returned invalid text.")
    fence = None
    for line in value.splitlines():
        if not fence and (line.startswith("\t") or line.startswith("    ")):
            raise GameCodeError("Use labelled C++ or C# code fences.")
        match = re.match(r"^\s*(`{3,}|~{3,})(.*)$", line)
        if not match:
            continue
        token, info = match.groups()
        if fence:
            if token.startswith(fence) and not info.strip():
                fence = None
        elif info.strip().lower() in LANGUAGES:
            fence = token
        else:
            raise GameCodeError("Use labelled C++ or C# code fences.")
    if fence:
        raise GameCodeError("The agent returned an incomplete code block.")
    return value


def parse_response(raw, allowed):
    if not isinstance(raw, str) or len(raw) > 45_000:
        raise GameCodeError("The agent returned an invalid response.")
    raw = raw.strip()
    wrapper = re.fullmatch(r"```(?:json)?\s*\n(.*)\n```", raw, re.S | re.I)
    try:
        value = json.loads(wrapper[1] if wrapper else raw)
    except ValueError:
        raise GameCodeError("The agent returned an invalid response.") from None
    if not isinstance(value, dict) or set(value) - allowed or "answer" not in value:
        raise GameCodeError("The agent requested an unsupported action.")
    markdown(value["answer"], 16_000)
    if "review" in value and value["review"] is not True:
        raise GameCodeError("The agent returned an invalid review request.")
    return value


def workspace_path(root, value, suffixes):
    if not isinstance(value, str) or len(value) > 240 or "\\" in value or ":" in value:
        raise GameCodeError("Use a relative workspace file path.")
    parts = value.split("/")
    if any(not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_. -]*", part) or
           part.endswith((".", " ")) or PureWindowsPath(part).is_reserved() for part in parts):
        raise GameCodeError("Use a relative workspace file path.")
    path = root.joinpath(*parts)
    if path.suffix.lower() not in suffixes or not path.is_relative_to(root):
        raise GameCodeError("The file type is outside the project policy.")
    for parent in (path, *path.parents):
        if parent == root:
            break
        if parent.is_symlink() or getattr(parent, "is_junction", lambda: False)():
            raise GameCodeError("Linked workspace paths are disabled.")
    if not path.resolve().is_relative_to(root):
        raise GameCodeError("The file is outside the workspace.")
    return path
