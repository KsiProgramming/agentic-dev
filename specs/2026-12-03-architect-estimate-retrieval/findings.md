# Findings: phase 9.6 real runs

Real runs on **GitHub Copilot** (the connection of the Default workspace), 2026-12-03, through
`POST /architect/drafts` on the local stack, repo `KsiProgramming/GildedRoseKata`. Not run: a chat
turn on a stored workflow (it needs a workflow in the Default workspace; the unit and e2e tests
cover the chat proposal's estimate).

## Run 1: a goal a template fits

Goal: "Document every module of the repo and open a PR after my approval".

- `valid` in 1 round of 3. The Activity tab shows `get_repo_profile`, `search_templates`,
  `search_runs`, `list_primitives`, `list_custom_nodes`, a second `search_templates`, then one
  `propose_ops` with `from_template: generate-docs`. **The model used the template unprompted**,
  so the open question in requirements ("does it use `from_template` unprompted") needs no
  instruction change.
- Based on Generate docs, with parameters fitted to the repo (`output_dir: docs`, C# notes). Every
  node has a rationale.
- Estimate: $0.19 to $0.30, 57.5 to 89.9 s active, 3 agents, basis `past_runs` (6 runs).
  The draft itself cost $0.0019 (40.8K tokens in, 1.6K out).

## Run 2: a goal no template fits

Goal: "Every night, check the repo for outdated dependencies and message me a short summary,
without changing any code".

- `valid` in 1 round. It looked at the templates twice, built a single read-only agent from
  primitives and said so: "No template fits ... this draft must be started manually". Page shows
  "Built from primitives".
- Estimate: basis `list_prices`, `agent_1` unpriced (a Copilot node with no baseline), so the cost
  reads "At least $0.00" and the time 45 s to 3 min from the allowance. This is the designed
  unpriced path, honest but not useful: a lower bound of zero says little.
- The Architect's own summary quotes "$0.00-$0.00", dropping the lower-bound caveat. Its
  instructions say to name the platform's estimate; they do not say to keep "at least".

## Accuracy check

Generate docs, active time: the four completed runs in the Default workspace took 73, 84, 68
and 110 s. The estimate (57.5 to 89.9 s) holds three of four. Cost was not cross-checked: the
query I ran summed the wrong event field and returned $0 for every run, so cost accuracy is
**not verified**. The token allowance and duration constants for a node with no history
(run 2) have no real run to be compared with yet: they stay placeholders.

## Found only on the real screen

At 1440 px the two estimate tiles sat in a six-column strip and cut their values ("$0.193 – $..."),
and at 375 px "At least $..." and "45s – 3m ...". No unit test sees a width. Fixed: the estimate is
its own two-tile strip and `StatTile` takes `wrap`. Lessons 19.

## Other fixes found by running the whole stack

- The repo profile button of a run had no accessible name that the specs (9.1) look for
  (visible text beats `title`): it now has an `aria-label`.
- Four worker tests expected a PR title that 13.13 had replaced.
