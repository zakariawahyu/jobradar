"""Materialize a user's DB profile into a crawler workspace.

The crawler reads ``profile.yaml`` + ``sources.yaml`` from a directory. Users
now live in the relational database, so before any crawl or config-dependent
check we write the current DB profile into the user's workspace and load the
config from there. This keeps the crawler package untouched.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from jobradar.config import AppConfig, load_config, load_yaml
from jobradar.users import Workspace

from app.config import Settings, get_settings


def workspace_for(
    user_id: str,
    profile: dict[str, Any] | None = None,
    settings: Settings | None = None,
) -> Workspace:
    settings = settings or get_settings()
    ws = Workspace(settings.data_dir, user_id).ensure(settings.config_dir)
    if profile is not None:
        ws.save_profile(profile)
    return ws


def user_config(
    user_id: str,
    profile: dict[str, Any] | None,
    settings: Settings | None = None,
) -> tuple[AppConfig, Workspace]:
    settings = settings or get_settings()
    ws = workspace_for(user_id, profile, settings)
    return load_config(str(ws.config_dir)), ws


def profile_template(settings: Settings | None = None) -> dict[str, Any]:
    """Neutral vocabulary template for CV parsing (never a personal profile).

    Prefers ``config/profile.template.yaml``; falls back to ``profile.yaml``
    only for backward compatibility if the template file is missing.
    """
    settings = settings or get_settings()
    config_dir = Path(settings.config_dir)
    template_path = config_dir / "profile.template.yaml"
    if not template_path.exists():
        template_path = config_dir / "profile.yaml"
    try:
        return load_yaml(template_path) or {}
    except FileNotFoundError:
        return {}


__all__ = ["profile_template", "user_config", "workspace_for"]
