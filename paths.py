"""Filesystem path resolution for both dev mode (`python app.py`) and a
PyInstaller-frozen executable.

Two concerns are kept separate:
- bundle_dir(): read-only resources shipped with the app (templates, static,
  reference JSON) — resolves into PyInstaller's _MEIPASS when frozen.
- user_data_dir(): writable per-user data (warbands, portraits) — never
  inside the (read-only, temp-extracted) bundle; defaults to Documents,
  overridable via the FWK_DATA_DIR env var or a saved config file.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

APP_NAME = "FrostgraveWarbandKeeper"


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def bundle_dir() -> Path:
    """Read-only resources: templates, static, bundled reference data."""
    if is_frozen():
        return Path(sys._MEIPASS)  # type: ignore[attr-defined]
    return Path(__file__).resolve().parent


def app_version() -> str:
    """The single-sourced version from pyproject.toml's [project] table (see
    CLAUDE.md — bumped in its own commit before a release). Bundled into both
    PyInstaller specs and the Pyodide browser bundle (scripts/
    build_browser_bundle.py) so this resolves the same way in every build;
    "" if pyproject.toml isn't present (shouldn't happen outside a broken
    bundle) rather than raising, since this only feeds a UI label."""
    import tomllib

    try:
        data = tomllib.loads((bundle_dir() / "pyproject.toml").read_text(encoding="utf-8"))
        return str(data.get("project", {}).get("version", ""))
    except (OSError, tomllib.TOMLDecodeError):
        return ""


def config_dir() -> Path:
    appdata = os.environ.get("APPDATA")
    base = Path(appdata) if appdata else Path.home() / ".config"
    return base / APP_NAME


def _config_path() -> Path:
    return config_dir() / "config.json"


def load_config() -> dict:
    path = _config_path()
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def save_config(config: dict) -> None:
    path = _config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(config, indent=2), encoding="utf-8")


def default_user_data_dir() -> Path:
    # Dev mode keeps data next to the source checkout (unchanged behavior,
    # existing .warbands files stay where they are). Only the frozen exe
    # defaults to Documents, since its bundle dir is a read-only temp extract.
    if is_frozen():
        return Path.home() / "Documents" / APP_NAME
    return bundle_dir() / "data"


def user_data_dir() -> Path:
    """Writable data folder (warbands + portraits). Priority:
    FWK_DATA_DIR env var > saved config > Documents/FrostgraveWarbandKeeper."""
    env = os.environ.get("FWK_DATA_DIR")
    if env:
        return Path(env)
    saved = load_config().get("data_dir")
    if saved:
        return Path(saved)
    return default_user_data_dir()


def set_user_data_dir(path: Path | str) -> bool:
    """Persist the chosen data folder. Returns False (writing nothing) when
    FWK_DATA_DIR is set.

    The env var already wins on read, so writing the config in that case would
    have no effect on this process — but config.json lives in %APPDATA%, outside
    whatever FWK_DATA_DIR points at, so it *would* silently overwrite the real
    install's setting. That makes the sandbox one-way: a test or script that
    reaches /settings could repoint the user's actual data folder. Same rule
    get_or_create_secret_key() follows — nothing here should ever touch a real
    install's files by accident."""
    if os.environ.get("FWK_DATA_DIR"):
        return False
    cfg = load_config()
    cfg["data_dir"] = str(path)
    save_config(cfg)
    return True


def get_or_create_secret_key() -> str:
    """Flask session secret (only used for flash messages — this app has no
    accounts). A per-install random key persisted next to the warband data
    (E6), generated once on first run, instead of a fixed value baked into
    the exe. Kept inside user_data_dir() rather than the global config.json
    so it respects the same FWK_DATA_DIR sandboxing tests/scripts already use
    — nothing here should ever touch a real install's files by accident."""
    key_path = user_data_dir() / ".secret_key"
    if key_path.is_file():
        existing = key_path.read_text(encoding="utf-8").strip()
        if existing:
            return existing
    import secrets

    key = secrets.token_hex(32)
    key_path.parent.mkdir(parents=True, exist_ok=True)
    key_path.write_text(key, encoding="utf-8")
    return key
