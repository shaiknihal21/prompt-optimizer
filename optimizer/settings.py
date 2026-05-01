"""Local persistence of user preferences across Streamlit reloads.

Stored at ~/.prompt_optimizer/settings.json. Only a hard-coded WHITELIST of
keys is persisted - API keys are NEVER written here. Those continue to live
in .env / environment variables only.

Failure modes are silent by design: a corrupt or missing settings file is
treated as 'no saved settings' so the app always starts cleanly.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

_SETTINGS_DIR = Path.home() / ".prompt_optimizer"
_SETTINGS_PATH = _SETTINGS_DIR / "settings.json"

# Anything not in this set is silently dropped on save. This is the line of
# defense that prevents API keys (or any future sensitive state) from ever
# being written to disk by accident.
_PERSISTED_KEYS: set[str] = {
    "provider",
    "model",
    "strict_mode",
    "cross_grade_enabled",
    "cross_grade_choice",
}


def load_settings() -> dict[str, Any]:
    """Read persisted settings. Returns {} on missing or invalid file."""
    if not _SETTINGS_PATH.exists():
        return {}
    try:
        with _SETTINGS_PATH.open("r", encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if k in _PERSISTED_KEYS}


def save_settings(state: dict[str, Any]) -> None:
    """Atomically write whitelisted keys from `state` to settings.json.

    Keys not in the whitelist are silently ignored. No-op on any I/O error.
    """
    payload = {k: state[k] for k in _PERSISTED_KEYS if k in state}
    try:
        _SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
        tmp = _SETTINGS_PATH.with_suffix(".json.tmp")
        with tmp.open("w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
        tmp.replace(_SETTINGS_PATH)
    except OSError:
        return


def settings_path() -> Path:
    """Expose the settings path for diagnostics / tests."""
    return _SETTINGS_PATH
