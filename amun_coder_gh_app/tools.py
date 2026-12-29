"""Focused GitHub App tools built on the protected request and pruning pipeline."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable

from .auth import GitHubAppAuth, GitHubAuthError, append_audit, audit_line_count, scrub_text
from .client import GitHubError, UrllibClient, validate_endpoint
from .config import ConfigurationError, GitHubAppConfig, hermes_home, load_config
from .prune import clamp_context, prune_response

_AUDIT_LINE_LIMIT = 50

_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE"}
_ARGUMENTS = {"endpoint", "method", "params", "body", "all_pages"}
_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
_FULL_SHA_RE = re.compile(r"^(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})$")

def _tool_schema(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {
        "name": name,
        "description": description,
        "parameters": {
            "type": "object",
            "properties": properties,
            "required": required,
            "additionalProperties": False,
        },
    }


GITHUB_IDENTITY_SCHEMA = _tool_schema(
    "github_identity",
    "Verify the GitHub App identity and list repositories accessible to its installation.",
    {},
    [],
)
LIST_ISSUES_SCHEMA = _tool_schema(
    "list_issues",
    "List issues in a repository. `labels` must be a comma-separated string (example: `bug,ui`) — arrays are rejected.",
    {
        "owner": {"type": "string", "description": "The account owner of the repository. The name is not case sensitive."},
        "repo": {"type": "string", "description": "The name of the repository without the `.git` extension. The name is not case sensitive."},
        "state": {"type": "string", "description": "Indicates the state of the issues to return. Default: `open`", "enum": ["open", "closed", "all"]},
        "labels": {"type": "string", "description": "A list of comma separated label names. Example: `bug,ui,@high`"},
        "sort": {"type": "string", "description": "What to sort results by. Default: `created`", "enum": ["created", "updated", "comments"]},
        "direction": {"type": "string", "description": "The direction to sort the results by. Default: `desc`", "enum": ["asc", "desc"]},
        "since": {"type": "string", "description": "Only show results that were last updated after the given time. This is a timestamp in ISO 8601 format: `YYYY-MM-DDTHH:MM:SSZ`."},
        "per_page": {"type": "integer", "description": "The number of results per page (max 100). Default: `30`"},
        "page": {"type": "integer", "description": "The page number of the results to fetch. Default: `1`"},
    },
    ["owner", "repo"],
)
ISSUE_READ_SCHEMA = _tool_schema(
    "issue_read",
    "Get information about a specific issue in a GitHub repository. `method` must be `get`; set `include_comments` to true to fetch the comment thread; `issue_number` is the integer issue number.",
    {
        "method": {"type": "string", "enum": ["get"], "description": "Only `get` is supported."},
        "owner": {"type": "string", "description": "The owner of the repository"},
        "repo": {"type": "string", "description": "The name of the repository"},
        "issue_number": {"type": "integer", "description": "The number of the issue"},
        "include_comments": {"type": "boolean", "description": "Whether to fetch the comment thread."},
    },
    ["method", "owner", "repo", "issue_number"],
)
CREATE_ISSUE_SCHEMA = _tool_schema(
    "create_issue",
    "Create a new issue in a GitHub repository. `title` is required and must be a non-empty string; `body` is optional.",
    {
        "owner": {"type": "string", "description": "Repository owner (username or organization)"},
        "repo": {"type": "string", "description": "Repository name"},
        "title": {"type": "string", "description": "Issue title"},
        "body": {"type": "string", "description": "Issue body content (optional)"},
    },
    ["owner", "repo", "title"],
)
ADD_ISSUE_COMMENT_SCHEMA = _tool_schema(
    "add_issue_comment",
    "Add a comment to an issue or pull request (every pull request is an issue). `body` is required and must be a non-empty string; `issue_number` is the integer issue or pull-request number.",
    {
        "owner": {"type": "string", "description": "The account owner of the repository. The name is not case sensitive."},
        "repo": {"type": "string", "description": "The name of the repository without the `.git` extension. The name is not case sensitive."},
        "issue_number": {"type": "integer", "description": "The number that identifies the issue."},
        "body": {"type": "string", "description": "The contents of the comment."},
    },
    ["owner", "repo", "issue_number", "body"],
)
CREATE_PULL_REQUEST_REVIEW_SCHEMA = _tool_schema(
    "create_pull_request_review",
    "Create a review on a pull request. use it to comment on PR, `event` is required: COMMENT — a review without `event` would stay PENDING and block all further reviews on the pull request, and this toolset has no way to submit or discard it. `body` is required for  COMMENT.",
    {
        "owner": {"type": "string", "description": "Repository owner (username or organization)"},
        "repo": {"type": "string", "description": "Repository name"},
        "pull_number": {"type": "integer", "description": "The pull request number", "minimum": 1},
        "body": {"type": "string", "description": "The review body text. Required when event is COMMENT."},
        "event": {"type": "string", "description": "The review action to perform. Only COMMENT is supported. Required.", "enum": ["COMMENT"]},
        "commit_id": {"type": "string", "description": "The full commit SHA of the commit to review — 40 characters (SHA-1) or 64 (SHA-256); optional, defaults to the pull request's current head"},
    },
    ["owner", "repo", "pull_number", "event"],
)
MERGE_PULL_REQUEST_SCHEMA = _tool_schema(
    "merge_pull_request",
    "Merge a pull request in a GitHub repository. `merge_method` is one of `merge`, `squash`, `rebase`; `sha` is optional and must be the pull request's current full head SHA (40 or 64 characters) — a stale `sha` is refused by GitHub with 409.",
    {
        "owner": {"type": "string", "description": "Repository owner"},
        "repo": {"type": "string", "description": "Repository name"},
        "pull_number": {"type": "integer", "description": "Pull request number"},
        "commit_title": {"type": "string", "description": "Title for merge commit"},
        "commit_message": {"type": "string", "description": "Extra detail for merge commit"},
        "merge_method": {"type": "string", "description": "Merge method", "enum": ["merge", "squash", "rebase"]},
        "sha": {"type": "string", "description": "SHA that the pull request head must match to allow merge (full 40 or 64 characters)"},
    },
    ["owner", "repo", "pull_number"],
)
LIST_PULL_REQUESTS_SCHEMA = _tool_schema(
    "list_pull_requests",
    "List pull requests in a GitHub repository. `head` filter uses the `user:ref-name` format; `sort` is one of created/updated/popularity/long-running.",
    {
        "owner": {"type": "string", "description": "The account owner of the repository. The name is not case sensitive."},
        "repo": {"type": "string", "description": "The name of the repository without the `.git` extension. The name is not case sensitive."},
        "state": {"type": "string", "description": "Either `open`, `closed`, or `all` to filter by state. Default: `open`", "enum": ["open", "closed", "all"]},
        "head": {"type": "string", "description": "Filter pulls by head user or head organization and branch name in the format of `user:ref-name` or `organization:ref-name`. For example: `github:new-script-format` or `octocat:test-branch`."},
        "base": {"type": "string", "description": "Filter pulls by base branch name. Example: `gh-pages`."},
        "sort": {"type": "string", "description": "What to sort results by. Default: `created`", "enum": ["created", "updated", "popularity", "long-running"]},
        "direction": {"type": "string", "description": "The direction of the sort. Default: `desc` when sort is `created` or sort is not specified, otherwise `asc`.", "enum": ["asc", "desc"]},
        "per_page": {"type": "integer", "description": "The number of results per page (max 100). Default: `30`"},
        "page": {"type": "integer", "description": "The page number of the results to fetch. Default: `1`"},
    },
    ["owner", "repo"],
)
PULL_REQUEST_READ_SCHEMA = _tool_schema(
    "pull_request_read",
    "Get information on a specific pull request in GitHub repository. `method` must be `get`; the response includes `head.sha` — the current head commit for `commit_id` (review) or `sha` (merge).",
    {
        "method": {"type": "string", "enum": ["get"], "description": "Only `get` is supported."},
        "owner": {"type": "string", "description": "Repository owner"},
        "repo": {"type": "string", "description": "Repository name"},
        "pull_number": {"type": "integer", "description": "Pull request number"},
    },
    ["method", "owner", "repo", "pull_number"],
)
CREATE_PULL_REQUEST_SCHEMA = _tool_schema(
    "create_pull_request",
    "Create a new pull request in a GitHub repository. `head` must be a branch with commits that are not in `base`; `draft` is a boolean.",
    {
        "owner": {"type": "string", "description": "The account owner of the repository. The name is not case sensitive."},
        "repo": {"type": "string", "description": "The name of the repository without the `.git` extension. The name is not case sensitive."},
        "title": {"type": "string", "description": "The title of the new pull request. Required unless `issue` is specified."},
        "body": {"type": "string", "description": "The contents of the pull request."},
        "head": {"type": "string", "description": "The name of the branch where your changes are implemented. For cross-repository pull requests in the same network, namespace `head` with a user like this: `username:branch`."},
        "base": {"type": "string", "description": "The name of the branch you want the changes pulled into. This should be an existing branch on the current repository. You cannot submit a pull request to one repository that requests a merge to a base of another repository."},
        "draft": {"type": "boolean", "description": "Indicates whether the pull request is a draft."},
    },
    ["owner", "repo", "title", "head", "base"],
)

TOOL_SPECS = (
    ("github_identity", GITHUB_IDENTITY_SCHEMA, "🆔"),
    ("create_issue", CREATE_ISSUE_SCHEMA, "🐛"),
    ("add_issue_comment", ADD_ISSUE_COMMENT_SCHEMA, "💬"),
    ("list_issues", LIST_ISSUES_SCHEMA, "📋"),
    ("issue_read", ISSUE_READ_SCHEMA, "🔍"),
    ("create_pull_request_review", CREATE_PULL_REQUEST_REVIEW_SCHEMA, "👁️"),
    ("merge_pull_request", MERGE_PULL_REQUEST_SCHEMA, "🔀"),
    ("list_pull_requests", LIST_PULL_REQUESTS_SCHEMA, "📃"),
    ("pull_request_read", PULL_REQUEST_READ_SCHEMA, "🔎"),
    ("create_pull_request", CREATE_PULL_REQUEST_SCHEMA, "🌿"),
)


def _invalid(message: str) -> GitHubError:
    return GitHubError(message, code="invalid_argument")


def _merge_page_data(data: Any, next_data: Any) -> None:
    if isinstance(data, list) and isinstance(next_data, list):
        data.extend(next_data)
        return
    if isinstance(data, dict) and isinstance(next_data, dict):
        merged = False
        for key, value in data.items():
            if isinstance(value, list) and isinstance(next_data.get(key), list):
                value.extend(next_data[key])
                merged = True
        if merged:
            return
    raise GitHubError("all_pages requires matching list results on every page", code="invalid_pagination")


def execute_api(
    args: dict[str, Any],
    *,
    config: GitHubAppConfig,
    client: UrllibClient,
    audit_log: Path,
) -> dict[str, Any]:
    """Validate, execute, and prune one API operation."""
    if not isinstance(args, dict):
        raise _invalid("tool arguments must be an object")
    unknown = set(args) - _ARGUMENTS
    if unknown:
        raise _invalid(f"unsupported tool argument: {sorted(unknown)[0]}")
    endpoint = validate_endpoint(args.get("endpoint", ""))
    method = str(args.get("method", "GET")).upper()
    if method not in _METHODS:
        raise _invalid("method must be GET, POST, PUT, PATCH, or DELETE")
    all_pages = args.get("all_pages", False)
    if not isinstance(all_pages, bool):
        raise _invalid("all_pages must be true or false")
    if all_pages and method != "GET":
        raise _invalid("all_pages is available only for GET requests")
    params = args.get("params")
    if params is not None and not isinstance(params, dict):
        raise _invalid("params must be an object")
    body = args.get("body")
    if isinstance(body, str):
        try:
            body = json.loads(body)
        except json.JSONDecodeError as exc:
            raise _invalid("body string must contain valid JSON") from exc
    if body is not None and not isinstance(body, dict):
        raise _invalid("body must be a JSON object or a string containing a JSON object")

    auth = GitHubAppAuth(config, client, audit_log=audit_log)
    response = auth.request(method, endpoint, params=params, body=body)
    data = response.data
    if all_pages:
        seen = {endpoint}
        while response.next_page:
            next_endpoint = response.next_page
            if next_endpoint in seen:
                raise GitHubError("GitHub pagination returned a repeated next-page link", code="invalid_pagination")
            seen.add(next_endpoint)
            response = auth.request("GET", next_endpoint)
            _merge_page_data(data, response.data)
    result = {
        "success": True,
        "status_code": response.status,
        "result": prune_response(data, endpoint, method),
    }
    if method == "GET":
        result["has_more"] = bool(response.next_page)
        if response.next_page:
            result["next_page"] = response.next_page
    if response.rate_limit:
        result["rate_limit"] = response.rate_limit
    return result


def _error_result(exc: Exception, *, endpoint: str = "") -> dict[str, Any]:
    if isinstance(exc, GitHubError):
        stage = exc.details.get("stage") if isinstance(exc.details, dict) else None
        error: dict[str, Any] = {"code": exc.code, "message": exc.message, "stage": stage or "api_request"}
        if exc.details is not None:
            # Error bodies never match a route (empty method), so they are
            # cleaned with _strip_noise only — the `errors` array survives.
            error["details"] = prune_response(exc.details, endpoint)
        result: dict[str, Any] = {"success": False, "error": error}
        if exc.status_code is not None:
            result["status_code"] = exc.status_code
        if exc.rate_limit:
            result["rate_limit"] = exc.rate_limit
        return result
    if isinstance(exc, ConfigurationError):
        return {"success": False, "error": {"code": "configuration_error", "message": str(exc)}}
    if isinstance(exc, GitHubAuthError):
        return {"success": False, "error": {"code": "authentication_error", "message": str(exc)}}
    return {"success": False, "error": {"code": "internal_error", "message": f"GitHub App tool failed: {type(exc).__name__}"}}


def _run_tool(
    args: dict[str, Any],
    *,
    endpoint: str,
    operation: Callable[..., dict[str, Any]],
    config: GitHubAppConfig | None,
    client: UrllibClient | None,
    audit_log: Path | None,
) -> str:
    log_path = audit_log or hermes_home() / "logs" / "github_app_audit.jsonl"
    if audit_line_count(log_path) >= _AUDIT_LINE_LIMIT:
        # Blocked before any validation or HTTP request. No new audit line is
        # written, so the file stays at the limit until the operator clears it.
        result: dict[str, Any] = {
            "success": False,
            "error": {
                "code": "audit_limit",
                "message": "The audit.jsonl log reached the line limit, clear the audit log before u make another tool call",
                "stage": "pre_flight",
            },
        }
        return scrub_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    try:
        result = operation(
            config=config or load_config(),
            client=client or UrllibClient(),
            audit_log=log_path,
        )
    except Exception as exc:
        if isinstance(exc, ConfigurationError) or (
            isinstance(exc, GitHubError) and exc.code in {"invalid_argument", "invalid_repo", "stale_head"}
        ):
            # Rejected before any HTTP request: still record the call (issue #3).
            # stale_head is raised after the head probe but before the review is
            # submitted, so it is also a pre-GitHub rejection.
            try:
                append_audit(log_path, action="tool_validation", method="LOCAL", endpoint=endpoint, outcome="configuration_error")
            except OSError:
                pass
        result = _error_result(exc, endpoint=endpoint)
    result = clamp_context(result)
    return scrub_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")))


def _owner_repo(args: dict[str, Any]) -> tuple[str, str]:
    owner = str(args.get("owner", "") or "").strip()
    repo = str(args.get("repo", "") or "").strip()
    for part in (owner, repo):
        if not part or part in {".", ".."} or not _NAME_RE.fullmatch(part):
            raise GitHubError("owner and repo must be valid repository owner and name", code="invalid_repo")
    return owner, repo


def _positive_value(value: Any, field: str) -> int:
    if isinstance(value, bool):
        raise GitHubError(f"{field} must be a positive integer", code="invalid_argument")
    if isinstance(value, int):
        number = value
    elif isinstance(value, str) and re.fullmatch(r"[0-9]+", value.strip()):
        number = int(value.strip())
    else:
        raise GitHubError(f"{field} must be a positive integer", code="invalid_argument")
    if number <= 0:
        raise GitHubError(f"{field} must be a positive integer", code="invalid_argument")
    return number


def _per_page(args: dict[str, Any]) -> int:
    if args.get("per_page") is None:
        return 30
    return min(_positive_value(args["per_page"], "per_page"), 100)


def _full_commit_sha(value: Any, field: str) -> str:
    sha = str(value or "").strip()
    if not _FULL_SHA_RE.fullmatch(sha):
        raise GitHubError(f"{field} must be a full Git commit SHA (40 or 64 characters)", code="invalid_argument")
    return sha


def _get_only(args: dict[str, Any]) -> None:
    method = str(args.get("method", "get") or "get")
    if method != "get":
        raise GitHubError("only method=get is supported", code="invalid_argument")


def github_identity(
    args: dict[str, Any],
    *,
    _config: GitHubAppConfig | None = None,
    _client: UrllibClient | None = None,
    _audit_log: Path | None = None,
    **kwargs: Any,
) -> str:
    def operation(*, config: GitHubAppConfig, client: UrllibClient, audit_log: Path) -> dict[str, Any]:
        auth = GitHubAppAuth(config, client, audit_log=audit_log)
        app_response = auth.app_request("GET", "/app")
        app_data = app_response.data if isinstance(app_response.data, dict) else {}
        token = auth.mint_installation_token()
        permissions = token.permissions if isinstance(token.permissions, dict) else {}
        repositories = execute_api(
            {
                "endpoint": "/installation/repositories",
                "method": "GET",
                "params": {"per_page": 100},
            },
            config=config,
            client=client,
            audit_log=audit_log,
        )
        repo_data = repositories.get("result", {})
        identity: dict[str, Any] = {"slug": app_data.get("slug")}
        if permissions:
            identity["permissions"] = permissions
        identity["repositories"] = repo_data.get("repositories", []) if isinstance(repo_data, dict) else []
        result = {
            "success": True,
            "status_code": repositories.get("status_code", app_response.status),
            "result": identity,
        }
        for key in ("has_more", "next_page"):
            if key in repositories:
                result[key] = repositories[key]
        return result

    return _run_tool(
        args,
        endpoint="/app",
        operation=operation,
        config=_config,
        client=_client,
        audit_log=_audit_log,
    )


def list_issues(
    args: dict[str, Any],
    *,
    _config: GitHubAppConfig | None = None,
    _client: UrllibClient | None = None,
    _audit_log: Path | None = None,
    **kwargs: Any,
) -> str:
    endpoint = "/repos/owner/repo/issues"

    def operation(*, config: GitHubAppConfig, client: UrllibClient, audit_log: Path) -> dict[str, Any]:
        owner, repo = _owner_repo(args)
        nonlocal endpoint
        endpoint = f"/repos/{owner}/{repo}/issues"
        state = str(args.get("state", "open"))
        if state not in {"open", "closed", "all"}:
            raise GitHubError("state must be open, closed, or all", code="invalid_argument")
        sort = str(args.get("sort", "created"))
        if sort not in {"created", "updated", "comments"}:
            raise GitHubError("sort must be created, updated, or comments", code="invalid_argument")
        direction = str(args.get("direction", "desc"))
        if direction not in {"asc", "desc"}:
            raise GitHubError("direction must be asc or desc", code="invalid_argument")
        params: dict[str, Any] = {
            "state": state,
            "sort": sort,
            "direction": direction,
            "per_page": _per_page(args),
        }
        if args.get("page") is not None:
            params["page"] = _positive_value(args["page"], "page")
        for key in ("labels", "since"):
            value = str(args.get(key, "") or "")
            if value:
                params[key] = value
        return execute_api(
            {"endpoint": endpoint, "method": "GET", "params": params},
            config=config,
            client=client,
            audit_log=audit_log,
        )

    return _run_tool(args, endpoint=endpoint, operation=operation, config=_config, client=_client, audit_log=_audit_log)


def issue_read(
    args: dict[str, Any],
    *,
    _config: GitHubAppConfig | None = None,
    _client: UrllibClient | None = None,
    _audit_log: Path | None = None,
    **kwargs: Any,
) -> str:
    endpoint = "/repos/owner/repo/issues"

    def operation(*, config: GitHubAppConfig, client: UrllibClient, audit_log: Path) -> dict[str, Any]:
        _get_only(args)
        owner, repo = _owner_repo(args)
        number = _positive_value(args.get("issue_number"), "issue_number")
        nonlocal endpoint
        endpoint = f"/repos/{owner}/{repo}/issues/{number}"
        issue = execute_api(
            {"endpoint": endpoint, "method": "GET"},
            config=config,
            client=client,
            audit_log=audit_log,
        )
        if not bool(args.get("include_comments")):
            return issue
        comments = execute_api(
            {"endpoint": f"{endpoint}/comments", "method": "GET", "params": {"per_page": 100}},
            config=config,
            client=client,
            audit_log=audit_log,
        )
        result = dict(issue)
        result["result"] = {"issue": issue.get("result"), "comments": comments.get("result")}
        return result

    return _run_tool(args, endpoint=endpoint, operation=operation, config=_config, client=_client, audit_log=_audit_log)


def create_issue(
    args: dict[str, Any],
    *,
    _config: GitHubAppConfig | None = None,
    _client: UrllibClient | None = None,
    _audit_log: Path | None = None,
    **kwargs: Any,
) -> str:
    endpoint = "/repos/owner/repo/issues"

    def operation(*, config: GitHubAppConfig, client: UrllibClient, audit_log: Path) -> dict[str, Any]:
        owner, repo = _owner_repo(args)
        nonlocal endpoint
        endpoint = f"/repos/{owner}/{repo}/issues"
        title = str(args.get("title", "") or "").strip()
        if not title:
            raise GitHubError("title is required", code="invalid_argument")
        body: dict[str, Any] = {"title": title}
        issue_body = str(args.get("body", "") or "")
        if issue_body:
            body["body"] = issue_body
        return execute_api(
            {"endpoint": endpoint, "method": "POST", "body": body},
            config=config,
            client=client,
            audit_log=audit_log,
        )

    return _run_tool(args, endpoint=endpoint, operation=operation, config=_config, client=_client, audit_log=_audit_log)


def add_issue_comment(
    args: dict[str, Any],
    *,
    _config: GitHubAppConfig | None = None,
    _client: UrllibClient | None = None,
    _audit_log: Path | None = None,
    **kwargs: Any,
) -> str:
    endpoint = "/repos/owner/repo/issues"

    def operation(*, config: GitHubAppConfig, client: UrllibClient, audit_log: Path) -> dict[str, Any]:
        owner, repo = _owner_repo(args)
        number = _positive_value(args.get("issue_number"), "issue_number")
        body = str(args.get("body", "") or "")
        if not body.strip():
            raise GitHubError("body is required", code="invalid_argument")
        nonlocal endpoint
        endpoint = f"/repos/{owner}/{repo}/issues/{number}/comments"
        return execute_api(
            {"endpoint": endpoint, "method": "POST", "body": {"body": body}},
            config=config,
            client=client,
            audit_log=audit_log,
        )

    return _run_tool(args, endpoint=endpoint, operation=operation, config=_config, client=_client, audit_log=_audit_log)


def create_pull_request_review(
    args: dict[str, Any],
    *,
    _config: GitHubAppConfig | None = None,
    _client: UrllibClient | None = None,
    _audit_log: Path | None = None,
    **kwargs: Any,
) -> str:
    endpoint = "/repos/owner/repo/pulls"

    def operation(*, config: GitHubAppConfig, client: UrllibClient, audit_log: Path) -> dict[str, Any]:
        owner, repo = _owner_repo(args)
        number = _positive_value(args.get("pull_number"), "pull_number")
        event = str(args.get("event", "") or "").strip().upper()
        if not event:
            raise GitHubError(
                "event is required (COMMENT); a review without event would stay PENDING and block further reviews",
                code="invalid_argument",
            )
        if event != "COMMENT":
            raise GitHubError("event must be COMMENT — this toolset offers only comment reviews", code="invalid_argument")
        review_body = str(args.get("body", "") or "")
        if not review_body.strip():
            raise GitHubError("body is required for COMMENT reviews", code="invalid_argument")
        body: dict[str, Any] = {"event": event}
        if review_body:
            body["body"] = review_body
        nonlocal endpoint
        pull_endpoint = f"/repos/{owner}/{repo}/pulls/{number}"
        endpoint = f"{pull_endpoint}/reviews"
        if args.get("commit_id") is not None:
            commit_sha = _full_commit_sha(args.get("commit_id"), "commit_id")
            pull_request = execute_api(
                {"endpoint": pull_endpoint, "method": "GET"},
                config=config,
                client=client,
                audit_log=audit_log,
            )
            pull_data = pull_request.get("result", {})
            head = pull_data.get("head") if isinstance(pull_data, dict) else None
            current_sha = head.get("sha") if isinstance(head, dict) else ""
            if not isinstance(current_sha, str) or current_sha.lower() != commit_sha.lower():
                raise GitHubError(
                    "pull request head changed; fetch the current full SHA before submitting a review",
                    code="stale_head",
                )
            body["commit_id"] = commit_sha
        return execute_api(
            {"endpoint": endpoint, "method": "POST", "body": body},
            config=config,
            client=client,
            audit_log=audit_log,
        )

    return _run_tool(args, endpoint=endpoint, operation=operation, config=_config, client=_client, audit_log=_audit_log)


def merge_pull_request(
    args: dict[str, Any],
    *,
    _config: GitHubAppConfig | None = None,
    _client: UrllibClient | None = None,
    _audit_log: Path | None = None,
    **kwargs: Any,
) -> str:
    endpoint = "/repos/owner/repo/pulls"

    def operation(*, config: GitHubAppConfig, client: UrllibClient, audit_log: Path) -> dict[str, Any]:
        owner, repo = _owner_repo(args)
        number = _positive_value(args.get("pull_number"), "pull_number")
        body: dict[str, Any] = {}
        if args.get("sha") is not None:
            body["sha"] = _full_commit_sha(args.get("sha"), "sha")
        merge_method = str(args.get("merge_method", "") or "").lower()
        if merge_method:
            if merge_method not in {"squash", "merge", "rebase"}:
                raise GitHubError("merge_method must be squash, merge, or rebase", code="invalid_argument")
            body["merge_method"] = merge_method
        for key in ("commit_title", "commit_message"):
            value = str(args.get(key, "") or "")
            if value:
                body[key] = value
        nonlocal endpoint
        endpoint = f"/repos/{owner}/{repo}/pulls/{number}/merge"
        return execute_api(
            {"endpoint": endpoint, "method": "PUT", "body": body},
            config=config,
            client=client,
            audit_log=audit_log,
        )

    return _run_tool(args, endpoint=endpoint, operation=operation, config=_config, client=_client, audit_log=_audit_log)


def list_pull_requests(
    args: dict[str, Any],
    *,
    _config: GitHubAppConfig | None = None,
    _client: UrllibClient | None = None,
    _audit_log: Path | None = None,
    **kwargs: Any,
) -> str:
    endpoint = "/repos/owner/repo/pulls"

    def operation(*, config: GitHubAppConfig, client: UrllibClient, audit_log: Path) -> dict[str, Any]:
        owner, repo = _owner_repo(args)
        nonlocal endpoint
        endpoint = f"/repos/{owner}/{repo}/pulls"
        state = str(args.get("state", "open"))
        if state not in {"open", "closed", "all"}:
            raise GitHubError("state must be open, closed, or all", code="invalid_argument")
        sort = str(args.get("sort", "created"))
        if sort not in {"created", "updated", "popularity", "long-running"}:
            raise GitHubError("sort must be created, updated, popularity, or long-running", code="invalid_argument")
        direction = str(args.get("direction", "desc"))
        if direction not in {"asc", "desc"}:
            raise GitHubError("direction must be asc or desc", code="invalid_argument")
        params: dict[str, Any] = {
            "state": state,
            "sort": sort,
            "direction": direction,
            "per_page": _per_page(args),
        }
        if args.get("page") is not None:
            params["page"] = _positive_value(args["page"], "page")
        for key in ("head", "base"):
            value = str(args.get(key, "") or "")
            if value:
                params[key] = value
        return execute_api(
            {"endpoint": endpoint, "method": "GET", "params": params},
            config=config,
            client=client,
            audit_log=audit_log,
        )

    return _run_tool(args, endpoint=endpoint, operation=operation, config=_config, client=_client, audit_log=_audit_log)


def pull_request_read(
    args: dict[str, Any],
    *,
    _config: GitHubAppConfig | None = None,
    _client: UrllibClient | None = None,
    _audit_log: Path | None = None,
    **kwargs: Any,
) -> str:
    endpoint = "/repos/owner/repo/pulls"

    def operation(*, config: GitHubAppConfig, client: UrllibClient, audit_log: Path) -> dict[str, Any]:
        _get_only(args)
        owner, repo = _owner_repo(args)
        number = _positive_value(args.get("pull_number"), "pull_number")
        nonlocal endpoint
        endpoint = f"/repos/{owner}/{repo}/pulls/{number}"
        return execute_api(
            {"endpoint": endpoint, "method": "GET"},
            config=config,
            client=client,
            audit_log=audit_log,
        )

    return _run_tool(args, endpoint=endpoint, operation=operation, config=_config, client=_client, audit_log=_audit_log)


def create_pull_request(
    args: dict[str, Any],
    *,
    _config: GitHubAppConfig | None = None,
    _client: UrllibClient | None = None,
    _audit_log: Path | None = None,
    **kwargs: Any,
) -> str:
    endpoint = "/repos/owner/repo/pulls"

    def operation(*, config: GitHubAppConfig, client: UrllibClient, audit_log: Path) -> dict[str, Any]:
        owner, repo = _owner_repo(args)
        title = str(args.get("title", "") or "").strip()
        head = str(args.get("head", "") or "").strip()
        base = str(args.get("base", "") or "").strip()
        if not title or not head or not base:
            raise GitHubError("title, head, and base are required", code="invalid_argument")
        body: dict[str, Any] = {"title": title, "head": head, "base": base}
        pr_body = str(args.get("body", "") or "")
        if pr_body:
            body["body"] = pr_body
        for key in ("draft",):
            value = args.get(key)
            if value is not None:
                body[key] = bool(value)
        nonlocal endpoint
        endpoint = f"/repos/{owner}/{repo}/pulls"
        return execute_api(
            {"endpoint": endpoint, "method": "POST", "body": body},
            config=config,
            client=client,
            audit_log=audit_log,
        )

    return _run_tool(args, endpoint=endpoint, operation=operation, config=_config, client=_client, audit_log=_audit_log)


TOOL_HANDLERS = {
    "github_identity": github_identity,
    "create_issue": create_issue,
    "add_issue_comment": add_issue_comment,
    "list_issues": list_issues,
    "issue_read": issue_read,
    "create_pull_request_review": create_pull_request_review,
    "merge_pull_request": merge_pull_request,
    "list_pull_requests": list_pull_requests,
    "pull_request_read": pull_request_read,
    "create_pull_request": create_pull_request,
}
