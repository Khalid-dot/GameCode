from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

from .config import DEFAULT_CONFIG, DEFAULT_ENV, load_config, load_env_file
from .context import SessionMemory
from .orchestrator import CascadeOrchestrator
from .providers import LiveProviderRouter, MockProviderRouter, ProviderError
from .telemetry import RunLedger

BENCH_FILE = Path(__file__).with_name("benchmarks") / "golden_suite.json"
RUNS_DIR = Path(__file__).with_name("runs")


def _load_suite(limit: int | None = None, ids: set[str] | None = None) -> list[dict]:
    suite = json.loads(BENCH_FILE.read_text(encoding="utf-8"))
    if ids:
        suite = [t for t in suite if t["id"] in ids]
    if limit is not None:
        suite = suite[:limit]
    return suite


def cmd_discover(config: dict) -> int:
    router = LiveProviderRouter(config["providers"])
    try:
        report = router.discover()
    except ProviderError as exc:
        print(f"[ERROR] Discovery failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2))
    return 0


def cmd_bench(config: dict, mode: str, live: bool, limit: int | None, ids: set[str] | None = None) -> dict:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    tag = "live" if live else "dry"
    run_id = f"{stamp}-{mode}-{tag}"
    ledger = RunLedger(
        run_id=run_id,
        output_dir=RUNS_DIR,
        daily_usd_cap=float(config["budget"]["daily_usd_cap"]),
        per_turn_usd_cap=float(config["budget"]["per_turn_usd_cap"]),
    )
    provider = LiveProviderRouter(config["providers"]) if live else MockProviderRouter()
    orchestrator = CascadeOrchestrator(config, provider, ledger)
    memory = SessionMemory()
    suite = _load_suite(limit=limit, ids=ids)

    for item in suite:
        orchestrator.run_task(
            task_id=item["id"],
            agent_name=item["agent"],
            request=item["prompt"],
            memory=memory,
            mode=mode,
            expected_lang=item.get("expected_lang"),
            is_write_task=bool(item.get("is_write_task", False)),
        )
    print(ledger.format_scoreboard())
    return ledger.aggregate()


def cmd_compare(
    config: dict,
    live: bool,
    limit: int | None,
    modes: tuple[str, ...] = ("free_only", "two_tier", "cascade", "always_monitor"),
    ids: set[str] | None = None,
) -> int:
    results = []
    for mode in modes:
        results.append((mode, cmd_bench(config, mode=mode, live=live, limit=limit, ids=ids)))

    print("\n=== Pareto Comparison Across Modes ===")
    print(f"{'Mode':<16} {'Pass%':>7} {'Esc%':>7} {'TotalTok':>10} {'PaidTok':>10} {'Paid%':>8} {'TotalUSD':>11}")
    print("-" * 76)
    for mode, stats in results:
        print(
            f"{mode:<16} {stats['pass_rate_pct']:>6.1f}% {stats['escalation_rate_pct']:>6.1f}% "
            f"{stats['total_tokens']:>10,} {stats['paid_tokens']:>10,} "
            f"{stats['paid_token_share_pct']:>7.2f}% ${stats['total_usd']:>10.6f}"
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    load_env_file(DEFAULT_ENV)
    config = load_config(DEFAULT_CONFIG)

    parser = argparse.ArgumentParser(prog="python3.12 -m rnd", description="GameCode Multi-LLM R&D Harness")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("discover", help="Inspect live models and credentials on OpenRouter & Google AI Studio")

    smoke = sub.add_parser("smoke", help="Run 3-task smoke test (Unity, Unreal, Architecture)")
    smoke.add_argument("--live", action="store_true", help="Use real API keys from .env.rnd")

    bench = sub.add_parser("bench", help="Run Golden Benchmark Suite in a single orchestration mode")
    bench.add_argument("--mode", choices=("free_only", "two_tier", "cascade", "always_monitor"), default="cascade")
    bench.add_argument("--live", action="store_true", help="Use real API keys from .env.rnd")
    bench.add_argument("--limit", type=int, default=None, help="Limit number of tasks")

    comp = sub.add_parser("compare", help="Run orchestration modes side-by-side and print Pareto table")
    comp.add_argument("--live", action="store_true", help="Use real API keys from .env.rnd")
    comp.add_argument("--limit", type=int, default=None, help="Limit number of tasks")
    comp.add_argument("--modes", default="free_only,two_tier,cascade,always_monitor", help="Comma-separated modes")
    comp.add_argument("--ids", default="", help="Optional comma-separated task IDs")

    args = parser.parse_args(argv)
    if args.command == "discover":
        return cmd_discover(config)
    if args.command == "smoke":
        cmd_bench(config, mode="cascade", live=args.live, limit=None, ids={"unity-01", "unreal-02", "arch-01"})
        return 0
    if args.command == "bench":
        cmd_bench(config, mode=args.mode, live=args.live, limit=args.limit)
        return 0
    if args.command == "compare":
        mode_tuple = tuple(m.strip() for m in args.modes.split(",") if m.strip())
        id_set = {i.strip() for i in args.ids.split(",") if i.strip()} or None
        return cmd_compare(config, live=args.live, limit=args.limit, modes=mode_tuple, ids=id_set)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

