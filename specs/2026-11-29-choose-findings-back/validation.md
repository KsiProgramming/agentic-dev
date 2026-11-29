# Validation: Choose which findings go back

## Done when (from roadmap)

> At a gate with review comments, an approver sends two chosen findings back, and the writer's next input holds exactly those two under `## Review`; findings left or dismissed are not sent

## Automated checks

Engine (`packages/engine`):
- [ ] The writer's next-pass input holds exactly the two chosen findings' `## Review` lines, one of them below `block_at`. A left finding and a dismissed finding are absent (an assertion on the agent's request, lessons 1).
- [ ] A person's send-back adds one to `rounds[<gate>.evidence]`, shared with the checks' and the review's send-backs. With no round left, or on the loop's last pass, it is refused and nothing is sent.
- [ ] `review` + `on_changes` on one gate validates. One request carries `## Review` and the person's `## <item>` sections and counts once. `evidence` + `on_changes` validates. `select` + `review` is still refused.
- [ ] A fingerprint dismissed in pass 1 is shown in pass 2 with `dismissed_before` and is not blocking, so the review does not send it back on its own.
- [ ] A restart between `gate_decided` and the gate's checkpoint sends the same findings.
- [ ] The SDD builders with `review` set `on_changes` on `approve_pr`, and the specs they build validate.

API and store (`packages/api`, `packages/store`; run from the package directory):
- [ ] `422` `send_back_not_allowed`, `unknown_send_back`, `duplicate_send_back`, `send_back_and_dismiss`. `409` when no round is left. `dismiss_not_allowed` no longer fires for a `changes` decision at a review gate.
- [ ] `gate_decided.send_back`, `approvals.send_back` stored, audit `gate.findings_sent_back` with `details.findings`.
- [ ] `GET /runs/{id}/gate` carries `review.dismissed_before`.

Web (`web/`):
- [ ] `pnpm lint && pnpm typecheck && pnpm test`: three-way control (radiogroup, keyboard), preselection from `blocking`/`rounds_left`/`dismissed_before`, "Send 2 back", disabled with a reason when no round is left, error sentences, Inbox decision bar action, timeline "Sent back by you".
- [ ] `pnpm test:e2e`: send two findings back from the review sheet and from the Inbox. `a11y.spec.ts` (axe) and `layout.spec.ts` stay green.
- [ ] `uv run` lint, type check and the engine, store and API suites, with no new failures beyond the known red ones (memory: known red tests on main).

## Manual / demo checks

- [ ] **Done when, on a real run** (lessons 1; required by the roadmap header for a phase that changes what agents receive): `AGENTIC_RUNTIME=claude`, an SDD run with `review` on. At `approve_pr`, mark two comments "Send back" (one medium), one "Dismiss" and the rest "Leave", then click "Send 2 back". In the console's Activity tab, the writer's next input holds those two lines under `## Review` and nothing else from the review. The next gate shows the dismissed one pre-marked "Dismiss".
- [ ] The gate's step reads "Sent back by you". The audit log has `gate.findings_sent_back` with the two fingerprints.
- [ ] Look at the review sheet and the Inbox at 375 and 1440 px, light and dark. The control fits on one row, with no horizontal page scroll.

## Merge criteria

- [ ] All checks above pass locally, then in CI (CI minutes are limited: run the suites locally first).
- [ ] `tech-stack.md` (contract, UI, validation codes, decisions log) and `roadmap.md` (plan link) are updated in the same PR, and `CHANGELOG.md` has an entry under `[Unreleased]`.
- [ ] The real run above has been read step by step, and the PR says what it showed. If it went wrong in a way the tests missed, there is a `lessons.md` entry.
- [ ] Finding messages are shown as text, never markup (rule 11). No token or secret appears in an event.
