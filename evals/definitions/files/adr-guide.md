# Architecture decision records

How our team records decisions.

## When to write one

Write an ADR when a choice is hard to undo: a new database, a new service boundary, a new public
API, or a library the whole codebase will depend on. A bug fix or a refactoring inside one module
does not need one.

## Where it lives

ADRs are Markdown files under `docs/adr/`, numbered `NNNN-short-title.md`. Numbers are never
reused. A superseded ADR stays in place and gets the status `Superseded by NNNN`.

## What it contains

1. **Status**: Proposed, Accepted or Superseded.
2. **Context**: the problem and the forces on it, in a few paragraphs.
3. **Decision**: one paragraph starting "We will".
4. **Consequences**: what gets easier, what gets harder, what we will have to revisit.

## How to review it

The pull request that adds an ADR is reviewed by someone outside the team that wrote it. The
reviewer checks that the alternatives were considered and that the consequences are honest.
