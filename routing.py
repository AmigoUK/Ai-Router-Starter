"""Offline teaching example. Percentages are fresh, synthetic weekly readings."""
import argparse
import json
import re
from pathlib import Path
from dataclasses import dataclass
from math import isfinite

ORDER = {
    "code": ("zai", "claude", "codex", "gemini"),
    "review": ("codex", "zai", "gemini", "claude"),
}


@dataclass(frozen=True)
class Budget:
    left: float
    elapsed: float

    def __post_init__(self):
        for value in (self.left, self.elapsed):
            if type(value) not in (int, float) or not 0 <= value <= 100 or not isfinite(value):
                raise ValueError("Expected a percentage in [0, 100]")

    @property
    def pace(self):
        return max(-25, min(40, self.left - (100 - self.elapsed)))

    @property
    def level(self):
        ratio = (100 - self.left) / max(10, self.elapsed)
        return 2 if ratio > 1.5 else 1 if ratio > 1 else 0


def rank(role, budgets, economy=False, *, config=None):
    order = (config["roles"] if config else ORDER)[role]
    protected = ([p for p, v in config["providers"].items() if v.get("protect")]
                 if config else ("claude", "codex"))
    levels = {p: budgets[p].level for p in protected if p in budgets}
    scores = {}
    for i, provider in enumerate(order):
        budget = budgets.get(provider)
        left = budget.left if budget else 50
        base = 0 if economy else 12 * (len(order) - 1 - i)
        score = base + left * (0.70 if economy else 0.04)
        score += 0.5 * budget.pace if budget else 0
        if left < 5:
            score -= 80
        if role == "code":
            score -= (0, 14, 48)[levels.get(provider, 0)]
        scores[provider] = score
    ranked = sorted(order, key=scores.get, reverse=True)
    reserve = config.get("reserve") if config else "zai"
    spare = budgets.get(reserve)
    if role == "review":
        ranked.remove(order[0])
        ranked.insert(0, order[0])
    elif role == "code" and any(levels.values()) and spare and spare.left >= 20 and spare.pace >= 0:
        ranked.remove(reserve)
        ranked.insert(0, reserve)
    return ranked, scores


def choose(role, budgets, *, authors, blocked=(), economy=False, config=None):
    ranked, scores = rank(role, budgets, economy, config=config)
    trace = []
    for provider in ranked:
        minimum = 10 if role == "code" else 3
        if config:
            minimum = config["providers"][provider].get("minimum", {}).get(role, minimum)
        elif provider == "claude":
            minimum = 20
        if role == "review" and provider in authors:
            reason = "author"
        elif provider in blocked:
            reason = "blocked"
        elif provider in budgets and budgets[provider].left < minimum:
            reason = "low budget"
        else:
            reason = "selected"
        trace.append((provider, round(scores[provider], 2), reason))
        if reason == "selected":
            return provider, trace
    return None, trace


def unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return obj


def load_config(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=unique_keys)
    allowed = {"providers", "roles", "economy", "blocked", "review_blocked", "reserve"}
    if not isinstance(data, dict) or set(data) - allowed or type(data.get("economy", False)) is not bool:
        raise ValueError("Check top-level fields and economy flag")
    providers, roles = data.get("providers"), data.get("roles")
    if not isinstance(providers, dict) or not providers or not isinstance(roles, dict) or not {"code", "review"} <= roles.keys():
        raise ValueError("Supply providers and both code and review roles")
    for name in [*providers, *roles]:
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", name):
            raise ValueError("Invalid provider or role ID")
    for key, group in [*roles.items(), ("blocked", data.get("blocked", [])),
                       ("review_blocked", data.get("review_blocked", []))]:
        if (not isinstance(group, list) or any(not isinstance(p, str) or p not in providers for p in group)
                or len(group) != len(set(group))):
            raise ValueError(f"{key} must list distinct, known provider IDs")
    if not all(roles.values()) or ("reserve" in data and data["reserve"] not in roles["code"]):
        raise ValueError("Each role needs a candidate and reserve must be a coding provider")
    budgets = {}
    for name, spec in providers.items():
        if (not isinstance(spec, dict) or set(spec) - {"left", "elapsed", "minimum", "protect"}
                or type(spec.get("protect", False)) is not bool):
            raise ValueError(f"Check fields for {name}")
        minimum = spec.get("minimum", {})
        if not isinstance(minimum, dict) or set(minimum) - roles.keys():
            raise ValueError(f"Check minimum roles for {name}")
        for field, value in [("left", spec.get("left")), ("elapsed", spec.get("elapsed")), *minimum.items()]:
            if type(value) not in (float, int) or not 0 <= value <= 100:
                raise ValueError(f"{name}.{field} must be a number between 0 and 100")
        budgets[name] = Budget(spec["left"], spec["elapsed"])
    return data, budgets


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("example.json"))
    parser.add_argument("--role", help="Run a single role instead of the code and review example")
    parser.add_argument("--author", action="append", default=[], help="Exclude an author from review")
    args = parser.parse_args()
    try:
        config, budgets = load_config(args.config)
    except (OSError, ValueError, RecursionError) as error:
        parser.error(str(error))
    authors = set(args.author)
    if authors - budgets.keys() or (args.role is not None and args.role not in config["roles"]):
        parser.error("Unknown author or role")
    for role in ([args.role] if args.role else ["code", "review"]):
        blocked = set(config.get("blocked", []))
        if role == "review":
            blocked.update(config.get("review_blocked", []))
        winner, trace = choose(role, budgets, authors=authors, blocked=blocked,
                               economy=config.get("economy", False) and role != "review", config=config)
        print(role, trace)
        if winner is None:
            print(f"Waiting for an eligible provider for {role}")
            return 1
        if role == "code":
            authors.add(winner)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
