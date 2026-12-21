"""The rule files of a run (15.1): read once, before its first step, and stored on the run.

`with_rule_files` runs on a run's first attempt, after the clone: the repo's rule files at the
base commit (`agentic_tools.repo.rules`, unless the workflow says `repo_rules.load: false`) and the
workspace's own rules, stored together as `runs.rule_files`. A resumed run, and a rerun from a
step, find them stored and read nothing again. Reading the files helps a run and is never
required: a read that fails stores no files, logs `rule_files_unreadable` and the run goes on.
"""

import logging
from dataclasses import replace

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_runtime.rules import RuleFiles, RuleFolders
from agentic_sandbox import Sandbox
from agentic_store import (
    StoredRun,
    WorkspaceNotFoundError,
    get_agent_rules,
    set_run_rule_files,
)
from agentic_tools.repo.rules import RuleFilesFailed, read_rule_files

log = logging.getLogger(__name__)


def loads_repo_rules(run: StoredRun) -> bool:
    """Whether the run's workflow lets its agents be told the repo's rule files."""
    rules = run.spec.repo_rules
    return rules is None or rules.load


async def with_rule_files(
    sessions: async_sessionmaker[AsyncSession], run: StoredRun, sandbox: Sandbox | None
) -> StoredRun:
    """`run` with its rule files read (from `sandbox`'s base commit, when the run has one and loads
    them) and stored; as it is if they are stored already."""
    if run.rule_files is not None:
        return run
    found = RuleFiles()
    if sandbox is not None and loads_repo_rules(run):
        try:
            found = await read_rule_files(sandbox)
        except RuleFilesFailed:
            log.warning("run %s: rule_files_unreadable", run.id)
    try:
        workspace = await get_agent_rules(sessions, run.workspace_id)
    except WorkspaceNotFoundError:
        workspace = None
    stored = await set_run_rule_files(
        sessions, run.id, found.model_copy(update={"workspace": workspace}).model_dump(mode="json")
    )
    log.info(
        "run %s: read %d rule file(s)%s",
        run.id,
        (found.root is not None) + len(found.folders),
        ", with the workspace's rules" if workspace else "",
    )
    return replace(run, rule_files=stored)


def rule_context(run: StoredRun) -> RuleFiles:
    """The rule files stored on `run`; none for a run that has not read them."""
    if run.rule_files is None:
        return RuleFiles()
    try:
        return RuleFiles.model_validate(run.rule_files)
    except ValidationError:
        log.warning("run %s: stored rule files do not parse; none are used", run.id)
        return RuleFiles()


def rule_folders(run: StoredRun) -> RuleFolders:
    """What gives each agent of `run` the folder rule files its repo calls are in."""
    return RuleFolders(rule_context(run))
