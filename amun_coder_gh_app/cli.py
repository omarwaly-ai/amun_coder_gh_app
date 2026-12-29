"""Unified operator CLI for the Hermes GitHub App integration."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from .auth import GitHubAppAuth, GitHubAuthError, mask_secret, scrub_text
from .client import GitHubError, UrllibClient
from .config import ConfigurationError, GitHubAppConfig, hermes_home, load_config
from .git_wrapper import main as git_main


def register_cli(parser: argparse.ArgumentParser) -> None:
    subparsers = parser.add_subparsers(dest="hermes_github_app_command", required=True)
    check = subparsers.add_parser("check", help="Verify App identity, token minting, and optional repository access")
    check.add_argument("--repo", metavar="OWNER/REPO", help="Also probe repository access")
    git = subparsers.add_parser("git", help="Run Git with a fresh repo-scoped App token")
    git.add_argument("git_args", nargs=argparse.REMAINDER, help="Arguments passed to git")


def _repo(value: str | None) -> tuple[str | None, str | None]:
    if not value:
        return None, None
    parts = value.split("/")
    if len(parts) != 2 or not all(re.fullmatch(r"[A-Za-z0-9_.-]+", part) for part in parts):
        raise ConfigurationError("--repo must use OWNER/REPO format")
    return parts[0], parts[1]


def run_check(
    repo_value: str | None,
    *,
    config: GitHubAppConfig,
    client: UrllibClient,
    audit_log: Path,
) -> dict:
    owner, repo = _repo(repo_value)
    auth = GitHubAppAuth(config, client, audit_log=audit_log)

    # JWT signing validates the PEM path and signs via openssl pipes; the PEM is never read.
    app = auth.app_request("GET", "/app").data
    token = auth.mint_installation_token(owner=owner, repo=repo)
    token_result = {"token_mask": mask_secret(token.token), "expires_at": token.expires_at}
    installation_id = token.installation_id
    del token

    result = {
        "success": True,
        "configuration": "ok",
        "private_key": "valid PEM",
        "app": {"slug": app.get("slug") if isinstance(app, dict) else None},
        "installation_id": installation_id,
        "token": token_result,
    }
    if owner and repo:
        repository = auth.request("GET", f"/repos/{owner}/{repo}").data
        result["repository"] = {
            "full_name": repository.get("full_name", f"{owner}/{repo}") if isinstance(repository, dict) else f"{owner}/{repo}",
            "access": "ok",
        }
    return result


def main(
    argv: list[str] | argparse.Namespace | None = None,
    *,
    _config: GitHubAppConfig | None = None,
    _client: UrllibClient | None = None,
    _audit_log: Path | None = None,
    _git_executable: str = "git",
) -> int:
    try:
        if isinstance(argv, argparse.Namespace):
            options = argv
        else:
            raw_args = sys.argv[1:] if argv is None else argv
            if raw_args and raw_args[0] == "git":
                options = argparse.Namespace(hermes_github_app_command="git", git_args=list(raw_args[1:]))
            else:
                parser = argparse.ArgumentParser(prog="hermes_github_app")
                register_cli(parser)
                options = parser.parse_args(raw_args)
        config = _config or load_config()
        client = _client or UrllibClient()
        audit_log = _audit_log or hermes_home() / "logs" / "github_app_audit.jsonl"
        if options.hermes_github_app_command == "git":
            return git_main(
                list(options.git_args),
                _config=config,
                _client=client,
                _audit_log=audit_log,
                _git_executable=_git_executable,
            )
        if options.hermes_github_app_command != "check":
            raise ConfigurationError("unsupported command; use 'check' or 'git'")
        result = run_check(options.repo, config=config, client=client, audit_log=audit_log)
        print(scrub_text(json.dumps(result, ensure_ascii=False, separators=(",", ":"))))
        return 0
    except (ConfigurationError, GitHubError, GitHubAuthError) as exc:
        print(f"hermes_github_app: {scrub_text(str(exc))}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"hermes_github_app: operator command failed: {type(exc).__name__}", file=sys.stderr)
        return 1
