"""Rerunning a run: a new run with the same workflow spec, input, repo and workspace, linked to
the original by `rerun_of`. The original is never changed (its log is append-only).

A rerun from a step (12.4) starts at one of the original's top-level steps instead, from its
checkpoint before that step and with its code as it was then (`agentic_engine.graph.fork`,
`agentic_store.branches.rerun_branches`), with that step's parameters edited at most."""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import cast
from uuid import UUID, uuid4

from pydantic import JsonValue
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.graph import steps_before
from agentic_engine.spec import iter_nodes, parse_spec, skill_issues, skill_pins
from agentic_engine.spec.mcp_resources import resource_issues
from agentic_engine.spec.ops import SetParam, apply_ops
from agentic_engine.spec.prompts import prompt_issues, prompt_pins
from agentic_store.approvals import RunNotFoundError
from agentic_store.audit import audit, usd
from agentic_store.baselines import baselines_in
from agentic_store.branches import (
    RerunBranchesError,
    has_uncommitted,
    last_started_step,
    rerun_branches,
)
from agentic_store.cancel import ENDED_STATUSES
from agentic_store.models import EVALUATION_TRIGGER, Run
from agentic_store.policy import PolicyViolationError, run_policy
from agentic_store.pr_review import FollowUp, check_follow_up
from agentic_store.prompt_pins import connection_kinds, load_prompt_catalogue, pin_resources
from agentic_store.providers import resolve_for_rerun, stored_resolution
from agentic_store.record_setting import resolve_run_record
from agentic_store.skills import load_catalogue, pins_column
from agentic_store.subflows import run_spec


class RunNotEndedError(Exception):
    """The run has not ended yet; only an ended run can be rerun."""


class StepNotRerunnableError(Exception):
    """The run cannot be rerun from this step: it never got there, its code before it is gone
    or was saved before 12.4, or it left no uncommitted work there to start from."""


@dataclass(frozen=True)
class RerunFromStep:
    """Rerun from the top-level step `node_id` (12.4), with its parameters `set_params` (path
    and value, as `setParam` takes them) and, if `use_wip`, the uncommitted work it left."""

    node_id: str
    set_params: Sequence[tuple[str, JsonValue]] = field(
        default_factory=tuple[tuple[str, JsonValue], ...]
    )
    use_wip: bool = False


