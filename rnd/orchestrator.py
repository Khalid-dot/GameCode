from __future__ import annotations

from dataclasses import dataclass
import json
import time
from typing import Any

from .config import AgentPolicy, ModelSpec, build_agent_policies
from .context import (
    SessionMemory,
    build_monitor_payload,
    build_reviewer_payload,
    build_worker_payload,
)
from .gates import check_layer0, classify_task_complexity, parse_json_envelope
from .providers import CompletionResult
from .telemetry import BudgetExceededError, HopMetric, RunLedger, TaskSummary

WORKER_SYSTEM = (
    "You are GameCode Worker, a senior C++ (Unreal) and C# (Unity) game engineer.\n"
    "Rules:\n"
    "- Output concise Markdown directly (DO NOT wrap your answer in JSON).\n"
    "- Use ONLY C++ or C# for code inside properly labelled ```cpp or ```csharp fences.\n"
    "- Avoid Unity Update() GC allocations and Find/GetComponent calls.\n"
    "- In Unreal C++, always include GENERATED_BODY() inside UCLASS() and protect UObject* with UPROPERTY()/TObjectPtr.\n"
    "- Optionally end with a single line `RISK_FLAGS: <comma-separated>` only if there is replication, concurrency, or unsafe memory risk."
)

REVIEWER_SYSTEM = (
    "You are GameCode Structured Reviewer (adversarial cross-family code auditor).\n"
    "Inspect ONLY the provided task and proposed output. Ignore minor style nits.\n"
    "Flag real bugs: compile errors, Unity GC/lifecycle bugs, Unreal UHT/GC/replication bugs, policy violations.\n"
    "Return STRICT JSON ONLY:\n"
    "{\"verdict\": \"PASS\"|\"WARN\"|\"FAIL\", \"confidence\": 0.0-1.0, "
    "\"defects\": [{\"severity\": \"BLOCKER\"|\"NIT\", \"location\": \"...\", \"issue\": \"<=20 words\", \"fix\": \"<=25 words\"}]}"
)

MONITOR_BLUEPRINT_SYSTEM = (
    "You are GameCode Architectural Micro-Blueprint Advisor.\n"
    "Produce a crisp, <=200-token architectural blueprint before implementation.\n"
    "Return STRICT JSON ONLY: {\"blueprint\": [\"step...\"], \"invariants\": [\"...\"], \"risk_level\": \"low\"|\"medium\"|\"high\"}"
)

MONITOR_AUDIT_SYSTEM = (
    "You are GameCode Monitoring Arbiter (final quality authority).\n"
    "You receive ONLY a compressed task goal, code slice, and reviewer defects.\n"
    "If the code slice is empty, truncated, or failed static checks, you MUST return decision='APPROVE_WITH_PATCH' "
    "and provide minimal, complete, valid C++ or C# fenced code in patched_code.\n"
    "Return STRICT JSON ONLY: {\"decision\": \"APPROVE\"|\"APPROVE_WITH_PATCH\"|\"REJECT\", "
    "\"summary\": \"<=30 words\", \"patched_code\": \"optional fenced ```cpp or ```csharp block or empty string\"}"
)


@dataclass
class TaskResult:
    task_id: str
    agent: str
    answer: str
    passed: bool
    escalated: bool
    free_retries: int
    final_verdict: str
    layer0_issues: list[str]
    summary: TaskSummary


