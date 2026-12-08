from __future__ import annotations

from dataclasses import dataclass, field
import json
from typing import Any

from .gates import extract_code_blocks


@dataclass
class SessionMemory:
    """Replaces raw 18,000-char rolling handoff replay with compact structured memory."""

    decisions: list[str] = field(default_factory=list)
    files_touched: list[str] = field(default_factory=list)
    constraints: list[str] = field(default_factory=lambda: ["C++ and C# game dev only"])
    last_turn_summary: str = ""
    raw_history_chars: int = 0

    def render_digest(self, max_chars: int = 2000) -> str:
        payload = {
            "decisions": self.decisions[-6:],
            "files": self.files_touched[-8:],
            "constraints": self.constraints[-5:],
            "last_turn": self.last_turn_summary[:800],
        }
        text = json.dumps(payload, ensure_ascii=False)
        return text[:max_chars]

    def record_turn(self, task: str, outcome_summary: str, decision: str | None = None) -> None:
        self.raw_history_chars += len(task) + len(outcome_summary)
        self.last_turn_summary = f"Task: {task[:220]} -> Outcome: {outcome_summary[:480]}"
        if decision and decision not in self.decisions:
            self.decisions.append(decision[:180])


def compress_code_slice(answer_text: str, max_chars: int = 8000) -> str:
    """Extract only code blocks (or compact answer excerpt) for Reviewer/Monitor."""
    blocks = extract_code_blocks(answer_text)
    if blocks:
        rendered = "\n\n".join(f"```{lang}\n{code.strip()}\n```" for lang, code in blocks)
        return rendered[:max_chars]
    return answer_text.strip()[:max_chars]


def build_worker_payload(
    task: str,
    memory: SessionMemory,
    blueprint: dict[str, Any] | None = None,
    feedback: dict[str, Any] | None = None,
    revision: int = 0,
) -> str:
    payload: dict[str, Any] = {
        "task": task,
        "session_digest": json.loads(memory.render_digest()),
    }
    if blueprint:
        payload["architect_blueprint"] = blueprint
    if feedback:
        payload["revision"] = revision
        payload["fix_these_blockers"] = feedback
    return json.dumps(payload, ensure_ascii=False)


def build_reviewer_payload(
    task: str,
    worker_answer: str,
    layer0_warnings: list[str],
    revision: int = 0,
    max_diff_chars: int = 8000,
) -> str:
    """Role-scoped context: Reviewer gets Task + Proposed Code/Excerpt ONLY (no history)."""
    payload: dict[str, Any] = {
        "task": task[:600],
        "revision": revision,
        "proposed_output": compress_code_slice(worker_answer, max_chars=max_diff_chars),
    }
    if layer0_warnings:
        payload["static_warnings"] = layer0_warnings
    return json.dumps(payload, ensure_ascii=False)


def build_monitor_payload(
    task: str,
    worker_answer: str,
    reviewer_json: dict[str, Any] | None,
    escalation_reason: str,
    max_diff_chars: int = 6000,
) -> str:
    """Ultra-compressed Monitor view: 1-paragraph task + code slice + compact defects."""
    payload: dict[str, Any] = {
        "task_goal": task[:400],
        "escalation_reason": escalation_reason,
        "code_slice": compress_code_slice(worker_answer, max_chars=max_diff_chars),
    }
    if reviewer_json:
        payload["reviewer_verdict"] = {
            "verdict": reviewer_json.get("verdict"),
            "confidence": reviewer_json.get("confidence"),
            "defects": reviewer_json.get("defects", [])[:5],
        }
    return json.dumps(payload, ensure_ascii=False)

