"""The built-in templates' recording histories, read from `<evals_dir>/<template>/history.json`
(17.4). The image ships these files only."""

import logging
from pathlib import Path

from agentic_engine.golden import GoldenHistory
from agentic_engine.templates import TEMPLATES

log = logging.getLogger(__name__)


def load_histories(folder: Path) -> dict[str, GoldenHistory]:
    """The history of each built-in template that has one, in the templates' order. A missing
    folder or a file that does not read lists nothing for it."""
    if not folder.is_dir():
        log.warning("no folder of recording histories at %s: no built-in template has any", folder)
        return {}
    found: dict[str, GoldenHistory] = {}
    for template in TEMPLATES:
        path = folder / template.id / "history.json"
        if not path.is_file():
            continue
        try:
            history = GoldenHistory.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            log.warning("the history of template %s does not read", template.id, exc_info=True)
            continue
        if history.template == template.id and history.entries:
            found[template.id] = history
    return found
