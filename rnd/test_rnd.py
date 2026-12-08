from __future__ import annotations

import copy
from pathlib import Path
import tempfile
import unittest

from rnd.config import ConfigError, load_config, validate_topology
from rnd.context import SessionMemory, build_monitor_payload, build_reviewer_payload
from rnd.gates import check_layer0, classify_task_complexity
from rnd.orchestrator import CascadeOrchestrator
from rnd.providers import MockProviderRouter
from rnd.telemetry import BudgetExceededError, RunLedger


class TestRnDHarness(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = load_config()

    def test_cross_family_validation_rejects_same_family(self) -> None:
        bad = copy.deepcopy(self.cfg)
        bad["model_catalog"]["free_reviewer_primary"]["family"] = bad["model_catalog"]["free_worker_primary"]["family"]
        with self.assertRaises(ConfigError):
            validate_topology(bad)

    def test_layer0_catches_unity_update_antipattern(self) -> None:
        bad_unity = (
            "```csharp\n"
            "using UnityEngine;\n"
            "public class Bad : MonoBehaviour {\n"
            "    void Update() { var x = GameObject.Find(\"Player\"); var l = new List<int>(); }\n"
            "}\n"
            "```"
        )
        res = check_layer0("agent2", bad_unity, expected_lang="csharp")
        self.assertFalse(res.passed)
        self.assertGreaterEqual(len(res.blockers), 2)

    def test_layer0_catches_unreal_missing_generated_body(self) -> None:
        bad_unreal = (
            "```cpp\n"
            "UCLASS()\n"
            "class ABadActor : public AActor { public: int X = 0; };\n"
            "```"
        )
        res = check_layer0("agent3", bad_unreal, expected_lang="cpp")
        self.assertFalse(res.passed)
        self.assertTrue(any("GENERATED_BODY" in b for b in res.blockers))

    def test_layer0_rejects_python_fence(self) -> None:
        res = check_layer0("build", "```python\ndef foo(): pass\n```")
        self.assertFalse(res.passed)

    def test_complexity_classifier(self) -> None:
        self.assertEqual(classify_task_complexity("Explain Awake vs Start in Unity", "build"), "low")
        self.assertEqual(classify_task_complexity("Implement replicated Unreal RPC state", "build"), "high")

    def test_context_compression_strips_history_for_reviewer_and_monitor(self) -> None:
        mem = SessionMemory()
        for i in range(20):
            mem.record_turn(f"Long historical task {i} " * 20, f"Long historical answer {i} " * 20)
        rev = build_reviewer_payload("Fix bug", "```csharp\nclass A {}\n```", [])
        mon = build_monitor_payload("Fix bug", "```csharp\nclass A {}\n```", {"verdict": "FAIL"}, "reviewer_fail")
        self.assertNotIn("Long historical task", rev)
        self.assertNotIn("Long historical task", mon)

    def test_budget_circuit_breaker(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ledger = RunLedger("budget-test", Path(tmp), daily_usd_cap=0.001, per_turn_usd_cap=0.001)
            with self.assertRaises(BudgetExceededError):
                ledger.check_budget("t1", projected_usd=0.002)

    def test_cascade_saves_paid_tokens_vs_always_monitor(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            l_cas = RunLedger("cas", Path(tmp))
            l_all = RunLedger("all", Path(tmp))
            orch_cas = CascadeOrchestrator(self.cfg, MockProviderRouter(), l_cas)
            orch_all = CascadeOrchestrator(self.cfg, MockProviderRouter(), l_all)

            tasks = [
                ("t1", "plan", "Outline a Unity checkpoint plan.", None, False),
                ("t2", "agent5", "Write Markdown docs for HealthComponent.", None, True),
                ("t3", "agent2", "Write a zero-alloc Unity C# HealthComponent.", "csharp", True),
                ("t4", "agent3", "Write replicated Unreal C++ Health actor.", "cpp", True),
            ]
            m1, m2 = SessionMemory(), SessionMemory()
            for tid, ag, prompt, lang, is_w in tasks:
                orch_cas.run_task(tid, ag, prompt, m1, mode="cascade", expected_lang=lang, is_write_task=is_w)
                orch_all.run_task(tid, ag, prompt, m2, mode="always_monitor", expected_lang=lang, is_write_task=is_w)

            s_cas = l_cas.aggregate()
            s_all = l_all.aggregate()
            self.assertEqual(s_cas["pass_rate_pct"], 100.0)
            self.assertLess(s_cas["paid_tokens"], s_all["paid_tokens"])
            self.assertLess(s_cas["total_usd"], s_all["total_usd"])


if __name__ == "__main__":
    unittest.main()

