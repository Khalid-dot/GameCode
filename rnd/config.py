from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = Path(__file__).with_name("config.json")
DEFAULT_ENV = ROOT / ".env.rnd"


class ConfigError(RuntimeError):
    """Raised when R&D topology or cross-family policy is invalid."""


@dataclass(frozen=True)
class ModelSpec:
    slot: str
    provider: str
    model: str
    fallbacks: tuple[str, ...]
    family: str
    input_usd_per_1m: float
    output_usd_per_1m: float

    @property
    def is_paid(self) -> bool:
        return self.input_usd_per_1m > 0.0 or self.output_usd_per_1m > 0.0

    def estimate_usd(self, prompt_tokens: int, completion_tokens: int, cached_tokens: int = 0) -> float:
        billable_prompt = max(0, prompt_tokens - cached_tokens)
        cached_rate = self.input_usd_per_1m * 0.25
        in_cost = (billable_prompt * self.input_usd_per_1m + cached_tokens * cached_rate) / 1_000_000.0
        out_cost = (completion_tokens * self.output_usd_per_1m) / 1_000_000.0
        return round(in_cost + out_cost, 8)


@dataclass(frozen=True)
class AgentPolicy:
    name: str
    label: str
    tier: int
    pattern: str
    read_only: bool
    worker: ModelSpec
    reviewer: ModelSpec | None
    monitor: ModelSpec | None


def load_env_file(path: Path = DEFAULT_ENV) -> dict[str, str]:
    loaded: dict[str, str] = {}
    if not path.is_file():
        return loaded
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and value and not os.environ.get(key):
            os.environ[key] = value
        if key:
            loaded[key] = value
    return loaded


def load_config(path: Path = DEFAULT_CONFIG) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    validate_topology(data)
    return data


def build_model_catalog(data: dict[str, Any]) -> dict[str, ModelSpec]:
    catalog: dict[str, ModelSpec] = {}
    for slot, raw in data["model_catalog"].items():
        catalog[slot] = ModelSpec(
            slot=slot,
            provider=raw["provider"],
            model=raw["model"],
            fallbacks=tuple(raw.get("fallbacks", ())),
            family=raw["family"],
            input_usd_per_1m=float(raw.get("input_usd_per_1m", 0.0)),
            output_usd_per_1m=float(raw.get("output_usd_per_1m", 0.0)),
        )
    return catalog


def build_agent_policies(data: dict[str, Any]) -> dict[str, AgentPolicy]:
    catalog = build_model_catalog(data)
    policies: dict[str, AgentPolicy] = {}
    for name, raw in data["agents"].items():
        worker = catalog[raw["worker"]]
        reviewer = catalog[raw["reviewer"]] if raw.get("reviewer") else None
        monitor = catalog[raw["monitor"]] if raw.get("monitor") else None
        policies[name] = AgentPolicy(
            name=name,
            label=raw["label"],
            tier=int(raw["tier"]),
            pattern=raw["pattern"],
            read_only=bool(raw.get("read_only", False)),
            worker=worker,
            reviewer=reviewer,
            monitor=monitor,
        )
    return policies


def validate_topology(data: dict[str, Any]) -> None:
    """Enforce cross-family model diversity and valid slot references."""
    catalog = build_model_catalog(data)
    for agent_name, raw in data.get("agents", {}).items():
        for field in ("worker", "reviewer", "monitor"):
            slot = raw.get(field)
            if slot is not None and slot not in catalog:
                raise ConfigError(f"Agent '{agent_name}' references unknown model slot '{slot}'.")
        worker_spec = catalog[raw["worker"]]
        reviewer_spec = catalog[raw["reviewer"]] if raw.get("reviewer") else None
        monitor_spec = catalog[raw["monitor"]] if raw.get("monitor") else None
        if reviewer_spec and worker_spec.family == reviewer_spec.family:
            raise ConfigError(
                f"Cross-family violation on '{agent_name}': worker ({worker_spec.family}) "
                f"and reviewer ({reviewer_spec.family}) must belong to different families."
            )
        if monitor_spec and reviewer_spec and reviewer_spec.family == monitor_spec.family:
            raise ConfigError(
                f"Cross-family violation on '{agent_name}': reviewer ({reviewer_spec.family}) "
                f"and monitor ({monitor_spec.family}) must belong to different families."
            )
        if monitor_spec and worker_spec.family == monitor_spec.family:
            raise ConfigError(
                f"Cross-family violation on '{agent_name}': worker ({worker_spec.family}) "
                f"and monitor ({monitor_spec.family}) must belong to different families."
            )

