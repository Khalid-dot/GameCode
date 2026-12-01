"""Rebuild the prompt vault from a private JSON document."""
import argparse
import json
from pathlib import Path
from secrets import token_bytes

from gamecode.catalog import AGENTS, REVIEWERS
from gamecode.storage import ASSETS, atomic_write, seal


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("roles", type=Path, help="private JSON object keyed by agent identifiers")
    args = parser.parse_args()
    roles = json.loads(args.roles.read_text(encoding="utf-8"))
    expected = set(AGENTS) | set(REVIEWERS)
    if (not isinstance(roles, dict) or roles.keys() != expected or
            any(not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 8_000
                for prompt in roles.values())):
        raise SystemExit("Supply one nonempty prompt per role in the agent catalog.")
    key = token_bytes(32)
    for role, prompt in roles.items():
        cipher = seal(key, prompt.encode(), f"prompt:{role}".encode())
        atomic_write(ASSETS / f"{role}.enc", cipher)
    atomic_write(ASSETS / "prompts.key", key)


if __name__ == "__main__":
    main()
