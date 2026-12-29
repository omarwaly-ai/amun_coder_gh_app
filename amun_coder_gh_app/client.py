"""Stdlib GitHub REST transport with no redirect credential leakage."""

from __future__ import annotations

import json
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Mapping

API_BASE = "https://api.github.com"
DEFAULT_TIMEOUT = 15.0
MAX_RESPONSE_BYTES = 5 * 1024 * 1024


class GitHubError(RuntimeError):
    """A safe transport error preserving GitHub's status and response."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        details: Any = None,
        code: str = "github_error",
        rate_limit: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.details = details
        self.code = code
        self.rate_limit = rate_limit or {}


@dataclass(frozen=True)
class HttpResponse:
    status: int
    data: Any
    rate_limit: dict[str, str] | None = None
    next_page: str | None = None


def _rate_limit(headers: Any) -> dict[str, str]:
    fields = (
        ("Retry-After", "retry_after_seconds"),
        ("X-RateLimit-Remaining", "remaining"),
        ("X-RateLimit-Reset", "reset_epoch"),
        ("X-RateLimit-Resource", "resource"),
    )
    return {key: value for name, key in fields if (value := headers.get(name)) is not None}


def validate_api_base(raw: str | None = None) -> str:
    candidate = API_BASE if raw is None else str(raw)
    error = GitHubError("GitHub API base must be an HTTPS URL without credentials, query, or fragment", code="invalid_api_url")
    if not candidate or candidate != candidate.strip():
        raise error
    if any(character.isspace() or ord(character) < 0x20 or ord(character) == 0x7F for character in candidate):
        raise error
    try:
        parts = urllib.parse.urlsplit(candidate)
        if not parts.hostname or parts.port is not None and not 0 < parts.port < 65536:
            raise error
    except ValueError as exc:
        raise error from exc
    if parts.scheme != "https" or parts.username or parts.password or parts.query or parts.fragment:
        raise error
    if "\\" in parts.netloc or "%" in parts.netloc:
        raise error
    api_path = parts.path.rstrip("/")
    return f"https://{parts.netloc.lower()}{api_path}"


def validate_endpoint(endpoint: str) -> str:
    if not isinstance(endpoint, str) or not endpoint.startswith("/") or endpoint.startswith("//"):
        raise GitHubError("endpoint must be a GitHub REST path starting with /", code="invalid_path")
    if "\\" in endpoint or any(ord(char) < 0x20 or ord(char) == 0x7F for char in endpoint):
        raise GitHubError("endpoint contains invalid characters", code="invalid_path")
    try:
        parsed = urllib.parse.urlsplit(endpoint)
        decoded_path = urllib.parse.unquote(parsed.path)
    except ValueError as exc:
        raise GitHubError("endpoint is invalid", code="invalid_path") from exc
    if parsed.scheme or parsed.netloc or parsed.fragment or "\\" in decoded_path:
        raise GitHubError("endpoint must not contain a full URL, fragment, or traversal", code="invalid_path")
    if any(segment == ".." for segment in decoded_path.split("/")):
        raise GitHubError("endpoint must not contain path traversal segments", code="invalid_path")
    return endpoint


def _next_page(headers: Any, api_base: str) -> str | None:
    link = headers.get("Link")
    if not link:
        return None
    match = re.search(r'<([^>]+)>\s*;\s*rel="?next"?', link)
    if not match:
        return None
    base = urllib.parse.urlsplit(api_base)
    target = urllib.parse.urlsplit(urllib.parse.urljoin(f"{api_base}/", match.group(1)))
    if target.scheme != base.scheme or target.netloc.lower() != base.netloc.lower():
        raise GitHubError("GitHub returned a pagination URL outside the API origin", code="invalid_pagination")
    return validate_endpoint(urllib.parse.urlunsplit(("", "", target.path, target.query, "")))


def _decode_body(raw: bytes) -> Any:
    if not raw:
        return {}
    try:
        return json.JSONDecoder().decode(raw.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        return {"_raw": raw.decode("utf-8", errors="replace")}


def _query_value(value: Any) -> Any:
    if isinstance(value, bool):
        return "true" if value else "false"
    return value


def _url_with_params(api_base: str, endpoint: str, method: str, params: Mapping[str, Any] | None) -> str:
    parsed = urllib.parse.urlsplit(endpoint)
    pairs: list[tuple[str, Any]] = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    if params:
        incoming = [(str(key), value) for key, value in params.items()]
        incoming_keys = {key for key, _ in incoming}
        pairs = [(key, value) for key, value in pairs if key not in incoming_keys]
        for key, value in incoming:
            if isinstance(value, (list, tuple)):
                pairs.extend((key, _query_value(item)) for item in value)
            elif value is not None:
                pairs.append((key, _query_value(value)))
    if method == "GET":
        supplied = [value for key, value in pairs if key == "per_page"]
        per_page = supplied[-1] if supplied else 15
        try:
            per_page = min(max(int(per_page), 1), 100)
        except (TypeError, ValueError):
            per_page = 15
        pairs = [(key, value) for key, value in pairs if key != "per_page"]
        pairs.append(("per_page", per_page))
    query = urllib.parse.urlencode(pairs)
    return f"{api_base}{urllib.parse.urlunsplit(('', '', parsed.path, query, ''))}"


def _is_actions_log_endpoint(endpoint: str) -> bool:
    path = urllib.parse.urlsplit(endpoint).path
    return bool(re.fullmatch(
        r"/repos/[^/]+/[^/]+/actions/(?:jobs/\d+(?:/steps/\d+)?|runs/\d+)/logs",
        path,
    ))


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        raise urllib.error.HTTPError(req.full_url, code, msg, headers, fp)


class UrllibClient:
    """One stdlib HTTP client; it stores no credentials or token state."""

    def __init__(
        self,
        api_base: str = API_BASE,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        ssl_context: ssl.SSLContext | None = None,
        max_response_bytes: int = MAX_RESPONSE_BYTES,
    ) -> None:
        self.api_base = validate_api_base(api_base)
        self.timeout = float(timeout)
        self.max_response_bytes = int(max_response_bytes)
        if self.max_response_bytes <= 0:
            raise ValueError("max_response_bytes must be positive")
        self._opener = urllib.request.build_opener(
            _NoRedirectHandler(),
            urllib.request.HTTPSHandler(context=ssl_context),
        )

    def _read_body(self, stream: Any, status_code: int) -> bytes:
        raw = stream.read(self.max_response_bytes + 1)
        if len(raw) > self.max_response_bytes:
            raise GitHubError(
                f"GitHub API response exceeded the {self.max_response_bytes}-byte safety limit",
                status_code=status_code,
                code="response_too_large",
            )
        return raw

    def _download_log(self, location: str) -> HttpResponse:
        parsed = urllib.parse.urlsplit(location)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.fragment
        ):
            raise GitHubError("GitHub Actions log redirect was not a safe HTTPS URL", code="invalid_log_redirect")
        request = urllib.request.Request(
            location,
            headers={"Accept": "text/plain", "User-Agent": "hermes-github-app/1.0.0"},
            method="GET",
        )
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                return HttpResponse(
                    response.status,
                    _decode_body(self._read_body(response, response.status)),
                    rate_limit=_rate_limit(response.headers),
                )
        except urllib.error.HTTPError as exc:
            try:
                decoded = _decode_body(self._read_body(exc, exc.code))
            finally:
                exc.close()
            raise GitHubError(
                "GitHub Actions log download failed",
                status_code=exc.code,
                details=decoded,
                code="log_download_error",
            ) from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise GitHubError("GitHub Actions log download connection failed", code="connection_error") from exc

    def request(
        self,
        method: str,
        endpoint: str,
        *,
        token: str | None = None,
        params: Mapping[str, Any] | None = None,
        body: Mapping[str, Any] | None = None,
    ) -> HttpResponse:
        method = method.upper()
        endpoint = validate_endpoint(endpoint)
        url = _url_with_params(self.api_base, endpoint, method, params)
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "hermes-github-app/1.0.0",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                return HttpResponse(
                    response.status,
                    _decode_body(self._read_body(response, response.status)),
                    rate_limit=_rate_limit(response.headers),
                    next_page=_next_page(response.headers, self.api_base),
                )
        except urllib.error.HTTPError as exc:
            if method == "GET" and exc.code == 302 and _is_actions_log_endpoint(endpoint):
                location = exc.headers.get("Location", "")
                exc.close()
                return self._download_log(location)
            try:
                decoded = _decode_body(self._read_body(exc, exc.code))
            finally:
                exc.close()
            message = decoded.get("message") if isinstance(decoded, dict) else None
            raise GitHubError(
                str(message or f"GitHub API returned HTTP {exc.code}"),
                status_code=exc.code,
                details=decoded,
                code="http_error",
                rate_limit=_rate_limit(exc.headers),
            ) from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise GitHubError("GitHub API connection failed", code="connection_error") from exc