class CascadeOrchestrator:
    """Policy-driven 1/2/3-LLM orchestrator supporting Cascade & Architect-Led patterns."""

    def __init__(self, config: dict[str, Any], provider: Any, ledger: RunLedger) -> None:
        self.config = config
        self.provider = provider
        self.ledger = ledger
        self.policies: dict[str, AgentPolicy] = build_agent_policies(config)
        self.token_caps: dict[str, int] = config["token_caps"]
        self.budget_cfg: dict[str, Any] = config["budget"]
        self.esc_cfg: dict[str, Any] = config["escalation"]
        self.pricing_table: dict[str, dict[str, float]] = config.get("model_pricing_usd_per_1m", {})

    def _estimate_actual_usd(self, spec: ModelSpec, res: CompletionResult) -> float:
        if res.reported_usd is not None:
            return round(res.reported_usd, 8)
        if not spec.is_paid:
            return 0.0
        model_key = res.model_used.removeprefix("models/")
        rates = self.pricing_table.get(model_key)
        if rates:
            billable = max(0, res.prompt_tokens - res.cached_tokens)
            in_usd = (billable * rates["input"] + res.cached_tokens * rates["input"] * 0.25) / 1_000_000.0
            out_usd = (res.completion_tokens * rates["output"]) / 1_000_000.0
            return round(in_usd + out_usd, 8)
        return spec.estimate_usd(res.prompt_tokens, res.completion_tokens, res.cached_tokens)

    def _call_hop(
        self,
        task_id: str,
        agent_name: str,
        role: str,
        spec: ModelSpec,
        system: str,
        user: str,
        max_tokens: int,
        json_mode: bool = True,
    ) -> tuple[CompletionResult, HopMetric]:
        if spec.is_paid:
            projected = spec.estimate_usd(len(system + user) // 4, max_tokens)
            self.ledger.check_budget(task_id, projected_usd=projected)
        res: CompletionResult = self.provider.complete(
            spec=spec,
            system=system,
            user=user,
            max_tokens=max_tokens,
            json_mode=json_mode,
        )
        usd = self._estimate_actual_usd(spec, res)
        metric = HopMetric(
            task_id=task_id,
            agent=agent_name,
            role=role,
            provider=res.provider,
            model=res.model_used,
            is_paid=spec.is_paid,
            prompt_tokens=res.prompt_tokens,
            completion_tokens=res.completion_tokens,
            cached_tokens=res.cached_tokens,
            estimated_usd=usd,
            latency_ms=res.latency_ms,
            fallback_used=res.fallback_used,
        )
        self.ledger.record_hop(metric)
        return res, metric

    def run_task(
        self,
        task_id: str,
        agent_name: str,
        request: str,
        memory: SessionMemory,
        *,
        mode: str = "cascade",  # free_only | two_tier | cascade | always_monitor
        expected_lang: str | None = None,
        is_write_task: bool = False,
    ) -> TaskResult:
        policy = self.policies[agent_name]
        t0 = time.perf_counter()
        hops_before = len(self.ledger.hops)
        escalated = False
        free_retries = 0
        final_verdict = "PASS"
        blueprint: dict[str, Any] | None = None

        # Adaptive tier resolution for `build`
        effective_tier = policy.tier
        effective_pattern = policy.pattern
        if effective_pattern == "adaptive":
            complexity = classify_task_complexity(request, agent_name)
            effective_tier = 1 if complexity == "low" else (2 if complexity == "medium" else 3)
            effective_pattern = "cascade"

        if mode == "free_only":
            effective_tier = 1
            effective_pattern = "cascade"
        elif mode == "two_tier":
            effective_tier = min(effective_tier, 2)
            effective_pattern = "cascade"

        # Pattern B (Architect-Led): Paid micro-blueprint BEFORE free implementation
        if mode == "cascade" and effective_pattern == "architect_led" and policy.monitor:
            try:
                bp_res, _ = self._call_hop(
                    task_id,
                    agent_name,
                    "monitor_blueprint",
                    policy.monitor,
                    MONITOR_BLUEPRINT_SYSTEM,
                    json.dumps({"task": request[:500], "digest": json.loads(memory.render_digest())}),
                    self.token_caps["monitor_blueprint"],
                )
                blueprint = parse_json_envelope(bp_res.text)
                escalated = True
            except (BudgetExceededError, ValueError):
                blueprint = None

        # Layer 1: Free Worker executes (plain Markdown — no JSON escaping waste)
        worker_payload = build_worker_payload(request, memory, blueprint=blueprint, revision=0)
        worker_res, _ = self._call_hop(
            task_id,
            agent_name,
            "worker",
            policy.worker,
            WORKER_SYSTEM,
            worker_payload,
            self.token_caps["worker"],
            json_mode=False,
        )
        answer, risk_flags = self._extract_worker_answer(worker_res.text)

        # Layer 0: Deterministic Static Gate (0 tokens)
        gate = check_layer0(agent_name, answer, expected_lang=expected_lang)
        if not gate.passed and free_retries < self.budget_cfg["max_free_retries"]:
            free_retries += 1
            retry_payload = build_worker_payload(
                request,
                memory,
                blueprint=blueprint,
                feedback={"layer0_blockers": gate.blockers},
                revision=free_retries,
            )
            worker_res, _ = self._call_hop(
                task_id,
                agent_name,
                "worker",
                policy.worker,
                WORKER_SYSTEM,
                retry_payload,
                self.token_caps["worker"],
                json_mode=False,
            )
            answer, risk_flags = self._extract_worker_answer(worker_res.text)
            gate = check_layer0(agent_name, answer, expected_lang=expected_lang)

        # Layer 2: Cross-Family Free Reviewer (Tier >= 2)
        reviewer_json: dict[str, Any] | None = None
        should_review = effective_tier >= 2 and policy.reviewer is not None
        if should_review and policy.reviewer is not None:
            rev_payload = build_reviewer_payload(
                request,
                answer,
                gate.warnings,
                revision=free_retries,
                max_diff_chars=self.config["context"]["max_diff_chars"],
            )
            rev_res, rev_metric = self._call_hop(
                task_id,
                agent_name,
                "reviewer",
                policy.reviewer,
                REVIEWER_SYSTEM,
                rev_payload,
                self.token_caps["reviewer"],
            )
            reviewer_json = self._parse_reviewer_json(rev_res.text)
            rev_metric.verdict = str(reviewer_json.get("verdict", "WARN"))

            blockers = [
                d for d in reviewer_json.get("defects", [])
                if isinstance(d, dict) and str(d.get("severity", "")).upper() == "BLOCKER"
            ]
            # Bounded single free retry on concrete BLOCKER
            if (
                reviewer_json.get("verdict") == "FAIL"
                and blockers
                and free_retries < self.budget_cfg["max_free_retries"]
            ):
                free_retries += 1
                retry_payload = build_worker_payload(
                    request,
                    memory,
                    blueprint=blueprint,
                    feedback={"reviewer_blockers": blockers},
                    revision=free_retries,
                )
                worker_res, _ = self._call_hop(
                    task_id,
                    agent_name,
                    "worker",
                    policy.worker,
                    WORKER_SYSTEM,
                    retry_payload,
                    self.token_caps["worker"],
                    json_mode=False,
                )
                answer, risk_flags = self._extract_worker_answer(worker_res.text)
                gate = check_layer0(agent_name, answer, expected_lang=expected_lang)

                rev_payload = build_reviewer_payload(
                    request, answer, gate.warnings, revision=free_retries,
                    max_diff_chars=self.config["context"]["max_diff_chars"],
                )
                rev_res, rev_metric = self._call_hop(
                    task_id,
                    agent_name,
                    "reviewer",
                    policy.reviewer,
                    REVIEWER_SYSTEM,
                    rev_payload,
                    self.token_caps["reviewer"],
                )
                reviewer_json = self._parse_reviewer_json(rev_res.text)
                rev_metric.verdict = str(reviewer_json.get("verdict", "WARN"))

        # Layer 3: Conditional Escalation to Main Monitor LLM
        escalation_reason = self._should_escalate(
            mode=mode,
            effective_tier=effective_tier,
            agent_name=agent_name,
            policy=policy,
            gate_passed=gate.passed,
            reviewer_json=reviewer_json,
            risk_flags=risk_flags,
            is_write_task=is_write_task,
            already_blueprinted=(blueprint is not None),
        )
        if escalation_reason and policy.monitor is not None:
            mon_payload = build_monitor_payload(
                request, answer, reviewer_json, escalation_reason
            )
            try:
                mon_res, mon_metric = self._call_hop(
                    task_id,
                    agent_name,
                    "monitor_audit",
                    policy.monitor,
                    MONITOR_AUDIT_SYSTEM,
                    mon_payload,
                    self.token_caps["monitor_audit"],
                )
                escalated = True
                mon_json = self._parse_monitor_json(mon_res.text)
                decision = str(mon_json.get("decision", "APPROVE")).upper()
                mon_metric.verdict = decision
                final_verdict = decision
                patched = str(mon_json.get("patched_code") or "").strip()
                if decision == "APPROVE_WITH_PATCH" and patched:
                    if "```" not in patched and expected_lang in {"csharp", "cpp"}:
                        patched = f"```{expected_lang}\n{patched}\n```"
                    answer = f"{mon_json.get('summary', 'Patched by monitor.')}\n\n{patched}"
                    gate = check_layer0(agent_name, answer, expected_lang=expected_lang)
            except BudgetExceededError:
                final_verdict = "BUDGET_DEGRADED"
        elif reviewer_json:
            final_verdict = f"FREE_{reviewer_json.get('verdict', 'PASS')}"
        else:
            final_verdict = "TIER1_PASS" if gate.passed else "TIER1_FAIL"

        # Aggregate task telemetry
        task_hops = self.ledger.hops[hops_before:]
        total_tokens = sum(h.total_tokens for h in task_hops)
        paid_tokens = sum(h.total_tokens for h in task_hops if h.is_paid)
        est_usd = round(sum(h.estimated_usd for h in task_hops), 8)
        elapsed_ms = int((time.perf_counter() - t0) * 1000)

        passed = gate.passed and final_verdict != "REJECT"
        memory.record_turn(request, answer[:400])

        summary = TaskSummary(
            task_id=task_id,
            agent=agent_name,
            mode=mode,
            passed=passed,
            escalated=escalated,
            free_retries=free_retries,
            total_tokens=total_tokens,
            paid_tokens=paid_tokens,
            estimated_usd=est_usd,
            latency_ms=elapsed_ms,
            layer0_issues=gate.blockers + gate.warnings,
            final_verdict=final_verdict,
        )
        self.ledger.record_task(summary)
        return TaskResult(
            task_id=task_id,
            agent=agent_name,
            answer=answer,
            passed=passed,
            escalated=escalated,
            free_retries=free_retries,
            final_verdict=final_verdict,
            layer0_issues=gate.blockers + gate.warnings,
            summary=summary,
        )

    def _should_escalate(
        self,
        *,
        mode: str,
        effective_tier: int,
        agent_name: str,
        policy: AgentPolicy,
        gate_passed: bool,
        reviewer_json: dict[str, Any] | None,
        risk_flags: list[str],
        is_write_task: bool,
        already_blueprinted: bool,
    ) -> str | None:
        if policy.monitor is None or mode in {"free_only", "two_tier"}:
            return None
        if mode == "always_monitor":
            return "always_monitor_benchmark_mode"
        if effective_tier < 3:
            return None
        if not gate_passed:
            return "layer0_static_gate_failed_after_retry"
        if reviewer_json is not None:
            verdict = str(reviewer_json.get("verdict", "WARN")).upper()
            conf = float(reviewer_json.get("confidence", 0.0) or 0.0)
            min_conf = float(self.esc_cfg.get("min_reviewer_confidence", 0.85))
            if verdict in {"FAIL", "WARN"}:
                return f"reviewer_{verdict.lower()}"
            if conf < min_conf:
                return f"low_reviewer_confidence_{conf:.2f}"
        if risk_flags and not already_blueprinted:
            return f"worker_risk_flags:{','.join(risk_flags[:3])}"
        if is_write_task and agent_name in self.esc_cfg.get("always_monitor_on_write_agents", []):
            return f"high_blast_radius_write_{agent_name}"
        return None

    @staticmethod
    def _extract_worker_answer(raw: str) -> tuple[str, list[str]]:
        stripped = raw.strip()
        # Support JSON envelope (mock/legacy) and direct Markdown (Round 2)
        if stripped.startswith("{"):
            try:
                obj = parse_json_envelope(stripped)
                if "answer" in obj:
                    ans = str(obj.get("answer") or stripped)
                    flags = [str(f) for f in (obj.get("risk_flags") or []) if f]
                    return ans, flags
            except ValueError:
                pass
        lines = stripped.splitlines()
        flags: list[str] = []
        if lines and lines[-1].upper().startswith("RISK_FLAGS:"):
            raw_flags = lines.pop().split(":", 1)[1].strip()
            if raw_flags.lower() not in {"", "none", "n/a"}:
                flags = [f.strip() for f in raw_flags.split(",") if f.strip()]
        return "\n".join(lines).strip(), flags

    @staticmethod
    def _parse_reviewer_json(raw: str) -> dict[str, Any]:
        try:
            obj = parse_json_envelope(raw)
            verdict = str(obj.get("verdict", "WARN")).upper()
            if verdict not in {"PASS", "WARN", "FAIL"}:
                verdict = "WARN"
            conf = float(obj.get("confidence", 0.5))
            defects = obj.get("defects") if isinstance(obj.get("defects"), list) else []
            return {"verdict": verdict, "confidence": max(0.0, min(1.0, conf)), "defects": defects}
        except (ValueError, TypeError):
            return {
                "verdict": "WARN",
                "confidence": 0.4,
                "defects": [{"severity": "BLOCKER", "location": "parser", "issue": "Unparseable reviewer JSON", "fix": "Audit draft"}],
            }

    @staticmethod
    def _parse_monitor_json(raw: str) -> dict[str, Any]:
        try:
            return parse_json_envelope(raw)
        except ValueError:
            return {"decision": "APPROVE", "summary": raw[:180], "patched_code": ""}

