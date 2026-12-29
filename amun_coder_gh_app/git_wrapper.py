"""`hermes_github_app git`: authenticate one Git subprocess without exposing its token on argv."""

from __future__ import annotations

import base64
import os
import re
import subprocess
import sys
import urllib.parse
from pathlib import Path

from .auth import GitHubAppAuth, GitHubAuthError, scrub_text
from .client import GitHubError, UrllibClient
from .config import ConfigurationError, GitHubAppConfig, hermes_home, load_config

def _valid_repo_part(value: str) -> bool:
    return bool(value) and all((character.isascii() and character.isalnum()) or character in "_.-" for character in value)


def repo_from_remote_url(remote: str) -> tuple[str, str]:
    """Extract OWNER/REPO from a GitHub.com HTTPS remote."""
    try:
        parsed = urllib.parse.urlsplit(remote.strip())
    except ValueError as exc:
        raise ValueError("Git remote URL is invalid") from exc
    if (
        parsed.scheme.lower() != "https"
        or (parsed.hostname or "").lower() != "github.com"
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("hermes_github_app git requires a credential-free GitHub.com HTTPS remote")
    parts = [part for part in parsed.path.split("/") if part]
    if len(parts) != 2:
        raise ValueError("GitHub remote must contain OWNER/REPO")
    owner, repo = parts
    repo = repo.removesuffix(".git")
    if not _valid_repo_part(owner) or not _valid_repo_part(repo) or owner in {".", ".."} or repo in {".", ".."}:
        raise ValueError("GitHub remote contains an invalid owner or repository")
    return owner, repo


def _git_config_context(args: list[str]) -> tuple[list[str], str]:
    """Preserve Git's location options and identify the named remote."""
    prefix: list[str] = []
    index = 0
    value_options = {"-C", "--git-dir", "--work-tree", "--namespace", "-c"}
    while index < len(args):
        argument = args[index]
        if argument in value_options:
            if index + 1 >= len(args):
                raise ConfigurationError(f"{argument} requires a value")
            prefix.extend(args[index:index + 2])
            index += 2
            continue
        if argument.startswith(("--git-dir=", "--work-tree=", "--namespace=")):
            prefix.append(argument)
            index += 1
            continue
        break
    remote = "origin"
    if index < len(args) and args[index] in {"fetch", "pull", "push"}:
        candidate = args[index + 1] if index + 1 < len(args) else ""
        if candidate and not candidate.startswith("-"):
            remote = candidate
    return prefix, remote


def _repository(args: list[str], git_executable: str) -> tuple[str, str]:
    for argument in args:
        if argument.startswith(("https://", "http://", "git@")):
            return repo_from_remote_url(argument)
    prefix, remote = _git_config_context(args)
    result = subprocess.run(
        [git_executable, *prefix, "config", "--get", f"remote.{remote}.url"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=10,
        check=False,
    )
    if result.returncode != 0 or not result.stdout.strip():
        raise ConfigurationError(f"provide a GitHub HTTPS remote URL or configure remote.{remote}.url")
    return repo_from_remote_url(result.stdout.strip())


def _bot_identity(auth: GitHubAppAuth, *, owner: str, repo: str) -> tuple[str, str]:
    app = auth.app_request("GET", "/app").data
    slug = app.get("slug") if isinstance(app, dict) else None
    if not isinstance(slug, str) or not re.fullmatch(r"[A-Za-z0-9-]+", slug):
        raise GitHubAuthError("GitHub App identity did not include a valid slug")
    bot_name = f"{slug}[bot]"
    endpoint = "/users/" + urllib.parse.quote(bot_name, safe="")
    user = auth.request("GET", endpoint, route_owner=owner, route_repo=repo).data
    bot_id = user.get("id") if isinstance(user, dict) else None
    if not isinstance(bot_id, int) or isinstance(bot_id, bool) or bot_id <= 0:
        raise GitHubAuthError("GitHub App bot user ID could not be resolved")
    return bot_name, f"{bot_id}+{bot_name}@users.noreply.github.com"


def run_git(
    args: list[str],
    *,
    config: GitHubAppConfig,
    client: UrllibClient,
    audit_log: Path,
    git_executable: str = "git",
) -> tuple[int, str, str]:
    owner, repo = _repository(args, git_executable)
    auth = GitHubAppAuth(config, client, audit_log=audit_log)
    bot_name, bot_email = _bot_identity(auth, owner=owner, repo=repo)
    token = auth.mint_installation_token(owner=owner, repo=repo)
    basic = ""
    child_env = os.environ.copy()
    try:
        credentials = f"x-access-token:{token.token}".encode("utf-8")
        basic = base64.b64encode(credentials).decode("ascii")
        del credentials
        try:
            index = int(child_env.get("GIT_CONFIG_COUNT", "0"))
        except ValueError:
            index = 0
        child_env["GIT_CONFIG_COUNT"] = str(index + 1)
        child_env[f"GIT_CONFIG_KEY_{index}"] = "http.https://github.com/.extraheader"
        child_env[f"GIT_CONFIG_VALUE_{index}"] = f"AUTHORIZATION: basic {basic}"
        child_env.update({
            "GIT_AUTHOR_NAME": bot_name,
            "GIT_AUTHOR_EMAIL": bot_email,
            "GIT_COMMITTER_NAME": bot_name,
            "GIT_COMMITTER_EMAIL": bot_email,
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_TRACE": "0",
            "GIT_TRACE_CURL": "0",
            "GIT_TRACE_PACKET": "0",
            "GIT_CURL_VERBOSE": "0",
        })
        child_env.pop("GIT_ASKPASS", None)
        child_env.pop("SSH_ASKPASS", None)
        result = subprocess.run(
            [git_executable, *args],
            env=child_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        stdout = scrub_text(result.stdout).replace(basic, "[redacted]").replace(token.token, "[redacted]")
        stderr = scrub_text(result.stderr).replace(basic, "[redacted]").replace(token.token, "[redacted]")
        return result.returncode, stdout, stderr
    finally:
        if basic:
            for key, value in child_env.items():
                if basic in value:
                    child_env[key] = ""
            del basic
        del token


def main(
    argv: list[str] | None = None,
    *,
    _config: GitHubAppConfig | None = None,
    _client: UrllibClient | None = None,
    _audit_log: Path | None = None,
    _git_executable: str = "git",
) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in {"-h", "--help"}:
        print("usage: hermes_github_app git <git args...>  (for example: hermes_github_app git push origin main)")
        return 0 if args else 2
    try:
        code, stdout, stderr = run_git(
            args,
            config=_config or load_config(),
            client=_client or UrllibClient(),
            audit_log=_audit_log or hermes_home() / "logs" / "github_app_audit.jsonl",
            git_executable=_git_executable,
        )
        sys.stdout.write(stdout)
        sys.stderr.write(stderr)
        return code
    except (ConfigurationError, GitHubError, GitHubAuthError, ValueError, OSError, subprocess.SubprocessError) as exc:
        print(f"hermes_github_app git: {scrub_text(str(exc))}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
