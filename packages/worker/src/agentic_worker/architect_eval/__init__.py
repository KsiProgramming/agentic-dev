"""The Architect evaluation (9.10): the evaluation set in `evals/architect/`, a runner that drafts
its cases live on a real provider or replays recorded drafts through today's code, and the
metrics. `uv run python -m agentic_worker.architect_eval --help`."""

from agentic_worker.architect_eval.loader import (
    EvalSetError,
    ProfileDoc,
    find_root,
    load_baseline,
    load_cases,
    load_profile,
    load_recordings,
)
from agentic_worker.architect_eval.runner import (
    RoundRecorder,
    live_case,
    regressions,
    replay_case,
    run_live,
    run_replay,
)
from agentic_worker.architect_eval.seed import (
    EvalWorkspace,
    draft_base,
    seed_eval_workspace,
)
from agentic_worker.evaluation import SeedError

__all__ = [
    "EvalSetError",
    "EvalWorkspace",
    "ProfileDoc",
    "RoundRecorder",
    "SeedError",
    "draft_base",
    "find_root",
    "live_case",
    "load_baseline",
    "load_cases",
    "load_profile",
    "load_recordings",
    "regressions",
    "replay_case",
    "run_live",
    "run_replay",
    "seed_eval_workspace",
]
