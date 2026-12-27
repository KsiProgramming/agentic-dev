"""Golden cases (17.1): real runs of templates on pinned repos, scored by deterministic checks."""

from agentic_engine.golden.cases import (
    COMPLETED,
    CaseSet,
    ExpectedFinding,
    GoldenCase,
    GoldenExpect,
    Trap,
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
    "Trap",
    "judge",
    "new_report",
    "read_page",
    "regressions",
    "short_reason",
]