async def create_rerun(
    sessions: async_sessionmaker[AsyncSession],
    run_id: UUID,
    budget_usd: Decimal | None = None,
    from_step: RerunFromStep | None = None,
    follow_up: FollowUp | None = None,
) -> UUID:
    """Insert a `queued` copy of the ended run `run_id` (its spec, input, repo, workspace,
    template and template options, the workflow version it ran and the copies of the workflows it
    calls, so it runs the same versions) with `rerun_of` set to it,
    and return the new run's id. Raises `RunNotFoundError`, or `RunNotEndedError` if the run is
    still queued, running or waiting. The new run gets the workspace's policy as it is now, not
    the original's, with `budget_usd` as its budget if given, and `PolicyViolationError` is
    raised if the spec is above it. The original's spend does not count toward it.

    With `from_step` the new run starts at that top-level step (12.4): its spec is the
    original's with the step's parameters set, it keeps the original's base commit, and
    `rerun_from` records the step, `use_wip` and the paths edited (never their values). Raises
    `StepNotFoundError` for a node that is not a top-level step, `OpError` for a parameter that
    cannot be set, and `StepNotRerunnableError` when the run never reached the step, its code
    before it cannot be restored, or `use_wip` finds no uncommitted work there.

    With `follow_up` (7.6, which needs `from_step`) the new run follows up a review of the pull
    request the original published: it keeps `pr_review`, its trigger is `github`, it restores
    the latest version of the original's branches (`rerun_branches(latest=True)`), and
    `github.review_received` is audited with it. Under a lock on the pull request it raises
    `ReviewBusyError` or `ReviewLimitError` (`check_follow_up`) instead."""
    assert follow_up is None or from_step is not None, "a follow-up starts from a step"
    new_id = uuid4()
    async with sessions.begin() as session:
        # An ended run never changes again, so it needs no lock while it is copied.
        original = await session.get(Run, run_id)
        if original is None:
            raise RunNotFoundError(f"run {run_id} not found")
        if original.status not in ENDED_STATUSES:
            raise RunNotEndedError(f"run {run_id} has not ended ({original.status})")
        if original.trigger == EVALUATION_TRIGGER:
            raise StepNotRerunnableError(f"run {run_id} is an evaluation's, and is not rerun")
        spec = original.spec
        rerun_from: dict[str, JsonValue] | None = None
        if from_step is not None:
            spec = _edited(original.spec, from_step)
            await _check_step(sessions, original, from_step, latest=follow_up is not None)
            edited: list[JsonValue] = [path for path, _ in from_step.set_params]
            rerun_from = {
                "node_id": from_step.node_id,
                "use_wip": from_step.use_wip,
                "edited": edited,
            }
        if follow_up is not None:
            await check_follow_up(session, follow_up)
        new_spec = run_spec(spec, original.subflows)
        # A path names an item too (`skills[0].version`), and a removed tool can be one a skill
        # needs.
        if from_step is not None and any(
            re.split(r"[.\[]", p)[0] in ("skills", "tools") for p, _ in from_step.set_params
        ):
            # A pin set on the rerun is checked as a new run's is (15.3): the workspace has it,
            # it is published, and the node grants the tools it needs.
            pins = skill_pins(new_spec.root)
            refs = {
                (str(pin["id"]), int(str(pin["version"]))) for node in pins.values() for pin in node
            }
            catalogue = await load_catalogue(session, original.workspace_id, refs)
            # Only the edited step is judged: another step's pin, a draft since a newer version
            # was published, was accepted when the run started and is not what this edit changes.
            found = skill_issues(new_spec.root, catalogue)
            if issues := [i for i in found if i.node_id == from_step.node_id]:
                raise PolicyViolationError(issues)
        if from_step is not None and any(
            re.split(r"[.\[]", p)[0] in ("resources", "instructions_from")
            for p, _ in from_step.set_params
        ):
            # A grant or a prompt set on the rerun is checked as a new run's is (15.9).
            raw = new_spec.model_dump(mode="json", by_alias=True)
            found = resource_issues(
                new_spec.root, await connection_kinds(session, original.workspace_id)
            )
            found += prompt_issues(
                new_spec.root, await load_prompt_catalogue(session, original.workspace_id, raw)
            )
            if issues := [i for i in found if i.node_id == from_step.node_id]:
                raise PolicyViolationError(issues)
        resolved = await resolve_for_rerun(
            session,
            original,
            new_spec,
            from_step=from_step is not None,
            follow_up=follow_up is not None,
        )
        policy = await run_policy(session, original.workspace_id, new_spec, budget_usd, resolved)
        # As the policy is: the setting as it is now, not the original's (14.5).
        run_record = await resolve_run_record(
            session, original.workspace_id, new_spec, original.repo_url
        )
        baselines = await baselines_in(
            session,
            original.workspace_id,
            original.template_id or original.workflow_id,
            {node.id for _, node in iter_nodes(new_spec.root)},
        )
        session.add(
            Run(
                id=new_id,
                workspace_id=original.workspace_id,
                status="queued",
                spec=spec,
                policy=policy.model_dump(mode="json"),
                run_record=run_record,
                input=original.input,
                repo=original.repo,
                repo_url=original.repo_url,
                template_id=original.template_id,
                template_parameters=original.template_parameters,
                workflow_id=original.workflow_id,
                workflow_version=original.workflow_version,
                subflows=original.subflows,
                cost_baselines=baselines,
                rerun_of=original.id,
                rerun_from=rerun_from,
                base_sha=original.base_sha if from_step is not None else None,
                trigger="github" if follow_up is not None else "rerun",
                jira_issue=original.jira_issue,
                # A rerun from a step reuses the issue as its run was told it, as it reuses its
                # code; a rerun from the beginning reads it again (7.4).
                jira_brief=original.jira_brief if from_step is not None else None,
                # So are the rule files (15.1): a rerun from a step tells its agents the rules
                # its run was told; one from the beginning reads them again.
                rule_files=original.rule_files if from_step is not None else None,
                # Skills are never resolved again (15.3): the pins are in the spec this rerun holds,
                # which a from-step rerun may have edited.
                skills=pins_column(skill_pins(new_spec.root)),
                # So are its grants and prompt pins (15.9): the spec holds them.
                mcp_resources=await pin_resources(session, original.workspace_id, new_spec),
                prompts=prompt_pins(new_spec.root) or None,
                # User tools are never resolved again (15.4): the rerun holds the pins and
                # snapshots its original did.
                custom_tools=original.custom_tools,
                branch=original.repo.get("ref") if original.repo else None,
                pr_review=follow_up.pr_review if follow_up is not None else None,
                # The spec file as the run was given it (7.7): never read again.
                spec_file=original.spec_file,
                # A person's Copilot goes on with a rerun they ask for, never with a follow-up a
                # webhook starts: no one's subscription is used for events others cause (8.1).
                copilot_connection_id=(
                    original.copilot_connection_id if follow_up is None else None
                ),
                copilot_login=original.copilot_login if follow_up is None else None,
                **stored_resolution(resolved),
            )
        )
        if follow_up is not None:
            audit(
                session,
                original.workspace_id,
                "github.review_received",
                actor_type="system",
                run_id=new_id,
                details={
                    "delivery_id": follow_up.pr_review.get("delivery_id"),
                    "pr_url": follow_up.pr_url,
                    "author": follow_up.pr_review.get("author"),
                    "follows": str(original.id),
                },
            )
        audit(
            session,
            original.workspace_id,
            "run.rerun",
            run_id=new_id,
            details={
                "rerun_of": str(original.id),
                "template_id": original.template_id,
                "repo_url": original.repo_url,
                "budget_usd": usd(policy.budget_usd),
                **({"from": rerun_from} if rerun_from is not None else {}),
            },
        )
    return new_id


