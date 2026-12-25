# AI Router Starter

[Po polsku](README.pl.md) · [Download v1.1.0](https://github.com/AmigoUK/Ai-Router-Starter/archive/refs/tags/v1.1.0.zip) · [Roadmap and suggested experiments](ROADMAP.md)

Why would a router give a coding task to GLM with **41 points** when Gemini scored **83**? Run this small Python simulation to see how a weekly quota policy changes the order of candidates. Then try choosing an independent reviewer when the preferred provider is unavailable.

The examples run offline with synthetic data. All you need is Python 3.10 or later. They use the standard library and make no calls to AI providers.

## Run the example

Download and extract the ZIP above, or clone the repository. In the directory containing `routing.py`, run the following commands.

```sh
python3 -B -m unittest -v
python3 -B routing.py
```

The first command runs 16 tests. The second prints the decisions made by the router.

```text
code [('zai', 41.0, 'selected')]
review [('codex', 48.8, 'blocked'), ('gemini', 35.6, 'selected')]
```

Each tuple records the provider ID, score and decision. The trace ends as soon as the router finds an eligible candidate. The ID `zai` stands for GLM.

## Follow the decision

Halfway through the week, GLM has 55% of its quota left, Claude 20%, Codex 70% and Gemini 90%.

1. **Rank the candidates.** In Economy mode, Gemini scores 83 points and GLM scores 41. Claude has already used 80% of its weekly quota in 50% of the time.
2. **Apply the quota policy.** When Claude or Codex is spending too quickly, the router prioritises GLM for coding if it has at least 20% left and is on or below its expected rate of use. GLM meets both conditions.
3. **Choose a reviewer.** Codex is the first choice, but the example marks it as blocked. Gemini is next in the ranking. GLM wrote the code, so it would be ineligible to review it.

### Try a different policy

Copy [example.json](example.json) to `team.json`. Change one input at a time.

- Set Claude’s `left` to 50. Claude is now on budget. Gemini gets the coding task.
- Restore the original figures and set `review_blocked` to `[]`. Codex gets the review.
- Add `"design": ["gemini", "zai"]` to `roles` to try a specialist role.

```sh
python3 -B routing.py --config team.json
python3 -B routing.py --config team.json --role review --author codex --author zai
python3 -B routing.py --config team.json --role design
```

Each provider needs `left` and `elapsed` as percentages. Set `minimum` by role to reserve capacity. Keep both `code` and `review` in `roles`. List candidates in preference order. With `economy` enabled, a protected provider spending too quickly can promote the reserve for coding. `blocked` applies to all roles. Only `review` enforces author exclusion. For a standalone review, supply every author with a separate `--author` flag.

Exit codes are 0 for a selection, 1 for a wait and 2 for invalid input. Scenarios stay on your machine. Use invented names and figures and keep credentials out of JSON.

To see the author exclusion directly, run this snippet in a Python interpreter from the same directory.

```python
from routing import choose

reviewer, trace = choose("review", {}, authors={"codex"})
print(reviewer)  # zai
print(trace[0])  # ('codex', 38.0, 'author')
```

Pass every provider that contributed code in `authors`. If no candidate qualifies, `choose()` returns `(None, trace)`. The caller should pause the task until an eligible reviewer is available.

## Check the delivery plan

The companion example in [delivery.py](delivery.py) checks a proposed route against the original order. Times are minutes after midnight on a single day.

```python
from delivery import accepts

orders = {"A": (480, 540)}  # 08:00 to 09:00
assert accepts(orders, [("A", (480, 540), 540)])
assert not accepts(orders, [("A", (480, 570), 538)])  # deadline changed
assert not accepts(orders, [("A", (480, 540), 558)])  # 18 minutes late
```

Keep the original orders separate from the proposed plan. The validator checks that each order appears exactly once, its time window is unchanged and its stated arrival falls within that window. To determine whether the driver can actually arrive on time, you would also need journey and service times.

## Scope

`Budget(left, elapsed)` takes two percentages from 0 to 100. Each provider has one weekly window. In the Python API a missing reading gives a neutral 50% for scoring and skips the minimum quota check. The simulation assumes all supplied readings are current.

The example covers routing decisions and validation. Connecting live providers, running generated code, isolating processes and managing a work queue are outside its scope. See [test_demo.py](test_demo.py) for the cases covered.

## Possible next steps

Explore the [roadmap](ROADMAP.md), from configurable scenarios and specialist teams to independent checks that catch impossible journeys. Each proposal includes a practical benefit and a way to test it.

## Licence

[MIT Licence](LICENSE) © 2026 Tomasz Lewandowski
