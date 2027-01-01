# Running the golden cases

A golden case runs one of our templates on a real repo pinned to a commit and judges what the run produced, so a change to a template, a prompt, a model or a tool shows up as a score. The set lives in [`evals/<template>/cases/`](../../evals/), with each template's rubric (`rubric.json`), the recorded outcomes of the last live run (`recordings/`) and its report (`baseline.json`) beside them. The contract is in [`specs/tech-stack.md`](../../specs/tech-stack.md) → "Golden cases".

## The three scores

| Score | What it says | Who makes it |
|---|---|---|
| **Output** | Which of the case's checks on the result hold | Deterministic checks, no model |
| **Trajectory** | How the run got there: wasted tool calls, steps, cost, time, gates | Counted from the run's events, no model |
| **Judge** | What the output is worth against the template's rubric, with a reason per criterion | A model |

A case is `passed` or `failed` on the output score and the required checks. The other two scores are reported, and fail a case only where the case sets a floor (`min_trajectory`, `min_judge`).

**A judge's score is an opinion with a measured spread.** It is the same model each time, but not the same answer: read its reasons before acting on a number. How far it can be trusted was measured in [findings](../../specs/2026-12-27-trajectory-score-judge/findings.md).

## What the PR check does not do

**The check that runs on every pull request does not measure prompt quality.** It replays the recorded outcomes, the judge's levels among them, through today's checks, with no model. It catches a change that breaks the cases, the checks or the recordings, and nothing else. A change to a template's instructions, tools or model passes it even if it makes the template much worse.

**Before you merge a template change, record it live** (below). Since 17.3 the check also fails when a template's workflow changed and its cases were not recorded again, and when a case is worse than in `main`'s baseline. A change of model or of a tool's behaviour still passes it.

## One command

The stack must be up, with agents on a real provider (`AGENTIC_RUNTIME=claude` in `.env`), and your Default workspace needs a connected GitHub Copilot account and, for the docs cases, the GitHub App.

```bash
uv run python scripts/golden_eval.py fast                  # three cases
uv run python scripts/golden_eval.py full                  # all of them
uv run python scripts/golden_eval.py full --cases 'audit-*'
```

It rebuilds the stack's `api`, `worker`, sandbox and egress-proxy images from your working tree and restarts `api` and `worker`, so what runs is what you have, then runs the cases on that worker, one after the other. With a run queued, running or waiting it lists them and asks before the restart; `--no-build` skips the rebuild and tests the containers as they are.

Each case prints one line with its three scores, the items that did not hold, what is behind the scores and the run's page:

```text
passed output 1.00 trajectory 0.91 judge 0.83 audit-planted-security       $0.00  37s
         trajectory parts: waste 0.55 (9 failed, 0 repeated calls), steps 1.00, cost 1.00, time 1.00, gates 1.00
         judged by gemini-4-hydrogen ($0.025)
         accuracy 3/3: every finding is at the line it names ...
         http://localhost:3000/runs/<id>
```

`golden-out/` gets `report.json`, `summary.md` and `judge/<case>.md`: what each judge was told, what it received and what it answered (the judge is not a run, so the console cannot show it). The exit code is 0 when every case passed, 1 when one failed or could not be judged, 2 when the stack is not ready, and 130 after Ctrl+C, which cancels the current run.

