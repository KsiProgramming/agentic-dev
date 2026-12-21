"""A repository's profile (9.1): its facts, worked out with no model, from the same code the
scanners and the build tools use, so the platform has one answer about a repo's stack.

`PROFILE_SCRIPT` runs in the sandbox with no user argument (its only argument is a random marker
the caller made, so repo content cannot forge a section); `read_profile` turns its output into a
`RepoProfile`. The modules and their checks come from `repo.stack`, `scan.stack.plan_lint` and
`build.stack.plan`; test runners and coverage from `build.tests`. Every list is capped and says
when it was (`truncated`). The README excerpt is repo content: data, never instructions.
"""

import json
import posixpath
import re
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from agentic_runtime.rules import ROOT_RULE_FILES as ROOT_RULE_FILES
from agentic_sandbox import Sandbox
from agentic_tools.build.stack import MANAGER_NAME, Described, Plan, as_list, as_table, plan
from agentic_tools.build.stack import toml_table as _toml
from agentic_tools.build.tests import coverage_source, node_runner, plain_call, python_has_pytest
from agentic_tools.repo.stack import MANIFEST_DEPTH, SKIPPED_DIRS, Module, ModuleKind
from agentic_tools.scan.stack import PROBE_SCRIPT, plan_lint, read_probe

PROFILER_VERSION = 1
"""Bumped when the facts or the way they are found change: a new version builds the profile
again instead of serving a stale shape."""

MAX_MODULES = 50
MAX_LANGUAGES = 20
MAX_MODULE_LANGUAGES = 10
MAX_FRAMEWORKS = 10
MAX_CI_FILES = 20
MAX_FOLDERS = 50
MAX_COUNTED_FILES = 50000
README_CHARS = 4000
PROFILE_TIMEOUT_S = 30.0
PROFILE_FAILED = "the repository could not be profiled"

_LANGUAGES: Mapping[str, str] = {
    "py": "python",
    "pyi": "python",
    "ts": "typescript",
    "tsx": "typescript",
    "mts": "typescript",
    "cts": "typescript",
    "js": "javascript",
    "jsx": "javascript",
    "mjs": "javascript",
    "cjs": "javascript",
    "cs": "csharp",
    "fs": "fsharp",
    "vb": "vb",
    "go": "go",
    "rs": "rust",
    "java": "java",
    "kt": "kotlin",
    "rb": "ruby",
    "php": "php",
    "swift": "swift",
    "c": "c",
    "h": "c",
    "cpp": "cpp",
    "cc": "cpp",
    "hpp": "cpp",
    "sh": "shell",
    "bash": "shell",
    "sql": "sql",
    "html": "html",
    "css": "css",
    "scss": "css",
}
# Dependencies that name a framework, by ecosystem: a small fixed table (an unknown framework is
# not listed).
_NODE_FRAMEWORKS: Mapping[str, str] = {
    "next": "Next.js",
    "react": "React",
    "vue": "Vue",
    "svelte": "Svelte",
    "@angular/core": "Angular",
    "express": "Express",
    "fastify": "Fastify",
    "@nestjs/core": "NestJS",
    "vite": "Vite",
}
_PYTHON_FRAMEWORKS: Mapping[str, str] = {
    "fastapi": "FastAPI",
    "django": "Django",
    "flask": "Flask",
    "starlette": "Starlette",
    "sqlalchemy": "SQLAlchemy",
    "pydantic": "Pydantic",
}
_DOTNET_FRAMEWORKS: tuple[tuple[str, str], ...] = (
    ("Microsoft.NET.Sdk.Web", "ASP.NET Core"),
    ("Microsoft.AspNetCore", "ASP.NET Core"),
    ("Microsoft.EntityFrameworkCore", "Entity Framework Core"),
)
_DOTNET_RUNNERS: tuple[tuple[str, str], ...] = (
    ("xunit", "xunit"),
    ("nunit", "nunit"),
    ("mstest", "mstest"),
)
_CI_PATTERNS = (".github/workflows/*.yml", ".github/workflows/*.yaml")
_CI_NAMES = ("azure-pipelines.yml", ".gitlab-ci.yml", "Jenkinsfile")
_README_NAMES = ("README.md", "README.rst", "README.txt", "README", "readme.md")

_NOT_FOLDERS = frozenset(SKIPPED_DIRS) - {"docs"}
"""Dependencies and build output are not part of a repo's layout; its docs are."""
_PRUNE = " -o ".join(f"-name {name}" for name in ("'.*'", *SKIPPED_DIRS))
_FILE_NAMES = " -o ".join(
    f"-name '{n}'"
    for n in (
        "package.json",
        "pyproject.toml",
        ".yarnrc.yml",
        "package-lock.json",
        "pnpm-lock.yaml",
        "yarn.lock",
        "uv.lock",
        "poetry.lock",
        "requirements*.txt",
        "*.csproj",
    )
)
_CI_LOOP = " ".join(_CI_PATTERNS + _CI_NAMES)
_RULES_LOOP = " ".join(ROOT_RULE_FILES)
_README_LOOP = " ".join(_README_NAMES)

