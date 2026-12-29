"""GitHub App JWT helpers, owner routing, and secret scrubbing."""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import stat
import subprocess
import time
import urllib.parse
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows has no fcntl
    fcntl = None

from .client import GitHubError, HttpResponse, UrllibClient, validate_endpoint
from .config import ConfigurationError, GitHubAppConfig, hermes_home, validate_key_file


class GitHubAuthError(RuntimeError):
    """An authentication failure safe to show to the operator."""


def _b64url(data: bytes) -> str:
    """Base64url without padding, per RFC 7515."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def build_app_jwt(config: GitHubAppConfig, *, now: float | None = None) -> str:
    """Sign a fresh RS256 App JWT via openssl pipes; the PEM never enters this process."""
    issued_now = int(time.time() if now is None else now)
    key_path = validate_key_file(config)
    header = _b64url(json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode("ascii"))
    claims = _b64url(
        json.dumps(
            {"iat": issued_now - 60, "exp": issued_now + 540, "iss": config.issuer},
            separators=(",", ":"),
        ).encode("utf-8")
    )
    signing_input = f"{header}.{claims}".encode("ascii")
    openssl = shutil.which("openssl")
    if not openssl:
        raise ConfigurationError("the openssl binary is required to sign GitHub App JWTs")
    try:
        result = subprocess.run(
            [openssl, "dgst", "-sha256", "-sign", str(key_path)],
            input=signing_input,
            capture_output=True,
            timeout=10,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise GitHubAuthError("GitHub App JWT signing timed out") from None
    except OSError:
        raise GitHubAuthError("failed to run openssl for GitHub App JWT signing") from None
    if result.returncode != 0:
        detail = scrub_text(result.stderr.decode("utf-8", errors="replace").strip())
        raise GitHubAuthError(f"failed to sign the GitHub App JWT ({detail})") from None
    if not result.stdout:
        raise GitHubAuthError("openssl returned an empty GitHub App JWT signature")
    return f"{header}.{claims}.{_b64url(result.stdout)}"


def mask_secret(token: str) -> str:
    return f"{token[:4]}****{token[-4:]}" if len(token) >= 10 else "****"


_SECRET_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.DOTALL),
    re.compile(r"gh[opsur]_[A-Za-z0-9_]+"),
    re.compile(r"github_pat_[A-Za-z0-9_]+"),
    re.compile(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
)


def scrub_text(text: str) -> str:
    """Remove tokens, JWTs, and complete PEM blocks from agent-bound text."""
    scrubbed = str(text)
    for pattern in _SECRET_PATTERNS:
        scrubbed = pattern.sub("[redacted]", scrubbed)
    return scrubbed


def append_audit(path: Path, *, action: str, method: str, endpoint: str, installation_id: str = "", repo: str = "", token_mask: str = "****", status_code: int | None = None, outcome: str) -> None:
    """Append one secret-free JSON audit event with atomic-per-line writes."""
    event = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "pid": os.getpid(),
        "uid": getattr(os, "getuid", lambda: -1)(),
        "action": action,
        "method": method,
        "endpoint": urllib.parse.urlsplit(endpoint).path,
        "installation_id": installation_id,
        "repo": repo,
        "token_mask": token_mask,
        "status_code": status_code,
        "outcome": outcome,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    line = (scrub_text(json.dumps(event, separators=(",", ":"))) + "\n").encode("utf-8")
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise OSError("GitHub App audit log must be a regular file")
        if fcntl is not None:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
        remaining = memoryview(line)
        while remaining:
            written = os.write(descriptor, remaining)
            if written <= 0:
                raise OSError("GitHub App audit log write made no progress")
            remaining = remaining[written:]
    finally:
        os.close(descriptor)


def audit_line_count(path: Path) -> int:
    """Count records in the audit log; 0 when the file does not exist yet."""
    try:
        with open(path, "rb") as handle:
            return sum(chunk.count(b"\n") for chunk in iter(lambda: handle.read(1 << 20), b""))
    except FileNotFoundError:
        return 0


def extract_owner_repo(endpoint: str) -> tuple[str | None, str | None]:
    path = urllib.parse.unquote(urllib.parse.urlsplit(validate_endpoint(endpoint)).path)
    repo_match = re.match(r"^/repos/([^/]+)/([^/]+)(?:/|$)", path)
    if repo_match:
        return repo_match.group(1), repo_match.group(2)
    org_match = re.match(r"^/orgs/([^/]+)(?:/|$)", path)
    if org_match:
        return org_match.group(1), None
    return None, None


@dataclass(frozen=True)
class InstallationToken:
    token: str
    expires_at: str
    installation_id: str
    repo: str
    permissions: dict


class GitHubAppAuth:
    """Mint a new installation token for every operation; retain no token cache."""

    def __init__(self, config: GitHubAppConfig, client: UrllibClient | None = None, *, audit_log: Path | None = None) -> None:
        self.config = config
        self.client = client or UrllibClient()
        self.audit_log = audit_log or hermes_home() / "logs" / "github_app_audit.jsonl"

    def app_request(self, method: str, endpoint: str, *, params: Mapping[str, Any] | None = None, body: Mapping[str, Any] | None = None) -> HttpResponse:
        """Call an App-authenticated endpoint with a fresh JWT, never an installation token."""
        app_jwt = build_app_jwt(self.config)
        token_mask = mask_secret(app_jwt)
        try:
            response = self.client.request(method, endpoint, token=app_jwt, params=params, body=body)
            append_audit(
                self.audit_log, action="api", method=method.upper(), endpoint=endpoint,
                token_mask=token_mask, status_code=response.status, outcome="ok",
            )
            return response
        except Exception as exc:
            append_audit(
                self.audit_log, action="api", method=method.upper(), endpoint=endpoint,
                token_mask=token_mask, status_code=getattr(exc, "status_code", None), outcome="error",
            )
            raise
        finally:
            del app_jwt

    def mint_installation_token(self, *, owner: str | None = None, repo: str | None = None) -> InstallationToken:
        installation_id = self.config.installation_id
        endpoint = f"/app/installations/{installation_id}/access_tokens"
        repo_label = f"{owner}/{repo}" if owner and repo else ""
        app_jwt = ""
        try:
            app_jwt = build_app_jwt(self.config)
            response = self.client.request(
                "POST",
                endpoint,
                token=app_jwt,
                body={"repositories": [repo]} if repo else {},
            )
            raw_token = response.data.get("token") if isinstance(response.data, dict) else None
            if not isinstance(raw_token, str) or not raw_token:
                raise GitHubAuthError("GitHub did not return an installation token")
            mint_permissions = response.data.get("permissions")
            result = InstallationToken(
                token=raw_token,
                expires_at=str(response.data.get("expires_at", "")),
                installation_id=installation_id,
                repo=repo_label,
                permissions=mint_permissions if isinstance(mint_permissions, dict) else {},
            )
            append_audit(
                self.audit_log, action="token", method="POST", endpoint=endpoint,
                installation_id=installation_id, repo=repo_label,
                token_mask=mask_secret(raw_token), status_code=response.status, outcome="ok",
            )
            del response
            return result
        except (GitHubError, GitHubAuthError) as exc:
            append_audit(
                self.audit_log, action="token", method="POST", endpoint=endpoint,
                installation_id=installation_id, repo=repo_label,
                status_code=getattr(exc, "status_code", None), outcome="error",
            )
            raise
        finally:
            if app_jwt:
                del app_jwt

    def request(
        self,
        method: str,
        endpoint: str,
        *,
        params: Mapping[str, Any] | None = None,
        body: Mapping[str, Any] | None = None,
        route_owner: str | None = None,
        route_repo: str | None = None,
    ) -> HttpResponse:
        """Run one API request using one freshly minted token."""
        path_owner, path_repo = extract_owner_repo(endpoint)
        owner = route_owner or path_owner
        repo = route_repo or path_repo
        repo_label = f"{owner}/{repo}" if owner and repo else owner or ""
        token: InstallationToken | None = None
        token_mask = "****"
        installation_id = ""
        try:
            try:
                token = self.mint_installation_token(owner=owner, repo=repo)
            except GitHubError as exc:
                # Mark the failing stage so the caller can tell a token-mint
                # failure (for example an unknown repository) from an API failure.
                if isinstance(exc.details, dict):
                    exc.details.setdefault("stage", "token_mint")
                else:
                    exc.details = {"stage": "token_mint"}
                raise
            installation_id = token.installation_id
            token_mask = mask_secret(token.token)
            response = self.client.request(method, endpoint, token=token.token, params=params, body=body)
            append_audit(
                self.audit_log, action="api", method=method.upper(), endpoint=endpoint,
                installation_id=installation_id, repo=repo_label, token_mask=token_mask,
                status_code=response.status, outcome="ok",
            )
            return response
        except Exception as exc:
            append_audit(
                self.audit_log, action="api", method=method.upper(), endpoint=endpoint,
                installation_id=installation_id, repo=repo_label, token_mask=token_mask,
                status_code=getattr(exc, "status_code", None), outcome="error",
            )
            raise
        finally:
            if token is not None:
                del token