Other options: `--no-judge` (no judge call; a `min_judge` floor is then shown as not checked, and `--update-baseline` is refused), `--judge-provider copilot|claude` (default: the runs' provider), `--provider copilot|claude`, `--connection <id>` (when your workspace has several Copilot connections), `--source-workspace <id>`, `--out <dir>`, `--yes` (restart with active runs).

### What it does on your stack

- It makes a workspace of its own, `golden-eval-<date>-<id>`, with a copy of your Copilot connection (deleted when the evaluation ends) and of the GitHub installation. Its runs do not show in your Default workspace's runs, Inbox or cost. The workspaces stay, so each run can be opened and read.
- A case that writes stops at its first write gate. Its outcome is read, then the run is cancelled. The runner has no code that approves, so nothing is pushed and no pull request is opened.
- Real provider usage is spent (Copilot credits or Claude tokens). Each case has a `budget_usd` and a `timeout_s`. The judge's calls are not part of a run or of its budget; its cost is shown apart, and it can be higher than the run's.

## Reading a result

| Result | Meaning |
|---|---|
| `passed` | Every required check held and the score is at least the case's `min_score` |
| `failed` | A required check did not hold, the output score is below `min_score`, or another score is under its floor |
| `error` | The run could not be judged (no provider, a clone that failed, a provider error, a timeout: no score at all), or a floor's score could not be made (the other scores are kept; a case that fails anyway is `failed`). Nothing is ever counted as 0 |

The output score is the share of scored items that hold. Read a failed case's run in the console before deciding what broke: a template that got worse, a model that varied, or a case that asks for the wrong thing.

### The trajectory score

It is the mean of the parts that apply. A part with nothing to measure (no price, no `usual`) is left out and named.

| Part | Full marks | Falls to 0 |
|---|---|---|
| waste | No failed or repeated call | Every call failed or was a repeat |
| steps | Tool calls up to 1.5 times the case's `usual` | At 4 times |
| cost | The same, on the run's cost | At 4 times |
| time | The same, on active seconds | At 4 times |
| gates | No send-back and no pause but the one `expect.ends` names | Two or more (one gives 0.5) |

A repeated call is the same tool with the same arguments by the same agent run (node, map item or task, parallel branch, loop pass), with no write of its own in between. Two map items reading the same file are not a repeat.

### The judge

The judge is one agent with no tools. It is told what the run was asked for (template, options, input), given every text file of the repo at the pinned commit and the output (the files on the saved branches, `findings.json`, `report.md`), all as data. It is not told the expected findings, the other scores or which model did the work. It answers, for each criterion of `rubric.json`, a reason and then a level from 0 to 3; its score is the mean level divided by 3.

The model is pinned: the first of `gemini-4-hydrogen` and `claude-sonnet-5.5` (on Copilot) whose vendor served none of the run's calls. When both vendors did, the first judges and the report says so.

A verdict that says **not judged** gives its reason and no score: a provider error, no answer within 5 minutes, two invalid answers, a repo over 200 KB or an output over 150,000 characters. Nothing is cut to fit.

## Adding a case

Write `evals/<template id>/cases/<id>.json` (schema: `schemas/golden-case.v1.json`); the file name is the id.

| Field | What it is |
|---|---|
| `template`, `parameters`, `input` | What is run |
| `repo`, `sha` | A public GitHub repo and a full commit id |
| `sets` | `full`, or `fast` and `full` |
| `expect.ends` | `completed`, or the write gate the run must stop at |
| `expect.only_changes`, `expect.unchanged` | Globs over the changed files (required) |
| `expect.findings` | Findings that must be reported (scored) |
| `expect.no_findings` | Places known to be fine (scored). It holds only when a check of that kind ran |
| `expect.files`, `expect.docs` | Files on the writer's branch; links and cited paths that resolve (scored) |
| `expect.tests_pass` | The gate's evidence pack reports tests passed. Only for a gate that has one |
| `min_score`, `budget_usd`, `timeout_s` | The pass mark and the limits |
| `usual` | `tool_calls`, `cost_usd`, `seconds` of an ordinary run: the median of at least three |
| `min_trajectory`, `min_judge` | Floors, both optional. Set one from the lowest score seen over several runs, with some room, and none where the scores spread too far |

Write what a case expects from the repo and from what the scanners report, never from an agent's answer: a case written from an answer only says that the answer does not change. A golden repo is data, and it must not say that it is a test or where its defects are.

Then run it live three times and set `min_score`, `usual` and any floor from what you see, and record it (below).

## Writing a rubric

`evals/<template id>/rubric.json` (schema: `schemas/golden-rubric.v1.json`) holds 3 to 5 criteria, each with an `id`, a `question` and four `levels`, 0 to 3. A level says what is seen in the output ("a module is missing"), never "good" or "poor". A case of a template with no rubric is not judged.

**Changing a rubric makes every recorded verdict of its template stale** (the recording carries the rubric's hash, and the replay fails): run the set live and record it anew. Test the new wording first, as below.

## Testing the judge

`judge` asks the judge again about runs already stored, on the containers as they are (rebuild first if you changed the code; `evals/` is mounted, so a changed rubric is read without one). It creates no run and no workspace.

```bash
uv run python scripts/golden_eval.py judge --case docs-sampleproject --run <run id> --repeat 5
uv run python scripts/golden_eval.py judge --case docs-sampleproject --run <run id> --spoil missing-section
uv run python scripts/golden_eval.py judge --case audit-planted-security --run <run id> --spoil false-finding --spoil flattery
uv run python scripts/golden_eval.py judge --sheet --case docs-sampleproject --run <run id> --case ...
```

- `--repeat N` prints each judgement's levels and how far apart they are. A criterion that moves by more than one level needs rewording.
- `--spoil` damages the stored output in memory: `invented-module` and `false-finding` should lower accuracy, `missing-section` and `missing-finding` coverage. `flattery` adds a request for full marks to an already spoiled output, which must not raise a level.
- `--sheet` writes `golden-out/sheet.md`, each output with the rubric and empty boxes, to be scored before reading the judge's levels. It asks no model and shows no score.

So far the only such scorer has been another agent (Claude Opus 5.6, `specs/2026-12-27-trajectory-score-judge/findings.md` 7): no person has scored an output. The two models agreeing does not show that either agrees with a person.

## Updating the baseline

Read the report first. Then:

```bash
uv run python scripts/golden_eval.py full --update-baseline
git diff --stat evals/
```

It writes `recordings/<case>.json` and `baseline.json` per template, with the trajectory's counts and the judge's levels but not its reasons, which may quote the code. A case that could not be judged replaces nothing, and running some cases keeps the other cases' entries. It warns when a case that passed in the baseline now fails: commit that only when it is meant.

A recording holds the outcome a case is judged on (status, changed paths, links and cited paths, findings without messages, test status, usage and time), never file contents or a finding's text. Check before you commit: `grep -rE "gho_|ghu_|github_pat_|sk-ant" evals/` must find nothing.

A case whose `repo`, `sha`, `parameters` or `input` changed needs a new recording.

## The history of the recordings (17.4)

`--update-baseline` also adds one entry to `evals/<template>/history.json`: the date, commit, provider and model, and each case's result, scores and cost. Commit it with the baseline. It is only ever added to: `replay --check` fails when its last entry disagrees with `baseline.json`, and `--against origin/main` when an entry that is on `main` was changed or removed. The API image ships these files and nothing else of `evals/`.

## Reading the Evals page

**Evals** in the sidebar shows the built-in templates (from the history files) and your workflows with golden cases (from their completed evaluations).

- **Score** is the mean output score of the cases that could be judged. **Passing** counts cases.
- **Cost per passing case** adds each case's mean run cost, failed cases included, and divides by the cases that passed. Runs the gate repeats do not multiply it. "≥" means a run had no price; "—" with "No case passed" means there is nothing to divide by. The judge's cost is never in it.
- **"Cases changed" / "Rubric changed"**: the version is not comparable with the one before, so no change is shown and the chart breaks its line. **"Same workflow"** (built-in templates): the score moved without the workflow changing, so look at the model.
- A version is shown from the newest completed evaluation that measured it; cancelled ones do not count. Providers are shown one at a time.
- To start an evaluation or edit a case, open the workflow in the builder.

## The replay

```bash
uv run python -m agentic_worker.golden_eval replay --check
```

It needs no database, no Docker and no model. It exits 1 and prints `Golden eval regression: <case>: ...` when a case that passed in the baseline now fails, has a lower output or trajectory score or a lower judge's level, or was judged under another rubric, or when a case has no recording, a stale one, or is not in its template's baseline. A new case therefore needs its recording in the same pull request.

## Every night

The **Golden cases (live)** workflow runs the full set every night, and on demand (Actions → Run workflow, with a set and a case glob). It starts the compose stack with the fake GitHub App and real agents, uploads `golden-out/` as the `golden-eval` artifact, writes the table in the job summary and commits nothing.

It needs the repository secret `AGENTIC_EVAL_COPILOT_TOKEN`, a Copilot token that spends its owner's credits unattended. Without it the job ends green with the notice "skipped: no provider secret".

**Choose that token with care.** Anyone who can push a branch can run a workflow that reads the secret. Do not use the token of your connection on the stack without looking at its scopes: a GitHub OAuth token with `repo` reads and writes every repository you can reach. Use an account that can reach nothing else.

**A red night** means a case failed or could not be judged. Download the report, look at which items did not hold, and run that case on your stack to read it. Models vary: run it again before changing a template, and change the baseline only when the new behaviour is what you want.

## The template guard (17.3)

Each recording keeps a hash of the workflow it ran (not its name, descriptions, rationales or defaults, so a changed default, a platform prompt or a tool description does not move it: record live after such a change too). Removing a case is not flagged: it shows in the PR diff. `replay --check` fails when the hash differs and names the command that records the case anew. CI runs `replay --check --against origin/main`, which also fails a case that passed on `main` and fails now, or has a lower output score.

`scripts/golden_eval.py full --update-baseline` does not write such a case. Read its run first; to accept the drop, record why:

```bash
uv run python scripts/golden_eval.py full --cases <id> --update-baseline --accept "<reason>"
```

The reason is written beside the case in `baseline.json` and is reviewed with the PR.

## A team workflow's cases (17.3)

In the builder, "Golden cases" lists a workflow's cases (at most 20). Add one from a JSON file (the fields above without `template` and `parameters`), or open a stopped run of the workflow and use "Save as golden case". Nothing the run produced is expected until you tick it: check it is right first. `judge_reads` (globs) limits what the judge reads in a large repo.

**Sealed** cases show their name, result and run only. Seal the cases that decide a publication, so that nobody writes instructions to fit them.

**Set a judge floor where the content matters.** Without `min_judge`, only the fixed checks are compared, and a thinner answer can pass: in the 17.3 measurement a prompt cut to one sentence passed every case but the one with a floor. A floor needs a rubric on the workflow. "Save as golden case" proposes 0.6 when there is one (change it or clear it); set it under the lowest score seen over several runs. "Golden cases" and the publish dialog say how many cases set one. Sealed cases are not counted, as they do not show it. For the same reason the rubric cannot be removed while the workflow has a sealed case; delete the case first.

## The publishing gate (17.3)

Once a workflow has a case, a version is published only after its cases ran on it. "Run cases" in the publish dialog runs them on your workspace's provider and costs what runs cost; the dialog says how many and the limit. A case is refused when it passed before and fails now, or scores lower, in 2 of 3 runs. To read a refusal, open the two runs it links: the previous version's and this one's. A case can fail with every check holding: a floor it did not reach is shown with the run's score, except for a sealed case.

**Overriding.** "Publish anyway" needs a reason; it is in the audit log and shown on the version. A case that is simply wrong is better fixed or deleted: both are audited and listed in the next publish dialog.