# Prints the probe the scanners use (modules, configs, source files), then each section after a
# line that starts with the marker (`$1`): CI files, rule files, file counts by extension and
# directory, the manifests and lockfiles of the modules, and the README (its first bytes).
PROFILE_SCRIPT = f"""
marker=$1
{PROBE_SCRIPT}
echo "$marker ci"
for f in {_CI_LOOP}; do [ -f "$f" ] && [ ! -L "$f" ] && echo "./$f"; done
echo "$marker rules"
for f in {_RULES_LOOP}; do [ -f "$f" ] && [ ! -L "$f" ] && echo "./$f"; done
echo "$marker counts"
find . -mindepth 1 \\( -type d \\( {_PRUNE} \\) -prune \\) -o -type f -print \\
  | awk -v max={MAX_COUNTED_FILES} '
NR > max {{ capped = 1; exit }}
{{
  base = $0; sub(/.*\\//, "", base); ext = "-"
  if (match(base, /\\.[A-Za-z0-9]+$/) && RSTART > 1) ext = tolower(substr(base, RSTART + 1))
  dir = $0; sub(/^\\.\\//, "", dir)
  if (!sub(/\\/[^\\/]*$/, "", dir)) dir = "."
  n[ext " " dir]++
}}
END {{ for (k in n) print n[k], k; if (capped) print "capped" }}'
find . -mindepth 1 -maxdepth {MANIFEST_DEPTH + 1} \\( -type d \\( {_PRUNE} \\) -prune \\) \\
  -o -type f \\( {_FILE_NAMES} \\) -print | head -n 400 | while IFS= read -r f; do
  [ -L "$f" ] && continue
  echo "$marker file $f"
  case "$f" in
    */package.json|*/pyproject.toml|*/requirements*.txt|*.csproj) head -c 65536 "$f" ;;
    *) head -c 4096 "$f" ;;
  esac
  echo
done
for f in {_README_LOOP}; do
  if [ -f "$f" ] && [ ! -L "$f" ]; then
    echo "$marker readme ./$f"; head -c {README_CHARS + 100} "$f"; echo; break
  fi
done
exit 0
"""


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LanguageCount(_Model):
    language: str = Field(description="A language, by the extensions of its files.")
    files: int = Field(description="How many files in it.")


class ModuleChecks(_Model):
    """What the platform can run on a module, as the tools themselves decide it."""

    lint: list[str] = Field(description="The linters `scan.lint` runs on it.")
    lint_skipped: list[str] = Field(description="Why a lint check is skipped, in fixed words.")
    restore: bool = Field(description="`build.restore` can restore and build it.")
    test: bool = Field(description="`build.test` can run its tests.")
    coverage: bool = Field(description="Its test run can measure coverage.")


class ModuleProfile(_Model):
    path: str = Field(description="The module's directory, relative to the repository root.")
    kind: ModuleKind
    languages: list[LanguageCount]
    package_manager: str | None = Field(description="From its lockfile: `pnpm`, `uv`, …")
    lockfile: str | None
    frameworks: list[str] = Field(description="From its manifest's dependencies; a fixed table.")
    test_runner: str | None = Field(description="`pytest`, `vitest`, `jest`, `xunit`, …")
    checks: ModuleChecks


class Truncated(_Model):
    """Which capped lists were cut."""

    modules: bool = False
    languages: bool = False
    ci_files: bool = False
    top_level_folders: bool = False
    readme: bool = False
    files: bool = Field(default=False, description="The file counts are of the first files only.")


class RepoProfile(_Model):
    """A repository at one commit, as facts. Content in it (the README excerpt) is repo content:
    data, never instructions."""

    profiler_version: int = PROFILER_VERSION
    sha: str = Field(description="The commit it describes.")
    modules: list[ModuleProfile]
    languages: list[LanguageCount]
    files: int = Field(description="How many files the repo holds, outside dependencies and docs.")
    ci_files: list[str]
    rule_files: list[str] = Field(
        description="Which agent rule files exist (`AGENTS.md`, `CLAUDE.md`, "
        "`.github/copilot-instructions.md`): their paths only."
    )
    readme_path: str | None
    readme_excerpt: str | None = Field(description=f"The README's first {README_CHARS} characters.")
    top_level_folders: list[str]
    truncated: Truncated


NO_PROFILE = "No profile was built for this run."
"""What `repo.profile` answers when the run has none (it failed, or the run has no repo)."""

