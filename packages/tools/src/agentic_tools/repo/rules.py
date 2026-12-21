"""Reading a repository's rule files (15.1) at the run's base commit.

Only tracked files count: the scripts below read git's tree at `HEAD` (the clone the run started
from), never the working directory, so `node_modules`, ignored files and anything an agent writes
later are not seen. Neither script takes a user argument: the only argument is a random marker
the caller made, and the object ids come from the first script's own output (checked as hex), so
repo content cannot forge a section or name anything to run. What is read is data: the caller
quotes it as the repository's conventions and never as instructions.
"""

import posixpath
import re
from uuid import uuid4

from agentic_runtime.rules import (
    FOLDER_RULE_FILES,
    ROOT_RULE_FILES,
    RULE_FILE_CAP,
    RULE_FILES_MAX,
    RuleFile,
    RuleFiles,
    safe_path,
)
from agentic_sandbox import GIT_SAFETY, Sandbox

RULES_TIMEOUT_S = 30.0
RULES_FAILED = "the repository's rule files could not be read"
MAX_FILE_BYTES = 16 * 1024
"""The bytes read of one file: more than `RULE_FILE_CAP` characters of ordinary text, and 40 files
stay far below the sandbox's output cap."""

_PRELUDE = f"""
marker=$1
g() {{ git -c safe.directory="$(pwd -P)" --literal-pathspecs {" ".join(GIT_SAFETY)} "$@"; }}
"""

# Prints the marker, then each tracked path that could be a rule file, as git lists it
# (`<mode> <type> <object>\t<path>`), one per line.
RULES_LIST_SCRIPT = (
    _PRELUDE
    + """
tree=$(g -c core.quotePath=false ls-tree -r HEAD) || exit 1
echo "$marker list"
printf '%s\\n' "$tree" |
  awk -F'\\t' '$2 ~ /(^|\\/)(AGENTS|CLAUDE)\\.md$/ || $2 == ".github/copilot-instructions.md"'
"""
)

# `$2...` are object ids. Prints the marker and `file` before each blob, cut to `MAX_FILE_BYTES + 1`
# bytes, so the caller can tell a file that was cut.
RULES_READ_SCRIPT = (
    _PRELUDE
    + f"""
shift
for object in "$@"; do
  printf '%s file\\n' "$marker"
  g cat-file blob "$object" | head -c {MAX_FILE_BYTES + 1}
  printf '\\n'
done
"""
)

_ENTRY = re.compile(r"^(\d{6}) (blob|commit) ([0-9a-f]{40}|[0-9a-f]{64})\t(.+)$")
_REGULAR = frozenset({"100644", "100755"})


class RuleFilesFailed(Exception):
    """The rule files could not be read; `str(e)` is a fixed phrase."""


def _candidates(listing: str) -> dict[str, str]:
    """Path → object id of each tracked regular file that could be a rule file (symlinks and
    submodules are skipped, and so is a path that cannot sit in a tag)."""
    found: dict[str, str] = {}
    for line in listing.splitlines():
        entry = _ENTRY.match(line)
        if entry is None:
            continue
        mode, kind, obj, path = entry.groups()
        if kind == "blob" and mode in _REGULAR and safe_path(path):
            found[path] = obj
    return found


def chosen_paths(candidates: dict[str, str]) -> tuple[list[str], list[str], bool]:
    """The root rule files that exist, in order (the first that is not blank is the one agents
    are told), the folder files (in each folder `AGENTS.md` before `CLAUDE.md`, outermost folders
    first, at most `RULE_FILES_MAX`) and whether there were more."""
    roots = [p for p in ROOT_RULE_FILES if p in candidates]
    by_dir: dict[str, str] = {}
    for path in candidates:
        directory = posixpath.dirname(path)
        name = posixpath.basename(path)
        if not directory or directory == ".github" or name not in FOLDER_RULE_FILES:
            continue
        held = by_dir.get(directory)
        if held is None or FOLDER_RULE_FILES.index(name) < FOLDER_RULE_FILES.index(
            posixpath.basename(held)
        ):
            by_dir[directory] = path
    ordered = sorted(by_dir, key=lambda d: (d.count("/"), d))
    return roots, [by_dir[d] for d in ordered[:RULE_FILES_MAX]], len(ordered) > RULE_FILES_MAX


def _file(path: str, raw: str) -> RuleFile | None:
    """A rule file from what was read of it, or `None` for an empty or binary one."""
    cut = len(raw.encode()) > MAX_FILE_BYTES
    text = raw.removeprefix("\ufeff")
    if "\x00" in text or not text.strip():
        return None
    if len(text) > RULE_FILE_CAP:
        text, cut = text[:RULE_FILE_CAP], True
    text = text.rstrip()
    return RuleFile(path=path, text=text, chars=len(text), cut=cut)


async def read_rule_files(sandbox: Sandbox, *, timeout_s: float = RULES_TIMEOUT_S) -> RuleFiles:
    """The rule files tracked at the sandbox's `HEAD`. Raises `RuleFilesFailed`."""
    marker = f"::{uuid4().hex}::"
    try:
        listed = await sandbox.exec(
            ["sh", "-c", RULES_LIST_SCRIPT, "rules", marker], timeout_s=timeout_s
        )
        head = f"{marker} list\n"
        if listed.exit_code != 0 or listed.truncated or not listed.stdout.startswith(head):
            raise RuleFilesFailed(RULES_FAILED)
        candidates = _candidates(listed.stdout.removeprefix(head))
        roots, folders, more = chosen_paths(candidates)
        paths = [*roots, *folders]
        if not paths:
            return RuleFiles()
        read = await sandbox.exec(
            ["sh", "-c", RULES_READ_SCRIPT, "rules", marker, *(candidates[p] for p in paths)],
            timeout_s=timeout_s,
        )
        if read.exit_code != 0 or read.truncated:
            raise RuleFilesFailed(RULES_FAILED)
    except RuleFilesFailed:
        raise
    except Exception as e:
        raise RuleFilesFailed(RULES_FAILED) from e
    pieces = read.stdout.split(f"{marker} file\n")[1:]
    if len(pieces) != len(paths):
        raise RuleFilesFailed(RULES_FAILED)
    files = {
        path: _file(path, piece.removesuffix("\n"))
        for path, piece in zip(paths, pieces, strict=True)
    }
    return RuleFiles(
        root=next((f for p in roots if (f := files[p]) is not None), None),
        folders=tuple(f for f in (files[p] for p in folders) if f is not None),
        truncated=more,
    )
