"""Golden cases (17.1): real runs of templates on pinned repos, scored by deterministic checks."""

from agentic_engine.golden.cases import (
    COMPLETED,
    CaseSet,
    ExpectedFinding,
    GoldenCase,
    GoldenExpect,
    Trap,
    Usual,
)
from agentic_engine.golden.judge import GoldenResult, JudgedItem, judge
from agentic_engine.golden.outcome import (
    ChangedPath,
    CitedPath,
    GoldenOutcome,
    GoldenUsage,
    OutcomeFinding,
    Page,
    PageLink,
    Part,
    RunStatus,
    TestsStatus,
    Trajectory,
    short_reason,
)
from agentic_engine.golden.pages import read_page
from agentic_engine.golden.report import (
    GoldenReport,
    Recording,
    ReportKind,
    new_report,
    regressions,
)
from agentic_engine.golden.trajectory import TrajectoryScore, read_trajectory, score_trajectory

__all__ = [
    "COMPLETED",
    "CaseSet",
    "ChangedPath",
    "CitedPath",
    "ExpectedFinding",
    "GoldenCase",
    "GoldenExpect",
    "GoldenOutcome",
    "GoldenReport",
    "GoldenResult",
    "GoldenUsage",
    "JudgedItem",
    "OutcomeFinding",
    "Page",
    "PageLink",
    "Part",
    "Recording",
    "ReportKind",
    "RunStatus",
    "TestsStatus",
    "Trajectory",
    "TrajectoryScore",
    "Trap",
    "Usual",
    "judge",
    "new_report",
    "read_page",
    "read_trajectory",
    "regressions",
    "score_trajectory",
    "short_reason",
]