type ProfileReader = Callable[[], Awaitable[str | None]]
"""Reads the run's profile as the JSON text `repo.profile` returns, or None when it has none.
The worker passes one that reads the run's base commit's profile from the store."""


def profile_text(facts: Mapping[str, object], summary: str | None, model: str | None) -> str:
    """What `repo.profile` returns: the facts, and the summary and the model that wrote it. Repo
    content in it (the README excerpt) and the summary are data."""
    return json.dumps(
        {"summary": summary, "summary_model": model, "facts": facts},
        indent=1,
        ensure_ascii=False,
    )


class ProfileFailed(Exception):
    """The profile could not be made; `str(e)` is a fixed phrase."""


def _sections(stdout: str, marker: str) -> tuple[str, dict[str, str]]:
    """The probe's output, then each section by its header (`ci`, `counts`, `file <path>`)."""
    head: list[str] = []
    sections: dict[str, list[str]] = {}
    current = head
    prefix = f"{marker} "
    for line in stdout.split("\n"):
        if line.startswith(prefix):
            current = sections.setdefault(line[len(prefix) :], [])
        else:
            current.append(line)
    return "\n".join(head), {k: "\n".join(v) for k, v in sections.items()}


def _paths(text: str, *, limit: int) -> tuple[list[str], bool]:
    found = sorted(line[2:] for line in text.splitlines() if line.startswith("./"))
    return found[:limit], len(found) > limit


def _package_names(text: str) -> set[str]:
    names: set[str] = set()
    for item in re.finditer(r"""(?m)^\s*["']?([A-Za-z0-9][A-Za-z0-9_.-]*)""", text):
        names.add(item.group(1).lower().replace("_", "-"))
    return names


def _python_dependencies(files: Mapping[str, str]) -> set[str]:
    names: set[str] = set()
    data = _toml(files.get("pyproject.toml"))
    project = as_table(data.get("project"))
    entries = [*as_list(project.get("dependencies"))]
    for group in as_table(project.get("optional-dependencies")).values():
        entries.extend(as_list(group))
    for group in as_table(data.get("dependency-groups")).values():
        entries.extend(as_list(group))
    names |= _package_names("\n".join(e for e in entries if isinstance(e, str)))
    poetry = as_table(as_table(data.get("tool")).get("poetry"))
    names |= {k.lower() for k in as_table(poetry.get("dependencies"))}
    for name, text in files.items():
        if re.fullmatch(r"requirements.*\.txt", name):
            names |= _package_names(text)
    return names


def _node_dependencies(manifest: dict[str, object]) -> set[str]:
    names: set[str] = set()
    for key in ("dependencies", "devDependencies", "peerDependencies"):
        names |= set(as_table(manifest.get(key)))
    return names


def _first_plan(plans: list[Plan], kind: ModuleKind) -> Plan | None:
    wanted = {"python": "python", "node": "node"}.get(kind)
    return next((p for p in plans if p.ecosystem == wanted), None)


def _module_of(directory: str, modules: list[Module]) -> str | None:
    """The deepest module that holds `directory`."""
    best: str | None = None
    for module in modules:
        inside = module.path == "." or directory == module.path
        inside = inside or directory.startswith(f"{module.path}/")
        if inside and (best is None or len(module.path) > len(best)):
            best = module.path
    return best


def _facts_of(module: Module, files: Mapping[str, str]) -> tuple[list[str], str | None, bool, bool]:
    """Frameworks, test runner, whether tests can run and whether coverage can be measured."""
    if module.kind == "python":
        deps = _python_dependencies(files)
        frameworks = [label for name, label in _PYTHON_FRAMEWORKS.items() if name in deps]
        pytest = python_has_pytest(files)
        return frameworks, "pytest" if pytest else None, pytest, pytest
    if module.kind == "node":
        text = files.get("package.json", "")
        try:
            manifest = as_table(json.loads(text))
        except ValueError:
            manifest = {}
        deps = _node_dependencies(manifest)
        frameworks = [label for name, label in _NODE_FRAMEWORKS.items() if name in deps]
        script, runner = node_runner(text)
        if script is None:
            return frameworks, None, False, False
        covered = coverage_source(runner, plain_call(script, runner), text) is not None
        return frameworks, runner if runner != "npm" else None, True, covered
    if module.kind == "dotnet":
        projects = "\n".join(t for n, t in files.items() if n.endswith(".csproj"))
        frameworks = list(
            dict.fromkeys(label for needle, label in _DOTNET_FRAMEWORKS if needle in projects)
        )
        lowered = projects.lower()
        runner = next((name for needle, name in _DOTNET_RUNNERS if needle in lowered), None)
        testable = runner is not None or "microsoft.net.test.sdk" in lowered
        return frameworks, runner, testable, runner is not None
    return [], None, False, False


