"""Local persistence for user-defined prompt templates.

Templates support {{variable}} placeholder syntax. Variables are extracted
in declaration order and rendered by string substitution at use-time.

Storage: ~/.prompt_optimizer/templates.json (FIFO cap of 50, atomic writes,
gracefully tolerant of corruption - returns empty list rather than crashing).
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

TEMPLATES_DIR = Path.home() / ".prompt_optimizer"
TEMPLATES_PATH = TEMPLATES_DIR / "templates.json"
MAX_TEMPLATES = 50
MAX_NAME_LEN = 64
MAX_BODY_LEN = 50_000

# {{ var_name }} - alphanumeric + underscore, optional whitespace inside braces.
VAR_PATTERN = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}")


@dataclass
class Template:
    name: str
    body: str

    def variables(self) -> list[str]:
        """Unique variable names in first-occurrence order."""
        seen: list[str] = []
        for m in VAR_PATTERN.finditer(self.body):
            v = m.group(1)
            if v not in seen:
                seen.append(v)
        return seen

    def render(self, values: dict[str, str]) -> str:
        """Substitute {{var}} occurrences. Missing variables remain unchanged."""
        def _replace(match: re.Match[str]) -> str:
            v = match.group(1)
            sub = values.get(v)
            return sub if sub is not None and sub != "" else match.group(0)

        return VAR_PATTERN.sub(_replace, self.body)


def _ensure_dir() -> None:
    TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)


def get_templates() -> list[Template]:
    """Read all templates from disk. Returns [] if file missing or corrupt."""
    if not TEMPLATES_PATH.exists():
        return []
    try:
        data = json.loads(TEMPLATES_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []
    out: list[Template] = []
    for entry in data.get("templates", []):
        if (
            isinstance(entry, dict)
            and isinstance(entry.get("name"), str)
            and isinstance(entry.get("body"), str)
        ):
            out.append(Template(name=entry["name"], body=entry["body"]))
    return out


def _atomic_write(templates: list[Template]) -> None:
    _ensure_dir()
    payload = {
        "templates": [{"name": t.name, "body": t.body} for t in templates]
    }
    fd, tmp_path = tempfile.mkstemp(
        prefix="templates.", suffix=".json", dir=str(TEMPLATES_DIR)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
        os.replace(tmp_path, TEMPLATES_PATH)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def save_template(name: str, body: str) -> None:
    """Insert or update a template by name. Raises ValueError on bad input."""
    name = name.strip()
    if not name:
        raise ValueError("Template name cannot be empty.")
    if len(name) > MAX_NAME_LEN:
        raise ValueError(f"Template name too long (max {MAX_NAME_LEN} chars).")
    if not body or not body.strip():
        raise ValueError("Template body cannot be empty.")
    if len(body) > MAX_BODY_LEN:
        raise ValueError(
            f"Template body too long (max {MAX_BODY_LEN} chars)."
        )

    templates = get_templates()
    for t in templates:
        if t.name == name:
            t.body = body
            _atomic_write(templates)
            return

    if len(templates) >= MAX_TEMPLATES:
        raise ValueError(
            f"Template limit reached ({MAX_TEMPLATES}). Delete some first."
        )
    templates.append(Template(name=name, body=body))
    _atomic_write(templates)


def delete_template(name: str) -> None:
    """Delete by exact name. No-op if not found."""
    templates = [t for t in get_templates() if t.name != name]
    _atomic_write(templates)


def get_template(name: str) -> Template | None:
    """Lookup by exact name."""
    for t in get_templates():
        if t.name == name:
            return t
    return None
