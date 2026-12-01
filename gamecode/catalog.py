from dataclasses import dataclass


@dataclass(frozen=True)
class Agent:
    name: str
    label: str
    model: str
    reviewer: str | None = None
    read_only: bool = False


AGENTS = {
    "build": Agent("build", "Build", "opencode/big-pickle"),
    "plan": Agent("plan", "Plan", "opencode/big-pickle", read_only=True),
    "agent1": Agent("agent1", "Agent1 · Architecture", "opencode/deepseek-v4.1-flash-free", "architecture", True),
    "agent2": Agent("agent2", "Agent2 · Unity", "opencode/mimo-v2.5-free", "unity"),
    "agent3": Agent("agent3", "Agent3 · Unreal", "opencode/nemotron-3-ultra-free", "unreal"),
    "agent4": Agent("agent4", "Agent4 · Quality", "opencode/nemotron-3.5-lightning-free", "quality"),
    "agent5": Agent("agent5", "Agent5 · Documentation", "opencode/ling-3.0-flash-fin-free", "documentation"),
}
REVIEWERS = {
    "architecture": Agent("architecture", "Architecture reviewer", "opencode/mimo-v2.5-free", read_only=True),
    "unity": Agent("unity", "Unity reviewer", "opencode/nemotron-3-ultra-free", read_only=True),
    "unreal": Agent("unreal", "Unreal reviewer", "opencode/big-pickle", read_only=True),
    "quality": Agent("quality", "Quality reviewer", "opencode/ling-3.0-flash-fin-free", read_only=True),
    "documentation": Agent("documentation", "Documentation reviewer", "openrouter/openrouter/free", read_only=True),
}
