from __future__ import annotations

from dataclasses import dataclass, field
import json
import re
from typing import Any

ALLOWED_CODE_LANGS = {"cpp", "c++", "cxx", "cs", "csharp", "c#"}
FORBIDDEN_LANGS = {"python", "py", "javascript", "js", "typescript", "ts", "rust", "go", "bash", "sh", "lua"}

COMPLEX_KEYWORDS = re.compile(
    r"\b(?:architect(?:ure)?|replicated|replication|netmulticast|rpc|multiplayer|"
    r"save/load|serialization|thread[- ]?safe|job system|burst|ecs|dots|"
    r"memory leak|race condition|uproperty|garbage collect|navmesh|custom shader|"
    r"multi-file|refactor.*system|state machine)\b",
    re.I,
)
SIMPLE_KEYWORDS = re.compile(
    r"^(?:what is|explain|summarize|list|how does|document|write readme|add comments)\b",
    re.I,
)


@dataclass
class GateResult:
    passed: bool
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def parse_json_envelope(raw: str) -> dict[str, Any]:
    """Robustly extract a JSON object from LLM output (tolerates fenced JSON)."""
    text = raw.strip()
    fenced = re.search(r"```(?:json)?\s*\n(.*?)\n```", text, re.S | re.I)
    if fenced:
        text = fenced.group(1).strip()
    if not text.startswith("{"):
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            text = text[start : end + 1]
    obj = json.loads(text)
    if not isinstance(obj, dict):
        raise ValueError("Top-level JSON value must be an object.")
    return obj


def extract_code_blocks(markdown_text: str) -> list[tuple[str, str]]:
    """Return list of (language, code) pairs from fenced markdown blocks."""
    blocks: list[tuple[str, str]] = []
    pattern = re.compile(r"```([A-Za-z0-9_+#.-]*)\s*\n(.*?)```", re.S)
    for match in pattern.finditer(markdown_text):
        blocks.append((match.group(1).strip().lower(), match.group(2)))
    return blocks


def _balanced_braces(code: str) -> bool:
    depth = 0
    in_string = False
    escape = False
    for ch in code:
        if escape:
            escape = False
            continue
        if ch == "\\" and in_string:
            escape = True
            continue
        if ch == '"':
            in_string = not in_string
            continue
        if in_string:
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def check_layer0(
    agent_name: str,
    answer_text: str,
    expected_lang: str | None = None,
) -> GateResult:
    """Zero-token deterministic quality & policy gate before Reviewer/Monitor."""
    blockers: list[str] = []
    warnings: list[str] = []

    if not isinstance(answer_text, str) or not answer_text.strip():
        return GateResult(passed=False, blockers=["Empty answer returned by Worker."])

    # Check unclosed markdown fences
    fence_count = len(re.findall(r"(?m)^\s*```", answer_text))
    if fence_count % 2 != 0:
        blockers.append("Unclosed markdown code fence detected (possible truncation).")

    blocks = extract_code_blocks(answer_text)
    for lang, code in blocks:
        if lang in FORBIDDEN_LANGS:
            blockers.append(f"Disallowed language code fence '{lang}' (C++ and C# only).")
        elif lang and lang not in ALLOWED_CODE_LANGS and agent_name != "agent5":
            warnings.append(f"Non-standard fence label '{lang}'.")
        if lang in ALLOWED_CODE_LANGS and not _balanced_braces(code):
            blockers.append(f"Unbalanced curly braces in {lang} code block.")

        # Unity C# hot-path GC & lookup checks
        if lang in {"cs", "csharp", "c#"}:
            update_body = re.search(r"void\s+(?:Fixed|Late)?Update\s*\([^)]*\)\s*\{([^}]*)\}", code, re.S)
            if update_body:
                body = update_body.group(1)
                if re.search(r"\b(?:GameObject\.Find|FindObjectOfType|GetComponent\s*<)", body):
                    blockers.append("Unity anti-pattern: expensive Find/GetComponent call inside Update() loop.")
                if re.search(r"\bnew\s+(?:List|Dictionary|HashSet|string)\b", body):
                    blockers.append("Unity GC trap: heap allocation inside Update() hot path.")

        # Unreal C++ UHT & GC checks
        if lang in {"cpp", "c++", "cxx"}:
            if "UCLASS(" in code and "GENERATED_BODY()" not in code:
                blockers.append("Unreal UHT error: UCLASS() declared without GENERATED_BODY().")
            if re.search(r"(?m)^\s*(?:UObject|AActor|UActorComponent|USceneComponent)\s*\*\s*\w+\s*;", code):
                if "UPROPERTY(" not in code:
                    warnings.append("Raw UObject/AActor pointer member detected without UPROPERTY().")

    if expected_lang == "csharp" and not any(lang in {"cs", "csharp", "c#"} for lang, _ in blocks):
        blockers.append("Expected a C# code block (```csharp) for Unity task.")
    if expected_lang == "cpp" and not any(lang in {"cpp", "c++", "cxx"} for lang, _ in blocks):
        blockers.append("Expected a C++ code block (```cpp) for Unreal task.")

    return GateResult(passed=(len(blockers) == 0), blockers=blockers, warnings=warnings)


def classify_task_complexity(request: str, agent_name: str) -> str:
    """Zero-token deterministic complexity tiering for adaptive routing."""
    text = request.strip()
    if agent_name in {"agent1", "agent3"} or COMPLEX_KEYWORDS.search(text) or len(text) > 500:
        return "high"
    if agent_name == "plan" or (SIMPLE_KEYWORDS.search(text) and len(text) < 160):
        return "low"
    return "medium"

