"""Local history persistence: ~/.prompt_optimizer/history.json.

Single-file JSON store with atomic writes. Caps at 20 entries (FIFO).
Stores enough to fully restore a past run's input + output in the UI.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from optimizer.output_schema import OptimizerOutput

HISTORY_DIR = Path.home() / ".prompt_optimizer"
HISTORY_FILE = HISTORY_DIR / "history.json"
MAX_ENTRIES = 20


def _ensure_dir() -> None:
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(HISTORY_DIR, 0o700)
    except (PermissionError, NotImplementedError):
        # Windows or restricted FS - non-fatal.
        pass


def get_history() -> list[dict]:
    """Return all entries, newest first. Empty list if file is missing or corrupt."""
    if not HISTORY_FILE.exists():
        return []
    try:
        with HISTORY_FILE.open("r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, list):
            return []
        return data
    except (json.JSONDecodeError, OSError):
        return []


def append_history(
    *,
    input_prompt: str,
    output: OptimizerOutput,
    provider: str,
    model: str,
    original_token_count: int,
    optimized_token_count: int | None,
    cost_usd: float,
) -> None:
    """Append one run to history; trim to MAX_ENTRIES (newest kept)."""
    _ensure_dir()
    entries = get_history()
    entries.insert(
        0,
        {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "provider": provider,
            "model": model,
            "input_prompt": input_prompt,
            "output": output.model_dump(),
            "original_token_count": original_token_count,
            "optimized_token_count": optimized_token_count,
            "cost_usd": round(cost_usd, 6),
        },
    )
    entries = entries[:MAX_ENTRIES]
    _atomic_write_json(HISTORY_FILE, entries)


def clear_history() -> None:
    if HISTORY_FILE.exists():
        HISTORY_FILE.unlink()


def _atomic_write_json(path: Path, data: list[dict]) -> None:
    """Write via temp file + replace so a crash mid-write can't corrupt history."""
    tmp = tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        delete=False,
        dir=str(path.parent),
        prefix=".history_",
        suffix=".tmp",
    )
    try:
        json.dump(data, tmp, ensure_ascii=False, indent=2)
        tmp.flush()
        os.fsync(tmp.fileno())
        tmp.close()
        os.replace(tmp.name, path)
    except Exception:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass
        raise
