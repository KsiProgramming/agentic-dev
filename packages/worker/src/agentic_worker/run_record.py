"""The run record's source (14.5): what `github.pushRunRecord` pushes, built from what the platform
stored about the run.

`StoredRecordSource` reads the run from Postgres (`agentic_store.record_inputs`), builds its record
(`agentic_engine.run_record.build_record`), and redacts and caps it into the two files of the
commit (`record_files`), the secrets this worker holds now redacted first, then every token-shaped
string. It is called for the gate's preview and again for the push, so the pushed record holds
what happened up to the push: the pull request, the cost so far and the steps after the gate."""

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.run_record import build_record, record_files
from agentic_secrets import live_secrets
from agentic_store import record_inputs
from agentic_tools.github import RunRecordFiles


class StoredRecordSource:
    """The record of run `run_id`, with prompts only when the frozen setting says so."""

    def __init__(
        self, sessions: async_sessionmaker[AsyncSession], run_id: UUID, include_prompts: bool
    ) -> None:
        self._sessions = sessions
        self._run_id = run_id
        self._include_prompts = include_prompts

    async def __call__(self) -> RunRecordFiles:
        inputs = await record_inputs(self._sessions, self._run_id)
        # The record step is the run's last and always completes, so the run it records does.
        inputs = inputs.model_copy(
            update={"run": inputs.run.model_copy(update={"status": "completed"})}
        )
        record = build_record(inputs, self._include_prompts)
        files = record_files(record, live_secrets())
        return RunRecordFiles(files=files, include_prompts=self._include_prompts)
