# Findings: the real Copilot run of 9.7

Run on 2026-12-03 on the dev stack, rebuilt from this branch (migration 0050 applied on start), with
GitHub Copilot as the provider, against a public kata repo. Read step by step through the API
(draft events, run, thread) because the console could not be driven from here.

## Autonomous, the happy path

- With the switch off, `POST /architect/drafts` in `autonomous` mode answers 422
  `autonomous_disabled`. With it on (`PUT /policy`), the same request is accepted.
- Goal "Document this repo", Draft and run, budget $2: the draft ended **valid**, based on the
  `generate-docs` template from 6 past runs, estimate $0.19 to $0.30, `launch = {started: true}`.
- The run it started has `trigger = architect` and `architect_draft_id` set, runs on Copilot, and
  stopped at the `approve` gate ("Open a pull request with the generated docs?"). Nothing was pushed.
- The draft's accepted workflow (`docs`) was created by the hand-off, with no one accepting it.

## Fallbacks

- Budget $0.01 against an estimate of $0.19: valid, `launch = {started: false, reason: over_budget}`.
- A goal no template fits: valid, `launch = {started: false, reason: not_from_template}`, no
  estimate. No run started in either case.

## Manual

- A Suggest only thread ("what would you change?") ended `answered` with no ops. The answer says
  the workflow is valid (the result of `validate`) and suggests scoping a step, in text.

## What tests had not shown

- Nothing wrong was found in the engine path. The tool errors in the worker log during the run
  (`read_file` on paths a C# repo does not have) are the Generate docs agents guessing paths, not
  something this phase changed.
- Not run here: the e2e specs and the 375 / 1440 px light and dark screenshots. They need the e2e
  stack with the fake runtime, and a second worker on this host would sweep the dev stack's kept
  sandboxes. CI runs them.
