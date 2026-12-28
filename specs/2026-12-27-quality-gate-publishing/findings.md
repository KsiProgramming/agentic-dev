# Findings: Quality gate on publishing

Measured on 2026-12-28, on the local stack, with GitHub Copilot as the provider and the GitHub App
against `pypa/sampleproject` (and `gildedrose` for the sealed case) at pinned commits.

## The demo

A workflow created from "Generate docs", with its rubric and three golden cases:

| Case | What it checks |
|---|---|
| `docs-judged` | output checks and a judge floor of 0.6 |
| `docs-sealed` | sealed, output checks only |
| `docs-plain` | output checks only |

## The refusal

1. Version 1 was evaluated (3 of 3 passed) and published as a template.
2. Version 2 cut the instructions of `document_module` to one sentence. Its evaluation ran
   `docs-judged` twice, both failed: the judge gave 0.44, under the floor of 0.6.
3. Publishing version 2 was refused with `409 scored_worse`, naming `docs-judged` with its result
   before and after. The sealed case showed only its name, result and runs.
4. Version 3 (version 1 restored) was evaluated, 3 of 3 passed, and published.

The output checks alone did not catch the weak prompt: `docs-plain` and `docs-sealed` passed. The
weak version wrote a page of 177 bytes where version 1 wrote 2976, and only the case with a judge
floor saw it. A team that wants the gate to notice a thinner answer must set a floor, so the
console now says how many cases set one, proposes one when a case is saved from a run, and shows
the floor a refused case did not reach (before, it read "Passed 100%" then "Failed 100%").

## False refusals

10 evaluations of an unchanged version (version 4, version 1 restored) against the published
version 3: **0 of 10 refused**. The rule in "Open questions" (more than 1 in 10) did not apply.

- `docs-sealed` failed its first attempt in 3 of the 10 evaluations (score 0.95 to 0.96, under its
  minimum of 1.0) and passed both repeats, so the confirmation in 2 of 3 is what kept these three
  from refusing the version. A rule that refused on one failed run would have refused 3 of 10.
  The cause is in the template, not in the case or the check: see "The sealed case's first-run
  failures" below.
- The three cases are one repository family and one template. The number says little about a
  large repository or a review workflow.

## The sealed case's first-run failures

All three failures were one item: `docs/src-Core.md` cited
`ProposedCode/ItemMaturingPolicy.cs`, while the file is
`src/Core/ProposedCode/Domain/ItemMaturingPolicy.cs`. The check is right. The instructions of
`document_module` did not say how to cite a file, so they now ask for the full path from the
repository root, as the tools return it, never shortened.

Measured with `docs-gildedrose` (the same repository, commit and checks), on Copilot, no judge:

| | Runs | Failed |
|---|---|---|
| Before (the sealed case's runs on version 4) | 16 | 3 |
| After the new instruction | 16 | 1 |

**The new instruction did not remove the failure.** The one that remained is the same kind: it
cites `src/Core/ProposedCode/ItemMaturingPolicy.cs`, now from the root but still without
`Domain/`. The tools had returned the right path, and the file's namespace
(`GildedRoseKata.ProposedCode`) has no `Domain`, so the model seems to build the path from the
namespace. 1 against 3 of 16 is too few runs to say the rate went down. The wording was not
tuned further.

So a case of this repository can still fail its first run, and the confirmation in 2 of 3 is
what keeps that from refusing a version.

Both docs cases were recorded live again with the new instruction: both passed with an output
score of 1.00. The judge gave 0.89 to each, against 0.89 (`docs-gildedrose`) and 0.78
(`docs-sampleproject`) in the recording before.

## Override, case from a run, built-in guard

- A weak version (5) was evaluated, refused, and then published with a reason. The template history
  shows `gate.state: override` with the reason, and the audit log's `template.published` entry holds
  the reason, the refusal code and the worse case.
- A case was proposed from an ordinary run of version 6 that stopped at its gate. Nothing was
  ticked. With the files it wrote, `docs/**` and `docs` ticked, it was saved and evaluated: it
  passed on version 6, and on the published version 5.
- Changing one instruction of "Generate docs" made `replay --check --against origin/main` fail on
  `docs-gildedrose` and `docs-sampleproject` ("the template's workflow changed since the
  recording"). The change was reverted.

## Times and costs

| Evaluation | Runs | Time |
|---|---|---|
| 3 cases, none repeated | 3 | 3 min 20 s to 4 min 10 s |
| 3 cases, one repeated twice | 5 | 6 min 30 s to 7 min 20 s |

- Cases run one after another, about 70 s each, so a workflow with 20 cases takes over 20 minutes.
- The estimated run cost was $0.002 to $0.003 for an evaluation. Copilot bills premium requests,
  so this is an estimate at list price. It counts the case runs only: the judge's calls are not in
  it, and the evaluation does not show what they cost.
- The live recording of the six built-in cases cost an estimated $0.03 for the runs and $0.30 for
  the judge, and all six passed.

## Follow-ups

- An ended evaluation run still offers Rerun and rating, which the API refuses.
- Show what the judge cost in an evaluation.
- Cases run one at a time. Running several at once would shorten an evaluation.
- The roadmap's "Next up" line still names Milestones 9 and 14 and asks for its own PR, and #263 is
  out of date.
