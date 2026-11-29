# Choose which findings go back

Roadmap phase: 13.12
Branch: plan/13.12-choose-findings-back

## Context

With 13.6 the review sends findings at or above `block_at` back to the writer on its own, and everything else reaches the gate as comments a person can only dismiss or leave. A person who wants a medium finding fixed, or wants only two of five comments acted on, has no way to say so. They must approve and fix it later, or reject. This phase gives the approver that choice at the gate (principle 3: a person decides what happens to the work) without a second way of counting passes (lessons 13).

Builds on 13.6 (`review` on a gate, `ReviewComments`, dismissals), 13.3 (the round counter under `<gate>.evidence`) and 7.8 (a request for changes, `## <item>` text as the loop's next input). Nothing it depends on is open. It changes what the writer receives, so lessons rule 1 applies: the phase is done only once a real run has been read in the console.

## Scope

### In scope

- **A three-way mark per comment** at a waiting gate with `review`: send back, dismiss or leave (default leave). This replaces 13.6's Dismiss toggle, and the existing `dismissed` behaviour is kept.
- **Preselection:** when the gate opens with a send-back left, blocking comments start as "send back". Comments dismissed in an earlier pass start as "dismiss". All the others start as "leave".
- **"Send N back"** completes the gate as a request for changes: `{decision: "changes", source: "person", send_back: [fingerprint], comments}`. The writer's next input holds exactly the chosen findings, in the same `## Review` lines the review writes (`review_gate.send_back_comments` on the chosen subset), including findings below `block_at`. Left and dismissed findings are not sent.
- **One round counter.** A person's send-back uses the gate's counter (`RunState.rounds`, key `<gate>.evidence`) with `rounds_left = min(max_rounds - used, passes left)`, so it never uses the loop's last pass. With no round left, "Send N back" is disabled and gives the reason.
- **`review` and `on_changes` may share a gate.** The person's own comments (`## <item>`) and the chosen findings (`## Review`) go back in one request, which counts once on the shared counter. Because a person's request now counts on that counter, `evidence` and `on_changes` may share a gate too. The SDD builders ("Build from a Jira issue", "Build from a spec file") set `on_changes: max_revisions` on `approve_pr` when `review` is on.
- **Dismissals carry to later passes.** A fingerprint dismissed in one pass of a run starts out dismissed when the same gate shows it again. The review does not send it back on its own (it is shown, not blocking). Dismissals are allowed on a send-back as well as on an approval.
- **API:** `POST /runs/{id}/approvals` takes `send_back` (fingerprints) with `decision: "changes"`. Refused with `422`: `send_back_not_allowed` (a gate with no review, or a decision other than `changes`), `unknown_send_back`, `duplicate_send_back`, `send_back_and_dismiss` (a fingerprint in both lists). Refused with `409` when no round is left. `GET /runs/{id}/gate`'s `review` adds `dismissed_before` (fingerprints) and `rounds_left` (already present) for the web to preselect. `gate_decided` carries `send_back`. The audit records `gate.findings_sent_back` (actor: the workspace until users exist, `details.findings`).
- **Web:** the three-way control in `ReviewComments` (dock review sheet, Inbox review, review sheet beside the diff), the "Send N back" button in the decision controls, and the same action in the Inbox's decision bar. It uses the current marks, so the approver can send the preselected findings without opening the list. A decided gate shows "Sent back" or "Dismissed" on its rows. The console step reads "Sent back by you" (`source: "person"`, `send_back`).

### Out of scope

- Editing a finding's text before it goes back. A person adds their own words through `on_changes` comments.
- Carrying dismissals across runs or reruns (a rerun is a new run; `ideas.md` if wanted).
- Users and roles: the actor is the workspace, as everywhere until sign-in exists (roadmap header).
- Sending findings back from a gate with no `review` (a selection gate, 6.7, is the tool there).

## Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Counter | A person's send-back, with or without their own comments, counts once on `<gate>.evidence`; `on_changes` still caps the person's requests | Lessons 13: two mechanisms that send work back count together; the last pass stays unused |
| `evidence` + `on_changes` | Allowed, superseding 13.3's refusal (decisions-log row) | 13.3 refused it because a person's requests were counted by pauses. They now count on the shared counter, so the reason is gone, and the SDD templates need both on `approve_pr` |
| Input shape | Chosen findings use `send_back_comments` (one `## Review` line each: severity, `path:line`, lenses, message); a person's comments follow as `## <item>` | One shape for the writer whether the review or a person sent it; the lead is already told `## Review` is data (13.6) |
| Fingerprints, not indexes | `send_back` and `dismissed` name fingerprints the gate showed this pass | Same rule as `dismissed` (13.6); stable across a resume |
| Carried dismissals | Read from the run's earlier approvals of the same gate; such a finding is shown pre-dismissed and is never blocking | A person's dismissal would mean nothing if the next pass sent the same finding back automatically (principle 3) |
| Default mark | Leave, except that blocking comments are "send back" while a round is left and earlier dismissals are "dismiss" | Chosen in the interview; nothing goes back that the approver did not see marked |
| Inbox | "Send N back" in the Inbox decision bar, from the current marks | Chosen in the interview; one Inbox clears every waiting gate (success measure) |

## Open questions

- None. The carried-dismissal rule (a dismissed fingerprint is never blocking again in that run) goes beyond what the roadmap row says. It is written into tech-stack in this phase's PR.
