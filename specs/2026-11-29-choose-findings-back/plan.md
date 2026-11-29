# Plan: Choose which findings go back

Order: contract, then engine, then API and store, then web (chosen in the interview). Main stays green after each group. Read `specs/lessons.md` (rules 1 and 13) before group 2.

## 1. Contract in the specs

- [ ] `tech-stack.md` → Gates and writers → Review (13.6): add **Send back (13.12)**. Cover the decision shape (`send_back`, `source: "person"`), the shared counter, the `422`/`409` codes, `dismissed_before`, carried dismissals never blocking, and `gate_decided.send_back`.
- [ ] `tech-stack.md` → Request changes (7.8) and Evidence policy (13.3): remove the refusals of `review` + `on_changes` and `evidence` + `on_changes`, and say that a person's request on such a gate counts on `<gate>.evidence`.
- [ ] `tech-stack.md` → Validation codes (13.6 line): drop `on_changes` from the list of things `review` refuses.
- [ ] `tech-stack.md` → UI design system → Review comments: the three-way control, preselection, "Send N back", the Inbox decision bar, "Sent back by you".
- [ ] `tech-stack.md` → SDD templates: `on_changes: max_revisions` on `approve_pr` with `review`.
- [ ] Decisions log: rows for the counter, `evidence` + `on_changes` (superseding 13.3's row), carried dismissals, and the default mark.
- [ ] `roadmap.md` 13.12: add `[Plan](2026-11-29-choose-findings-back/requirements.md)`.

## 2. Engine: send back, counter, carried dismissals

- [ ] `spec/models.py`: lift the `review`/`on_changes` and `evidence`/`on_changes` validators in `GateNode`. Keep `on_changes < max_iterations` (`_check_loops`). Update `test_a_review_cannot_share_a_gate_with_select_or_on_changes` (select only).
- [ ] `gate.py`: add `check_send_back(shown, decision, send_back, dismissed, rounds_left)` beside `check_dismissals`, raising `SendBackError` with the four codes. `check_dismissals` accepts `changes` on a review gate.
- [ ] `gate.py`/`review_gate.py`: build the request's text from the chosen findings (`send_back_comments` on the subset, uncapped list of the chosen ones) followed by `changes_text(comments)`. Fix the `gate_decided` payload (`source: "person"`, `send_back`, `dismissed`).
- [ ] `graph/compile.py`: a person's `changes` at a gate with `review` or `evidence` adds 1 to `rounds[<gate>.evidence]`, at the same place as the checks' send-back (line ~983). `_review` reads the dismissed fingerprints of earlier passes from the state (`evidence[<gate>.review].dismissed`, accumulated on each decision) and marks them not blocking, so `sends` ignores them. They go into the `shown` view as `dismissed_before`.
- [ ] Tests (`tests/test_review_gate.py`, `test_review_run.py`): assert what the writer **receives**: its next pass's input holds exactly the two chosen fingerprints' lines under `## Review`, one of them below `block_at`, and no left or dismissed finding. Also cover: the counter is shared with the checks and the review; no send-back on the loop's last pass; a carried dismissal is shown pre-dismissed and not sent back automatically; a resume after `gate_decided` decides the same; `review` + `on_changes` sends both sections in one request and counts once.

## 3. API and store

- [ ] `agentic_store/approvals.py`: store `send_back` (Alembic migration after `0042`, `approvals.send_back`). `ChangesNotAllowedError` no longer fires for a `send_back` at a review gate with a round left, and a new `NoRoundsLeftError` maps to `409`. Add an earlier-pass dismissals query for the runner.
- [ ] `agentic_store/audit.py` + `sink.py`: add `gate.findings_sent_back` (`details.findings`, count of dismissed).
- [ ] `agentic_api/runs/models.py` + `routes.py`: `send_back` on the approval body, the `422` codes from `SendBackError`, `409` for no round left, `review.dismissed_before` on `GET /runs/{id}/gate`, `send_back` on `gate_decided`.
- [ ] API tests (run from `packages/api`): each code, a happy path, and the audit entry.
- [ ] SDD templates (`templates/sdd.py`): `on_changes: params.max_revisions` on `approve_pr` with `review`. Template tests validate both builders.

## 4. Web

- [ ] `pnpm gen:api` (`web/src/api/schema.d.ts`).
- [ ] `use-gate-decision.ts`: replace `dismissed`/`toggleDismiss` with `marks: Record<fingerprint, "send" | "dismiss" | "leave">` and `setMark`, initialised from `blocking && rounds_left > 0` and `dismissed_before`. Derive `sendBack` and `dismissed`.
- [ ] `review-comments.tsx`: a three-option radio group per row (shadcn `ToggleGroup`, `role="radiogroup"`, keyboard operable, labels "Send back", "Leave", "Dismiss"). A decided gate shows "Sent back" or "Dismissed" as neutral badges.
- [ ] `decision-controls.tsx` / `gate-decision.tsx`: "Send N back" beside Approve, disabled with a reason when no round is left or nothing is marked. Approve still reads "Approve, N dismissed". Map the error codes to sentences that tell the person to reload.
- [ ] `inbox/inbox-view.tsx` / `inbox-review.tsx`: the same action in the Inbox decision bar.
- [ ] `timeline.ts`: "Sent back by you" for `source: "person"` with `send_back`.
- [ ] Unit tests (`review-comments.test.tsx`, `review-run.test.tsx`, `inbox-view.test.tsx`, `timeline.test.ts`), an e2e spec for sending two findings back from the review sheet and the Inbox, and the axe check.

## 5. Real run and wrap-up

- [ ] Real Claude run (`AGENTIC_RUNTIME=claude`): an SDD run with `review` on. At the gate, send back two findings, one of them below `block_at`, and dismiss one. In the Activity tab, read the writer's next input step by step and check that the next gate shows the dismissed one pre-dismissed.
- [ ] `CHANGELOG.md` under `[Unreleased]`. Add a `lessons.md` entry if the real run shows something the tests missed.
