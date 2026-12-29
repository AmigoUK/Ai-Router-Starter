# AI Router Starter

[Po polsku](README.pl.md) · [Download v1.2.1](https://github.com/AmigoUK/Ai-Router-Starter/archive/refs/tags/v1.2.1.zip) · [Roadmap and suggested experiments](ROADMAP.md)

Why would a router give a coding task to GLM with **41 points** when Gemini scored **83**? Run this small Python simulation to see how a weekly quota policy changes the order of candidates. Then try choosing an independent reviewer when the preferred provider is unavailable.

The examples run offline with synthetic data and make no calls to AI providers. A small [panel](#see-your-own-hours-and-limits) shows your own project hours and limits, and can hand those limits to the router. All you need is Python 3.10 or later with its standard library.

## Run the example

Download and extract the ZIP above, or clone the repository. In the directory containing `routing.py`, run the following commands.

```sh
python3 -B -m unittest -v
python3 -B routing.py
```

The first command runs the tests of the examples and the panel. The second prints the decisions made by the router. GitHub Actions tests Python 3.10 and 3.14 on Ubuntu. Run the same test command locally on macOS with each Python version.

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

## See your own hours and limits

`panel/` is a small dashboard for people who work with Claude Code and Codex. It shows how long agents worked on each project, what is left of your limits and whether that lasts until the reset. It runs on Linux and macOS, on your own computer only.

![The panel with invented data: limits, work in progress and hours per project](docs/panel.png)

Look around with invented data first. Then answer a few questions and start it with your own.

```sh
python3 -m panel --demo
python3 -m panel setup
python3 -m panel
```

Run all commands from the folder that contains `routing.py`. The panel prints an address with a random key. Open it in a browser on the same computer. Ctrl+C ends it.

**Setup** finds your agents and projects and asks for a title, time zone and port. A project is a git repository, and its worktrees count towards it. A folder without git is a project of its own. You can rename projects or give several the same name to merge them. Run setup again at any time. New names also apply to past months.

**Working time** is the time with at least one agent at work. Waiting for your next message is left out, and parallel work counts once. The Time page exports a month as CSV with one row per day and project. If the figures of an exported month change later, the page tells you. Check them before you bill from them.

### Keep recording

The panel records when it starts and every five minutes while it runs. Claude Code deletes its session logs after 30 days by default, so hours are lost if nothing records for longer than that. To record without the panel open, add a line like this with `crontab -e`:

```text
*/15 * * * * cd /path/to/Ai-Router-Starter && python3 -m panel record
```

On macOS you can use launchd instead. Save this as `~/Library/LaunchAgents/ai-router-panel.plist`, correct both paths and run `launchctl load ~/Library/LaunchAgents/ai-router-panel.plist`.

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>ai-router-panel</string>
  <key>WorkingDirectory</key><string>/path/to/Ai-Router-Starter</string>
  <key>ProgramArguments</key>
  <array><string>/path/to/python3</string><string>-m</string><string>panel</string><string>record</string></array>
  <key>StartInterval</key><integer>900</integer>
</dict></plist>
```

Both need Python 3.10 or later. Give the full path if `python3` is an older one.

### What it reads and keeps

- It reads the session logs in `~/.claude/projects` and `~/.codex/sessions`, or below `CLAUDE_CONFIG_DIR` and `CODEX_HOME`. It keeps only times, folder names, session IDs, counts and limit percentages. Prompts, replies, commands and file contents are never stored.
- Its database, a daily copy and the key are in `~/.local/state/ai-router-panel`. The configuration is `~/.config/ai-router-panel/config.json`. Delete both folders to remove everything.
- The panel itself makes no network requests. It starts your installed `claude` and `codex`, which ask Anthropic and OpenAI for your limits without running a model. This happens every 10 minutes at most while the panel runs. Set `"claude_limits"` or `"codex_limits"` to `false` in the configuration to switch it off. If you switched Claude off before version 1.2.1, Codex stays off too until you switch it on in setup.
- When `codex` cannot be asked, the panel uses the limits Codex wrote into its logs. That reading is as old as your last Codex session on this computer. It misses use elsewhere and a limit that was renewed early. The panel shows its time once it is over 40 minutes old, and so does `budgets`.
- Both requests can change with an update of `claude` or `codex`. If one stops working, the panel shows the time of the last reading or “no current reading”.

### Give the router your real limits

```sh
python3 -m panel budgets --config example.json --out live.json
python3 -B routing.py --config live.json
```

The first command copies a scenario and replaces the figures of `claude` and `codex` with your weekly limits. A provider whose 5-hour limit is used up is added to `blocked`. Other providers keep the figures you gave them. If there is no usable reading, the command says so and writes nothing. A Codex reading from its logs is used until its reset, and the command tells you its age once it is over 40 minutes old. If you use only one of the two agents, remove the other from your scenario first.

## Scope

`Budget(left, elapsed)` takes two percentages from 0 to 100. Each provider has one weekly window. In the Python API a missing reading gives a neutral 50% for scoring and skips the minimum quota check. The simulation assumes all supplied readings are current.

The examples cover routing decisions and validation. The panel covers time and limits of Claude Code and Codex on one computer. Sending tasks to live providers, running generated code, isolating processes and managing a work queue are outside their scope. See [test_demo.py](test_demo.py) and [panel/tests](panel/tests) for the cases covered.

## Possible next steps

Explore the [roadmap](ROADMAP.md), from configurable scenarios and specialist teams to independent checks that catch impossible journeys. Each proposal includes a practical benefit and a way to test it.

## Licence

[MIT Licence](LICENSE) © 2026 Tomasz Lewandowski