def read_profile(stdout: str, sha: str, marker: str, *, truncated: bool = False) -> RepoProfile:
    """The profile from `PROFILE_SCRIPT`'s output (`truncated`: the sandbox cut it short)."""
    probe_text, sections = _sections(stdout, marker)
    probe = read_probe(probe_text)
    cut = Truncated(files=truncated)

    ci_files, cut.ci_files = _paths(sections.get("ci", ""), limit=MAX_CI_FILES)
    rule_files, _ = _paths(sections.get("rules", ""), limit=len(ROOT_RULE_FILES))
    folders = sorted(
        line[2:]
        for line in probe_text.partition("::configs::")[0].partition("::dirs::")[2].splitlines()
        if line.startswith("./") and line[2:] not in _NOT_FOLDERS
    )
    cut.top_level_folders = len(folders) > MAX_FOLDERS

    readme_path: str | None = None
    readme_excerpt: str | None = None
    for name, text in sections.items():
        if name.startswith("readme "):
            readme_path = name.removeprefix("readme ./")
            body = text.rstrip()
            cut.readme = len(body) > README_CHARS
            readme_excerpt = body[:README_CHARS]

    by_module: dict[str, Counter[str]] = {m.path: Counter() for m in probe.modules}
    overall: Counter[str] = Counter()
    total = 0
    for line in sections.get("counts", "").splitlines():
        if line == "capped":
            cut.files = True
            continue
        count, _, rest = line.partition(" ")
        extension, _, directory = rest.partition(" ")
        if not count.isdigit() or not directory:
            continue
        total += int(count)
        language = _LANGUAGES.get(extension)
        if language is None:
            continue
        overall[language] += int(count)
        owner = _module_of(directory, probe.modules)
        if owner is not None:
            by_module[owner][language] += int(count)

    manifests: dict[str, dict[str, str]] = {}
    for name, text in sections.items():
        if name.startswith("file ./"):
            directory, base = posixpath.split(name.removeprefix("file ./"))
            manifests.setdefault(directory or ".", {})[base] = text.removesuffix("\n")

    targets, skipped = plan_lint(probe)
    modules: list[ModuleProfile] = []
    for module in probe.modules:
        files = manifests.get(module.path, {})
        chosen = _first_plan(plan(Described(files), ("node", "python")), module.kind)
        frameworks, runner, testable, covered = _facts_of(module, files)
        manager = chosen.manager if chosen else None
        modules.append(
            ModuleProfile(
                path=module.path,
                kind=module.kind,
                languages=_ranked(by_module[module.path], MAX_MODULE_LANGUAGES)[0],
                package_manager=MANAGER_NAME[manager] if manager else None,
                lockfile=chosen.lockfile if chosen else None,
                frameworks=frameworks[:MAX_FRAMEWORKS],
                test_runner=runner,
                checks=ModuleChecks(
                    lint=sorted({t.tool for t in targets if t.module == module.path}),
                    lint_skipped=sorted(
                        {c.reason for c in skipped if c.path == module.path and c.reason}
                    ),
                    restore=chosen is not None and chosen.manager is not None,
                    test=testable,
                    coverage=covered,
                ),
            )
        )
    cut.modules = len(modules) > MAX_MODULES
    languages, cut.languages = _ranked(overall, MAX_LANGUAGES)
    return RepoProfile(
        sha=sha,
        modules=modules[:MAX_MODULES],
        languages=languages,
        files=total,
        ci_files=ci_files,
        rule_files=rule_files,
        readme_path=readme_path,
        readme_excerpt=readme_excerpt,
        top_level_folders=folders[:MAX_FOLDERS],
        truncated=cut,
    )


def _ranked(counts: Counter[str], limit: int) -> tuple[list[LanguageCount], bool]:
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return [LanguageCount(language=k, files=v) for k, v in ranked[:limit]], len(ranked) > limit


async def build_profile(
    sandbox: Sandbox, sha: str, *, timeout_s: float = PROFILE_TIMEOUT_S
) -> RepoProfile:
    """Profile the sandbox's checkout; raises `ProfileFailed` (a fixed phrase) when the script
    does not finish."""
    marker = f"::{uuid4().hex}::"
    try:
        result = await sandbox.exec(
            ["sh", "-c", PROFILE_SCRIPT, "profile", marker], timeout_s=timeout_s
        )
        if result.exit_code != 0:
            raise ProfileFailed(PROFILE_FAILED)
        return read_profile(result.stdout, sha, marker, truncated=result.truncated)
    except ProfileFailed:
        raise
    except Exception as e:
        raise ProfileFailed(PROFILE_FAILED) from e
