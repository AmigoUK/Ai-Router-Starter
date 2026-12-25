# Where could AI Router Starter go next?

[Version 1.0.0](https://github.com/AmigoUK/Ai-Router-Starter/releases/tag/v1.0.0) runs offline. You can already rank providers, block a candidate, exclude authors from review and check a delivery plan. The nine tests show which guarantees the examples actually provide.

The ideas below are proposals. Each includes a small experiment you could build on a fork. No release dates have been set.

## 1. Try your own team without editing Python

Move provider names, roles, quotas and blocked status into a scenario file. A team could compare a quiet Monday with a Friday when its preferred reviewer has almost run out of quota.

**First experiment.** Load a JSON file that reproduces the 41 versus 83 point example in the [README](README.md). Reject a quota of 110% with an error that identifies the field.

## 2. See the trade-offs behind a decision

The current trace ends at the first eligible candidate. A fuller explanation could show each score component, the reason for any change in priority and what would have happened under another policy. This would help teams spot a rule that saves one provider’s quota at the expense of another.

**First experiment.** Change Claude’s remaining quota from 20% to 50%. Show exactly which rule stops promoting GLM and why Gemini now wins.

## 3. Assemble specialists for each task

A small fix might need a developer and a reviewer. A larger change might also need someone to design tests from the original brief, a test runner and a debugger. Choosing roles per task could save calls on small changes and give complex work a second perspective.

**First experiment.** Have two providers contribute code, then block the only independent reviewer. The workflow should pause and explain who is ineligible. It should resume when a suitable reviewer becomes available.

## 4. Give each agent a limited scope

A task could specify editable files, a change budget and acceptance tests held separately from the proposed patch. Running changes in an isolated workspace would make it easier to inspect or discard an attempt.

**First experiment.** Let an agent reorder deliveries. If it also changes the original deadline, reject the patch, keep the original order intact and request a human decision.

## 5. Replay real demand before connecting providers

A command-line tool could import sanitised quota readings and replay the same workload under several policies. Teams could compare waiting time, retries, completed reviews and estimated costs before committing to a provider.

**First experiment.** Replay a week that includes a quota reset and a missing reading. Label gaps explicitly and keep subscription percentages separate from token counts. Export the results as JSON so a team can repeat the comparison in CI.

## 6. Check whether the result works in practice

The delivery validator accepts the stated arrival time. An independent calculation using journey times and time spent at each stop could catch plans that look punctual on paper but are impossible to drive.

**First experiment.** A driver leaves at 08:50. The journey takes 28 minutes. The plan claims an 08:58 arrival for a 09:00 deadline. Report the earliest possible arrival of 09:18 and flag the missed deadline.

## What would help you most?

[Open an issue](https://github.com/AmigoUK/Ai-Router-Starter/issues/new) with a small synthetic scenario, the current decision and the decision you expected. Please leave out credentials, customer data and private session logs.
