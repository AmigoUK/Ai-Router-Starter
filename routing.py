"""Offline teaching example. Percentages are fresh, synthetic weekly readings."""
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
            if not isfinite(value) or not 0 <= value <= 100:
                raise ValueError("Expected a percentage in [0, 100]")

    @property
    def pace(self):
        return max(-25, min(40, self.left - (100 - self.elapsed)))

    @property
    def level(self):
        ratio = (100 - self.left) / max(10, self.elapsed)
        return 2 if ratio > 1.5 else 1 if ratio > 1 else 0


def rank(role, budgets, economy=False):
    order = ORDER[role]
    levels = {p: budgets[p].level for p in ("claude", "codex") if p in budgets}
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
    glm = budgets.get("zai")
    if role == "review":
        ranked.remove("codex")
        ranked.insert(0, "codex")
    elif any(levels.values()) and glm and glm.left >= 20 and glm.pace >= 0:
        ranked.remove("zai")
        ranked.insert(0, "zai")
    return ranked, scores


def choose(role, budgets, *, authors, blocked=(), economy=False):
    ranked, scores = rank(role, budgets, economy)
    trace = []
    for provider in ranked:
        minimum = 20 if provider == "claude" else 10 if role == "code" else 3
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


if __name__ == "__main__":
    sample = {p: Budget(left, 50) for p, left in
              zip(ORDER["code"], (55, 20, 70, 90))}
    author, log = choose("code", sample, authors=set(), economy=True)
    print("code", log)
    if author:
        _, log = choose("review", sample, authors={author}, blocked={"codex"})
        print("review", log)
