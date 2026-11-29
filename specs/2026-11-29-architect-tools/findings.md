# Findings: the Architect probe on Copilot (9.2)

Run on 2026-11-29 on the local stack (worker rebuilt from this branch, `AGENTIC_RUNTIME=claude`), in the Default workspace, on a person's personal Copilot connection, with `agentic_worker.architect_probe` run inside the worker container. Repo `KsiProgramming/GildedRoseKata` (a C# kata) at the commit 9.1 profiled. Goal: "Audit the Python module and open a PR that fixes its lint findings" (the repo has no Python module, on purpose).

## The calls, in order

| # | Call | Answer |
|---|---|---|
| 1 | `get_repo_profile {repo}` | 4,512 chars: the real repo at its SHA, a C# summary, its .NET modules and checks |
| 2 | `list_primitives {}` | 10,692 chars, the whole catalog |
| 3 | `list_custom_nodes {}` | 541 chars, the workspace's two composites |
| 4-7 | `list_primitives {kind}` for `tool`, `agent`, `gate`, `sequence` | 6,521, 6,852, 9,745 and 483 chars |
| 8 | `validate {spec}` | `valid: false`, one issue: `github.openPR needs from_node` (`reference`, `root.steps[6]`) |
| 9 | `validate {spec, ops}` | `valid: true`, 8 nodes |

No tool answer was an error and none was truncated. Totals: 18 input and 3,594 output tokens as Copilot reported them, $0.0032, 58.6 s, 962 events. The model Copilot reported was `gpt-6-luna` (the workspace default, `auto`).

## Reading it

- It called all four tools in the order it was told, with well formed arguments, and used the intent `description` on every call.
- `validate` found a real issue in the first draft and the next round fixed it: the first complete draft had no `from_node` on its `github.openPR` step, which only the validator knows. Round two repaired it with `ops`.
- The final text is grounded. It says the profile shows C#/.NET modules and no Python, and builds for `src/Core` and `tests/Core.Tests` instead of following the goal's wording. Every primitive and tool it names exists (`repo.list_modules`, `scan.lint`, `repo.commit`, `github.openPR`, a gate). It says no composite fits, and names none that does not exist.
- Isolation: the same tools on the E2E workspace answer "No profile is stored for that repo (or that commit) in this workspace." and list only that workspace's own composites.

## Decisions it settles

- **The probe's model:** left on the workspace's `copilot_model`, else `COPILOT_MODEL` (`auto`). The run was good enough that nothing argues for pinning one; 9.3 decides the Architect's model when it has structured output to judge.
- **`validate`'s argument shape:** the flat object worked on Copilot's custom tools, including `spec` with `ops` together.

## Not shown

- Claude was not run. Only one run on one repo, so the number of rounds to a valid draft is one sample.
- The `description` of the 2nd and 3rd composites was not used by the agent: it chose none. Whether it would call one that fits is for 9.3's evaluation set (9.10).
