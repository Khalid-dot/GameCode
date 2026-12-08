from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any


class BudgetExceededError(RuntimeError):
    """Raised when a per-turn or daily USD spend cap would be exceeded."""


@dataclass
class HopMetric:
    task_id: str
    agent: str
    role: str  # worker | reviewer | monitor_audit | monitor_blueprint | monitor_patch | digest
    provider: str
    model: str
    is_paid: bool
    prompt_tokens: int
    completion_tokens: int
    cached_tokens: int
    estimated_usd: float
    latency_ms: int
    status: str = "ok"
    verdict: str = ""
    fallback_used: bool = False
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


@dataclass
class TaskSummary:
    task_id: str
    agent: str
    mode: str
    passed: bool
    escalated: bool
    free_retries: int
    total_tokens: int
    paid_tokens: int
    estimated_usd: float
    latency_ms: int
    layer0_issues: list[str]
    final_verdict: str


class RunLedger:
    """Tracks token usage, cost caps, and persists JSONL telemetry."""

    def __init__(
        self,
        run_id: str,
        output_dir: Path,
        daily_usd_cap: float = 1.00,
        per_turn_usd_cap: float = 0.05,
    ) -> None:
        self.run_id = run_id
        self.output_dir = output_dir
        self.daily_usd_cap = daily_usd_cap
        self.per_turn_usd_cap = per_turn_usd_cap
        self.hops: list[HopMetric] = []
        self.tasks: list[TaskSummary] = []
        self._turn_spend: dict[str, float] = {}
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = self.output_dir / f"{run_id}.jsonl"

    @property
    def total_usd(self) -> float:
        return round(sum(h.estimated_usd for h in self.hops), 8)

    def check_budget(self, task_id: str, projected_usd: float = 0.0) -> None:
        if self.total_usd + projected_usd > self.daily_usd_cap:
            raise BudgetExceededError(
                f"Daily USD budget cap (${self.daily_usd_cap:.4f}) exceeded "
                f"(current: ${self.total_usd:.4f})."
            )
        turn_total = self._turn_spend.get(task_id, 0.0) + projected_usd
        if turn_total > self.per_turn_usd_cap:
            raise BudgetExceededError(
                f"Per-turn USD cap (${self.per_turn_usd_cap:.4f}) exceeded for {task_id} "
                f"(current: ${turn_total:.4f})."
            )

    def record_hop(self, metric: HopMetric) -> None:
        self.hops.append(metric)
        self._turn_spend[metric.task_id] = self._turn_spend.get(metric.task_id, 0.0) + metric.estimated_usd
        with self.log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"type": "hop", **asdict(metric)}) + "\n")

    def record_task(self, summary: TaskSummary) -> None:
        self.tasks.append(summary)
        with self.log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"type": "task", **asdict(summary)}) + "\n")

    def aggregate(self) -> dict[str, Any]:
        total_tokens = sum(h.total_tokens for h in self.hops)
        paid_tokens = sum(h.total_tokens for h in self.hops if h.is_paid)
        cached_tokens = sum(h.cached_tokens for h in self.hops)
        task_count = len(self.tasks)
        passed_count = sum(1 for t in self.tasks if t.passed)
        escalated_count = sum(1 for t in self.tasks if t.escalated)
        latencies = sorted(t.latency_ms for t in self.tasks)
        p95_latency = latencies[int(0.95 * (len(latencies) - 1))] if latencies else 0
        return {
            "run_id": self.run_id,
            "tasks": task_count,
            "passed": passed_count,
            "pass_rate_pct": round((passed_count / task_count) * 100.0, 1) if task_count else 0.0,
            "escalated": escalated_count,
            "escalation_rate_pct": round((escalated_count / task_count) * 100.0, 1) if task_count else 0.0,
            "total_hops": len(self.hops),
            "total_tokens": total_tokens,
            "paid_tokens": paid_tokens,
            "paid_token_share_pct": round((paid_tokens / total_tokens) * 100.0, 2) if total_tokens else 0.0,
            "cached_tokens": cached_tokens,
            "total_usd": round(self.total_usd, 6),
            "avg_usd_per_task": round(self.total_usd / task_count, 6) if task_count else 0.0,
            "p95_latency_ms": p95_latency,
            "log_path": str(self.log_path),
        }

    def format_scoreboard(self) -> str:
        stats = self.aggregate()
        lines = [
            "",
            f"=== R&D Scoreboard ({stats['run_id']}) ===",
            f"Tasks: {stats['passed']}/{stats['tasks']} passed ({stats['pass_rate_pct']}%)",
            f"Escalations to Monitor: {stats['escalated']}/{stats['tasks']} ({stats['escalation_rate_pct']}%)",
            f"Total Hops: {stats['total_hops']} | P95 Latency: {stats['p95_latency_ms']} ms",
            f"Tokens: {stats['total_tokens']:,} total | {stats['paid_tokens']:,} paid ({stats['paid_token_share_pct']}% share) | {stats['cached_tokens']:,} cached",
            f"Cost: ${stats['total_usd']:.6f} total | ${stats['avg_usd_per_task']:.6f} avg/task",
            f"Telemetry Log: {stats['log_path']}",
            "",
            f"{'Task ID':<18} {'Agent':<8} {'Pass':<5} {'Esc':<4} {'Tokens':>8} {'PaidTok':>8} {'USD':>10} {'Verdict':<16}",
            "-" * 88,
        ]
        for t in self.tasks:
            lines.append(
                f"{t.task_id:<18} {t.agent:<8} {'YES' if t.passed else 'NO':<5} "
                f"{'YES' if t.escalated else 'no':<4} {t.total_tokens:>8,} {t.paid_tokens:>8,} "
                f"${t.estimated_usd:>9.6f} {t.final_verdict:<16}"
            )
        return "\n".join(lines)