def _edited(spec: dict[str, JsonValue], step: RerunFromStep) -> dict[str, JsonValue]:
    """`spec` with the step's parameters set; raises `StepNotFoundError` or `OpError`."""
    steps_before(parse_spec(spec), step.node_id)
    if not step.set_params:
        return spec
    ops = [
        SetParam(op="setParam", node_id=step.node_id, path=path, value=value)
        for path, value in step.set_params
    ]
    return cast(dict[str, JsonValue], apply_ops(spec, ops))


async def _check_step(
    sessions: async_sessionmaker[AsyncSession],
    original: Run,
    step: RerunFromStep,
    *,
    latest: bool = False,
) -> None:
    """Raise `StepNotRerunnableError` unless the run reached the step, its code before it (or,
    with `latest`, its latest code) can be restored and, with `use_wip`, the step left
    uncommitted work."""
    spec = run_spec(original.spec, original.subflows)
    if await last_started_step(sessions, original.id, [step.node_id]) is None:
        raise StepNotRerunnableError(f"the run never reached step {step.node_id!r}")
    if step.use_wip and not await has_uncommitted(sessions, original.id, step.node_id):
        raise StepNotRerunnableError(f"step {step.node_id!r} left no uncommitted work")
    try:
        await rerun_branches(
            sessions,
            original.id,
            uuid4(),
            steps_before(spec, step.node_id),
            step.node_id if step.use_wip else None,
            with_data=False,
            latest=latest,
        )
    except RerunBranchesError as e:
        raise StepNotRerunnableError(str(e)) from e
