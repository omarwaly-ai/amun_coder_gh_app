"""Profile-aware, file-only GitHub App configuration."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

_APP_KEYS = (
    "AMUN_CODER_GH_APP_CLIENT_ID",
    "AMUN_CODER_GH_APP_INSTALLATION_ID",
    "AMUN_CODER_GH_APP_PRIVATE_KEY_PATH",
)
_PROHIBITED_KEY_SOURCES = ("AMUN_CODER_GH_APP_PRIVATE_KEY", "AMUN_CODER_GH_APP_PRIVATE_KEY_CMD")


class ConfigurationError(RuntimeError):
    """A credential or configuration error that never contains key material."""


@dataclass(frozen=True)
class GitHubAppConfig:
    """Non-secret App configuration; the PEM is never stored here."""

    client_id: str | None
    installation_id: str
    private_key_path: Path
    secrets_dir: Path

    @property
    def issuer(self) -> str:
        return self.client_id or ""


def hermes_home() -> Path:
    """Resolve the active Hermes profile home."""
    try:
        from hermes_constants import get_hermes_home
    except ModuleNotFoundError as exc:
        if exc.name != "hermes_constants":
            raise
    else:
        return Path(get_hermes_home())
    raw = os.environ.get("HERMES_HOME", "").strip()
    return Path(raw).expanduser() if raw else Path.home() / ".hermes"


def load_github_env() -> dict[str, str]:
    """Read only this plugin's variables through Hermes' profile secret scope."""
    try:
        from agent.secret_scope import get_secret
    except ModuleNotFoundError as exc:
        if exc.name not in {"agent", "agent.secret_scope"}:
            raise
        get_secret = os.environ.get
    values: dict[str, str] = {}
    for key in (*_APP_KEYS, *_PROHIBITED_KEY_SOURCES):
        value = get_secret(key)
        if value is not None and str(value).strip():
            values[key] = str(value)
    return values


def app_credentials_attempted(env: Mapping[str, str]) -> bool:
    return any(str(env.get(key, "")).strip() for key in (*_APP_KEYS, *_PROHIBITED_KEY_SOURCES))


def app_credentials_configured(env: Mapping[str, str]) -> bool:
    has_identity = bool(str(env.get("AMUN_CODER_GH_APP_CLIENT_ID", "")).strip())
    has_installation = bool(str(env.get("AMUN_CODER_GH_APP_INSTALLATION_ID", "")).strip())
    return has_identity and has_installation and bool(str(env.get("AMUN_CODER_GH_APP_PRIVATE_KEY_PATH", "")).strip())


def _installation_id(raw: str) -> str:
    value = raw.strip()
    if not value.isascii() or not value.isdigit() or int(value) <= 0:
        raise ConfigurationError("GitHub App installation IDs must be positive numeric values")
    return value


def _resolve_key_path(raw_path: str, secrets_dir: Path) -> Path:
    secrets_dir = secrets_dir.resolve()
    supplied = Path(raw_path).expanduser()
    if ".." in supplied.parts:
        raise ConfigurationError("GitHub App private key must stay inside $HERMES_HOME/secrets")
    candidate = supplied if supplied.is_absolute() else secrets_dir / supplied
    resolved = candidate.resolve()
    if not resolved.is_relative_to(secrets_dir):
        raise ConfigurationError("GitHub App private key must stay inside $HERMES_HOME/secrets")
    if not resolved.is_file():
        raise ConfigurationError(f"GitHub App private key file is missing or not a regular file: {resolved}")
    return resolved


def load_config(env: Mapping[str, str] | None = None, *, home: Path | None = None) -> GitHubAppConfig:
    values = load_github_env() if env is None else env
    for name in _PROHIBITED_KEY_SOURCES:
        if str(values.get(name, "")).strip():
            raise ConfigurationError(f"{name} is not supported; use a PEM file in $HERMES_HOME/secrets")
    client_id = str(values.get("AMUN_CODER_GH_APP_CLIENT_ID", "")).strip() or None
    if not client_id:
        raise ConfigurationError("set AMUN_CODER_GH_APP_CLIENT_ID")
    raw_installation_id = str(values.get("AMUN_CODER_GH_APP_INSTALLATION_ID", "")).strip()
    if not raw_installation_id:
        raise ConfigurationError("set AMUN_CODER_GH_APP_INSTALLATION_ID")
    installation_id = _installation_id(raw_installation_id)
    raw_key_path = str(values.get("AMUN_CODER_GH_APP_PRIVATE_KEY_PATH", "")).strip()
    if not raw_key_path:
        raise ConfigurationError("set AMUN_CODER_GH_APP_PRIVATE_KEY_PATH")
    secrets_dir = ((home or hermes_home()) / "secrets").resolve()
    key_path = _resolve_key_path(raw_key_path, secrets_dir)
    return GitHubAppConfig(client_id, installation_id, key_path, secrets_dir)


def validate_key_file(config: GitHubAppConfig) -> Path:
    """Re-check the key path without reading it: regular file inside secrets."""
    return _resolve_key_path(str(config.private_key_path), config.secrets_dir)
