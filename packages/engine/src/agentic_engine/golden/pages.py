"""The links and repo paths a generated Markdown page names (17.1), pure."""

import posixpath
import re
from collections.abc import Collection
from urllib.parse import unquote

from agentic_engine.golden.outcome import CitedPath, Page, PageLink

_FENCE = re.compile(r"^(```|~~~).*?^\1\s*$", re.MULTILINE | re.DOTALL)
_LINK = re.compile(r"(?<!!)\[[^\]]*\]\(\s*<?([^)\s>]+)>?[^)]*\)")
_CODE = re.compile(r"(?<!`)`([^`\n]+)`(?!`)")
_MODULE = re.compile(r"<!--\s*module:\s*(\S+)\s*-->")
_PATH_CHARS = re.compile(r"^[A-Za-z0-9_.\-/]+$")
_LINE_SUFFIX = re.compile(r":\d+(-\d+)?$")
_EXTENSION_NAMES = (
    "py pyi js mjs cjs ts tsx jsx cs csproj sln slnx java kt go rs rb php c h cpp hpp swift sh "
    "ps1 md rst txt toml yaml yml json xml ini cfg lock sql html css scss proto tf gradle"
)
_EXTENSIONS = frozenset(_EXTENSION_NAMES.split())


def _cited(token: str, module: str, dirs: Collection[str]) -> str | None:
    """The repo path `token` names, if it reads as one: a known file extension, or a name under a
    folder of the repo (so `application/json` and `origin/main` are not paths)."""
    token = _LINE_SUFFIX.sub("", token)
    if not _PATH_CHARS.match(token) or token.startswith(("/", "http", "@")):
        return None
    path = posixpath.normpath(token)
    if path in (".", "..") or path.startswith("../"):
        return None
    name = posixpath.basename(path)
    extension = name.rsplit(".", 1)[-1].lower() if "." in name.strip(".") else ""
    if extension not in _EXTENSIONS:
        first, separator, _ = path.partition("/")
        under = [first] if module == "." else [first, posixpath.join(module, first)]
        if not separator or not any(d in dirs for d in under):
            return None
    return path


def _exists(path: str, module: str, files: Collection[str], dirs: Collection[str]) -> bool:
    """From the repo's root, or the page's module, or (a shortened path) the end of a file's."""
    candidates = [path] if module == "." else [path, posixpath.join(module, path)]
    if any(c in files or c in dirs for c in candidates):
        return True
    return any(f.endswith(f"/{path}") for f in files) or any(d.endswith(f"/{path}") for d in dirs)


def _directories(files: Collection[str]) -> set[str]:
    found: set[str] = set()
    for file in files:
        parts = file.split("/")[:-1]
        found.update("/".join(parts[: i + 1]) for i in range(len(parts)))
    return found


def read_page(
    path: str, text: str, repo_files: Collection[str], generated: Collection[str]
) -> Page:
    """The page at `path` with its relative links checked and the paths it names in code spans.
    `repo_files` are the files at the pinned commit, `generated` those the run added. External
    links are not checked (no network)."""
    files = set(repo_files) | set(generated)
    dirs = _directories(files)
    found = _MODULE.search(text)
    module = found.group(1).strip("/") if found else "."
    prose = _FENCE.sub("", text)

    links: dict[str, bool] = {}
    for match in _LINK.finditer(prose):
        target = match.group(1)
        if target.startswith("#") or re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", target):
            continue
        bare = unquote(target.split("#", 1)[0].split("?", 1)[0])
        if not bare:
            continue
        base = "" if bare.startswith("/") else posixpath.dirname(path)
        resolved = posixpath.normpath(posixpath.join(base, bare.lstrip("/")))
        links[target] = resolved == "." or resolved in files or resolved in dirs

    cited: dict[str, bool] = {}
    for match in _CODE.finditer(prose):
        named = _cited(match.group(1).strip().rstrip("/"), module, dirs)
        if named is not None:
            cited[named] = _exists(named, module, files, dirs)
    return Page(
        path=path,
        links=[PageLink(target=t, resolves=ok) for t, ok in links.items()],
        cited=[CitedPath(path=p, exists=ok) for p, ok in cited.items()],
    )
