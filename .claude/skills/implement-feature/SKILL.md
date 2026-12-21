---
name: implement-feature
description: Build a planned roadmap phase (specs/YYYY-MM-DD-<slug>/ with requirements.md, plan.md and validation.md) in a fresh context. Hands the whole build to the feature-implementer agent (Sonnet, medium effort), relays its questions to the user, and reports what it delivered and verified. Started only by the user with /implement-feature [phase or spec folder].
argument-hint: "[phase or spec folder]"
disable-model-invocation: true
---

# Implement a planned feature

Planning runs in the user's session on Opus at high effort. Implementation runs in the `feature-implementer` agent (`.claude/agents/feature-implementer.md`), which sets Sonnet at medium effort and starts with a fresh context. It reads `CLAUDE.md` and the specs itself, does the whole build, and starts helper agents for research, parallel work and review.

Your job in this session is to launch it, relay its questions, and report. Do not build, review or test the phase yourself, and do not redo what the agent reports. This keeps the cost and the context of this session small.

## 1. Find the phase

Read `$ARGUMENTS` (a phase number such as `15.1`, or a spec folder). Without it, use the spec folder that the current branch touches:

```bash
git diff --name-only origin/main...HEAD -- 'specs/*/requirements.md'
```

If there is none, use the newest `specs/<date>-<slug>/` whose phase is not `✅ Done` in `specs/roadmap.md`. Read only the `Roadmap phase:` line and the title in its `requirements.md`. If the folder has no `plan.md` or `validation.md`, stop and suggest planning it first with `plan-feature`.

Check `git status --short` and the branch. If there are uncommitted changes, ask the user with `AskUserQuestion` before launching: the agent commits as it goes.

Tell the user in one line which phase is being built, on which branch, and that it runs in a fresh Sonnet agent at medium effort.

## 2. Launch the agent

Start one `Agent` call with `subagent_type: "feature-implementer"` and `name: "implementer"`. Do not set `model` or `effort`: the agent file sets them. The prompt holds:

- the phase number and title, and the spec folder path
- the current branch, and whether its spec is committed there
- anything the user said about this phase in this session that the specs do not hold (decisions, constraints, what to leave out). The agent does not see this conversation, so pass the facts themselves, not "as discussed".

The agent runs in the background. Wait for its notification; do not poll it.

## 3. Relay questions

When the agent's report starts with `NEEDS USER INPUT`:

1. Tell the user in two or three lines what is done so far.
2. Ask its questions with **one** `AskUserQuestion` call. Keep the agent's headers, questions and options, with its recommendation first. Add context only if a question would not make sense on its own.
3. Send the answers back to the same agent with `SendMessage` to `"implementer"`. Give each answer next to its question, and add any notes the user typed. The agent keeps its context and continues.

If the report is marked partial because the agent hit its turn limit, send it `SendMessage` to continue. If it fails or stops with no report, tell the user what happened and ask whether to resume it or start a new one. Never finish its work in this session.

## 4. Report

When the report starts with `DONE` or `BLOCKED`, give the user its content (the agent's report is not shown to them):

- the phase and the branch
- the intent and the ledger with its evidence
- the commits
- the reviews, with what was fixed and what was rejected
- the flags
- anything left to do

Give flags and anything unproven first if there are any. Then offer the `open-pr` skill. Do not push or open a PR unless the user asks.
