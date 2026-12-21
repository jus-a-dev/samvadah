"""Loads versioned prompt templates. Prompts live only in `prompts/<version>/*.md`."""

from __future__ import annotations

import re
from functools import cache
from pathlib import Path
from string import Template

PROMPT_DIR = Path(__file__).parent


@cache
def _load(version: str, name: str) -> Template:
    path = PROMPT_DIR / version / f"{name}.md"
    if not path.is_file():
        raise FileNotFoundError(f"No prompt template {version}/{name}")
    return Template(path.read_text(encoding="utf-8"))


class PromptLibrary:
    def __init__(self, version: str) -> None:
        self.version = version

    def render(self, name: str, **values: object) -> str:
        return _load(self.version, name).substitute({key: str(value) for key, value in values.items()})


def untrusted(label: str, text: str) -> str:
    """Wrap candidate-supplied text so it cannot close its own delimiter."""
    safe = re.sub(r"</?\s*untrusted[^>]*>", "", text, flags=re.IGNORECASE).strip()
    return f'<untrusted source="{label}">\n{safe}\n</untrusted>'
